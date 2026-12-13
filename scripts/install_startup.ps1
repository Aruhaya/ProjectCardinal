param(
    [int]$DelaySeconds = 15,
    [switch]$ShortcutOnly
)

$ErrorActionPreference = "Stop"

$ProjectRoot = Split-Path -Parent $PSScriptRoot
$BatchPath = Join-Path $ProjectRoot "Launch_Yui.bat"
$StartupDir = [Environment]::GetFolderPath("Startup")
$ShortcutPath = Join-Path $StartupDir "ProjectYui.lnk"
$TaskName = "ProjectYuiAutostart"

if (-not (Test-Path $BatchPath)) {
    throw "Launch_Yui.bat not found at: $BatchPath"
}

$InstalledViaTask = $false

if (-not $ShortcutOnly) {
    try {
        $DelayIso = "PT{0}S" -f ([Math]::Max(5, $DelaySeconds))
        $Action = New-ScheduledTaskAction -Execute "cmd.exe" -Argument "/c `"$BatchPath`"" -WorkingDirectory $ProjectRoot
        $Trigger = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
        $Trigger.Delay = $DelayIso
        $Settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -StartWhenAvailable -ExecutionTimeLimit ([TimeSpan]::Zero)
        Register-ScheduledTask -TaskName $TaskName -Action $Action -Trigger $Trigger -Settings $Settings -Description "Project Yui 24/7 Background Companion" -Force | Out-Null

        if (Test-Path $ShortcutPath) {
            Remove-Item -Path $ShortcutPath -Force -ErrorAction SilentlyContinue
        }
        $InstalledViaTask = $true
        Write-Host "[OK] Registered per-user Task Scheduler logon task '$TaskName' (${DelaySeconds}s delay)." -ForegroundColor Green
    }
    catch {
        Write-Warning "Task Scheduler registration unavailable ($($_.Exception.Message)); falling back to Startup folder shortcut."
    }
}

if (-not $InstalledViaTask) {
    $WshShell = New-Object -ComObject WScript.Shell
    $Shortcut = $WshShell.CreateShortcut($ShortcutPath)
    $Shortcut.TargetPath = $BatchPath
    $Shortcut.WorkingDirectory = $ProjectRoot
    $Shortcut.Description = "Launch Project Yui 24/7 System Tray Resident"
    $Shortcut.Save()
    Write-Host "[OK] Installed Windows Startup shortcut at: $ShortcutPath" -ForegroundColor Green
}
