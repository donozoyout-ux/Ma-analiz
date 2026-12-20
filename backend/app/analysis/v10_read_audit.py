"""Explicit offline archive audit. Only GET on two pinned R2 packages."""
from collections import Counter, defaultdict
from app.analysis.v10_metrics import Metrics
from contextlib import closing
from datetime import date
from os import getenv
import re
from threading import Lock
from urllib.parse import urlsplit

from app.analysis.v10_audit import replay
from app.analysis.v10_technical import technical_replay


class Budget:
    def __init__(self, client):
        self.client = client
        self.lock = Lock()
        self.calls = self.used = 0

    def read(self, key):
        if not re.fullmatch(r"(?:v72/bzzoiro/|v75/history/(?:[a-z0-9.]+/[0-9]{4}-[0-9]{4}/)?)[a-f0-9]{64}\.(?:json|parquet)", key):
            raise ValueError("UNEXPECTED_KEY")
        with self.lock:
            if self.calls >= 300:
                raise ValueError("READ_LIMIT")
            self.calls += 1
        result = self.client.get_object(Bucket="sdfgdsgdg", Key=key)
        with closing(result["Body"]) as body:
            size = result["ContentLength"]
            with self.lock:
                if not 0 < size <= 16_777_216 or self.used + size > 128_000_000:
                    raise ValueError("SIZE_LIMIT")
                self.used += size
            raw = body.read(size)
            if len(raw) != size:
                raise ValueError("SHORT_READ")
            return raw


def run(cutoff):
    required = ("R2_ENDPOINT", "R2_ACCESS_KEY_ID", "R2_SECRET_ACCESS_KEY")
    missing = [k for k in required if not (getenv(k) or "").strip()]
    if missing:
        print("V10_READ_NOT_CONFIGURED", *missing)
        return
    url = urlsplit(getenv("R2_ENDPOINT"))
    if (getenv("R2_BUCKET") not in (None, "", "sdfgdsgdg") or url.scheme != "https"
            or not re.fullmatch(r"[a-f0-9]{32}(?:\.(?:eu|fedramp))?\.r2\.cloudflarestorage\.com", url.netloc)
            or url.path not in ("", "/") or url.query or url.fragment):
        raise ValueError("SCOPE")
    import boto3
    from botocore.config import Config
    from app.archive.versioned_archive import Archive
    from app.analysis.v9_index import load_base, load_history, pins
    config = Config(retries={"total_max_attempts": 1}, connect_timeout=5, read_timeout=15,
                    s3={"addressing_style": "path"})
    with closing(boto3.client("s3", endpoint_url=getenv("R2_ENDPOINT"), region_name="auto",
                              aws_access_key_id=getenv("R2_ACCESS_KEY_ID"),
                              aws_secret_access_key=getenv("R2_SECRET_ACCESS_KEY"), config=config)) as client:
        budget = Budget(client)
        archive = Archive(budget.read, pins.live_base_pin())
        games, pool = load_base(archive)
        pool, extra = load_history(archive, pool)
    print("V10_VERIFIED base_rows historical_rows loaded_base reads bytes",
          sum(p["rows"] for p in archive.parts), extra, len(games), budget.calls, budget.used)
    tech = technical_replay(games, cutoff)
    summary = defaultdict(Metrics)
    for section, rows in (("scores", replay(pool, cutoff, summary=summary)), ("technical", tech["tests"])):
        sums = Counter()
        for row in rows:
            sums[row["market"]] += row["n"]
        print("V10_TESTS", section, sum(sums.values()), dict(sums))
    for market, metrics in sorted(summary.items()):
        report = metrics.report()
        del report["latest"]
        print("V10_MODEL", market, report)
    from app.analysis.v10_challenger import compare
    for row in compare(pool, cutoff):
        print("V10_COMPARE", *(row[k] for k in ("period", "market", "model", "n", "hits",
                                                "accuracy_pct", "brier", "league_brier", "skill_pct")))
    from app.analysis.v10_audit import LEAGUES
    for league in LEAGUES:
        days = [g.day for g in games if g.league == league and g.season == "2026-2027" and g.day < cutoff]
        print("V10_SEASON", league, len(days), max(days, default=None))
    for part in tech["coverage"]:
        if part["season"] == "2026-2027":
            print("V10_CURRENT", part["league"], part["scored"], part["missing"])


if __name__ == "__main__":
    import sys
    try:
        run(date.fromisoformat(sys.argv[1]).isoformat())
    except Exception as exc:
        print("V10_READ_FAILED", type(exc).__name__)
        sys.exit(1)
