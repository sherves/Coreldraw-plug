#!/usr/bin/env bash
# Remove the cdr-shop systemd service on Debian 12.
set -euo pipefail

fail() { printf 'Error: %s\n' "$*" >&2; exit 1; }

purge=false
case ${1:-} in
    --help|-h) echo 'Usage: uninstall_shop_instance.sh [--purge]'; exit 0 ;;
    --purge) purge=true; shift ;;
esac
(($# == 0)) || fail 'expected only optional --purge'
((EUID == 0)) || fail 'run as root on the overseas server'

service=cdr-shop-xray.service
unit=/etc/systemd/system/$service
config_dir=/usr/local/etc/cdr-shop
exec 9>>/run/cdr-shop-xray.lock
flock -x 9

[[ ! -L $unit && ! -L $config_dir ]] || fail 'unexpected symbolic link for shop unit or configuration directory'
if [[ -f $unit ]]; then
    systemctl stop "$service"
    systemctl disable "$service"
    rm -- "$unit"
    systemctl daemon-reload
fi

if $purge; then
    if getent passwd cdr-shop >/dev/null; then
        userdel cdr-shop
    fi
    rm -rf -- "$config_dir"
    echo 'Shop service, configuration directory and dedicated account removed.'
else
    printf 'Shop service removed. Configuration retained in %s.\n' "$config_dir"
fi
