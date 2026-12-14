"""Explicit single-host entry point. No scheduling, deployment or remote writes."""
import argparse
import json
import os
from pathlib import Path

from dotenv import dotenv_values


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["tick-v75", "web", "tick", "refresh", "backtest", "training-preview", "capture-analysis", "stage", "plan", "report"])
    parser.add_argument("--env", type=Path)
    parser.add_argument("--state", type=Path)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    os.environ.update(MA_ANALIZ_WEB_READ_ONLY="true", MA_ANALIZ_STORAGE_MODE="r2_only",
                      MA_ANALIZ_V6610="1", DATABASE_URL="")
    from app.jobs.v667_transfer import profile
    from app.core.config import get_settings
    if args.env:
        os.environ.update(profile(args.env))
        pins = dotenv_values(args.env).get("MA_ANALIZ_DAILY_PINS")
        if pins:
            os.environ.setdefault("MA_ANALIZ_DAILY_PINS", pins)
        if args.action in ("tick", "tick-v75", "refresh"):
            os.environ["BZZOIRO_API_KEY"] = dotenv_values(args.env)["BZZOIRO_API_KEY"]
    if args.action == "web" and not args.state:
        os.environ.pop("MA_ANALIZ_WORKER_STATE", None)
    if args.state:
        os.environ["MA_ANALIZ_WORKER_STATE"] = str(args.state.resolve())
    get_settings.cache_clear()
    if args.action == "web":
        import uvicorn
        uvicorn.run("app.main:app", host=args.host, port=args.port, access_log=False)
        return
    from app.jobs.v6610_daily import tick, web_state, clock
    from app.analysis.v6610_learning import chronological, evaluate
    if args.action == "tick-v75":
        expected = Path(os.environ["LOCALAPPDATA"])/"MacAnaliz"/"v671"
        if (os.name != "nt" or not args.state or args.state.resolve() != expected.resolve()
                or os.getenv("RENDER") == "true" or os.getenv("MA_ANALIZ_V75_LOCAL") != "1"):
            parser.error("SHARED_LOCAL_WORKER_REQUIRED")
        os.environ["MA_ANALIZ_R2_READ_ONLY"] = "1"
        from app.jobs.v75 import local_tick
        result = local_tick(expected, expected.parent/"v75", os.environ["BZZOIRO_API_KEY"])
    elif args.action in ("stage", "plan"):
        if not args.state:
            parser.error("--state required")
        from app.jobs.v671_daily import stage
        from app.jobs.v6610_daily import read_file
        from app.storage.v671 import transfer
        from app.storage.v6610 import open_client
        from contextlib import closing
        if args.action == "stage":
            result = stage(args.state, dict(get=0, list=0, bytes=0))
        else:
            with closing(open_client()) as client:
                result = transfer(client, args.state/"outbox", read_file(args.state/"pins.json"))
    elif args.action == "capture-analysis":
        from app.api.local_archive import _r2_archive, DOMESTIC_LEAGUES
        from app.analysis.complete import resolve
        from app.storage.r2_daily import IST
        from datetime import timedelta
        history, _, manifest, _ = _r2_archive()
        state = web_state()
        today = clock().astimezone(IST).date()
        result = {}
        for day in (today, today+timedelta(days=1)):
            for row in state["days"].get(str(day), []):
                if row["league_id"] in DOMESTIC_LEAGUES:
                    data = resolve(row, state["predictions"].get(row["id"]), history.values(), manifest, capture=True)
                    result[row["id"]] = sum(bool(c["values"]) for c in data["cards"]) if data else 0
    elif args.action in ("backtest", "training-preview"):
        from app.api.local_archive import _r2_archive
        history = list(_r2_archive()[0].values())
        if args.action == "training-preview":
            from app.analysis.v6610_learning import training_rows
            rows = training_rows(history, web_state(), clock())
            result = dict(archive=len(history), added=len(rows)-len(history), evaluation=chronological(rows))
        else:
            result = chronological(history)
    elif args.action == "report":
        state = web_state()
        result = [evaluate(state, clock(), days) for days in (7, 30, 90)]
    else:
        if not args.state:
            parser.error("--state is required for worker runs")
        result = tick(args.state.resolve(), refresh_once=args.action == "refresh")
        checkpoint = args.state/"state.json"
        pins = args.state/"pins.json"
        if (result["status"] == "OK" or not pins.exists()
                or checkpoint.stat().st_mtime_ns > pins.stat().st_mtime_ns):
            from app.jobs.v671_daily import stage
            result["daily"] = stage(args.state, result["r2"])
    print(json.dumps(result, ensure_ascii=True, allow_nan=False))


if __name__ == "__main__":
    main()
