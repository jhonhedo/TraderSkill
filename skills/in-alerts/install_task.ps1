# Registers (or replaces) the Windows scheduled task that runs the
# NIFTY / BANKNIFTY ORB watch with Telegram alerts every weekday.
#
#   powershell -ExecutionPolicy Bypass -File install_task.ps1            # install at 09:12
#   powershell -ExecutionPolicy Bypass -File install_task.ps1 -At 09:10
#   powershell -ExecutionPolicy Bypass -File install_task.ps1 -Remove
#
# Times are the PC's local time; this PC should be on India Standard Time.
param(
    [string]$At = "09:12",
    [switch]$Remove
)

$name = "SM India ORB alerts"

if ($Remove) {
    Unregister-ScheduledTask -TaskName $name -Confirm:$false
    Write-Output "Removed scheduled task '$name'."
    return
}

if ((Get-TimeZone).Id -ne "India Standard Time") {
    Write-Warning "PC time zone is $((Get-TimeZone).Id), not IST. Pass -At in local time matching 09:12 IST."
}

$runner = Join-Path $PSScriptRoot "run_watch.cmd"
$action = New-ScheduledTaskAction -Execute "cmd.exe" -Argument "/c `"$runner`""
$trigger = New-ScheduledTaskTrigger -Weekly -DaysOfWeek Monday, Tuesday, Wednesday, Thursday, Friday -At $At
$settings = New-ScheduledTaskSettingsSet -WakeToRun -StartWhenAvailable `
    -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -ExecutionTimeLimit (New-TimeSpan -Hours 6) -MultipleInstances IgnoreNew

Register-ScheduledTask -TaskName $name -Action $action -Trigger $trigger -Settings $settings `
    -Description "Watches NIFTY/BANKNIFTY opening-range breakout and sends Telegram alerts (paper only)." `
    -Force | Out-Null

Write-Output "Scheduled '$name' for Mon-Fri at $At. Runs while you are signed in to Windows."
Write-Output "Log: trader\india\state\watch.log"
