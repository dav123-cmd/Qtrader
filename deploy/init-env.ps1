$ErrorActionPreference = "Stop"
if (Test-Path .env.prod) { throw ".env.prod already exists. Delete it only if you are sure: a new database password will not change an existing database." }
function New-Secret($code) { (& python -c $code).Trim() }
$secret = New-Secret "import secrets; print(secrets.token_urlsafe(64))"
$db     = New-Secret "import secrets; print(secrets.token_hex(16))"
$redis  = New-Secret "import secrets; print(secrets.token_hex(16))"
$fernet = New-Secret "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
$text = (Get-Content .env.prod.example -Raw).Replace("__SECRET_KEY__", $secret).Replace("__DB_PASSWORD__", $db).Replace("__REDIS_PASSWORD__", $redis).Replace("__FERNET_KEY__", $fernet)
[System.IO.File]::WriteAllText((Join-Path (Get-Location) ".env.prod"), $text, (New-Object System.Text.UTF8Encoding $false))
Write-Host ".env.prod created. Back up FIELD_ENCRYPTION_KEY somewhere private and separate from your database backups."