# P1-A acceptance: route=deep -> LOW spot-check ticket; route=fast -> no ticket.
# Uses a local stub engine on :8300 (no LLM needed) to prove the business rule end to end.
$ErrorActionPreference = 'Continue'
$base = 'http://127.0.0.1:8400'
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$stub = Join-Path $root '..\_build\_rem_ops\stub-engine.py'
$python = 'D:\ano\envs\venv_ml\Scripts\python.exe'
$pass = 0; $fail = 0
function Check($name, $cond, $detail) {
    if ($cond) { $script:pass++; Write-Output ("[PASS] " + $name + "  " + $detail) }
    else { $script:fail++; Write-Output ("[FAIL] " + $name + "  " + $detail) }
}
function Post-Json($url, $obj, $token) {
    $h = @{}
    if ($token) { $h['Authorization'] = 'Bearer ' + $token }
    $bytes = [System.Text.Encoding]::UTF8.GetBytes(($obj | ConvertTo-Json -Compress))
    Invoke-RestMethod -Uri $url -Method Post -Body $bytes -ContentType 'application/json; charset=utf-8' -Headers $h -TimeoutSec 60
}

# 0. start stub engine if 8300 free
$stubProc = $null
if (-not (netstat -ano | Select-String ':8300 .*LISTENING')) {
    $stubProc = Start-Process -FilePath $python -ArgumentList $stub -WindowStyle Hidden -PassThru
    Start-Sleep -Seconds 2
}
Check 'stub engine listening on 8300' [bool](netstat -ano | Select-String ':8300 .*LISTENING') ('port8300=' + [bool](netstat -ano | Select-String ':8300 .*LISTENING'))

# 1. login
$login = Post-Json "$base/api/auth/login" @{ username = 'admin'; password = 'admin123' } $null
$token = $login.data.token
Check 'admin login' ($login.code -eq 0) ("code=" + $login.code)

# 2. normal + route=deep -> LOW spot-check ticket
$s1 = Post-Json "$base/api/content/submit" @{ text = 'DEEP normal sample for spot check'; source = 'verify' } $token
Check 'normal+deep -> LOW ticket' ($s1.data.riskLevel -eq 'LOW' -and $s1.data.ticketStatus -eq 'PENDING') ("level=" + $s1.data.riskLevel + " status=" + $s1.data.ticketStatus + " spotCheck=" + $s1.data.spotCheck)
Check 'normal+deep -> spotCheck=true' ($s1.data.spotCheck -eq $true) ("spotCheck=" + $s1.data.spotCheck)

# 3. normal + route=fast -> no ticket（判定用 ASCII 字段，中文响应在 PS5.1 会乱码）
$s2 = Post-Json "$base/api/content/submit" @{ text = 'FAST normal sample should publish'; source = 'verify' } $token
Check 'normal+fast -> no ticket' ($s2.data.ticketNo -eq '-' -and $s2.data.spotCheck -eq $false) ("ticket=" + $s2.data.ticketNo + " spotCheck=" + $s2.data.spotCheck)

# 4. risky label -> HIGH ticket
$s3 = Post-Json "$base/api/content/submit" @{ text = 'RISK shill sample for regression'; source = 'verify' } $token
Check 'shill -> HIGH ticket' ($s3.data.riskLevel -eq 'HIGH') ("level=" + $s3.data.riskLevel + " status=" + $s3.data.ticketStatus)

# 5. stats spotCheck counter
$stats = Invoke-RestMethod -Uri "$base/api/stats/overview" -Headers @{ Authorization = 'Bearer ' + $token } -TimeoutSec 30
Check 'stats.spotCheck >= 1' ($stats.data.spotCheck -ge 1) ("spotCheck=" + $stats.data.spotCheck + " pending=" + $stats.data.pending)

# 6. ticket list exposes spotCheck flag
$tickets = Invoke-RestMethod -Uri "$base/api/tickets?size=10" -Headers @{ Authorization = 'Bearer ' + $token } -TimeoutSec 30
$spotRows = @($tickets.data.records | Where-Object { $_.spotCheck -eq 1 })
Check 'ticket rows carry spotCheck=1' ($spotRows.Count -ge 1) ("spotRows=" + $spotRows.Count)

if ($stubProc -and -not $stubProc.HasExited) { Stop-Process -Id $stubProc.Id -Force -ErrorAction SilentlyContinue }
Write-Output ("=== P1-A VERIFY pass=" + $pass + " fail=" + $fail + " ===")
if ($fail -gt 0) { exit 1 }
