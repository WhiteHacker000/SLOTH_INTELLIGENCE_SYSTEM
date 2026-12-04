#!/usr/bin/env bash
# Back up a database, restore it under a new name, and compare every table's
# row count. Used by CI: check-backup.sh DATABASE [OWNER]
set -euo pipefail

db="$1"
owner="${2:-$(whoami)}"
copy="${db}_restore_check"
dir="$(mktemp -d)"
here="$(cd "$(dirname "$0")" && pwd)"
trap 'dropdb --if-exists "$copy"; rm -rf "$dir"' EXIT

counts() {
  psql -tA -d "$1" -c "
    SELECT table_name, (xpath('/row/n/text()', query_to_xml(
      format('SELECT count(*) AS n FROM %I', table_name), false, true, '')))[1]
    FROM information_schema.tables
    WHERE table_schema = 'public' AND table_type = 'BASE TABLE'
    ORDER BY table_name"
}

SILS_DB="$db" SILS_BACKUP_DIR="$dir" "$here/backup.sh"
"$here/restore.sh" "$dir"/*.dump "$copy" "$owner"
if diff <(counts "$db") <(counts "$copy"); then
  echo "Restore matches: $(counts "$copy" | tr '\n' ' ')"
else
  echo "Restored row counts differ" >&2
  exit 1
fi
