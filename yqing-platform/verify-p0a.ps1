# P0-A acceptance: BCrypt migration + RBAC regression. ASCII output only.
$ErrorActionPreference = 'Continue'
$base = 'http://127.0.0.1:8400'
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$mysql = 'C:\Program Files\MySQL\MySQL Server 8.0\bin\mysql.exe'
$pass = 0; $fail = 0
function Check($name, $cond, $detail) {
    if ($cond) { $script:pass++; Write-Output ("[PASS] " + $name + "  " + $detail) }
    else { $script:fail++; Write-Output ("[FAIL] " + $name + "  " + $detail) }
}
function Post-Json($url, $obj) {
    $bytes = [System.Text.Encoding]::UTF8.GetBytes(($obj | ConvertTo-Json -Compress))
    Invoke-RestMethod -Uri $url -Method Post -Body $bytes -ContentType 'application/json' -TimeoutSec 30
}

# read db password (never printed)
$dbPwd = ''
$raw = Get-Content -LiteralPath (Join-Path $root 'secrets.local.bat') -Raw
$m = [regex]::Match($raw, '(?im)set\s+MYSQL_PASSWORD=([^\r\n]*)')
if ($m.Success) { $dbPwd = $m.Groups[1].Value.Trim() }
Check 'db password loaded' ($dbPwd.Length -gt 0) ("len=" + $dbPwd.Length)

# 1. admin login (legacy SHA-256 -> lazy rehash)
$a = Post-Json "$base/api/auth/login" @{ username = 'admin'; password = 'admin123' }
Check 'admin login code=0' ($a.code -eq 0) ("code=" + $a.code + " role=" + $a.data.role)

# 2. auditor login (same migration path)
$b = Post-Json "$base/api/auth/login" @{ username = 'auditor'; password = 'audit123' }
Check 'auditor login code=0' ($b.code -eq 0) ("code=" + $b.code + " role=" + $b.data.role)

# 3. DB readback: both rows must be bcrypt now
$rows = & $mysql -uroot ("-p" + $dbPwd) -N -e "select username, left(password,4) from yqing.sys_user order by id" 2>$null
$rows = $rows | Where-Object { $_ -and $_.Trim() -ne '' }
Write-Output ("[db] " + ($rows -join ' | '))
$okPrefix = $true
foreach ($r in $rows) {
    $parts = $r -split "`t"
    $name = $parts[0].Trim()
    $prefix = if ($parts.Count -ge 2) { $parts[1].Trim() } else { '' }
    if ($name -in @('admin', 'auditor')) {
        if (-not $prefix.StartsWith('$2')) { $okPrefix = $false }
    } else {
        Write-Output ("[db-info] pre-existing account not migrated yet (will migrate on first login): " + $name + " prefix=" + $prefix)
    }
}
Check 'admin/auditor passwords are bcrypt ($2 prefix)' $okPrefix ("rows=" + $rows.Count)

# 4. RBAC regression: auditor -> GET /api/auth/users must be 403
$hdr = @{ Authorization = 'Bearer ' + $b.data.token }
$rbacCode = 0
try {
    Invoke-RestMethod -Uri "$base/api/auth/users" -Headers $hdr -TimeoutSec 30 | Out-Null
    $rbacCode = 200
} catch {
    $resp = $_.Exception.Response
    if ($resp) { $rbacCode = [int]$resp.StatusCode } else { $rbacCode = -1 }
}
Check 'auditor GET /api/auth/users -> 403' ($rbacCode -eq 403) ("status=" + $rbacCode)

# 5. admin can still list users
$hdr2 = @{ Authorization = 'Bearer ' + $a.data.token }
$adminCode = 0
try {
    $u = Invoke-RestMethod -Uri "$base/api/auth/users" -Headers $hdr2 -TimeoutSec 30
    $adminCode = 200
} catch { $adminCode = if ($_.Exception.Response) { [int]$_.Exception.Response.StatusCode } else { -1 } }
Check 'admin GET /api/auth/users -> 200' ($adminCode -eq 200) ("status=" + $adminCode)

Write-Output ("=== P0-A VERIFY pass=" + $pass + " fail=" + $fail + " ===")
if ($fail -gt 0) { exit 1 }
