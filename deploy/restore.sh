#!/usr/bin/env bash
# Restore a dump into a NEW database: restore.sh FILE NEW_DATABASE [OWNER]
# Run as the postgres user. It never overwrites an existing database; to
# replace the live one, follow "Restoring a backup" in docs/deployment.md.
set -euo pipefail

file="$1"
db="$2"
owner="${3:-decision_intelligence}"

if [ -n "$(psql -tAc "SELECT 1 FROM pg_database WHERE datname = '$db'" postgres)" ]; then
  echo "Database $db already exists; pick a new name." >&2
  exit 1
fi
createdb --owner="$owner" "$db"
# Extensions need a superuser; everything else is restored as the owner.
psql -q -d "$db" -c "CREATE EXTENSION IF NOT EXISTS vector"
pg_restore --no-owner --no-comments --role="$owner" --exit-on-error -d "$db" "$file"
echo "Restored $file into $db"
