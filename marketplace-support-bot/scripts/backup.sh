#!/bin/sh
set -eu

backup_dir=${1:-./backups}
mkdir -p "$backup_dir"
timestamp=$(date -u +%Y%m%dT%H%M%SZ)
target="$backup_dir/marketbot-$timestamp.sql.gz"

docker compose --env-file .env.production -f compose.production.yaml exec -T db \
  pg_dump -U marketbot -d marketbot --clean --if-exists | gzip > "$target"

test -s "$target"
echo "Backup created: $target"
