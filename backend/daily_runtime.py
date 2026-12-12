"""Explicit single-host entry point. No scheduling, deployment or remote writes."""
import argparse
import json
import os
from pathlib import Path

from dotenv import dotenv_values


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["web", "tick", "refresh", "backtest", "training-preview", "report"])
    parser.add_argument("--env", type=Path)
    parser.add_argument("--state", type=Path)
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
        if args.action in ("tick", "refresh"):
            os.environ["BZZOIRO_API_KEY"] = dotenv_values(args.env)["BZZOIRO_API_KEY"]
    if args.state:
        os.environ["MA_ANALIZ_WORKER_STATE"] = str(args.state.resolve())
    get_settings.cache_clear()
    if args.action == "web":
        import uvicorn
        uvicorn.run("app.main:app", host="127.0.0.1", port=args.port, access_log=False)
        return
    from app.jobs.v6610_daily import tick, web_state, clock
    from app.analysis.v6610_learning import chronological, evaluate
    if args.action in ("backtest", "training-preview"):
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
    print(json.dumps(result, ensure_ascii=True, allow_nan=False))


if __name__ == "__main__":
    main()
