<#
.SYNOPSIS
    Installs or removes a Windows Scheduled Task for Tally -> Supabase -> Google Sheets sync.

.DESCRIPTION
    Creates a lightweight, read-only Windows Task Scheduler job running either:
      - Periodic `--once` mode (default: every 5 minutes — recommended, uses 0 idle RAM)
      - Continuous `--loop` mode at user logon

.EXAMPLE
    .\scripts\install_windows_task.ps1
    .\scripts\install_windows_task.ps1 -IntervalMinutes 10
    .\scripts\install_windows_task.ps1 -Mode Loop -LoopSeconds 300
    .\scripts\install_windows_task.ps1 -Uninstall
#>

[CmdletBinding()]
param(
    [ValidateSet("Once", "Loop")]
    [string]$Mode = "Once",

    [int]$IntervalMinutes = 5,

    [int]$LoopSeconds = 300,

    [string]$TaskName = "TallySupabaseGoogleSheetsSync",

    [switch]$Uninstall
)

$ErrorActionPreference = "Stop"

$ProjectDir = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$BatchRunner = Join-Path $PSScriptRoot "run_sync.bat"
$LogDir = Join-Path $ProjectDir "logs"

if ($Uninstall) {
    if (Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue) {
        Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
        Write-Host "Removed Windows Scheduled Task '$TaskName'." -ForegroundColor Green
    } else {
        Write-Host "Scheduled Task '$TaskName' does not exist." -ForegroundColor Yellow
    }
    exit 0
}

if (-not (Test-Path $LogDir)) {
    New-Item -ItemType Directory -Path $LogDir | Out-Null
}

if ($Mode -eq "Once") {
    $Arguments = "--once"
    $Trigger = New-ScheduledTaskTrigger `
        -Once `
        -At (Get-Date).AddMinutes(1) `
        -RepetitionInterval (New-TimeSpan -Minutes $IntervalMinutes) `
        -RepetitionDuration (New-TimeSpan -Days 3650)
} else {
    $Arguments = "--loop --interval $LoopSeconds"
    $Trigger = New-ScheduledTaskTrigger -AtLogOn
}

$Action = New-ScheduledTaskAction `
    -Execute "cmd.exe" `
    -Argument "/c `"`"$BatchRunner`" $Arguments`"" `
    -WorkingDirectory $ProjectDir

$Settings = New-ScheduledTaskSettingsSet `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries `
    -StartWhenAvailable `
    -MultipleInstances IgnoreNew `
    -ExecutionTimeLimit (New-TimeSpan -Hours 1)

Register-ScheduledTask `
    -TaskName $TaskName `
    -Action $Action `
    -Trigger $Trigger `
    -Settings $Settings `
    -Description "Read-only sync of TallyPrime data from Supabase PostgreSQL into live Google Sheets." `
    -Force | Out-Null

Write-Host ""
Write-Host "Installed Windows Scheduled Task '$TaskName' successfully!" -ForegroundColor Green
Write-Host "  Mode      : $Mode ($Arguments)"
Write-Host "  Directory : $ProjectDir"
Write-Host "  Logs      : $LogDir\sync.log"
Write-Host ""
Write-Host "To test immediately: Start-ScheduledTask -TaskName '$TaskName'" -ForegroundColor Cyan
Write-Host "To uninstall later : .\scripts\install_windows_task.ps1 -Uninstall" -ForegroundColor Cyan
