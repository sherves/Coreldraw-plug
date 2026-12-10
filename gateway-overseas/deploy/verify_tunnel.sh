#!/usr/bin/env bash
# Environment: Debian 12 and Xray 26.6.22. Uses temporary loopback listeners.
set -euo pipefail
umask 077

fail() { printf 'FAIL: %s\n' "$*" >&2; exit 1; }

xray=/usr/local/x-ui/bin/xray-linux-amd64
config=
credentials=
personal_config=
while (($#)); do
    case $1 in
        --help|-h)
            echo 'Usage: verify_tunnel.sh --config FILE --credentials FILE --personal-config FILE [--xray PATH]'
            exit 0 ;;
        --config|--credentials|--personal-config|--xray)
            (($# >= 2)) && [[ -n $2 && $2 != --* ]] || fail "$1 requires a value"
            case $1 in
                --config) config=$2 ;;
                --credentials) credentials=$2 ;;
                --personal-config) personal_config=$2 ;;
                --xray) xray=$2 ;;
            esac
            shift 2 ;;
        *) fail "unknown argument: $1" ;;
    esac
done

((EUID == 0)) || fail 'run as root to inspect the TCP 443 listener and its configuration'
[[ -f $config && -f $credentials && -f $personal_config ]] ||
    fail 'provide --config, --credentials and --personal-config as readable files'
