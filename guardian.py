#!/usr/bin/env python3
"""User-level Wi-Fi failover monitor for Windows. Standard library only."""
from __future__ import annotations

import argparse
import json
import logging
import os
import re
import socket
import subprocess
import sys
import time
import urllib.request
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DEFAULT_CONFIG = ROOT / "config.json"


def now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def run_native(args: list[str], timeout: int = 15) -> str:
    try:
        p = subprocess.run(args, capture_output=True, text=True, timeout=timeout,
                           encoding="utf-8", errors="replace",
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return (p.stdout or "") + (p.stderr or "")
    except (OSError, subprocess.TimeoutExpired) as exc:
        return f"{type(exc).__name__}: {exc}"


def ps_quote(value: str) -> str:
    return value.replace("'", "''")


def notify(title: str, message: str, enabled: bool) -> None:
    if not enabled:
        return
    # Windows Forms balloon notification is available to ordinary desktop users.
    script = ("Add-Type -AssemblyName System.Windows.Forms; Add-Type -AssemblyName System.Drawing; "
              "$n=New-Object System.Windows.Forms.NotifyIcon; "
              "$n.Icon=[System.Drawing.SystemIcons]::Information; "
              "$n.Visible=$true; "
              f"$n.ShowBalloonTip(5000,'{ps_quote(title)}','{ps_quote(message)}',1); "
              "Start-Sleep -Milliseconds 5200; $n.Dispose()")
    subprocess.Popen(["powershell.exe", "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-Command", script],
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def load_config(path: Path) -> dict:
    with path.open(encoding="utf-8") as fh:
        cfg = json.load(fh)
    cfg.setdefault("backup_ssids", [])
    cfg.setdefault("excluded_ssids", [])
    cfg.setdefault("minimum_signal_percent", 25)
    cfg.setdefault("monitor_interval_seconds", 15)
    cfg.setdefault("failure_threshold", 3)
    cfg.setdefault("recovery_successes", 5)
    cfg.setdefault("recovery_stability_seconds", 180)
    cfg.setdefault("switching_cooldown_seconds", 300)
    cfg.setdefault("grace_period_seconds", 30)
    cfg.setdefault("dry_run", True)
    cfg.setdefault("notifications", True)
    cfg.setdefault("log_file", "logs/guardian.log")
    return cfg


def setup_logging(cfg: dict) -> None:
    path = ROOT / cfg["log_file"]
    path.parent.mkdir(parents=True, exist_ok=True)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s",
                        handlers=[logging.FileHandler(path, encoding="utf-8"), logging.StreamHandler(sys.stdout)])


def current_network() -> str | None:
    out = run_native(["netsh", "wlan", "show", "interfaces"])
    for line in out.splitlines():
        m = re.match(r"\s*SSID\s*:\s*(.+?)\s*$", line, re.I)
        if m and m.group(1) and not m.group(1).startswith("BSSID"):
            return m.group(1)
    return None


def saved_profiles() -> set[str]:
    out = run_native(["netsh", "wlan", "show", "profiles"])
    return {m.group(1).strip() for line in out.splitlines()
            if (m := re.search(r"All User Profile\s*:\s*(.+)$", line, re.I))}


@dataclass
class Network:
    ssid: str
    signal: int
    secured: bool = True


def scan_networks() -> list[Network]:
    out = run_native(["netsh", "wlan", "show", "networks", "mode=bssid"])
    found: dict[str, Network] = {}
    ssid = None
    secured = True
    for line in out.splitlines():
        m = re.match(r"\s*SSID\s+\d+\s*:\s*(.*)$", line, re.I)
        if m:
            ssid = m.group(1).strip()
            secured = True
            continue
        if ssid is None:
            continue
        if re.search(r"Authentication\s*:\s*Open", line, re.I):
            secured = False
        m = re.search(r"Signal\s*:\s*(\d+)%", line, re.I)
        if m:
            signal = int(m.group(1))
            if ssid not in found or signal > found[ssid].signal:
                found[ssid] = Network(ssid, signal, secured)
    return list(found.values())


def default_gateway() -> str | None:
    out = run_native(["route", "print", "-4"])
    for line in out.splitlines():
        parts = line.split()
        if len(parts) >= 4 and parts[0] == "0.0.0.0" and parts[1] == "0.0.0.0":
            return parts[2]
    return None


def ping(host: str, timeout_ms: int = 1200) -> tuple[bool, float | None]:
    out = run_native(["ping", "-n", "1", "-w", str(timeout_ms), host], timeout=4)
    m = re.search(r"(?:[=<])\s*(\d+)\s*ms", out, re.I)
    return ("TTL=" in out.upper() or "Reply from" in out, float(m.group(1)) if m else None)


def https_check(url: str, timeout: int = 4) -> tuple[bool, float | None]:
    started = time.monotonic()
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "wifi-failover-guardian/1.0"}, method="HEAD")
        with urllib.request.urlopen(req, timeout=timeout) as response:
            return response.status < 500, (time.monotonic() - started) * 1000
    except Exception:
        return False, None


