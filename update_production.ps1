<#
  Update the production Knowledge Center with the code from the Dev-Abhishek branch.

  Only backend\ and frontend\ are updated. Production's KB content (863301644\,
  uploads\), database, runtime\ and .env stay as they are.

  Run from PowerShell opened with "Run as administrator" (needed to restart the service):

      .\update_production.ps1                         # update + go live (emails to real users)
      .\update_production.ps1 -PilotRedirect you@magicsoftware.com
                                                      # update, but every email goes to you
      .\update_production.ps1 -WhatIf                 # only show what would happen

  Steps
    1. Checks: admin rights, git, target folder, service
    2. Fetches Dev-Abhishek from GitHub and checks it has the expected files
       Pre-flight: runs the new code on a COPY of kb_system.db and stops if any
       existing user, KB, author or contribution count would change
    3. Backs up backend\, frontend\, .env and kb_system.db to <target>\backups\<timestamp>\
    4. Stops the service, checks out backend\ and frontend\ from Dev-Abhishek
    5. Makes sure .env has MAIL_CLIENT_SECRET (asks for it once) and KC_PUBLIC_URL
    6. Starts the service and checks the site answers and the mail worker started
    7. If anything in 4-6 fails, it rolls back automatically

  Rollback at any time:   .\rollback_production.ps1
#>
[CmdletBinding(SupportsShouldProcess = $true)]
param(
    [string]$Target = 'D:\Knowledge Base\Knowledge-Center-MSE1',
    [string]$Branch = 'Dev-Abhishek',
    [string]$PublicUrl = 'http://knowledgehub.mse.corp:8000',
    [string]$PilotRedirect = '',
    [string]$ServiceName = 'MagicKnowledgeCenter',
    [int]$Port = 8000,
    [switch]$NoService   # testing only: do not stop/start the Windows service
)

$ErrorActionPreference = 'Stop'
$Paths = @('backend', 'frontend')

function Write-Step([string]$t) { Write-Host "`n==> $t" -ForegroundColor Cyan }
function Fail([string]$t) { Write-Host "[STOPPED] $t" -ForegroundColor Red; exit 1 }

function Find-Git {
    $cmd = Get-Command git -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }
    foreach ($p in @((Join-Path $Target 'git_tools\portable_git\cmd\git.exe'), 'C:\Program Files\Git\cmd\git.exe')) {
        if (Test-Path $p) { return $p }
    }
    return $null
}

function Invoke-Git([string[]]$gitArgs) {
    # git writes progress to stderr; under Windows PowerShell 5.1 that must not count as an error.
    $prev = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try { $out = & $script:GitExe -c "safe.directory=*" -C $Target @gitArgs 2>&1 | ForEach-Object { "$_" } }
    finally { $ErrorActionPreference = $prev }
    if ($LASTEXITCODE -ne 0) { throw "git $($gitArgs -join ' ') failed: $($out -join ' ')" }
    return (($out | Where-Object { $_ -notmatch '^(From |remote:| \* branch)' }) -join "`n").Trim()
}

function Read-EnvValue([string]$path, [string]$key) {
    if (-not (Test-Path $path)) { return '' }
    foreach ($line in Get-Content -Path $path -Encoding UTF8) {
        $t = $line.Trim()
        if ($t.StartsWith("$key=")) { return $t.Substring($key.Length + 1).Trim().Trim('"').Trim("'") }
    }
    return ''
}

function Set-EnvValues([string]$path, [hashtable]$values, [string[]]$removeKeys) {
    $lines = @()
    if (Test-Path $path) { $lines = @(Get-Content -Path $path -Encoding UTF8) }
    $done = @{}
    $out = New-Object System.Collections.Generic.List[string]
    foreach ($line in $lines) {
        $t = $line.Trim()
        $key = $null
        if ($t -and -not $t.StartsWith('#') -and $t.Contains('=')) { $key = $t.Substring(0, $t.IndexOf('=')).Trim() }
        if ($key -and ($removeKeys -contains $key)) { continue }
        if ($key -and $values.ContainsKey($key)) {
            if (-not $done.ContainsKey($key)) { $out.Add("$key=$($values[$key])"); $done[$key] = $true }
            continue
        }
        $out.Add($line)
    }
    $missing = @($values.Keys | Where-Object { -not $done.ContainsKey($_) } | Sort-Object)
    if ($missing.Count -gt 0) {
        $out.Add('')
        $out.Add('# --- Email notifications ---')
        foreach ($k in $missing) { $out.Add("$k=$($values[$k])") }
    }
    [System.IO.File]::WriteAllLines($path, $out, (New-Object System.Text.UTF8Encoding($false)))
}

function Stop-KC {
    if ($NoService) { return }
    $svc = Get-Service -Name $ServiceName
    if ($svc.Status -ne 'Stopped') { Stop-Service -Name $ServiceName -Force; $svc.WaitForStatus('Stopped', [TimeSpan]::FromSeconds(30)) }
    Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue | ForEach-Object { Stop-Process -Id $_.OwningProcess -Force -ErrorAction SilentlyContinue }
    Start-Sleep -Seconds 2
}

