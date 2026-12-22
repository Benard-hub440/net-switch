# WiFi Failover Guardian

### Building network resilience through automation.

WiFi Failover Guardian is a lightweight Windows utility that monitors a primary Wi-Fi connection, detects genuine internet failures, and can switch to a configured, authorized backup Wi-Fi network. When the primary connection becomes stable again, it attempts to restore it.

## Why this project?

Reliable internet connectivity is essential for cloud applications, document and video uploads, development tools, and other long-running network-dependent work.

My home network has a primary router and a secondary router connected through Ethernet and operating as a Wi-Fi extender or access point. Although the primary connection is relatively stable, the secondary connection can fluctuate and interrupt work.

Manually identifying outages and changing networks is inconvenient. Instead of repeatedly solving the same problem manually, this project approaches it as an engineering challenge: detect, respond, and recover automatically while avoiding unnecessary switching.

## Goals

- Detect genuine internet connectivity failures.
- Distinguish temporary instability from a complete outage.
- Identify authorized backup Wi-Fi networks with working internet.
- Automatically switch only after conservative checks fail.
- Notify the user about important network events.
- Restore the primary connection after confirmed recovery.
- Minimize interruptions to ongoing work.

## How the program works

The monitor repeats this cycle:

1. Loads `config.json`.
2. Reads the current Wi-Fi network using Windows `netsh`.
3. Finds the default gateway from the route table.
4. Pings the gateway and records local reachability and latency.
5. Resolves `example.com` to test DNS.
6. Performs HTTPS checks against multiple configured external endpoints.
7. Records the results in `logs\guardian.log`.
8. Requires several consecutive failures before declaring an outage.
9. Waits through the configured grace period.
10. Scans visible networks and reads signal strength.
11. Filters candidates to configured, saved, secured, non-excluded profiles.
12. Rejects candidates below the minimum signal threshold.
13. Evaluates candidates from strongest signal to weakest.
14. Connects using the existing Windows Wi-Fi profile.
15. Verifies internet access after connecting before reporting success.
16. Waits for the primary to remain visible for the recovery period, reconnects to it, and verifies internet access.

Signal strength alone never determines the selected network. A strong network with no internet is rejected when it can be tested.

Failure thresholds, grace periods, recovery checks, and switching cooldowns provide hysteresis. This reduces network flapping caused by short interruptions.

## Important limitation

Changing Wi-Fi can change the computer's IP address and terminate active uploads, downloads, VPNs, and TCP sessions. The program does not kill applications and cannot guarantee that existing connections survive. Use resumable upload mechanisms for important transfers.

## Project structure

```text
guardian.py             Main monitoring program
config.example.json     Safe configuration template
install-startup.ps1     Installs current-user logon startup
uninstall-startup.ps1   Removes current-user startup
.gitignore              Excludes private configuration and logs
README.md               Documentation
```

`config.json` and `logs/` are intentionally ignored by Git because they may contain machine-specific network names or diagnostic information.

## Requirements

- Windows 10 or Windows 11.
- Python 3.10 or newer.
- Standard user access.
- Built-in Windows `netsh`, `route`, and `ping` utilities.
- Existing saved Windows Wi-Fi profiles for the primary and backup networks.

The program uses only Python's standard library. No third-party packages are required. Linux and macOS are not supported by this Windows implementation.

## Installation

Open PowerShell and move to the project directory:

```powershell
cd C:\Users\YOUR_USERNAME\Desktop\network_solver
```

Check Python:

```powershell
python --version
```

If that command is unavailable, try:

```powershell
py --version
```

Install Python for the current user if necessary. Ensure `python.exe` or `pythonw.exe` is available because the startup script uses it.

List saved Wi-Fi profiles:

```powershell
netsh wlan show profiles
```

Connect to each authorized network manually through Windows at least once. Windows will store the credentials securely in its Wi-Fi profile system.

Create the private configuration file:

```powershell
Copy-Item config.example.json config.json
notepad config.json
```

Do not put Wi-Fi passwords in `config.json`.

## Configuration

Example:

```json
{
  "primary_ssid": "Home_Main",
  "backup_ssids": ["Home_Backup", "Phone_Hotspot"],
  "excluded_ssids": [],
  "minimum_signal_percent": 25,
  "monitor_interval_seconds": 15,
  "failure_threshold": 3,
  "recovery_successes": 5,
  "recovery_stability_seconds": 180,
  "switching_cooldown_seconds": 300,
  "grace_period_seconds": 30,
  "connectivity_urls": [
    "https://www.cloudflare.com/",
    "https://www.google.com/generate_204"
  ],
  "notifications": true,
  "log_file": "logs/guardian.log",
  "dry_run": true
}
```

