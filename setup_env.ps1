# 一次性环境安装：创建 .venv 并安装 requirements.txt 中的固定版本
$ErrorActionPreference = "Continue"  # pip 会往 stderr 写提示，不能当错误中断
$root = $PSScriptRoot
$py = Join-Path $root ".venv\Scripts\python.exe"
if (-not (Test-Path $py)) { python -m venv (Join-Path $root ".venv") }
& $py -m pip install --timeout 60 torch==2.15.0 --index-url https://download.pytorch.org/whl/cpu
& $py -m pip install --timeout 60 -r (Join-Path $root "requirements.txt") --extra-index-url https://download.pytorch.org/whl/cpu
Write-Host "环境就绪：$py"
