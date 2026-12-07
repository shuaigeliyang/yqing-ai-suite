$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
& mvn package -DskipTests -q
if ($LASTEXITCODE -ne 0) { Write-Output 'BUILD_FAILED'; exit 1 }
Write-Output 'BUILD_OK'
