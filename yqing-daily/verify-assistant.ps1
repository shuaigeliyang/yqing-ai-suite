# AI workflow assistant integration smoke (40 checks across engine/platform/daily/regress). ASCII-only wrapper.
# Usage: powershell -NoProfile -ExecutionPolicy Bypass -File verify-assistant.ps1
$ErrorActionPreference = 'Continue'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$env:PYTHONIOENCODING = 'utf-8'
$py = 'D:\ano\envs\venv_ml\Scripts\python.exe'
$script = Join-Path $PSScriptRoot 'verify_assistant.py'
& $py $script
Write-Output ("exit=" + $LASTEXITCODE)
exit $LASTEXITCODE
