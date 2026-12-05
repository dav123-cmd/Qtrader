param(
  [Parameter(Position = 0)][string]$Command = "help",
  [Parameter(ValueFromRemainingArguments = $true)][string[]]$Rest
)
$ErrorActionPreference = "Stop"
$base = @("compose", "--env-file", ".env.prod", "-f", "docker-compose.prod.yml")
switch ($Command) {
  "init"      { & "$PSScriptRoot\init-env.ps1" }
  "config"    { docker @base config --quiet; Write-Host "Compose file is valid." }
  "up"        { New-Item -ItemType Directory -Force backups | Out-Null; docker @base up -d --build }
  "down"      { docker @base down }
  "ps"        { docker @base ps }
  "logs"      { docker @base logs -f --tail 100 @Rest }
  "manage"    { docker @base exec web python manage.py @Rest }
  "preflight" { docker @base exec web python manage.py preflight }
  "test"      { docker @base run --rm -e RUN_MIGRATIONS=false web python manage.py test @Rest }
  "backup-now" { docker @base exec backup sh -c 'tr -d "\r" < /scripts/backup.sh | BACKUP_ONCE=1 sh' }
  "restore" {
    if (-not $Rest) { throw "Usage: .\deploy\qtx.ps1 restore backups\qtx-YYYYMMDDTHHMMSSZ.dump" }
    $file = (Resolve-Path $Rest[0]).Path
    docker @base stop web worker worker-backtests beat caddy
    docker @base cp $file db:/tmp/restore.dump
    docker @base exec db sh -c 'pg_restore -U "$POSTGRES_USER" -d "$POSTGRES_DB" --clean --if-exists --no-owner /tmp/restore.dump; rm -f /tmp/restore.dump'
    docker @base up -d
  }
  default     { Write-Host "Commands: init, config, up, down, ps, logs, manage, preflight, test, backup-now, restore" }
}