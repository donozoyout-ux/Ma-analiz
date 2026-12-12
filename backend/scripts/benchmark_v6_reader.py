"""Measure the real read-only V6 endpoint in a constrained Linux container."""
import argparse
import json
import os
from pathlib import Path
import statistics
import subprocess
import time
from urllib.error import HTTPError, URLError
from urllib.request import urlopen
from urllib.parse import urlencode

CGROUP = Path("/sys/fs/cgroup")


def metrics():
    cpu = dict(line.split() for line in (CGROUP / "cpu.stat").read_text().splitlines())
    return {
        "container_memory_bytes": int((CGROUP / "memory.current").read_text()),
        "container_peak_bytes": int((CGROUP / "memory.peak").read_text()),
        "cpu_usec": int(cpu["usage_usec"]),
        "throttled_usec": int(cpu["throttled_usec"]),
    }


def read(path):
    started = time.monotonic()
    try:
        with urlopen("http://127.0.0.1:8000" + path, timeout=45) as response:
            return response.status, json.load(response), time.monotonic() - started
    except HTTPError as exc:
        return exc.code, {}, time.monotonic() - started


def await_ready(path, child, deadline, expected_pending):
    statuses = []
    while time.monotonic() < deadline and child.poll() is None:
        try:
            code, body, latency = read(path)
            if code not in statuses:
                statuses.append(code)
            if code == 200:
                return body, statuses, latency
            if code not in expected_pending:
                break
        except (URLError, TimeoutError):
            pass
        time.sleep(.25)
    raise RuntimeError(f"ENDPOINT_NOT_READY {path} {statuses} exit={child.poll()}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--backend-only", action="store_true")
    parser.add_argument("--deadline", type=int, default=360)
    parser.add_argument("--warm-cpu-max", help="Wait for an external cgroup update after the cold measurement")
    parser.add_argument("--measure-fixture", action="store_true")
    args = parser.parse_args()
    root = Path.cwd()
    env = os.environ | {
        "APP_ENV": "production", "V6_READ_ONLY_ENABLED": "1", "MA_ANALIZ_WEB_READ_ONLY": "true",
        "V6_DAILY_ARCHIVE_READ_ENABLED": "1", "BACKEND_PORT": "8000", "PORT": "3000",
        "DATABASE_URL": os.getenv("V6_BENCH_DATABASE_URL", ""), "PYTHONPATH": str(root / "backend"),
    }
    command = (["python", "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "8000"]
               if args.backend_only else ["node", "frontend/scripts/run-single-service.mjs"])
    started = time.monotonic()
    baseline = metrics()
    child = subprocess.Popen(command, env=env)
    try:
        deadline = started + args.deadline
        await_ready("/health/live", child, deadline, set())
        liveness = time.monotonic()
        payload, bulletin_statuses, bulletin_request = await_ready("/api/v1/v6-preview", child, deadline, {202})
        bulletin_ready = time.monotonic()
        target = "/api/v1/v6-preview"
        analysis_statuses = []
        if args.measure_fixture:
            fixtures = payload["fixtures"]
            if not fixtures or payload["summary"]["sql_coverage"].get("source") != "V6_DAILY_POSTGRES":
                raise RuntimeError("LIVE_STAGED_POSTGRES_FIXTURES_REQUIRED")
            fixture = next((item for item in fixtures if item["competition"] == "en.pl"), fixtures[0])
            target += "?" + urlencode({"day": fixture["date"], "fixture_id": fixture["id"]})
            analysis, analysis_statuses, _ = await_ready(target, child, deadline, {202})
            if analysis["fixture"]["id"] != fixture["id"]:
                raise RuntimeError("WRONG_FIXTURE")
        cold = time.monotonic()
        after_cold = metrics()
        cold_cpu = (CGROUP / "cpu.max").read_text().strip()
        if args.warm_cpu_max:
            print("V6_WARM_READY", flush=True)
            warm_deadline = time.monotonic() + 60
            while (CGROUP / "cpu.max").read_text().strip() != args.warm_cpu_max:
                if time.monotonic() >= warm_deadline:
                    raise RuntimeError("WARM_CPU_UPDATE_NOT_OBSERVED")
                time.sleep(0.25)
        warm_baseline = metrics()
        complete = payload["summary"]
        warm = []
        for _ in range(10):
            code, body, latency = read(target)
            expected = body.get("fixture", {}).get("id") == fixture["id"] if args.measure_fixture else (
                body.get("summary", {}).get("rows") == complete["rows"]
            )
            if code != 200 or not expected:
                raise RuntimeError("WARM_RESPONSE_CHANGED")
            warm.append(latency)
        if args.measure_fixture:
            code, latest, _ = read("/api/v1/v6-preview")
            if code != 200 or latest.get("summary", {}).get("status") != "VERIFIED_R2_READ_ONLY":
                raise RuntimeError("VERIFIED_SNAPSHOT_SUMMARY_REQUIRED")
            complete = latest["summary"]
        print(json.dumps({
            "mode": "backend" if args.backend_only else "single-service",
            "limits": {"memory_bytes": (CGROUP / "memory.max").read_text().strip(),
                       "cold_cpu_max": cold_cpu, "warm_cpu_max": (CGROUP / "cpu.max").read_text().strip()},
            "rows": complete["rows"], "archive_inputs": complete["archive_inputs"],
            "liveness_seconds": round(liveness - started, 3),
            "fixtures": len(payload["fixtures"]), "bulletin_ready_seconds": round(bulletin_ready - liveness, 3),
            "bulletin_request_seconds": round(bulletin_request, 4), "bulletin_statuses": bulletin_statuses,
            "cold_analysis_seconds": round(cold - bulletin_ready, 3) if args.measure_fixture else None,
            "analysis_ready_since_liveness_seconds": round(cold - liveness, 3) if args.measure_fixture else None,
            "analysis_statuses": analysis_statuses, "warm_median_seconds": round(statistics.median(warm), 4),
            "warm_max_seconds": round(max(warm), 4), "baseline": baseline, "after_cold": after_cold,
            "warm_baseline": warm_baseline, "after_warm": metrics(),
        }), flush=True)
    except RuntimeError as exc:
        print(json.dumps({"status": "FAILED", "reason": str(exc), "elapsed_seconds": round(time.monotonic() - started, 3),
                          "baseline": baseline, "at_failure": metrics()}, ensure_ascii=False), flush=True)
        raise
    finally:
        child.terminate()
        try:
            child.wait(timeout=10)
        except subprocess.TimeoutExpired:
            child.kill()
            child.wait()


if __name__ == "__main__":
    main()
