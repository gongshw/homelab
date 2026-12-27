#!/usr/bin/env bash
# Stage this Proxmox host's configuration into a single archive so that
# Duplicati (running in VM 101, which only sees /spool/workspace) can back it up.
#
# Installed on the PVE host as /usr/local/sbin/pve-config-backup.sh together with
# pve-config-backup.service / .timer (OnCalendar=03:15, Persistent=true).
#
# Output: /spool/workspace/pve-config/pve-config.tar.zst  (single file, overwritten;
# Duplicati keeps the history)
set -euo pipefail

DEST=/spool/workspace/pve-config
STAGE=$(mktemp -d /root/.pve-config-stage.XXXXXX)
trap 'rm -rf "$STAGE"' EXIT

mkdir -p "$STAGE/etc" "$STAGE/var/lib/pve-cluster" "$STAGE/root/.config/rclone" "$DEST"

# pmxcfs tree (/etc/pve) + the handful of plain files that make the host rebuildable.
tar -C / --ignore-failed-read --warning=no-file-ignored -cf - \
    etc/pve \
    etc/network \
    etc/hosts \
    etc/fstab \
    etc/resolv.conf \
    etc/systemd/system \
    2>/dev/null | tar -C "$STAGE" -xf -

# pmxcfs backing store. .backup gives a consistent copy (the DB is WAL mode).
sqlite3 /var/lib/pve-cluster/config.db ".backup '$STAGE/var/lib/pve-cluster/config.db'"

# rclone remote used by the openlist mount (contains the WebDAV credential).
if [ -f /root/.config/rclone/rclone.conf ]; then
    cp /root/.config/rclone/rclone.conf "$STAGE/root/.config/rclone/rclone.conf"
fi

printf 'host=%s\ndate=%s\n' "$(hostname)" "$(date -Is)" > "$STAGE/MANIFEST.txt"

tar -C "$STAGE" --zstd -cf "$DEST/.pve-config.tar.zst.tmp" .
chmod 0644 "$DEST/.pve-config.tar.zst.tmp"
mv -f "$DEST/.pve-config.tar.zst.tmp" "$DEST/pve-config.tar.zst"

# Keep the mount-point readable by the container user, nothing else.
chmod 0755 "$DEST"
echo "staged $(du -h "$DEST/pve-config.tar.zst" | cut -f1) -> $DEST/pve-config.tar.zst"
