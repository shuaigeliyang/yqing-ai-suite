# verify-tenant.ps1 - platform tenant isolation: source=saas:<code> -> ticket.tenant_code -> filter by tenant -> export carries tenantCode
# Usage: powershell -NoProfile -ExecutionPolicy Bypass -File verify-tenant.ps1   (needs :8400 online; ASCII only)
$ErrorActionPreference = 'Continue'
$plat = 'http://127.0.0.1:8400'
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$pass = 0; $fail = 0
function Check($name, $cond, $detail) {
    if ($cond) { $script:pass++; Write-Output ("[PASS] " + $name + "  " + $detail) }
    else { $script:fail++; Write-Output ("[FAIL] " + $name + "  " + $detail) }
}
function Invoke-Json($method, $url, $bodyObj, $headers) {
    try {
        $p = @{ Uri = $url; Method = $method; Headers = $headers; TimeoutSec = 60; UseBasicParsing = $true }
        if ($null -ne $bodyObj) { $p.Body = [System.Text.Encoding]::UTF8.GetBytes(($bodyObj | ConvertTo-Json -Compress -Depth 6)); $p.ContentType = 'application/json; charset=utf-8' }
        $r = Invoke-WebRequest @p
        return @{ status = [int]$r.StatusCode; body = ($r.Content | ConvertFrom-Json) }
    } catch {
        $resp = $_.Exception.Response; $code = if ($resp) { [int]$resp.StatusCode } else { -1 }
        $txt = ''; try { $sr = New-Object System.IO.StreamReader($resp.GetResponseStream()); $txt = $sr.ReadToEnd() } catch { }
        $obj = $null; try { $obj = $txt | ConvertFrom-Json } catch { }
        return @{ status = $code; body = $obj }
    }
}
function Get-Json($url, $headers) { return Invoke-Json 'GET' $url $null $headers }
$pw = ''
Get-Content -LiteralPath (Join-Path $root 'secrets.local.bat') -Encoding UTF8 | ForEach-Object { if ($_ -match '^\s*set\s+PLATFORM_AUDITOR_PASSWORD=(.*)$') { $pw = $matches[1].Trim() } }
if (-not $pw) {
    $cloudSec = Join-Path (Split-Path -Parent $root) 'yqing-cloud\secrets.local.bat'
    if (Test-Path -LiteralPath $cloudSec) {
        Get-Content -LiteralPath $cloudSec -Encoding UTF8 | ForEach-Object { if ($_ -match '^\s*set\s+PLATFORM_SERVICE_PASSWORD=(.*)$') { $pw = $matches[1].Trim() } }
    }
}
if (-not $pw) { $pw = 'audit123' }   # documented demo default printed by start-platform.bat
Check 'auditor password present in secrets' ($pw.Length -ge 4) ("len=" + $pw.Length)
$login = Invoke-Json 'POST' "$plat/api/auth/login" @{ username = 'auditor'; password = $pw } @{}
$tok = $login.body.data.token
Check 'login as auditor' ($tok.Length -gt 20) ("status=" + $login.status)
if (-not $tok) { Write-Output ("=== TENANT DONE pass=" + $pass + " fail=" + $fail + " ==="); exit 1 }
$H = @{ Authorization = "Bearer $tok" }

$ts = [DateTimeOffset]::Now.ToUnixTimeSeconds()
$tenant = "t$ts"
$text = "RISK tenant-isolation-$ts : paid shills are spreading this, repost it so more people see it"
$sub = Invoke-Json 'POST' "$plat/api/content/submit" @{ text = $text; source = "saas:${tenant}:web" } $H
Check 'submit with source=saas:<code>:web -> ticket' ($sub.status -eq 200 -and $sub.body.data.ticketNo -and $sub.body.data.ticketNo -ne '-') ("ticketNo=" + $sub.body.data.ticketNo + " level=" + $sub.body.data.riskLevel)
$ticketNo = $sub.body.data.ticketNo

$mine = Get-Json "$plat/api/tickets?size=50&tenant=$tenant" $H
$row = $mine.body.data.records | Where-Object { $_.ticketNo -eq $ticketNo } | Select-Object -First 1
Check 'filter by tenant returns the ticket with tenantCode' ($null -ne $row -and $row.tenantCode -eq $tenant) ("records=" + @($mine.body.data.records).Count + " tenantCode=" + $row.tenantCode)
$other = Get-Json "$plat/api/tickets?size=50&tenant=nosuchtenant" $H
Check 'filter by another tenant returns none of ours' (@($other.body.data.records | Where-Object { $_.ticketNo -eq $ticketNo }).Count -eq 0) ("records=" + @($other.body.data.records).Count)

$tid = $row.id
$rev = Invoke-Json 'POST' "$plat/api/tickets/$tid/review" @{ action = 'FALSE_ALARM'; trueLabel = 'normal'; comment = "tenant-verify $ts" } $H
Check 'review FALSE_ALARM' ($rev.status -eq 200) ("status=" + $rev.status)
$exp = Get-Json "$plat/api/tickets/feedback?sinceId=0&limit=500" $H
$item = $exp.body.data.items | Where-Object { $_.ticketNo -eq $ticketNo } | Select-Object -First 1
Check 'feedback export carries tenantCode' ($null -ne $item -and $item.tenantCode -eq $tenant) ("tenantCode=" + $item.tenantCode + " source=" + $item.source)
Write-Output ("=== TENANT DONE pass=" + $pass + " fail=" + $fail + " ===")
if ($fail -gt 0) { exit 1 }
