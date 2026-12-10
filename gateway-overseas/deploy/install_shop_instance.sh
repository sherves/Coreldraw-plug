#!/usr/bin/env bash
# Environment: Debian 12 (systemd) and Xray 26.6.22.
set -euo pipefail
umask 077

fail() { printf 'Error: %s\n' "$*" >&2; exit 1; }

deploy_dir=$(cd -- "$(dirname -- "$0")" && pwd)
service=cdr-shop-xray.service
unit=/etc/systemd/system/$service
config_dir=/usr/local/etc/cdr-shop
config=$config_dir/config.json
xray=/usr/local/x-ui/bin/xray-linux-amd64
source_config=

while (($#)); do
    case $1 in
        --help|-h)
            echo 'Usage: install_shop_instance.sh --config FILE [--xray PATH]'
            exit 0 ;;
        --config|--xray)
            (($# >= 2)) && [[ -n $2 && $2 != --* ]] || fail "$1 requires a value"
            if [[ $1 == --config ]]; then source_config=$2; else xray=$2; fi
            shift 2 ;;
        *) fail "unknown argument: $1" ;;
    esac
done

((EUID == 0)) || fail 'run as root on the overseas server'
[[ -f $source_config && -r $source_config ]] || fail 'provide a readable rendered file with --config'
if [[ $xray != */* ]]; then
    xray=$(command -v -- "$xray") || fail 'Xray not found. Provide --xray /path/to/xray'
fi
xray=$(realpath -e -- "$xray") || fail 'Xray not found. Provide --xray /path/to/xray'
[[ -f $xray && -x $xray ]] || fail 'provide an executable Xray binary with --xray'
[[ $xray != *[[:cntrl:]]* ]] || fail 'Xray path contains a control character'

echo '[1/4] Recheck available memory and TCP 10443'
free -m
exec 9>>/run/cdr-shop-xray.lock
flock -x 9
listeners=$(ss -H -ltnp 'sport = :10443')
if [[ -n $listeners ]]; then
    main_pid=$(systemctl show --property=MainPID --value "$service" || true)
    [[ $main_pid =~ ^[1-9][0-9]*$ && $listeners != *$'\n'* && $listeners == *"pid=$main_pid,"* ]] ||
        fail 'TCP 10443 is already occupied by another listener'
fi

echo '[2/4] Validate the shop policy and Xray configuration'
work=$(mktemp -d /tmp/cdr-shop-install.XXXXXXXX)
staged_unit=
staged_config=
changes_started=false
enable_attempted=false
was_active=false
was_enabled=false
unit_changed=false
config_changed=false

cleanup() {
    local status=$? keep_backup=false
    trap - EXIT
    if ((status != 0)) && $changes_started; then
        echo 'Restoring the previous shop service state' >&2
        (
            if $enable_attempted && ! $was_enabled; then systemctl disable "$service" || exit; fi
            systemctl stop "$service" || exit
            if $config_changed; then
                if [[ -f $work/config.previous ]]; then
                    install -o cdr-shop -g cdr-shop -m 0600 -- "$work/config.previous" "$config" || exit
                else
                    rm -f -- "$config" || exit
                fi
            fi
            if $unit_changed; then
                if [[ -f $work/unit.previous ]]; then
                    install -o root -g root -m 0644 -- "$work/unit.previous" "$unit" || exit
                else
                    rm -f -- "$unit" || exit
                fi
                systemctl daemon-reload || exit
            fi
            if $was_active; then systemctl start "$service"; fi
        ) || {
            keep_backup=true
            printf 'Error: restoring %s failed. Previous files are in %s.\n' "$service" "$work" >&2
        }
    fi
    [[ -z $staged_unit ]] || rm -f -- "$staged_unit"
    [[ -z $staged_config ]] || rm -f -- "$staged_config"
    if ! $keep_backup; then rm -rf -- "$work"; fi
    exit "$status"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

install -m 0600 -- "$source_config" "$work/config.json"
python3 "$deploy_dir/render_config.py" --check "$work/config.json"
if ! timeout 15 env -u XRAY_LOCATION_CONFDIR -u xray.location.confdir \
    "$xray" run -test -config "$work/config.json" >"$work/test.log" 2>&1; then
    fail 'Xray rejected the shop configuration. Run its -test privately for details'
fi

echo '[3/4] Prepare the dedicated system user, configuration and unit'
for path in "$config_dir" "$config" "$unit"; do
    [[ ! -L $path ]] || fail "unexpected symbolic link: $path"
done
if ! getent passwd cdr-shop >/dev/null; then
    group_option=(--user-group)
    if getent group cdr-shop >/dev/null; then group_option=(--gid cdr-shop); fi
    useradd --system "${group_option[@]}" --no-create-home --home-dir "$config_dir" \
        --shell /usr/sbin/nologin cdr-shop
fi
account=$(getent passwd cdr-shop)
[[ $account == *:/usr/sbin/nologin && $(id -gn cdr-shop) == cdr-shop && $(id -u cdr-shop) != 0 ]] ||
    fail 'existing cdr-shop account must be unprivileged, with group cdr-shop and shell /usr/sbin/nologin'
runuser -u cdr-shop -- test -x "$xray" || fail 'cdr-shop cannot execute the selected Xray binary'
install -d -o root -g cdr-shop -m 0750 -- "$config_dir"

staged_config=$(mktemp "$config_dir/.config.XXXXXXXX")
staged_unit=$(mktemp "/etc/systemd/system/.cdr-shop-xray.XXXXXXXX")
install -o cdr-shop -g cdr-shop -m 0600 -- "$work/config.json" "$staged_config"
# Escape systemd quoting and specifiers in the executable path.
unit_xray=${xray//\\/\\\\}
unit_xray=${unit_xray//\"/\\\"}
unit_xray=${unit_xray//%/%%}
cat >"$staged_unit" <<EOF
[Unit]
Description=CDR shop Xray tunnel
After=network-online.target
Wants=network-online.target

[Service]
User=cdr-shop
Group=cdr-shop
WorkingDirectory=$config_dir
ExecStart=:"$unit_xray" run -config $config
UnsetEnvironment=XRAY_LOCATION_CONFDIR
Restart=on-failure
RestartSec=2
RestartPreventExitStatus=23
NoNewPrivileges=true
ProtectSystem=strict
UMask=0077

[Install]
WantedBy=multi-user.target
EOF
chmod 0644 "$staged_unit"

if systemctl is-active --quiet "$service"; then was_active=true; fi
if systemctl is-enabled --quiet "$service"; then was_enabled=true; fi
if [[ -f $config ]]; then cp -- "$config" "$work/config.previous"; fi
if [[ -f $unit ]]; then cp -- "$unit" "$work/unit.previous"; fi
if ! cmp -s -- "$staged_config" "$config"; then config_changed=true; fi
if ! cmp -s -- "$staged_unit" "$unit"; then unit_changed=true; fi

echo '[4/4] Start the shop service and enable it after the listener is ready'
changes_started=true
mv -fT -- "$staged_config" "$config"
mv -fT -- "$staged_unit" "$unit"
if $unit_changed; then systemctl daemon-reload; fi
if $was_active && { $config_changed || $unit_changed; }; then
    systemctl restart "$service"
else
    systemctl start "$service"
fi

for ((attempt = 0; attempt < 30; attempt++)); do
    main_pid=$(systemctl show --property=MainPID --value "$service")
    listeners=$(ss -H -ltnpe 'sport = :10443')
    # Go can serve IPv4 through a dual-stack wildcard socket that ss -4 omits.
    if [[ $main_pid != 0 && $listeners != *$'\n'* && $listeners == *"pid=$main_pid,"* ]] &&
        { [[ $listeners == *' 0.0.0.0:10443 '* ]] ||
            [[ $listeners == *' *:10443 '* && " $listeners " == *' v6only:0 '* ]]; }; then
        enable_attempted=true
        systemctl enable "$service"
        echo 'Shop service is active and listening on TCP 10443.'
        exit 0
    fi
    sleep 0.2
done
fail "shop service did not listen on TCP 10443. Check journalctl -u $service"
