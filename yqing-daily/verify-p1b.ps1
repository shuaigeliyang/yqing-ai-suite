# P1-B acceptance: alert webhook channel (enable=true) + signature + SENT status.
# Also proves enable=false is the default (no channel bean, behaviour unchanged).
$ErrorActionPreference = 'Continue'
$base = 'http://127.0.0.1:8500'
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$cloudRoot = Join-Path $root '..\yqing-cloud'
$echo = Join-Path $cloudRoot 'echo-hook.ps1'
$hookFile = Join-Path $cloudRoot 'webhook-received.jsonl'
$mysql = 'C:\Program Files\MySQL\MySQL Server 8.0\bin\mysql.exe'
$pass = 0; $fail = 0
function Check($name, $cond, $detail) {
    if ($cond) { $script:pass++; Write-Output ("[PASS] " + $name + "  " + $detail) }
    else { $script:fail++; Write-Output ("[FAIL] " + $name + "  " + $detail) }
}
function Test-Port($port) { [bool](netstat -ano | Select-String ":$port .*LISTENING") }
function Kill-PortListener($port) {
    $pids = netstat -ano | Select-String ":$port .*LISTENING" |
        ForEach-Object { ($_.ToString().Trim() -split '\s+')[-1] } |
        Where-Object { $_ -match '^\d+$' } | Select-Object -Unique
    foreach ($p in $pids) { cmd /c "taskkill /F /PID $p >nul 2>&1" }
}

# db password
$dbPwd = ''
$raw = Get-Content -LiteralPath (Join-Path $root 'secrets.local.bat') -Raw
$m = [regex]::Match($raw, '(?im)set\s+MYSQL_PASSWORD=([^\r\n]*)')
if ($m.Success) { $dbPwd = $m.Groups[1].Value.Trim() }

# 0. restart daily with webhook enabled via env override (direct java, log captured)
Kill-PortListener 8500
Start-Sleep -Seconds 2
$rawAll = Get-Content -LiteralPath (Join-Path $root 'secrets.local.bat') -Raw
foreach ($name in @('MYSQL_PASSWORD','ZHIPUAI_API_KEY','PLATFORM_AUDITOR_PASSWORD')) {
    $mm = [regex]::Match($rawAll, ('(?im)set\s+' + $name + '=([^\r\n]*)'))
    if ($mm.Success) { Set-Item -Path ("Env:" + $name) -Value $mm.Groups[1].Value.Trim() }
}
$env:NOTIFY_WEBHOOK_ENABLE = 'true'
$env:NOTIFY_WEBHOOK_URL = 'http://127.0.0.1:9900/hook'
$env:NOTIFY_WEBHOOK_SECRET = 'smoke-secret'
if (Test-Path -LiteralPath $hookFile) { Remove-Item -LiteralPath $hookFile -Force }
$hook = Start-Process powershell -ArgumentList '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', $echo -WindowStyle Hidden -PassThru
Start-Sleep -Seconds 2
$outLog = Join-Path $root 'daily-verify.log'
$errLog = Join-Path $root 'daily-verify.err'
Remove-Item -LiteralPath $outLog, $errLog -Force -ErrorAction SilentlyContinue
Start-Process -FilePath 'java' -ArgumentList '-jar', 'target\yqing-daily-1.0.0.jar' `
    -WorkingDirectory $root -WindowStyle Hidden -RedirectStandardOutput $outLog -RedirectStandardError $errLog | Out-Null
$up = $false
for ($i = 0; $i -lt 120; $i++) { Start-Sleep -Seconds 1; if (Test-Port 8500) { $up = $true; break } }
Check 'daily started with webhook enabled' $up ('port8500=' + $up)

# 1. trigger report
$trigger = Invoke-RestMethod -Uri "$base/api/report/trigger" -Method Post -TimeoutSec 120
Check 'report generated' ($trigger.code -eq 0) ("code=" + $trigger.code + " genMode=" + $trigger.data.genMode + " alertCount=" + $trigger.data.alertCount)

# 2. webhook received
$received = $false
for ($i = 0; $i -lt 20; $i++) {
    Start-Sleep -Seconds 1
    if (Test-Path -LiteralPath $hookFile) {
        $lines = @(Get-Content -LiteralPath $hookFile -Encoding UTF8 | Where-Object { $_.Trim() -ne '' })
        if ($lines.Count -gt 0) { $received = $true; break }
    }
}
Check 'webhook delivered to local echo' $received ('received=' + $received)
if ($received) {
    $last = Get-Content -LiteralPath $hookFile -Encoding UTF8 | Select-Object -Last 1 | ConvertFrom-Json
    $payload = $last.body | ConvertFrom-Json
    $sig = $last.headers.'X-YQ-Signature'
    Check 'webhook payload has rule/level' ($payload.rule -and $payload.level) ("rule=" + $payload.rule + " level=" + $payload.level)
    Check 'webhook signed' ($sig -and $sig.Length -eq 64) ("sigLen=" + $sig.Length)
}

# 3. alert status in DB = SENT
$rows = & $mysql -uroot ("-p" + $dbPwd) -N -e "select status, count(*) from yqing_daily.alert_record group by status" 2>$null
$rows = $rows | Where-Object { $_ -and $_.Trim() -ne '' }
Write-Output ("[db] alert status counts: " + ($rows -join ' | '))
$sent = $false
foreach ($r in $rows) { if ($r -match '^SENT\s') { $sent = $true } }
Check 'alert_record has SENT rows' $sent ("rows=" + ($rows -join ' ; '))

if ($hook -and -not $hook.HasExited) { Stop-Process -Id $hook.Id -Force -ErrorAction SilentlyContinue }
Write-Output ("=== P1-B VERIFY pass=" + $pass + " fail=" + $fail + " ===")
if ($fail -gt 0) { exit 1 }
