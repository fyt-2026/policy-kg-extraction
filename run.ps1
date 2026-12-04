# 用法：.\run.ps1 <pipeline 下的脚本.py> [参数...]   —— 用项目 .venv 运行某一步
$ErrorActionPreference = "Continue"
$env:PYTHONIOENCODING = "utf-8"
$env:PYTHONUTF8 = "1"
$env:HF_HUB_DOWNLOAD_TIMEOUT = "60"
$py = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"
Push-Location (Join-Path $PSScriptRoot "pipeline")
try {
    & $py @args 2>&1 | ForEach-Object { "$_" }
} finally {
    Pop-Location
}
