# Registers Audixa Online Demo automatic startup on Windows user login (no Admin required)
param(
    [string]$TaskName = "AudixaOnlineAutoStart"
)

$ErrorActionPreference = "Stop"
$ProjectRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
$PythonW = Join-Path $ProjectRoot ".venv\Scripts\pythonw.exe"
$ManagerScript = Join-Path $ProjectRoot "scripts\audixa_online_manager.py"

if (-not (Test-Path $PythonW)) {
    throw "Missing pythonw.exe at $PythonW"
}
if (-not (Test-Path $ManagerScript)) {
    throw "Missing manager script at $ManagerScript"
}

$Action = New-ScheduledTaskAction `
    -Execute $PythonW `
    -Argument "`"$ManagerScript`"" `
    -WorkingDirectory $ProjectRoot

$Trigger = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME

$Settings = New-ScheduledTaskSettingsSet `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries `
    -StartWhenAvailable `
    -ExecutionTimeLimit (New-TimeSpan -Seconds 0) `
    -MultipleInstances IgnoreNew

Register-ScheduledTask `
    -TaskName $TaskName `
    -Action $Action `
    -Trigger $Trigger `
    -Settings $Settings `
    -Description "Automatically starts and monitors Audixa Waitress demo backend (port 5001) and Cloudflare Quick Tunnel on login." `
    -Force | Out-Null

Write-Host "Registered Windows startup task '$TaskName' for user '$env:USERNAME'."
Write-Host "To start immediately without logging out: Start-ScheduledTask -TaskName '$TaskName'"