if [[ $xray != */* ]]; then
    xray=$(command -v -- "$xray") || fail 'Xray not found. Provide --xray /path/to/xray'
fi
[[ -f $xray && -x $xray ]] || fail 'Xray not found or not executable. Provide --xray /path/to/xray'

deploy_dir=$(cd -- "$(dirname -- "$0")" && pwd)
health_url=http://127.0.0.1:8000/healthz
xray_env=(env -u XRAY_LOCATION_CONFDIR -u xray.location.confdir)

personal_listener_pid() {
    local listeners pattern='[(]"xray[^"]*",pid=([0-9]+),'
    listeners=$(ss -H -ltnp 'sport = :443') || return 1
    [[ $listeners =~ $pattern ]] || return 1
    printf '%s\n' "${BASH_REMATCH[1]}"
}

echo '[1/5] Recheck memory and listeners, then test the generated shop configuration'
free -m
exec 9>>/run/cdr-shop-xray.lock
flock -x 9
for port in 8000 10443; do
    listeners=$(ss -H -ltn "sport = :$port")
    [[ -z $listeners ]] || fail "TCP $port is occupied. The temporary check needs a free port"
done
personal_pid=$(personal_listener_pid) || fail 'cannot identify the personal Xray TCP 443 listener'

work=$(mktemp -d /tmp/cdr-shop-verify.XXXXXXXX)
probe_pid=
server_pid=
client_pid=
stop_child() {
    if [[ -n $1 ]]; then
        kill -- "$1" 2>/dev/null || true
        wait "$1" 2>/dev/null || true
    fi
}
cleanup() {
    local status=$?
    trap - EXIT
    stop_child "$client_pid"
    stop_child "$server_pid"
    stop_child "$probe_pid"
    rm -rf -- "$work"
    echo '[cleanup] Temporary clients, server, probe and files removed'
    exit "$status"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
trap 'exit 129' HUP

install -m 0600 -- "$config" "$work/production.json"
python3 "$deploy_dir/render_config.py" --check "$work/production.json"
if ! timeout 15 "${xray_env[@]}" "$xray" run -test -config "$work/production.json" >"$work/shop-test.log" 2>&1; then
    fail 'shop xray run -test failed. Run it privately for details'
fi
echo 'PASS: shop xray run -test'

wait_for_listener() {
    local port=$1 pid=$2 name=$3 listeners attempt
    for ((attempt = 0; attempt < 40; attempt++)); do
        kill -0 "$pid" 2>/dev/null || fail "$name exited before TCP $port was ready"
        listeners=$(ss -H -ltnp "sport = :$port")
        if [[ $listeners != *$'\n'* && $listeners == *"127.0.0.1:$port "* && $listeners == *"pid=$pid,"* ]]; then
            return 0
        fi
        sleep 0.2
    done
    fail "$name did not establish an exclusive loopback listener on TCP $port"
}

echo '[2/5] Start the loopback probe and temporary VLESS + REALITY instances'
socks_user=$(openssl rand -hex 16)
socks_pass=$(openssl rand -hex 16)
wrong_uuid=$(python3 -c 'import uuid; print(uuid.uuid4())')
client_configs=$(python3 - "$work" "$credentials" "$wrong_uuid" \
    3< <(printf '%s\n' "$socks_user" "$socks_pass") <<'PY'
import json
import os
from pathlib import Path
import re
import socket
import sys

work, credentials_path = map(Path, sys.argv[1:3])
with os.fdopen(3) as auth:
    username, password = auth.read().splitlines()
with credentials_path.open(encoding="utf-8") as source:
    credentials = json.load(source)
config = json.loads((work / "production.json").read_text(encoding="utf-8"))
inbound = config["inbounds"][0]
user = inbound["settings"]["clients"][0]
reality = inbound["streamSettings"]["realitySettings"]
for key, value in (
    ("CDR_SHOP_UUID", user["id"]),
    ("CDR_REALITY_TARGET", reality["target"]),
    ("CDR_REALITY_SERVER_NAME", reality["serverNames"][0]),
    ("CDR_REALITY_SHORT_ID", reality["shortIds"][0]),
):
    if credentials.get(key) != value:
        sys.exit(f"FAIL: credentials do not match the shop config for {key}")
public_key = credentials.get("CDR_REALITY_PUBLIC_KEY")
if not isinstance(public_key, str) or not re.fullmatch(r"[A-Za-z0-9_-]{43}", public_key):
    sys.exit("FAIL: missing or invalid CDR_REALITY_PUBLIC_KEY")

inbound["listen"] = "127.0.0.1"
config["log"]["access"] = str(work / "access.log")
(work / "server.json").write_text(json.dumps(config), encoding="utf-8")

with socket.socket() as listener:
    listener.bind(("127.0.0.1", 0))
    socks_port = listener.getsockname()[1]
print(socks_port)
for uuid in (user["id"], sys.argv[3]):
    client = {
        "log": {"loglevel": "warning", "access": "none"},
        "inbounds": [{
            "listen": "127.0.0.1", "port": socks_port, "protocol": "socks",
            "settings": {"auth": "password", "accounts": [{"user": username, "pass": password}], "udp": True},
        }],
        "outbounds": [{
            "protocol": "vless",
            "settings": {"vnext": [{
                "address": "127.0.0.1", "port": inbound["port"],
                "users": [{"id": uuid, "flow": user["flow"], "encryption": "none"}],
            }]},
            "streamSettings": {
                "network": "raw", "security": "reality",
                "realitySettings": {
                    "fingerprint": "chrome", "serverName": reality["serverNames"][0],
                    "password": public_key, "shortId": reality["shortIds"][0],
                },
            },
        }],
    }
    print(json.dumps(client))
PY
)
mapfile -t profiles <<< "$client_configs"
socks_port=${profiles[0]}
unset client_configs

python3 "$deploy_dir/healthcheck_server.py" >"$work/health.log" 2>&1 9>&- &
probe_pid=$!
wait_for_listener 8000 "$probe_pid" 'health probe'
echo 'PASS: TCP 8000 binds only to 127.0.0.1'

"${xray_env[@]}" "$xray" run -config "$work/server.json" >"$work/server.log" 2>&1 9>&- &
server_pid=$!
wait_for_listener 10443 "$server_pid" 'shop server'

start_client() {
    "${xray_env[@]}" "$xray" run -config stdin: < <(printf '%s\n' "$1") >"$work/client.log" 2>&1 9>&- &
    client_pid=$!
    wait_for_listener "$socks_port" "$client_pid" 'SOCKS client'
}

socks_curl() {
    printf 'proxy-user = "%s:%s"\n' "$socks_user" "$socks_pass" |
        curl -q --config - --noproxy '' --socks5 "127.0.0.1:$socks_port" \
            --silent --connect-timeout 3 --max-time 8 "$@"
}

require_access_log() {
    local marker=$1 attempt
    for ((attempt = 0; attempt < 30; attempt++)); do
        if grep -Fq -- "$marker" "$work/access.log"; then return 0; fi
        sleep 0.1
    done
    fail 'the temporary server did not log the expected routing or authentication decision'
}

check_health_through_tunnel() {
    local status
    status=$(socks_curl --output "$work/health.json" --write-out '%{http_code}' "$health_url") ||
        fail 'valid credentials could not connect through VLESS + REALITY'
    [[ $status == 200 ]] || fail "expected HTTP 200 through the tunnel, got $status"
    python3 -c 'import json, sys; data = json.load(sys.stdin); sys.exit(0 if data.get("status") == "ok" and data.get("ts") else 1)' \
        <"$work/health.json" || fail 'invalid health response from the loopback probe'
}

start_client "${profiles[1]}"
check_health_through_tunnel
require_access_log 'accepted tcp:127.0.0.1:8000 [cdr-shop-vless -> cdr-shop-loopback]'
echo 'PASS: valid credentials returned HTTP 200 and health JSON through the tunnel'

echo '[3/5] Check denial of other destination IPs, other ports, UDP and invalid credentials'
expect_no_http() {
    local status
    if status=$(socks_curl --output /dev/null --write-out '%{http_code}' "$1"); then
        fail "unexpected HTTP response ($status) through the tunnel for $1"
    fi
    [[ $status == 000 ]] || fail "unexpected HTTP response ($status) through the tunnel for $1"
}

expect_no_http 'http://1.1.1.1:8000/'
require_access_log 'accepted tcp:1.1.1.1:8000 [cdr-shop-vless >> blocked]'
echo 'PASS: other destination IP went to blackhole'

expect_no_http 'http://127.0.0.1:9999/'
require_access_log 'accepted tcp:127.0.0.1:9999 [cdr-shop-vless >> blocked]'
echo 'PASS: other destination port went to blackhole'

# Negotiate a real authenticated SOCKS5 UDP association and send a datagram.
python3 - "$socks_port" 3< <(printf '%s\n' "$socks_user" "$socks_pass") <<'PY'
import os
import socket
import struct
import sys

with os.fdopen(3, "rb") as auth:
    username, password = auth.read().splitlines()

with socket.create_connection(("127.0.0.1", int(sys.argv[1])), timeout=4) as control, \
        control.makefile("rb") as replies, socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as udp:
    control.sendall(b"\x05\x01\x02")  # SOCKS5, one method: username/password
    if replies.read(2) != b"\x05\x02":
        sys.exit("FAIL: SOCKS5 UDP authentication negotiation failed")
    control.sendall(b"\x01" + bytes([len(username)]) + username + bytes([len(password)]) + password)
    if replies.read(2) != b"\x01\x00":
        sys.exit("FAIL: SOCKS5 UDP authentication failed")

    udp.bind(("127.0.0.1", 0))
    address = socket.inet_aton("127.0.0.1")
    control.sendall(b"\x05\x03\x00\x01" + address + struct.pack("!H", udp.getsockname()[1]))
    if replies.read(4) != b"\x05\x00\x00\x01" or replies.read(4) != address:
        sys.exit("FAIL: SOCKS5 UDP associate did not return an IPv4 loopback relay")
    relay_port, = struct.unpack("!H", replies.read(2))
    udp.connect(("127.0.0.1", relay_port))
    udp.settimeout(3)
    udp.send(b"\x00\x00\x00\x01" + address + struct.pack("!H", 8000) + b"cdr-shop-udp-probe")
    try:
        udp.recv(4096)
    except TimeoutError:
        pass  # The shell also requires the matching blackhole decision in the server log.
    else:
        sys.exit("FAIL: received an unexpected UDP reply through the tunnel")
PY
require_access_log 'accepted udp:127.0.0.1:8000 [cdr-shop-vless >> blocked]'
echo 'PASS: UDP datagram reached the server and went to blackhole'

check_health_through_tunnel
stop_child "$client_pid"
client_pid=
start_client "${profiles[2]}"
expect_no_http "$health_url"
require_access_log "invalid request user id: $wrong_uuid"
echo 'PASS: server rejected the wrong VLESS UUID with the same REALITY settings'
stop_child "$client_pid"
client_pid=

echo '[4/5] Test the current personal configuration without opening its live log files'
python3 - "$personal_config" "$work/personal.json" <<'PY'
import json
from pathlib import Path
import sys

source, destination = map(Path, sys.argv[1:])
with source.open(encoding="utf-8") as handle:
    config = json.load(handle)
if not any(str(inbound.get("port")) == "443" for inbound in config.get("inbounds", [])):
    sys.exit("FAIL: the supplied personal config has no TCP 443 inbound")
config["log"] = {"loglevel": "none"}
destination.write_text(json.dumps(config), encoding="utf-8")
PY
if ! (cd -- "/proc/$personal_pid/cwd" &&
    timeout 15 "${xray_env[@]}" "/proc/$personal_pid/exe" run -test -config "$work/personal.json") >"$work/personal-test.log" 2>&1; then
    fail 'personal xray run -test failed. Check the file used by the running TCP 443 instance'
fi
echo 'PASS: personal xray run -test'

echo '[5/5] Confirm the original personal listener is still on TCP 443'
[[ $(personal_listener_pid) == "$personal_pid" ]] || fail 'the original Xray process is no longer listening on TCP 443'
echo "PASS: original Xray PID $personal_pid is still listening on TCP 443"
echo 'PASS: server-local tunnel acceptance. Verify public TCP 10443 and shop-network connectivity from the shop.'
