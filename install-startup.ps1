# Registers a current-user Task Scheduler task. No administrator rights are requested.
$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $MyInvocation.MyCommand.Path
$python = (Get-Command pythonw.exe -ErrorAction SilentlyContinue).Source
if (-not $python) { $python = (Get-Command python.exe -ErrorAction Stop).Source }
$action = New-ScheduledTaskAction -Execute $python -Argument ('"' + (Join-Path $root 'guardian.py') + '" --config "' + (Join-Path $root 'config.json') + '"') -WorkingDirectory $root
$trigger = New-ScheduledTaskTrigger -AtLogOn -User ([System.Security.Principal.WindowsIdentity]::GetCurrent().Name)
$settings = New-ScheduledTaskSettingsSet -ExecutionTimeLimit (New-TimeSpan -Days 3650) -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1)
Register-ScheduledTask -TaskName 'WiFi Failover Guardian' -Action $action -Trigger $trigger -Settings $settings -Description 'Per-user Wi-Fi failover monitoring' -Force | Out-Null
Write-Host 'Installed current-user startup task. It will start at next logon.'
