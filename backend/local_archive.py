"""Loopback-only, opt-in archive analysis. Never imported by app.main."""
import argparse
import hashlib
import json
from datetime import date, datetime
from pathlib import Path
from uuid import NAMESPACE_URL, UUID, uuid5
from zoneinfo import ZoneInfo

from fastapi import APIRouter, HTTPException
from app.analysis import advanced_match_analysis as engine
from app.archive.team_identity import resolve_verified_team_id
from app.archive.bzzoiro_reader import read_bzzoiro_payload
from app.jobs.european_league_r2 import source_block

PIN = "f7d54c34da8288d1961c019f5917045258d8723c9d7db9dbdf05e7cca54503b9"
FIELDS = ("regulation", "corners", "first_half_corners", "yellow_cards", "red_cards")
IST = ZoneInfo("Europe/Istanbul")


def archive(root: Path):
    raw = (root / "v573-transfer-manifest.json").read_bytes()
    if hashlib.sha256(raw).hexdigest() != PIN:
        raise ValueError("MANIFEST_HASH_MISMATCH")
    matches = {}
    fixtures = set()
    partitions = []
    for entry in json.loads(raw)["entries"]:
        league, season = entry["league"], entry["season"]
        if source_block(league, season) == "BLOCKED_SOURCE_LICENSE":
            partitions.append(dict(league=league, season=season, blocked=True))
            continue
        path = root / "archive" / f"season={season}" / f"league={league}" / "data.parquet"
        result = read_bzzoiro_payload(
            path.read_bytes(), league=league, season=season,
            expected_sha256=entry["sha256"], expected_size_bytes=entry["size_bytes"],
            expected_row_count=entry["row_count"])
        if result.quarantined or len(result.rows) != entry["valid_rows"]:
            raise ValueError("PARTITION_CONFLICT")
        counts = {k: sum(r[k] is not None for r in result.rows) for k in FIELDS}
        partitions.append(dict(league=league, season=season, counts=counts, sha256=entry["sha256"],
                               updated=max(r["observed_at"] for r in result.rows if r["observed_at"])))
        for row in result.rows:
            if row["status"] != "FINISHED" or not row["regulation"]:
                continue
            # Same provider namespace as jobs/bzzoiro_fixture_preview.py
            uid = uuid5(NAMESPACE_URL, f"ma-analiz/bzzoiro/match/{row['provider_match_id']}")
            key = (league, row["date"], row["home_provider_team_id"], row["away_provider_team_id"])
            if uid in matches or key in fixtures:
                raise ValueError("DUPLICATE_FIXTURE")
            fixtures.add(key)
            matches[uid] = row
    return matches, partitions


def profile(rows, target, side, now):
    name = target[side + "_team"]
    pid = target[side + "_provider_team_id"]
    if not pid:
        raise HTTPException(409, "TEAM_ID_UNAVAILABLE")
    history = []
    for row in rows:
        if row["league"] != target["league"] or row["date"] >= target["date"]:
            continue
        if not row["observed_at"] or row["observed_at"] > now:
            continue
        home = row["home_provider_team_id"] == pid
        if not home and row["away_provider_team_id"] != pid:
            continue
        if row["home_provider_team_id"] == row["away_provider_team_id"]:
            raise HTTPException(409, "AMBIGUOUS_TEAM")
        history.append((row, home))
    history.sort(key=lambda item: item[0]["date"], reverse=True)
    samples = {}
    for venue in ("all", "home", "away"):
        selected = [(r, h) for r, h in history if venue == "all" or h == (venue == "home")]
        for size in engine.WINDOWS:
            window = selected[:size]
            scores = [r["regulation"] if h else r["regulation"][::-1] for r, h in window]
            form = engine.stats(scores)
            values = {"Atılan gol": [a for a,b in scores], "Yenilen gol": [b for a,b in scores],
                      "Karşılıklı gol %": [100 * int(min(pair) > 0) for pair in scores],
                      "2,5 üst %": [100 * int(sum(pair) > 2) for pair in scores],
                      "2,5 alt %": [100 * int(sum(pair) <= 2) for pair in scores]}
            for key, label in zip(FIELDS[1:], ("Korner", "İlk yarı korner", "Sarı kart", "Kırmızı kart")):
                pairs = [r[key] if h else r[key][::-1] for r,h in window
                         if r[key] is not None and (r["technical_observed_at"] or r["observed_at"]) <= now]
                values[label] = [a for a,b in pairs]
                values[label + " · rakip"] = [b for a,b in pairs]
                values[label + " · toplam"] = [sum(pair) for pair in pairs]
            cards = [sum(r["yellow_cards"]) + sum(r["red_cards"]) for r,h in window
                     if r["yellow_cards"] and r["red_cards"] and (r["technical_observed_at"] or r["observed_at"]) <= now]
            values["Tüm kartlar"] = cards
            metrics = {}
            for label, series in values.items():
                metric = engine._pair_metric(series, len(window))
                if len(series) < engine.MINIMUM:
                    metric.update(status="INSUFFICIENT_DATA", average=None, total=None)
                metrics[label] = metric
            samples[f"{venue}-{size}"] = dict(form=form, metrics=metrics)
    return dict(name=name, samples=samples)


