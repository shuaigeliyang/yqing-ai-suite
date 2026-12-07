# Smoke test for yqing-platform (ASCII output only; Chinese bodies read from UTF-8 files)
# Usage: powershell -NoProfile -ExecutionPolicy Bypass -File smoke.ps1
$ErrorActionPreference = 'Stop'
$base = 'http://127.0.0.1:8400'
$root = Split-Path -Parent $MyInvocation.MyCommand.Path

function Post-Json($url, $bodyObj, $token) {
    $json = $bodyObj | ConvertTo-Json -Compress
    $bytes = [System.Text.Encoding]::UTF8.GetBytes($json)
    $headers = @{}
    if ($token) { $headers['Authorization'] = "Bearer $token" }
    Invoke-RestMethod -Uri $url -Method Post -Body $bytes `
        -ContentType 'application/json; charset=utf-8' -Headers $headers -TimeoutSec 60
}

function Get-Json($url, $token) {
    $headers = @{}
    if ($token) { $headers['Authorization'] = "Bearer $token" }
    Invoke-RestMethod -Uri $url -Method Get -Headers $headers -TimeoutSec 30
}

# 0. start platform if not listening on 8400
$listen = netstat -ano | Select-String ':8400 .*LISTENING'
if (-not $listen) {
    Start-Process -FilePath 'java' -ArgumentList '-jar', "$root\target\yqing-platform-1.0.0.jar" `
        -WorkingDirectory $root -WindowStyle Hidden -RedirectStandardOutput "$root\platform.log" -RedirectStandardError "$root\platform.err"
    Write-Output '[boot] starting platform...'
    for ($i = 0; $i -lt 60; $i++) {
        Start-Sleep -Seconds 2
        if (netstat -ano | Select-String ':8400 .*LISTENING') { break }
    }
}
Write-Output "[boot] port 8400 = $(if (netstat -ano | Select-String ':8400 .*LISTENING') {'UP'} else {'DOWN'})"

# 1. login
$login = Post-Json "$base/api/auth/login" @{ username = 'admin'; password = 'admin123' } $null
if ($login.code -ne 0) { throw "login failed: $($login.msg)" }
$token = $login.data.token
Write-Output "[auth] login OK, role=$($login.data.role)"

# 2. submit content (engine is DOWN now -> expect PENDING_MANUAL fallback)
$submitBody = Get-Content "$root\smoke_body.json" -Encoding UTF8 -Raw | ConvertFrom-Json
$r1 = Post-Json "$base/api/content/submit" @{ text = $submitBody.text; source = 'weibo' } $token
Write-Output "[submit/engine-down] label=$($r1.data.engineLabel) level=$($r1.data.riskLevel) status=$($r1.data.ticketStatus) ticket=$($r1.data.ticketNo) contentId=$($r1.data.contentId)"

# 3. review FALSE_ALARM on that ticket (misjudge backflow)
$tickets = Get-Json "$base/api/tickets?size=5" $token
$t = $tickets.data.records | Where-Object { $_.status -eq 'PENDING_MANUAL' } | Select-Object -First 1
if ($t) {
    $r2 = Post-Json "$base/api/tickets/$($t.id)/review" @{ action = 'FALSE_ALARM'; comment = 'smoke-false-alarm' } $token
    Write-Output "[review] ticket=$($t.ticketNo) -> $($r2.data.status) by $($r2.data.reviewer)"
} else { Write-Output '[review] no PENDING_MANUAL ticket found, skip' }

# 4. stats + corpus
$s = Get-Json "$base/api/stats/overview" $token
Write-Output "[stats] engineUp=$($s.data.engineUp) pending=$($s.data.pending) manual=$($s.data.manual) misjudge=$($s.data.misjudge)"
$c = Get-Json "$base/api/corpus/misjudged" $token
Write-Output "[corpus] misjudged rows = $($c.data.Count)"
Write-Output '=== SMOKE DONE ==='
