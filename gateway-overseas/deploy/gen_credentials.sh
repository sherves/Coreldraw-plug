#!/usr/bin/env bash
# Generate credentials on Debian 12 with Xray 26.6.22. JSON goes to stdout.
set -euo pipefail

usage() {
    echo 'Usage: gen_credentials.sh [--xray PATH] --target HOST:PORT --server-name NAME'
}

fail() { printf 'Error: %s\n' "$*" >&2; exit 1; }

xray=/usr/local/x-ui/bin/xray-linux-amd64
target=
server_name=
while (($#)); do
    case $1 in
        --help|-h) usage; exit 0 ;;
        --xray|--target|--server-name)
            (($# >= 2)) && [[ -n $2 && $2 != --* ]] || fail "$1 requires a value"
            case $1 in
                --xray) xray=$2 ;;
                --target) target=$2 ;;
                --server-name) server_name=$2 ;;
            esac
            shift 2 ;;
        *) fail "unknown argument: $1" ;;
    esac
done

[[ -n $target && -n $server_name ]] || fail 'provide --target and --server-name'
if [[ $xray != */* ]]; then
    xray=$(command -v -- "$xray") || fail 'Xray not found. Provide --xray /path/to/xray'
fi
[[ -f $xray && -x $xray ]] || fail 'Xray not found or not executable. Provide --xray /path/to/xray'
for command in openssl python3; do
    command -v "$command" >/dev/null || fail "missing dependency: $command"
done

uuid=$("$xray" uuid)
keys=$("$xray" x25519)
short_id=$(openssl rand -hex 8)

# Pass key material on stdin so it does not appear in process arguments.
printf '%s\n' "$uuid" "$short_id" "$keys" | python3 -c '
import json
import re
import sys
from uuid import UUID

uuid = sys.stdin.readline().strip()
short_id = sys.stdin.readline().strip()
fields = dict(tuple(part.strip() for part in line.split(":", 1))
              for line in sys.stdin if ":" in line)
private_key = fields.get("PrivateKey", "")
# Xray 26.6.22 calls the REALITY public key Password (PublicKey).
public_key = fields.get("Password (PublicKey)") or fields.get("Password") or fields.get("PublicKey", "")
try:
    if str(UUID(uuid)) != uuid or not re.fullmatch(r"[0-9a-f]{16}", short_id):
        raise ValueError
    if any(not re.fullmatch(r"[A-Za-z0-9_-]{43}", key) for key in (private_key, public_key)):
        raise ValueError
except ValueError:
    sys.exit("Error: unexpected output from xray uuid, xray x25519 or openssl rand")

print(json.dumps({
    "CDR_SHOP_UUID": uuid,
    "CDR_REALITY_TARGET": sys.argv[1],
    "CDR_REALITY_SERVER_NAME": sys.argv[2],
    "CDR_REALITY_PRIVATE_KEY": private_key,
    "CDR_REALITY_PUBLIC_KEY": public_key,
    "CDR_REALITY_SHORT_ID": short_id,
}, indent=2))
' "$target" "$server_name"
