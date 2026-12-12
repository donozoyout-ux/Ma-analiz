"""Task Scheduler entry point. Only the local tick command is available."""
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import subprocess
import sys
from time import monotonic
from uuid import uuid4


def run(root, env):
    start = datetime.now(timezone.utc)
    timer = monotonic()
    history = root / "runs"
    history.mkdir(parents=True, exist_ok=True)
    event = {"started": start.isoformat(), "status": "ERROR", "jobs": [], "error": "WORKER_FAILED"}
    try:
        # Do not persist output, credentials, paths or exception text from the child.
        proc = subprocess.run([sys.executable, "-X", "utf8", "daily_runtime.py", "tick",
                               "--state", str(root), "--env", str(env)],
                              cwd=Path(__file__).resolve().parent, capture_output=True, timeout=840,
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        if proc.returncode == 0:
            result = json.loads(proc.stdout)
            event.update(status=result["status"], jobs=result.get("jobs", []), error=None,
                         quota=result["quota"], r2=result["r2"])
        else:
            for reason in ("PERSISTENT_QUOTA_EXHAUSTED", "STATE_INTEGRITY", "INDEX_INTEGRITY",
                           "HISTORY_PIN", "FINAL_CONFLICT", "FIXTURE_CONFLICT", "AccessDenied",
                           "ProviderUnavailable", "ProviderRateLimited", "Timeout", "NoSuchBucket"):
                if reason.encode() in proc.stderr:
                    event["error"] = reason
                    break
    except (OSError, subprocess.TimeoutExpired, ValueError, KeyError) as exc:
        event["error"] = type(exc).__name__
    event.update(finished=datetime.now(timezone.utc).isoformat(), seconds=round(monotonic()-timer, 2))
    folder = history / start.strftime("%Y-%m")
    folder.mkdir(exist_ok=True)
    path = folder / (start.strftime("%Y%m%dT%H%M%S%f")+"-"+uuid4().hex+".json")
    tmp = path.with_suffix(".partial")
    with tmp.open("xb") as output:
        output.write(json.dumps(event, allow_nan=False).encode())
        output.flush()
        os.fsync(output.fileno())
    tmp.replace(path)
    return int(event["status"] == "ERROR")


if __name__ == "__main__":
    raise SystemExit(run(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve()))
