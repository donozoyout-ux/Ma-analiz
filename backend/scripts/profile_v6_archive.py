"""Profile the complete V6 archive and the offline model work on read-only inputs."""
from collections import defaultdict
from datetime import datetime
from functools import wraps
import json
from threading import Lock
from time import perf_counter, thread_time

import pyarrow.parquet as parquet
from botocore.client import BaseClient

from app.analysis import local_europe, local_hybrid, local_model_selection, local_rating
from app.archive import v6_production
from app.providers.v6_daily import ISTANBUL
from app.storage.r2 import R2ObjectStore


def main():
    elapsed = defaultdict(lambda: [0, 0.0, 0.0])
    lock = Lock()
    phases = {}

    def wrap(module, attr, label):
        original = getattr(module, attr)

        @wraps(original)
        def timed(*args, **kwargs):
            name = label(*args, **kwargs) if callable(label) else label
            wall, cpu = perf_counter(), thread_time()
            try:
                return original(*args, **kwargs)
            finally:
                with lock:
                    row = elapsed[name]
                    row[0] += 1
                    row[1] += perf_counter() - wall
                    row[2] += thread_time() - cpu

        setattr(module, attr, timed)

    wrap(BaseClient, "_make_api_call", lambda self, operation_name, api_params: f"R2.{operation_name}")
    wrap(R2ObjectStore, "get_object_with_info_bounded", "R2.download_and_body")
    wrap(parquet, "read_table", "Parquet.read_table")
    wrap(v6_production, "project", "archive.project_row")
    wrap(v6_production, "merge", "archive.deduplicate")
    wrap(local_rating.Replay, "apply_day", "Elo.Replay.apply_day")
    wrap(local_europe.Europe, "__init__", "Elo.Europe")
    wrap(local_europe.Europe, "calibrated", "Europe.holdout")
    wrap(local_hybrid.HybridState, "__init__", "HybridState.training")
    wrap(local_rating, "poisson", "Poisson.replay_grid")

    def distribution_name(a, b, rho=0.0):
        return "Dixon-Coles.distribution" if rho else "Poisson.distribution"

    wrap(local_model_selection, "distribution", distribution_name)
    wrap(local_europe, "distribution", distribution_name)
    wrap(local_model_selection, "tournament", "model.tournament")

    def run(name, function, *args):
        wall, cpu = perf_counter(), thread_time()
        out = function(*args)
        phases[name] = {"wall_seconds": round(perf_counter() - wall, 4),
                        "main_cpu_seconds": round(thread_time() - cpu, 4)}
        return out

    stamp = datetime.now(ISTANBUL).date().isoformat()
    rows, coverage = run("archive_load", v6_production.load_archive)
    run("hybrid", local_hybrid.HybridState, rows, stamp)
    europe = run("europe", local_europe.Europe, rows, stamp)
    run("europe_holdout", europe.calibrated)
    run("tournament", local_model_selection.tournament, rows, stamp)
    print(json.dumps({"rows": len(rows), "coverage": coverage, "phases": phases,
                      "functions": {k: {"calls": v[0], "inclusive_wall_seconds": round(v[1], 4),
                                        "thread_cpu_seconds": round(v[2], 4)}
                                    for k, v in sorted(elapsed.items())}}, indent=2))


if __name__ == "__main__":
    main()
