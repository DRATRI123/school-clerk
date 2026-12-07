#!/bin/sh
# Nightly encrypted backup of PostgreSQL and uploaded files; keeps 14 days.
# Restore drill (do it monthly): gpg -d db-*.sql.gz.gpg | gunzip | psql ...
set -eu
STAMP=$(date +%Y%m%d-%H%M%S)
OUT=/backups
pg_dump -h db -U schoolclerk schoolclerk | gzip > "$OUT/db-$STAMP.sql.gz"
tar czf "$OUT/files-$STAMP.tar.gz" -C /data files
if [ -n "${BACKUP_GPG_RECIPIENT:-}" ]; then
  for f in "$OUT/db-$STAMP.sql.gz" "$OUT/files-$STAMP.tar.gz"; do
    gpg --batch --yes --trust-model always -r "$BACKUP_GPG_RECIPIENT" -e "$f" && rm "$f"
  done
fi
find "$OUT" -type f -mtime +14 -delete
echo "backup $STAMP done"
