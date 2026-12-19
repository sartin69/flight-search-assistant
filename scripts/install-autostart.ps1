# Registers a Windows scheduled task that runs start-bot.ps1 every time you log in.
# No admin rights needed. Remove with:  Unregister-ScheduledTask -TaskName FlightBot -Confirm:$false
$script = Join-Path $PSScriptRoot "start-bot.ps1"
$action = New-ScheduledTaskAction -Execute "powershell.exe" `
    -Argument "-NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File `"$script`""
$trigger = New-ScheduledTaskTrigger -AtLogOn -User $env:USERNAME
$settings = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries `
    -ExecutionTimeLimit ([TimeSpan]::Zero) -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1)
Register-ScheduledTask -TaskName "FlightBot" -Action $action -Trigger $trigger -Settings $settings `
    -Description "Flight search bot + ngrok address" -Force | Out-Null
Write-Host "FlightBot will start at every logon. Start it now with:  Start-ScheduledTask -TaskName FlightBot"
