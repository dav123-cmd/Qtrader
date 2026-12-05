#!/bin/sh
# Nightly PostgreSQL backup: dump, verify the file can be read back, keep RETENTION_DAYS days.
export PGPASSWORD="$POSTGRES_PASSWORD"

run_backup() {
  ts=$(date -u +%Y%m%dT%H%M%SZ)
  out="/backups/qtx-$ts.dump"
  if pg_dump -h db -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc -f "$out.tmp"; then
    if pg_restore --list "$out.tmp" > /dev/null; then
      mv "$out.tmp" "$out"
      echo "backup ok: $out"
    else
      echo "backup FAILED verification"
      rm -f "$out.tmp"
    fi
  else
    echo "pg_dump FAILED"
    rm -f "$out.tmp"
  fi
  find /backups -name 'qtx-*.dump' -mtime +"${RETENTION_DAYS:-14}" -delete
}

if [ -n "$BACKUP_ONCE" ]; then
  run_backup
  exit 0
fi
while true; do
  run_backup
  sleep 86400
done