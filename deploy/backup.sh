#!/usr/bin/env bash
# Back up the database: one dump per run, the last SILS_BACKUP_KEEP_DAYS kept.
# Run as the postgres user (sils-backup.timer does this nightly).
set -euo pipefail

db="${SILS_DB:-decision_intelligence}"
dir="${SILS_BACKUP_DIR:-/var/backups/sils}"
keep_days="${SILS_BACKUP_KEEP_DAYS:-7}"

# Dumps hold encrypted GitHub tokens and imported data: owner-only.
umask 077
mkdir -p "$dir"
file="$dir/$db-$(date -u +%Y%m%d-%H%M%S).dump"
pg_dump --format=custom --no-owner "$db" > "$file.partial"
# A dump that cannot be listed cannot be restored; never keep it.
pg_restore --list "$file.partial" > /dev/null
mv "$file.partial" "$file"
find "$dir" -name "$db-*.dump" -mtime +"$((keep_days - 1))" -delete
echo "Saved $file ($(du -h "$file" | cut -f1))"
