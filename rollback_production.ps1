<#
  Roll the production Knowledge Center back to the code it ran before an update.

  Run from PowerShell opened with "Run as administrator":

      .\rollback_production.ps1                       # undo the latest update
      .\rollback_production.ps1 -Backup 20261208-153000
      .\rollback_production.ps1 -RestoreDatabase      # also put back the database from before the update
      .\rollback_production.ps1 -List                 # show available backups

  It restores backend\ and frontend\ exactly as they were, and .env, then restarts
  the service. The database is kept by default: the update only ADDS columns and an
  email table, which the previous version simply ignores, so no KBs, users or
  comments added since the update are lost. Use -RestoreDatabase only if the
  database itself is the problem (everything written since the update is lost).
#>
[CmdletBinding(SupportsShouldProcess = $true)]
param(
    [string]$Target = 'D:\Knowledge Base\Knowledge-Center-MSE1',
    [string]$Backup = '',
    [switch]$RestoreDatabase,
    [switch]$List,
    [string]$ServiceName = 'MagicKnowledgeCenter',
    [int]$Port = 8000,
    [switch]$NoService   # testing only
)

$ErrorActionPreference = 'Stop'
function Fail([string]$t) { Write-Host "[STOPPED] $t" -ForegroundColor Red; exit 1 }

$root = Join-Path $Target 'backups'
$all = @(Get-ChildItem $root -Directory -ErrorAction SilentlyContinue | Where-Object { Test-Path (Join-Path $_.FullName 'deploy-info.json') } | Sort-Object Name -Descending)
if ($List) {
    if ($all.Count -eq 0) { Write-Host 'No update backups found.'; exit 0 }
    foreach ($b in $all) {
        $info = Get-Content (Join-Path $b.FullName 'deploy-info.json') -Raw | ConvertFrom-Json
        Write-Host ("{0}   before: {1}   deployed: {2}" -f $b.Name, $info.previous_commit.Substring(0, 7), $info.deployed_commit.Substring(0, 7))
    }
    exit 0
}

$isAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $NoService -and -not $isAdmin -and -not $WhatIfPreference) { Fail 'Open PowerShell with "Run as administrator" and run this again.' }
if ($all.Count -eq 0) { Fail "No update backups found in $root" }
$dir = if ($Backup) { Join-Path $root $Backup } else { $all[0].FullName }
foreach ($p in 'backend\main.py', 'frontend\app.js') { if (-not (Test-Path (Join-Path $dir $p))) { Fail "Backup is incomplete: $dir (missing $p)" } }
if ($RestoreDatabase -and -not (Test-Path (Join-Path $dir 'kb_system.db'))) { Fail "This backup has no kb_system.db: $dir" }

Write-Host "Rolling back to the backup in $dir"
if ($RestoreDatabase) { Write-Host 'The database will also be restored: everything saved since that update is lost.' -ForegroundColor Yellow }
if (-not $PSCmdlet.ShouldProcess($Target, "Restore code from $dir")) { exit 0 }

if (-not $NoService) {
    $svc = Get-Service -Name $ServiceName
    if ($svc.Status -ne 'Stopped') { Stop-Service -Name $ServiceName -Force; $svc.WaitForStatus('Stopped', [TimeSpan]::FromSeconds(30)) }
    Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue | ForEach-Object { Stop-Process -Id $_.OwningProcess -Force -ErrorAction SilentlyContinue }
    Start-Sleep -Seconds 2
}

foreach ($p in 'backend', 'frontend') {
    robocopy (Join-Path $dir $p) (Join-Path $Target $p) /MIR /XD __pycache__ /NFL /NDL /NJH /NJS /NP | Out-Null
    if ($LASTEXITCODE -ge 8) { Fail "Restoring $p failed (robocopy $LASTEXITCODE)." }
}
if (Test-Path (Join-Path $dir '.env')) { Copy-Item (Join-Path $dir '.env') (Join-Path $Target '.env') -Force }
if ($RestoreDatabase) {
    $now = Join-Path $Target ("kb_system.db.before-rollback-" + (Get-Date -Format 'yyyyMMdd-HHmmss'))
    Copy-Item (Join-Path $Target 'kb_system.db') $now -Force
    Copy-Item (Join-Path $dir 'kb_system.db') (Join-Path $Target 'kb_system.db') -Force
    Write-Host "  Current database kept as $now"
}

if ($NoService) { Write-Host 'Restored (service not touched).'; exit 0 }
Start-Service -Name $ServiceName
for ($i = 0; $i -lt 60; $i++) {
    Start-Sleep -Seconds 2
    try { if ((Invoke-WebRequest -Uri "http://127.0.0.1:$Port/" -UseBasicParsing -TimeoutSec 5).StatusCode -eq 200) { Write-Host 'Rolled back. The previous version is running.' -ForegroundColor Green; exit 0 } } catch { }
}
Fail "Restored the files, but the site did not answer on port $Port. Check $Target\logs."