function Start-KC {
    if ($NoService) { return $true }
    Start-Service -Name $ServiceName
    for ($i = 0; $i -lt 60; $i++) {
        Start-Sleep -Seconds 2
        try {
            $r = Invoke-WebRequest -Uri "http://127.0.0.1:$Port/" -UseBasicParsing -TimeoutSec 5
            if ($r.StatusCode -eq 200) { return $true }
        } catch { }
    }
    return $false
}

function Restore-Backup([string]$dir) {
    Write-Host "  Restoring backend and frontend from $dir" -ForegroundColor Yellow
    Stop-KC
    foreach ($p in $Paths) {
        robocopy (Join-Path $dir $p) (Join-Path $Target $p) /MIR /XD __pycache__ /NFL /NDL /NJH /NJS /NP | Out-Null
    }
    if (Test-Path (Join-Path $dir '.env')) { Copy-Item (Join-Path $dir '.env') (Join-Path $Target '.env') -Force }
    if (Start-KC) { Write-Host '  Previous version is running again.' -ForegroundColor Yellow }
    else { Write-Host "  The previous version did not answer on port $Port either. Check $Target\logs." -ForegroundColor Red }
}

# ------------------------------------------------------------------ 1. checks
Write-Step 'Checking'
$isAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $NoService -and -not $isAdmin -and -not $WhatIfPreference) { Fail 'Open PowerShell with "Run as administrator" and run this again (needed to restart the service).' }
if (-not (Test-Path (Join-Path $Target 'backend\main.py'))) { Fail "Not a Knowledge Center folder: $Target" }
if (-not (Test-Path (Join-Path $Target '.git'))) { Fail "Not a git checkout: $Target" }
$script:GitExe = Find-Git
if (-not $script:GitExe) { Fail 'git was not found.' }
if (-not $NoService -and -not (Get-Service -Name $ServiceName -ErrorAction SilentlyContinue)) { Fail "Service '$ServiceName' is not installed." }

# ------------------------------------------------------------------ 2. fetch
Write-Step "Fetching $Branch"
Invoke-Git @('fetch', 'origin', $Branch) | Out-Null
$newCommit = (Invoke-Git @('rev-parse', 'FETCH_HEAD')).ToString().Trim()
$newSubject = (Invoke-Git @('log', '-1', '--format=%h %ad %s', '--date=short', 'FETCH_HEAD')).ToString().Trim()
foreach ($f in 'backend/main.py', 'backend/notify.py', 'backend/mail_sender.py', 'backend/email_templates.py', 'frontend/app.js', 'frontend/index.html', 'update_production.ps1', 'rollback_production.ps1', 'tools/check_upgrade.py') {
    try { Invoke-Git @('cat-file', '-e', "FETCH_HEAD:$f") | Out-Null }
    catch { Fail "The fetched $Branch is missing $f. Nothing was changed." }
}
Write-Host "  Deploying : $newSubject"
Write-Host "  Target    : $Target"
Write-Host "  Links     : $PublicUrl"
if ($PilotRedirect) { Write-Host "  Mode      : PILOT - every email goes to $PilotRedirect" -ForegroundColor Yellow }
else { Write-Host '  Mode      : LIVE - emails go to the real recipients' -ForegroundColor Green }

# ------------------------------------------------------------------ pre-flight data check (read-only)
Write-Step 'Pre-flight check: running the new code on a COPY of the database'
$py = @((Join-Path $Target '.venv\Scripts\python.exe'), (Join-Path $Target 'runtime\python.exe')) | Where-Object { Test-Path $_ } | Select-Object -First 1
if (-not $py) { $pc = Get-Command python -ErrorAction SilentlyContinue; if ($pc) { $py = $pc.Source } }
if (-not $py) { Fail 'No Python found for the pre-flight check. Nothing was changed.' }
$checkDir = Join-Path $env:TEMP ('kc_upgrade_' + (Get-Date -Format 'yyyyMMddHHmmss'))
New-Item -ItemType Directory -Force -Path $checkDir -WhatIf:$false | Out-Null
try {
    $tarFile = Join-Path $checkDir 'new.tar'
    Invoke-Git @('archive', '--format=tar', '-o', $tarFile, 'FETCH_HEAD', 'backend', 'tools/check_upgrade.py') | Out-Null
    & tar -xf $tarFile -C $checkDir
    if ($LASTEXITCODE -ne 0) { Fail 'Could not unpack the new code for the check. Nothing was changed.' }
    $prev = $ErrorActionPreference; $ErrorActionPreference = 'Continue'
    & $py (Join-Path $checkDir 'tools\check_upgrade.py') --db (Join-Path $Target 'kb_system.db') --code $checkDir 2>&1 |
        ForEach-Object { "$_" } |
        Where-Object { $_ -notmatch 'ARC4|CryptographyDeprecation|^\[Help Indexer\]|^Discovered |^Successfully processed|^Indexing completed|^INFO' } |
        ForEach-Object { Write-Host "  $_" }
    $checkExit = $LASTEXITCODE
    $ErrorActionPreference = $prev
} finally {
    Remove-Item $checkDir -Recurse -Force -ErrorAction SilentlyContinue -WhatIf:$false
}
if ($checkExit -eq 1) { Fail 'The new code would change existing users or KB contributions (see above). Nothing was changed.' }
if ($checkExit -ne 0) { Fail 'The pre-flight check could not run (see above). Nothing was changed.' }
Write-Host '  Existing users, KBs and contributions are safe.' -ForegroundColor Green