def connectivity(cfg: dict) -> dict:
    gateway = default_gateway()
    gateway_ok, gateway_ms = ping(gateway) if gateway else (False, None)
    dns_ok = False
    try:
        socket.getaddrinfo("example.com", 443, type=socket.SOCK_STREAM)
        dns_ok = True
    except OSError:
        pass
    checks = [https_check(url) for url in cfg.get("connectivity_urls", [
        "https://www.cloudflare.com/", "https://www.google.com/generate_204"])]
    external_ok = sum(1 for ok, _ in checks if ok) >= max(1, (len(checks) + 1) // 2)
    latencies = [ms for ok, ms in checks if ok and ms is not None]
    return {"wifi": current_network() is not None, "gateway": gateway_ok, "dns": dns_ok,
            "external": external_ok, "ok": gateway_ok and dns_ok and external_ok,
            "gateway_ms": gateway_ms, "external_ms": min(latencies) if latencies else None}


def connect(ssid: str) -> bool:
    logging.info("Connecting to saved Wi-Fi profile: %s", ssid)
    out = run_native(["netsh", "wlan", "connect", f"name={ssid}", f"ssid={ssid}", "interface=Wi-Fi"], timeout=20)
    return "completed successfully" in out.lower() or "successfully" in out.lower()


def eligible_backups(cfg: dict, current: str | None) -> list[Network]:
    allowed = set(cfg["backup_ssids"]) & saved_profiles()
    excluded = set(cfg["excluded_ssids"])
    return [n for n in scan_networks() if n.ssid in allowed and n.ssid not in excluded
            and n.ssid != current and n.secured and n.signal >= int(cfg["minimum_signal_percent"])]


def choose_backup(cfg: dict, current: str | None) -> Network | None:
    candidates = sorted(eligible_backups(cfg, current), key=lambda n: n.signal, reverse=True)
    for candidate in candidates:
        logging.info("Evaluating backup %s (%d%% signal)", candidate.ssid, candidate.signal)
        if cfg.get("dry_run", True):
            return candidate
        if connect(candidate.ssid):
            time.sleep(4)
            result = connectivity(cfg)
            associated = current_network()
            if result["ok"] and (associated == candidate.ssid or associated is None):
                if associated is None:
                    logging.warning("Internet verified, but current SSID readback is unavailable")
                return candidate
            logging.warning("Backup %s failed internet verification", candidate.ssid)
    return None


def monitor(cfg: dict) -> None:
    logging.info("Guardian started; dry_run=%s primary=%r", cfg["dry_run"], cfg.get("primary_ssid"))
    notify("Wi-Fi Failover Guardian", "Monitoring started", cfg["notifications"])
    primary = cfg.get("primary_ssid", "").strip()
    if not primary:
        raise ValueError("config.json must define primary_ssid")
    failures = successes = 0
    outage_started = None
    last_switch = 0.0
    primary_seen_since = None
    active_backup = False
    current = current_network()
    while True:
        result = connectivity(cfg)
        current = result.get("wifi") and current_network() or None
        # If Windows denies SSID readback but all connectivity checks pass,
        # never risk a false failover. A failed connectivity result can still
        # trigger normal outage handling.
        primary_connected = current == primary or (current is None and result["ok"])
        logging.info("network=%r primary=%s gateway=%s dns=%s external=%s latency_ms=%s",
                     current, primary_connected, result["gateway"], result["dns"], result["external"], result["external_ms"])
        if primary_connected and result["ok"]:
            failures = 0
            successes += 1
            primary_seen_since = None
            active_backup = False
            if outage_started and successes >= int(cfg["recovery_successes"]):
                logging.info("Primary connectivity recovered")
                notify("NETWORK RECOVERY", f"Primary connection restored: {primary}", cfg["notifications"])
                outage_started = None
        else:
            successes = 0
            failures += 1
            # While on a backup, wait for the primary to be continuously visible
            # before attempting the disruptive return switch. Visibility is the
            # safest user-level pre-check; internet verification happens after connect.
            if current and current != primary:
                visible = next((n for n in scan_networks() if n.ssid == primary), None)
                if visible:
                    primary_seen_since = primary_seen_since or time.monotonic()
                    stable_for = time.monotonic() - primary_seen_since
                    if stable_for >= int(cfg["recovery_stability_seconds"]) and time.monotonic() - last_switch >= int(cfg["switching_cooldown_seconds"]):
                        logging.info("Primary has been visible for recovery stability period; testing return")
                        notify("NETWORK RECOVERY", f"Primary appears available; testing return to {primary}", cfg["notifications"])
                        if cfg.get("dry_run", True):
                            logging.info("DRY-RUN: primary recovery and return switch simulated")
                            notify("NETWORK RECOVERY", f"Primary recovery verified in dry-run: {primary}", cfg["notifications"])
                            last_switch = time.monotonic()
                            primary_seen_since = None
                            active_backup = False
                        elif connect(primary):
                            time.sleep(4)
                            returned = connectivity(cfg)
                            if returned["ok"] and current_network() == primary:
                                logging.info("Returned to verified primary: %s", primary)
                                notify("NETWORK RECOVERY", f"Switched back to primary: {primary}", cfg["notifications"])
                                last_switch = time.monotonic()
                                failures = 0
                                outage_started = None
                                primary_seen_since = None
                                active_backup = False
                            else:
                                logging.warning("Primary return test failed; retaining backup")
                                notify("NETWORK ALERT", "Primary return test failed; retaining current network", cfg["notifications"])
                                primary_seen_since = None
                                last_switch = time.monotonic()
                else:
                    primary_seen_since = None
            if failures == 1:
                outage_started = time.monotonic()
                logging.warning("Primary connection degraded: %s", result)
                notify("NETWORK ALERT", f"Primary connection unavailable: {primary}", cfg["notifications"])
            threshold = int(cfg["failure_threshold"])
            grace = int(cfg["grace_period_seconds"])
            cooldown = int(cfg["switching_cooldown_seconds"])
            if failures >= threshold and (not active_backup or not result["ok"]) \
                    and time.monotonic() - (outage_started or time.monotonic()) >= grace \
                    and time.monotonic() - last_switch >= cooldown:
                logging.warning("Backup discovery begins")
                notify("NETWORK ALERT", "Discovering a reliable backup network", cfg["notifications"])
                candidate = choose_backup(cfg, current)
                if candidate:
                    logging.warning("Backup selected: %s (%d%%)", candidate.ssid, candidate.signal)
                    notify("NETWORK SWITCH", f"Selected backup: {candidate.ssid}", cfg["notifications"])
                    if cfg.get("dry_run", True):
                        logging.info("DRY-RUN: no network change performed")
                    else:
                        notify("NETWORK SWITCH", f"Switching from {current or 'offline'} to {candidate.ssid}", cfg["notifications"])
                        time.sleep(2)
                        if connectivity(cfg)["ok"]:
                            logging.info("Backup internet connectivity verified: %s", candidate.ssid)
                            notify("NETWORK ALERT", f"Backup connection established: {candidate.ssid}", cfg["notifications"])
                            active_backup = True
                            last_switch = time.monotonic()
                else:
                    logging.error("No usable backup network available")
                    notify("NETWORK ALERT", "No usable backup network is available", cfg["notifications"])
                    last_switch = time.monotonic()
        time.sleep(max(3, int(cfg["monitor_interval_seconds"])))


def main() -> int:
    parser = argparse.ArgumentParser(description="User-level Wi-Fi failover guardian")
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    parser.add_argument("--status", action="store_true", help="show one non-disruptive status check")
    args = parser.parse_args()
    cfg = load_config(args.config)
    setup_logging(cfg)
    if args.status:
        print(json.dumps({"time": now(), "network": current_network(), "saved_profiles": sorted(saved_profiles()),
                          "connectivity": connectivity(cfg), "visible_networks": [n.__dict__ for n in scan_networks()]}, indent=2))
        return 0
    try:
        monitor(cfg)
    except KeyboardInterrupt:
        logging.info("Guardian stopped")
    except Exception:
        logging.exception("Guardian stopped due to an error")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