| Option | Purpose |
|---|---|
| `primary_ssid` | Preferred Wi-Fi network; use the exact saved profile name. |
| `backup_ssids` | Authorized backup SSIDs that may be evaluated. |
| `excluded_ssids` | Networks that must never be selected. |
| `minimum_signal_percent` | Minimum visible signal for a backup candidate. |
| `monitor_interval_seconds` | Seconds between monitoring cycles. |
| `failure_threshold` | Consecutive failed cycles required before outage handling. |
| `recovery_successes` | Successful primary checks required to clear an outage. |
| `recovery_stability_seconds` | How long the primary must remain visible before return is attempted. |
| `switching_cooldown_seconds` | Minimum time between switch attempts. |
| `grace_period_seconds` | Extra wait after the first detected failure. |
| `connectivity_urls` | Independent HTTPS endpoints used for internet checks. |
| `notifications` | Enables or disables desktop notifications. |
| `log_file` | Relative path for diagnostic logs. |
| `dry_run` | Simulates decisions without changing Wi-Fi when `true`. |

## Dry-run and normal operation

Run a non-disruptive status check:

```powershell
python guardian.py --config config.json --status
```

Start monitoring manually with dry-run enabled:

```powershell
python guardian.py --config config.json
```

Dry-run monitors the real connection but does not manufacture an outage. If an outage occurs, it simulates backup discovery and selection without connecting or disconnecting. Review:

```powershell
Get-Content .\logs\guardian.log -Tail 20
```

Stop foreground monitoring with `Ctrl+C`.

After reviewing the behavior, change:

```json
"dry_run": false
```

Only then will the program be permitted to connect to a configured backup profile.

## Automatic startup at login

From a normal PowerShell window, install the current-user scheduled task:

```powershell
.\install-startup.ps1
```

If PowerShell blocks scripts because of execution policy, use a process-only bypass:

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\install-startup.ps1
```

This creates a Task Scheduler task triggered at user logon. It is not a Windows service and does not request administrator privileges.

Check that it exists:

```powershell
Get-ScheduledTask -TaskName "WiFi Failover Guardian"
```

Check whether it is configured to run at login:

```powershell
$task = Get-ScheduledTask -TaskName "WiFi Failover Guardian"
$task.Triggers | Format-List *
```

You should see an `AtLogOn` trigger.

Start it immediately for testing:

```powershell
Start-ScheduledTask -TaskName "WiFi Failover Guardian"
```

Check its latest run:

```powershell
Get-ScheduledTaskInfo -TaskName "WiFi Failover Guardian"
```

Check the running process:

```powershell
Get-Process python,pythonw -ErrorAction SilentlyContinue
```

Check recent activity:

```powershell
Get-Content .\logs\guardian.log -Tail 20
```

Stop the scheduled task temporarily:

```powershell
Stop-ScheduledTask -TaskName "WiFi Failover Guardian"
```

Remove automatic startup:

```powershell
.\uninstall-startup.ps1
```

## Notifications, logs, and permissions

The log records startup, shutdown, current network, gateway/DNS/HTTPS results, latency, outage detection, backup evaluation, connection attempts, successful changes, and recovery events.

Windows Forms balloon notifications are enabled by default and can be disabled with `"notifications": false`.

Wi-Fi passwords are handled by Windows saved profiles. The program does not connect to unknown networks, change router settings, change firewall settings, alter security policies, or install a system-wide service.

Some managed Windows environments may deny current-SSID or adapter queries. The program uses `netsh` and fails conservatively when identity information is unavailable; it does not switch merely because a healthy connection cannot be identified by SSID.

## Troubleshooting

### `install-startup.ps1` is blocked

Run:

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\install-startup.ps1
```

### No backup is selected

Check that:

1. The backup SSID is spelled exactly as shown by `netsh wlan show profiles`.
2. The computer has connected to it previously.
3. The SSID is visible.
4. Its signal meets `minimum_signal_percent`.
5. It is not in `excluded_ssids`.
6. It has working internet access.

### The program is not running

Use:

```powershell
Get-ScheduledTaskInfo -TaskName "WiFi Failover Guardian"
Get-Content .\logs\guardian.log -Tail 30
```

Confirm that `config.json` exists and that Python is available:

```powershell
Test-Path .\config.json
python --version
```

## Security considerations

- Never commit `config.json`, logs, passwords, API keys, or credentials.
- Only commit `config.example.json` with placeholder SSIDs.
- Review ignored files before publishing.
- Do not use `git add -f config.json`.
- Network switching can interrupt active work; test with dry-run first.

## Publishing to GitHub

The repository should contain the source code, startup scripts, example configuration, `.gitignore`, and this README. Keep `config.json`, `logs/`, passwords, API keys, credentials, and machine-specific network information private. Review ignored files before publishing.

## Known limitations

- Switching can terminate active uploads, downloads, VPNs, and TCP sessions.
- The program cannot guarantee that applications survive an IP address change.
- HTTPS endpoints can occasionally be unavailable; multiple endpoints reduce false decisions but cannot eliminate them.
- Backup networks must already have saved Windows profiles.
- Recovery requires reconnecting to the primary to verify it.
- This implementation supports Windows 10/11 only.
