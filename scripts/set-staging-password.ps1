# Choose a new password interactively in your own terminal. No values are displayed.
param([ValidateSet("reviewer", "bicf-owner")] [string]$Account = "reviewer")
$ErrorActionPreference = "Stop"
Push-Location (Split-Path -Parent $PSScriptRoot)
$previous = $env:DATABASE_URL
try {
    $env:DATABASE_URL = (neon connection-string --project-id weathered-frog-67965275 --database-name neondb --no-analytics 2>$null | Out-String).Trim()
    if ($LASTEXITCODE -ne 0 -or $env:DATABASE_URL -notmatch '^postgres(ql)?://') {
        throw 'Sign in to the Neon CLI for the BICF project first.'
    }
    & .\.venv\Scripts\python.exe manage.py changepassword $Account
    if ($LASTEXITCODE -ne 0) { throw 'Password was not updated.' }
    Write-Host "Sign in as $Account at https://bicf-staging.onrender.com/review/"
} finally {
    $env:DATABASE_URL = $previous
    Pop-Location
}
