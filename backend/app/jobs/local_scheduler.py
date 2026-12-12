"""Read-only Windows Task Scheduler telemetry and local execution journal."""
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import subprocess

from app.analysis.verified_read_cache import VerifiedReadCache

_CACHE = VerifiedReadCache(ttl_seconds=15, max_entries=2)
_QUERY = """
$ErrorActionPreference = 'Stop'
$t = Get-ScheduledTask -TaskName 'MacAnaliz-Local-Daily' -TaskPath '\\'
$i = $t | Get-ScheduledTaskInfo
$repeat = @($t.Triggers | Where-Object { $_.Enabled -and $_.Repetition.Interval -eq 'PT5M' })
$login = @($t.Triggers | Where-Object { $_.Enabled -and $_.CimClass.CimClassName -eq 'MSFT_TaskLogonTrigger' })
[PSCustomObject]@{
 active = ($t.Settings.Enabled -and $repeat.Count -gt 0 -and $t.State -ne 'Disabled')
 login = ($login.Count -gt 0)
 running = ($t.State -eq 'Running')
 last = $(if ($i.LastRunTime.Year -ge 2000) { $i.LastRunTime.ToUniversalTime().ToString('o') })
 next = $(if ($i.NextRunTime.Year -ge 2000) { $i.NextRunTime.ToUniversalTime().ToString('o') })
 boot = (Get-CimInstance Win32_OperatingSystem).LastBootUpTime.ToUniversalTime().ToString('o')
 code = $i.LastTaskResult
} | ConvertTo-Json -Compress
"""


def windows_status():
    if os.name != "nt":
        return {}
    exe = Path(os.environ["SystemRoot"])/"System32/WindowsPowerShell/v1.0/powershell.exe"
    try:
        output = subprocess.run([str(exe), "-NoProfile", "-NonInteractive", "-Command", _QUERY],
                                check=True, timeout=8, capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)
        return json.loads(output.stdout)
    except (subprocess.SubprocessError, OSError, ValueError):
        return {}


def history(root):
    events = []
    for folder in sorted((root/"runs").glob("????-??"), reverse=True):
        for file in sorted(folder.glob("*.json"), reverse=True):
            try:
                event = json.loads(file.read_bytes())
                if (not isinstance(event, dict) or event.get("status") not in ("OK", "NOOP", "ERROR")
                        or not isinstance(event.get("jobs"), list)
                        or not isinstance(event.get("started"), str)
                        or datetime.fromisoformat(event["started"]).tzinfo is None):
                    continue
                events.append({k: event.get(k) for k in ("started", "finished", "status", "jobs", "error", "seconds")})
            except (OSError, ValueError):
                continue
            if len(events) == 12:
                return events
    return events


def monitor(root, limit):
    from app.jobs.v6610_daily import Quota
    info = _CACHE.get(("windows",), windows_status)
    events = history(root)
    error = events[0]["error"] if events else None
    if not info and os.name == "nt":
        error = error or "SCHEDULER_UNAVAILABLE"
    if not info.get("running") and info.get("code") not in (None, 0, 267011):
        error = error or f'Windows {info["code"]}'
    try:
        quota = Quota(root, limit).status()
    except (OSError, ValueError, KeyError):
        quota = {}
        error = "QUOTA_UNAVAILABLE"
    boot = info.get("boot")
    resumed = False
    if boot and events:
        boundary = datetime.fromisoformat(boot)
        after = any(e["status"] in ("OK", "NOOP") and datetime.fromisoformat(e["started"]) >= boundary
                    for e in events)
        before = any(path.name[:15] < boundary.strftime("%Y%m%dT%H%M%S")
                     for path in (root/"runs").glob("????-??/*.json"))
        resumed = before and after
    return dict(last_boot=boot, boot_resume_verified=resumed, scheduler_active=info.get("active", False), running=info.get("running", False),
                login_trigger=info.get("login", False), next_run=info.get("next"),
                last_check=info.get("last") or (events[0]["started"] if events else None),
                checked_at=datetime.now(timezone.utc).isoformat(), history=events, error=error,
                quota=quota, quota_limit=limit)
