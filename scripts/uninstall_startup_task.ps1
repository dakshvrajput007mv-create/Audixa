# Removes the Audixa Online Demo automatic startup task from Windows Task Scheduler
param(
    [string]$TaskName = "AudixaOnlineAutoStart"
)

$ErrorActionPreference = "Stop"
if (Get-ScheduledTask -TaskName $TaskName -ErrorAction SilentlyContinue) {
    Unregister-ScheduledTask -TaskName $TaskName -Confirm:$false
    Write-Host "Removed scheduled task '$TaskName'."
} else {
    Write-Host "Scheduled task '$TaskName' is not currently registered."
}