$envPath = Join-Path $Target '.env'
$secret = Read-EnvValue $envPath 'MAIL_CLIENT_SECRET'
if (-not $secret -and -not $WhatIfPreference) {
    Write-Host '  .env has no MAIL_CLIENT_SECRET yet. Paste the Graph client secret (input is hidden):'
    $sec = Read-Host -AsSecureString '  MAIL_CLIENT_SECRET'
    $secret = [Runtime.InteropServices.Marshal]::PtrToStringAuto([Runtime.InteropServices.Marshal]::SecureStringToBSTR($sec))
    if (-not $secret) { Fail 'No secret entered. Nothing was changed.' }
}

if (-not $PSCmdlet.ShouldProcess($Target, "Update backend and frontend to $newSubject")) { exit 0 }

# ------------------------------------------------------------------ 3. backup
$stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
$backup = Join-Path $Target "backups\$stamp"
Write-Step "Backing up to $backup"
New-Item -ItemType Directory -Force -Path $backup | Out-Null
foreach ($p in $Paths) {
    robocopy (Join-Path $Target $p) (Join-Path $backup $p) /E /XD __pycache__ /NFL /NDL /NJH /NJS /NP | Out-Null
    if ($LASTEXITCODE -ge 8) { Fail "Backup of $p failed. Nothing was changed." }
}
foreach ($f in '.env', 'kb_system.db') {
    if (Test-Path (Join-Path $Target $f)) { Copy-Item (Join-Path $Target $f) (Join-Path $backup $f) -Force }
}
$oldCommit = (Invoke-Git @('rev-parse', 'HEAD')).ToString().Trim()
@{ stamp = $stamp; previous_commit = $oldCommit; deployed_commit = $newCommit; branch = $Branch; when = (Get-Date).ToString('s') } |
    ConvertTo-Json | Set-Content -Path (Join-Path $backup 'deploy-info.json') -Encoding UTF8

# ------------------------------------------------------------------ 4-6. update, configure, start
try {
    Write-Step 'Stopping the service'
    Stop-KC

    Write-Step "Updating backend and frontend from $Branch"
    Invoke-Git (@('checkout', 'FETCH_HEAD', '--') + $Paths + @('update_production.ps1', 'rollback_production.ps1')) | Out-Null
    Get-ChildItem (Join-Path $Target 'backend') -Filter '__pycache__' -Directory -Recurse -ErrorAction SilentlyContinue | Remove-Item -Recurse -Force -ErrorAction SilentlyContinue

    Write-Step 'Updating .env (other settings are kept)'
    $values = @{ 'MAIL_CLIENT_SECRET' = $secret; 'KC_PUBLIC_URL' = $PublicUrl.TrimEnd('/') }
    $remove = @('MAIL_PROVIDER')
    if ($PilotRedirect) { $values['MAIL_REDIRECT_ALL'] = $PilotRedirect } else { $remove += 'MAIL_REDIRECT_ALL' }
    Set-EnvValues -path $envPath -values $values -removeKeys $remove

    Write-Step 'Starting the service'
    if (-not (Start-KC)) { throw "The site did not answer on port $Port within 2 minutes." }
    if ($NoService) { Write-Host '  (Service not touched: -NoService)' } else { Write-Host "  Site is up on port $Port." -ForegroundColor Green }

    if (-not $NoService) {
        Start-Sleep -Seconds 3
        $logs = @(Get-ChildItem (Join-Path $Target 'logs') -Filter 'MagicService*.log' -ErrorAction SilentlyContinue | Where-Object { $_.LastWriteTime -gt (Get-Date).AddMinutes(-10) })
        if ($logs.Count -gt 0) {
            $lines = Select-String -Path ($logs | ForEach-Object { $_.FullName }) -Pattern '\[MAIL\]' | Select-Object -Last 4
            $lines | ForEach-Object { Write-Host "  $($_.Line)" }
        }
    }
} catch {
    Write-Host "`n[FAILED] $($_.Exception.Message)" -ForegroundColor Red
    Write-Host 'Rolling back automatically...' -ForegroundColor Yellow
    Restore-Backup $backup
    exit 1
}

Write-Host "`nDone. Production now runs $newSubject" -ForegroundColor Green
Write-Host "Backup  : $backup"
Write-Host 'Rollback: .\rollback_production.ps1'
Write-Host 'Next    : Admin suite > 7. Email & Notifications > check "Connected" > Send test.'