def router(root):
    api = APIRouter(prefix="/api/v1/local-archive")
    matches, partitions = archive(root)

    @api.get("/status")
    def status():
        return dict(reader="VERIFIED_LOCAL_PARQUET", manifest=PIN, matches=len(matches))

    @api.get("")
    def listing(league: str = "", season: str = "", team: str = "", day: str = ""):
        if any(p.get("blocked") and p["league"] == league and p["season"] == season for p in partitions):
            raise HTTPException(403, "BLOCKED_SOURCE_LICENSE")
        items = []
        for uid, row in matches.items():
            if league and row["league"] != league or season and row["season"] != season:
                continue
            if day and row["date"] != day:
                continue
            if team.casefold() not in (row["home_team"] + " " + row["away_team"]).casefold():
                continue
            items.append(dict(id=uid, **{k: row[k] for k in ("league", "date", "home_team", "away_team",
                                                          "kickoff_utc", "regulation", "provider_match_id")}))
        items.sort(key=lambda r: r["date"], reverse=True)
        return dict(items=items[:60], total=len(items), partitions=partitions, manifest=PIN)

    def daily_target(uid, day, now):
        from app.api.daily_prediction import nearby_fixtures
        fixtures = nearby_fixtures(day, now)["matches"]
        selected = [r for r in fixtures if r["id"] == str(uid) and r["date"] == day.isoformat()]
        if len(selected) != 1 or selected[0].get("schedule_conflict"):
            raise HTTPException(404, "VERIFIED_FIXTURE_NOT_FOUND")
        fixture = selected[0]
        league = fixture["league_id"]
        if source_block(league, fixture["season"]) == "BLOCKED_SOURCE_LICENSE":
            raise HTTPException(403, "BLOCKED_SOURCE_LICENSE")
        target = dict(league=league, date=day.isoformat())
        for side in ("home", "away"):
            name = fixture[side + "_team"]
            verified = resolve_verified_team_id(league, name)
            ids = {r[pos + "_provider_team_id"] for r in matches.values()
                   for pos in ("home", "away")
                   if r["league"] == league and r[pos + "_team"].casefold() == name.casefold()}
            if verified:
                ids.add(verified)
            if len(ids) != 1 or None in ids:
                raise HTTPException(409, "TEAM_ID_UNAVAILABLE")
            target[side + "_provider_team_id"] = ids.pop()
            target[side + "_team"] = name
        if target["home_provider_team_id"] == target["away_provider_team_id"]:
            raise HTTPException(409, "AMBIGUOUS_TEAM")
        return target

    @api.get("/{uid}")
    def detail(uid: UUID, day: date | None = None):
        if not day and uid not in matches:
            raise HTTPException(404, "MATCH_NOT_FOUND")
        now = datetime.now(IST)
        target = daily_target(uid, day, now) if day else matches[uid]
        return dict(id=uid, day=target["date"], teams=[
            profile(matches.values(), target, side, now) for side in ("home", "away")])
    return api


if __name__ == "__main__":
    import os
    import uvicorn
    parser = argparse.ArgumentParser()
    parser.add_argument("root", type=Path)
    args = parser.parse_args()
    os.environ["MA_ANALIZ_LOCAL_ARCHIVE_ROOT"] = str(args.root.resolve())
    os.environ["MA_ANALIZ_STORAGE_MODE"] = "r2_only"
    os.environ["MA_ANALIZ_WEB_READ_ONLY"] = "true"
    from app.main import app
    uvicorn.run(app, host="127.0.0.1", port=8162)
