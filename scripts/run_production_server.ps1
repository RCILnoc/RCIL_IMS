<#
.SYNOPSIS
    Starts MPLS NOC IMS in production mode using Waitress WSGI server.

.EXAMPLE
    .\scripts\run_production_server.ps1 -ListenHost 0.0.0.0 -Port 8000 -Threads 8
#>
param(
    [string]$ListenHost = "0.0.0.0",
    [int]$Port = 8000,
    [int]$Threads = 8,
    [switch]$SkipCollectStatic,
    [switch]$RunMigrate
)

$ErrorActionPreference = "Stop"

$ProjectRoot = Split-Path -Parent $PSScriptRoot
$VenvPython = Join-Path $ProjectRoot ".venv\Scripts\python.exe"
$StartPgScript = Join-Path $PSScriptRoot "start_postgres.ps1"
$EnvPath = Join-Path $ProjectRoot ".env"

# Preflight: fail closed if DEBUG=True or SECRET_KEY is missing/placeholder
$EnvVars = @{}
if (Test-Path $EnvPath) {
    Get-Content $EnvPath | ForEach-Object {
        $line = $_.Trim()
        if ($line -and -not $line.StartsWith('#') -and $line.Contains('=')) {
            $parts = $line.Split('=', 2)
            $EnvVars[$parts[0].Trim()] = $parts[1].Trim()
        }
    }
}
$EffectiveDebug = if ($env:DEBUG) { $env:DEBUG } elseif ($EnvVars.ContainsKey('DEBUG')) { $EnvVars['DEBUG'] } else { 'False' }
if ($EffectiveDebug -match '^(1|true|yes|on)$') {
    throw "Production preflight failed: DEBUG is enabled ($EffectiveDebug). Set DEBUG=False in .env before running production server."
}
$EffectiveSecret = if ($env:SECRET_KEY) { $env:SECRET_KEY } elseif ($EnvVars.ContainsKey('SECRET_KEY')) { $EnvVars['SECRET_KEY'] } else { '' }
$PlaceholderSecrets = @(
    '',
    'django-insecure-change-me-for-production-railway-inventory',
    'change-this-to-a-secure-random-secret-key-in-production'
)
if ($PlaceholderSecrets -contains $EffectiveSecret) {
    throw "Production preflight failed: SECRET_KEY is missing or uses a known placeholder. Configure a strong SECRET_KEY in .env."
}

if (Test-Path $EnvPath) {
    $PgConfigured = Select-String -Path $EnvPath -Pattern '^\s*DB_ENGINE\s*=\s*postgresql' -Quiet
    if ($PgConfigured -and (Test-Path $StartPgScript)) {
        Write-Output "Ensuring PostgreSQL 17 cluster is running..."
        & $StartPgScript -Quiet
    }
}

if (-not (Test-Path $VenvPython)) {
    throw "Virtual environment Python not found at $VenvPython. Create .venv and install requirements.txt first."
}

Push-Location $ProjectRoot
try {
    if ($RunMigrate) {
        & $VenvPython manage.py migrate --noinput
        if ($LASTEXITCODE -ne 0) { throw "Database migration failed." }
    }
    if (-not $SkipCollectStatic) {
        & $VenvPython manage.py collectstatic --noinput
        if ($LASTEXITCODE -ne 0) { throw "collectstatic failed." }
    }

    Write-Output "Starting MPLS NOC IMS via Waitress on ${ListenHost}:${Port} ($Threads threads)..."
    & $VenvPython -m waitress "--host=$ListenHost" "--port=$Port" "--threads=$Threads" "config.wsgi:application"
}
finally {
    Pop-Location
}
