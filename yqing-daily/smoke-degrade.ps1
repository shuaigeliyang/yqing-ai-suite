# Degradation-path smoke for yqing-daily (ASCII output only)
# TEST A: broken GLM key  -> expect genMode=RULE_FALLBACK + rule-template report
# TEST B: platform down   -> expect [CRITICAL] PLATFORM_DOWN + degraded report
# Restores BOTH services (daily with real key, platform) before exiting.
# NOTE: restarts 8500/8500 processes started outside will be re-owned by detached java.
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8   # PS5.1 控制台中文显示修复
$daily = 'http://127.0.0.1:8500'
$plat  = 'http://127.0.0.1:8400'
$root  = Split-Path -Parent $MyInvocation.MyCommand.Path
$platRoot = Join-Path (Split-Path -Parent $root) 'yqing-platform'

function Test-Port($port) {
    [bool](netstat -ano | Select-String ":$port .*LISTENING")
}
function Kill-PortListener($port) {
    # IPv4/IPv6 双监听同一 PID → 去重；taskkill stderr 走 cmd 吞掉（PS5.1 下会变终止错误）
    $pids = netstat -ano | Select-String ":$port .*LISTENING" |
        ForEach-Object { ($_.ToString().Trim() -split '\s+')[-1] } |
        Where-Object { $_ -match '^\d+$' } | Select-Object -Unique
    foreach ($p in $pids) { cmd /c "taskkill /F /PID $p >nul 2>&1" }
}
function Wait-Port($port, $sec = 60) {
    for ($i = 0; $i -lt $sec; $i++) {
        if (Test-Port $port) { return $true }
        Start-Sleep -Seconds 1
    }
    return $false
}
function Start-Daily([string]$key) {
    $env:ZHIPUAI_API_KEY = $key
    Start-Process java -ArgumentList '-jar', 'target\yqing-daily-1.0.0.jar' `
        -WorkingDirectory $root -WindowStyle Hidden | Out-Null
    if (-not (Wait-Port 8500 90)) { throw 'daily :8500 did not come up' }
}
function Trigger([string]$tag) {
    $t = Invoke-RestMethod -Uri "$daily/api/report/trigger" -Method Post `
        -ContentType 'application/json; charset=utf-8' -Body '{}' -TimeoutSec 150
    # 注意：函数内一律用 Write-Host（Write-Output 会混进返回值管道污染断言）
    Write-Host ("[{0}] code={1} mode={2} alerts={3} file={4}" -f `
        $tag, $t.code, $t.data.genMode, $t.data.alertCount, $t.data.file)
    $t.data.alerts | ForEach-Object { Write-Host ("    alert: [{0}] {1} - {2}" -f $_.level, $_.rule, $_.message) }
    return $t
}
function Show-ReportHead($t, [string]$expect, [string]$evidenceName) {
    if (-not $t.data.file) { Write-Host '    (no file field)'; return }
    $f = $t.data.file
    if (-not [System.IO.Path]::IsPathRooted($f)) { $f = Join-Path $root $f }
    if (Test-Path $f) {
        # 幂等覆盖会把本轮产物抹掉：先留证据副本
        Copy-Item $f (Join-Path $root ("reports\" + $evidenceName)) -Force
        $head = Get-Content $f -Encoding UTF8 -TotalCount 3
        $head | ForEach-Object { Write-Host ("    md| " + $_) }
        $hit = Select-String -Path $f -Pattern $expect -SimpleMatch -Quiet
        Write-Host ("    marker '{0}' present = {1} (evidence: reports\{2})" -f $expect, $hit, $evidenceName)
    } else {
        Write-Host ("    report file not found: " + $f)
    }
}

# ---------- preconditions ----------
Write-Output ("[pre] platform={0} daily={1}" -f (Test-Port 8400), (Test-Port 8500))
if (-not (Test-Port 8500)) { throw 'daily service not running on 8500' }
if (-not (Test-Port 8400)) { throw 'platform not running on 8400' }
$realKey = ''
$secretFile = "$root\secrets.local.bat"   # 凭证出库后真 Key 在 secrets.local.bat（旧版 bat 内联也兼容）
foreach ($cand in @($secretFile, "$root\start-daily.bat")) {
    if ((Test-Path $cand) -and -not $realKey) {
        $m = Select-String -Path $cand -Pattern 'ZHIPUAI_API_KEY=(.+)$'
        if ($m) { $realKey = $m.Matches[0].Groups[1].Value.Trim() }
    }
}
if (-not $realKey) { throw 'cannot resolve real ZHIPUAI_API_KEY (secrets.local.bat / start-daily.bat)' }
Write-Output '[pre] real key resolved from secrets file (kept private)'

# ---------- TEST A: broken GLM key ----------
Write-Output '=== TEST A: broken GLM key -> RULE_FALLBACK ==='
Kill-PortListener 8500
Start-Sleep -Seconds 2
Start-Daily 'broken-key-degrade-test'
$tA = Trigger 'A-trigger'
Show-ReportHead $tA '规则模板兜底版' 'evidence-testA-rulefallback.md'
$passA = ($tA.data.genMode -eq 'RULE_FALLBACK')

# restore daily with real key
Kill-PortListener 8500
Start-Sleep -Seconds 2
Start-Daily $realKey
Write-Output "[A-restore] daily :8500 back with real key = $(Test-Port 8500)"

# ---------- TEST B: platform down ----------
Write-Output '=== TEST B: platform down -> PLATFORM_DOWN CRITICAL ==='
Kill-PortListener 8400
Start-Sleep -Seconds 3
Write-Output "[B-setup] platform :8400 alive = $(Test-Port 8400)"
$tB = Trigger 'B-trigger'
Show-ReportHead $tB '降级' 'evidence-testB-platformdown.md'
$hasR0 = @($tB.data.alerts | Where-Object { $_.rule -eq 'PLATFORM_DOWN' }).Count -gt 0
Write-Output ("[B-check] PLATFORM_DOWN alert present = {0}" -f $hasR0)
$passB = $hasR0

# restore platform
Start-Process java -ArgumentList '-jar', 'target\yqing-platform-1.0.0.jar' `
    -WorkingDirectory $platRoot -WindowStyle Hidden | Out-Null
if (-not (Wait-Port 8400 90)) { throw 'platform :8400 did not come back' }
Write-Output "[B-restore] platform :8400 back = $(Test-Port 8400)"

# ---------- recovery ----------
Write-Output '=== RECOVERY: all up, trigger again ==='
Start-Sleep -Seconds 3
$tR = Trigger 'R-trigger'

Write-Output ("=== RESULT: TEST_A_RULE_FALLBACK={0} TEST_B_PLATFORM_DOWN={1} RECOVERY_MODE={2} ===" -f `
    $passA, $passB, $tR.data.genMode)
Write-Output '=== DEGRADE SMOKE DONE (all services restored) ==='
