#!/bin/sh
set -eu
umask 077
cd /backups
backup() (
    set -eu
    name="addiction-$(date -u +%Y%m%dT%H%M%SZ).dump"
    tmp=".$name.$$.part"
    trap 'rm -f "$tmp"' EXIT
    pg_dump --format=custom --no-owner --no-acl --file="$tmp"
    pg_restore --list "$tmp" >/dev/null
    mv "$tmp" "$name"
    # Never rotate on failed backup. Only this job's completed dumps qualify.
    find . -maxdepth 1 -type f -name 'addiction-*.dump' -mmin +10080 -delete
    echo "Backup completed: $name"
)
case "${1:-loop}" in
    once) backup ;;
    loop) while :; do sh /backup.sh once && sleep 86400 || sleep 300; done ;;
    check) find . -maxdepth 1 -type f -name 'addiction-*.dump' -mmin -1560 | grep -q . ;;
    *) exit 2 ;;
esac
