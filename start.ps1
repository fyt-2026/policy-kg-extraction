# Start the app on loopback only (127.0.0.1). Usage: .\start.ps1 [-Port 8780]
# ASCII only on purpose: Windows PowerShell 5.1 reads BOM-less files as ANSI.
param([int]$Port = 8780)
$ErrorActionPreference = "Stop"
$env:PYTHONIOENCODING = "utf-8"
$env:PYTHONUTF8 = "1"
$env:HF_HUB_DOWNLOAD_TIMEOUT = "60"
$py = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $py)) { Write-Host "No .venv yet: run .\setup_env.ps1 first"; exit 1 }
if (-not (Test-Path (Join-Path $PSScriptRoot "data\index\emb.npy"))) { Write-Host "No index yet: run .\run_pipeline.ps1 first"; exit 1 }
Write-Host "Policy document graph -> http://127.0.0.1:$Port   (loading indexes takes about 25 s; login fyt2026 / fyt2026)"
Set-Location $PSScriptRoot
$ErrorActionPreference = "Continue"  # uvicorn logs to stderr
& $py -m uvicorn app.main:app --host 127.0.0.1 --port $Port --log-level warning
