$ErrorActionPreference = "Stop"

$StartupDir = [Environment]::GetFolderPath("Startup")
$ShortcutPath = Join-Path $StartupDir "ProjectYui.lnk"
$TaskName = "ProjectYuiAutostart"

$RemovedAny = $false

try {
    $ExistingTask = Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue
    if ($ExistingTask) {
        Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false -ErrorAction Stop
        $RemovedAny = $true
        Write-Host "[OK] Removed Task Scheduler startup entry '$TaskName'." -ForegroundColor Green
    }
}
catch {
    Write-Warning "Could not query/unregister ScheduledTask '${TaskName}': $($_.Exception.Message)"
}

if (Test-Path $ShortcutPath) {
    Remove-Item -Path $ShortcutPath -Force
    $RemovedAny = $true
    Write-Host "[OK] Removed Startup shortcut at: $ShortcutPath" -ForegroundColor Green
}

if (-not $RemovedAny) {
    Write-Host "[OK] Project Yui Windows Startup is already disabled." -ForegroundColor Gray
}
