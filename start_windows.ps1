$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
if (-not (Test-Path ".venv\Scripts\python.exe")) {
    py -3 -m venv .venv
    if ($LASTEXITCODE -ne 0) { throw "Install Python 3.11+ first" }
    & ".venv\Scripts\python.exe" -m pip install -r requirements.txt
    if ($LASTEXITCODE -ne 0) { throw "Dependency installation failed" }
}
if (-not $env:DASHBOARD_PASSWORD -or $env:DASHBOARD_PASSWORD.Length -lt 16) {
    $secure = Read-Host "Choose a dashboard password (at least 16 characters)" -AsSecureString
    $ptr = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($secure)
    try { $env:DASHBOARD_PASSWORD = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($ptr) }
    finally { [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($ptr) }
}
Write-Host "Dashboard: http://127.0.0.1:8080  Username: owner"
& ".venv\Scripts\python.exe" app.py
