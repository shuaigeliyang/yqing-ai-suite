# Smoke test for yqing-daily (ASCII output only)
# Flow: login platform -> seed high-risk contents -> trigger report (engine UP)
#       -> kill engine -> trigger report (expect ENGINE_DOWN CRITICAL) -> show alerts/files
# NOTE: this script KILLS the process listening on port 8300 (engine). Restart engine after smoke.
$ErrorActionPreference = 'Stop'
$daily = 'http://127.0.0.1:8500'
$plat  = 'http://127.0.0.1:8400'
$root  = Split-Path -Parent $MyInvocation.MyCommand.Path

function Post-Json($url, $bodyObj, $token, $timeout = 120) {
    $json = $bodyObj | ConvertTo-Json -Compress -Depth 5
    $bytes = [System.Text.Encoding]::UTF8.GetBytes($json)
    $headers = @{}
    if ($token) { $headers['Authorization'] = "Bearer $token" }
    Invoke-RestMethod -Uri $url -Method Post -Body $bytes `
        -ContentType 'application/json; charset=utf-8' -Headers $headers -TimeoutSec $timeout
}
function Get-Json($url, $token) {
    $headers = @{}
    if ($token) { $headers['Authorization'] = "Bearer $token" }
    Invoke-RestMethod -Uri $url -Method Get -Headers $headers -TimeoutSec 60
}
function Test-Port($port) {
    [bool](netstat -ano | Select-String ":$port .*LISTENING")
}
function Kill-PortListener($port) {
    $conns = netstat -ano | Select-String ":$port .*LISTENING"
    foreach ($c in $conns) {
        $procId = ($c.ToString().Trim() -split '\s+')[-1]
        if ($procId -match '^\d+$') { taskkill /F /PID $procId 2>$null | Out-Null }
    }
}

# 0. preconditions
Write-Output ("[pre] platform={0} daily={1} engine={2}" -f (Test-Port 8400), (Test-Port 8500), (Test-Port 8300))
if (-not (Test-Port 8500)) { throw 'daily service not running on 8500' }
if (-not (Test-Port 8400)) { throw 'platform not running on 8400' }
if (-not (Test-Port 8300)) { throw 'engine not running on 8300 (needed for smoke)' }

# 1. login platform (auditor = service account, least privilege)
$login = Post-Json "$plat/api/auth/login" @{ username = 'auditor'; password = 'audit123' } $null
if ($login.code -ne 0) { throw "platform login failed: $($login.msg)" }
$token = $login.data.token
Write-Output "[plat-login] OK role=$($login.data.role)"

# 2. seed high-risk contents
$seeds = Get-Content "$root\high_risk_seeds.json" -Encoding UTF8 -Raw | ConvertFrom-Json
$i = 0
foreach ($s in $seeds) {
    $i++
    $r = Post-Json "$plat/api/content/submit" @{ text = $s.text; source = 'seed' } $token
    Write-Output "[seed$i] label=$($r.data.engineLabel) conf=$($r.data.confidence) level=$($r.data.riskLevel) status=$($r.data.ticketStatus)"
}

# 3. trigger daily report (engine UP)
$t1 = Post-Json "$daily/api/report/trigger" @{} $null 150
Write-Output "[trigger#1/engine-up] mode=$($t1.data.genMode) totalNew=$($t1.data.totalNew) high=$($t1.data.highCount) alerts=$($t1.data.alertCount) file=$($t1.data.file)"
$t1.data.alerts | ForEach-Object { Write-Output "  alert: [$($_.level)] $($_.rule)" }

# 4. engine DOWN -> trigger again (expect CRITICAL ENGINE_DOWN)
Kill-PortListener 8300
Start-Sleep -Seconds 3
Write-Output "[engine-killed] port 8300 alive = $(Test-Port 8300)"
$t2 = Post-Json "$daily/api/report/trigger" @{} $null 150
Write-Output "[trigger#2/engine-down] mode=$($t2.data.genMode) alerts=$($t2.data.alertCount)"
$t2.data.alerts | ForEach-Object { Write-Output "  alert: [$($_.level)] $($_.rule) - $($_.message)" }

# 5. alert history + report files
$a = Get-Json "$daily/api/alerts" $null
Write-Output "[alert-history] rows=$($a.data.Count)"
$a.data | Select-Object -First 8 | ForEach-Object { Write-Output "  $($_.createdAt) [$($_.level)] $($_.ruleCode)" }
$files = (Get-ChildItem (Join-Path $root 'reports') -Filter 'daily-*.md' -ErrorAction SilentlyContinue).Name
Write-Output "[report-files] $($files -join ', ')"
Write-Output '=== SMOKE DONE (engine is DOWN now, restart it!) ==='
