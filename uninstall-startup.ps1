Unregister-ScheduledTask -TaskName 'WiFi Failover Guardian' -Confirm:$false -ErrorAction SilentlyContinue
Write-Host 'Removed current-user startup task.'
