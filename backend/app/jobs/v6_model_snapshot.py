"""Build pinned, content-addressed analysis snapshots on a separate worker."""
import argparse
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
import gzip
from hashlib import sha256
from os import replace
from pathlib import Path
from tempfile import NamedTemporaryFile
from time import perf_counter

from app.analysis import local_model_selection as selection, local_rating
from app.analysis.advanced_match_analysis import profile
from app.analysis.local_europe import Europe
from app.analysis.local_hybrid import HybridState
from app.archive.v6_cc0 import APPROVED_MANIFEST_SHA256, TECHNICAL
from app.archive.v6_production import load_archive, team_identity
from app.archive.v6_snapshot import (
    BUNDLE_LIMIT, EXPANDED_LIMIT, MANIFEST_LIMIT, SnapshotRepository, encoded,
    league_key, local_reader, manifest_key, team_token,
)
from app.jobs.v511_inventory import pair
from app.jobs.v516_readiness import cutoff_at
from app.jobs.v6_preview import format_profile
from app.providers.v6_daily import ISTANBUL


def archive_index(rows, cutoff):
    index = defaultdict(list)
    for row in rows:
        if row["date"] >= cutoff:
            continue
        for side in ("home", "away"):
            key = local_rating.token(row, side)
            index[key].append((row, side))
    return index


def team_profile(entries, name, day, rating):
    observations = [
        {**row, f"{side}_team": name, "id": index, "observed_at": None, "technical_observed_at": None,
         "regulation": (row["home_score"], row["away_score"]),
         **{field: pair([row.get(f"home_{field}"), row.get(f"away_{field}")]) for field in TECHNICAL}}
        for index, (row, side) in enumerate(entries)
    ]
    result = format_profile(name, profile(observations, name, cutoff_at(day), False, 20), 0)
    result["technical"]["source"] = "BZZOIRO"
    result["rating"] = rating
    result["status"] = "AVAILABLE" if result["windows"]["5"]["matches"] >= 5 else "INSUFFICIENT_DATA"
    return result


def export_europe(europe):
    result = {name: sorted(getattr(europe, name).items()) for name in (
        "count", "cup_count", "edges", "ratings", "cup_totals",
    )}
    result.update({name: [(key, sorted(values)) for key, values in sorted(getattr(europe, name).items())]
                   for name in ("domestic", "name_index")})
    return {**result, "league_matches": dict(europe.league_matches), "league_ratings": dict(europe.league_ratings),
            "goal_sum": europe.goal_sum}


def bundle_data(rows, day, hybrid):
    leagues = {}
    for key, items in archive_index(rows, day.isoformat()).items():
        league = key[0]
        bundle = leagues.setdefault(league, {"day": day.isoformat(), "league": league,
                                            "teams": {}, "aliases": {}, "frequency": {}})
        token = team_token(key[1:])
        for row, side in items:
            alias = team_token(team_identity(league, row[f"{side}_team"]))
            bundle["aliases"].setdefault(alias, set()).add(token)
        team = items[-1][0][items[-1][1] + "_team"]
        bundle["teams"][token] = {
            "profile": team_profile(items, team, day, hybrid.model.team(key)),
            "rating": hybrid.model.rating.get(key, 1500.0),
            "goals": [[stamp.isoformat(), *values] for stamp, *values in hybrid.history.get(key, ())],
            "technical": {field: [[stamp.isoformat(), total] for stamp, total in hybrid.tech.get((key, field), ())]
                          for field in selection.MARKETS},
        }
    for (league, market), counts in hybrid.freq.items():
        leagues[league]["frequency"][market] = sorted(counts.items())
    for bundle in leagues.values():
        bundle["aliases"] = {key: next(iter(tokens)) for key, tokens in bundle["aliases"].items() if len(tokens) == 1}
    return leagues


def pack(data, limit):
    raw = encoded(data)
    if len(raw) > EXPANDED_LIMIT:
        raise ValueError("V6_SNAPSHOT_EXPANDED_LIMIT")
    compressed = gzip.compress(raw, compresslevel=6, mtime=0)
    if len(compressed) > limit:
        raise ValueError("V6_SNAPSHOT_COMPRESSED_LIMIT")
    return compressed, sha256(compressed).hexdigest()


def write_object(out, key, body):
    target = out / key
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        if target.read_bytes() != body:
            raise ValueError("V6_SNAPSHOT_LOCAL_COLLISION")
        return
    with NamedTemporaryFile(dir=target.parent, delete=False) as temp:
        temp.write(body)
    replace(temp.name, target)
    if target.read_bytes() != body:
        raise ValueError("V6_SNAPSHOT_LOCAL_READBACK")


def build(out, rows, coverage, today, *, days=4):
    out = Path(out)
    rows.sort(key=lambda row: row["date"])
    data_hash = sha256()
    fields = Counter(score=len(rows))
    for row in rows:
        data_hash.update(encoded(row) + b"\n")
        for field in TECHNICAL:
            fields[field] += row.get(f"home_{field}") is not None and row.get(f"away_{field}") is not None
    release = {"version": 1, "archive_pin": APPROVED_MANIFEST_SHA256,
               "data_sha256": data_hash.hexdigest(), "days": {}}
    objects = {}
    for offset in range(days):
        day = today - timedelta(days=offset)
        cutoff = day.isoformat()
        hybrid = HybridState(rows, cutoff)
        europe = Europe(rows, cutoff)
        leagues = {}
        for league, payload in bundle_data(rows, day, hybrid).items():
            body, digest = pack(payload, BUNDLE_LIMIT)
            key = league_key(digest)
            write_object(out, key, body)
            leagues[league] = digest
            objects[key] = len(body)
        summary = {"status": "VERIFIED_R2_READ_ONLY", "rows": len(rows), "publishable": False,
                   "archive_sha256": APPROVED_MANIFEST_SHA256, "archive_coverage": dict(fields),
                   "archive_inputs": coverage, "europe": europe.report(),
                   "model_tournament": selection.tournament(rows, cutoff),
                   "european_test": europe.calibrated(),
                   "ranking": {league: hybrid.model.rank(league) for league in sorted({k[0] for k in hybrid.model.count})},
                   "ledger_status": "PRODUCTION_LEDGER_UNAVAILABLE",
                   "publication_status": "STRICT_AS_OF_EVIDENCE_UNAVAILABLE"}
        release["days"][cutoff] = {"summary": summary, "leagues": leagues,
                                   "europe": export_europe(europe), "empty": team_profile([], "", day, None)}
    body, digest = pack(release, MANIFEST_LIMIT)
    key = manifest_key(digest)
    write_object(out, key, body)
    objects[key] = len(body)
    repo = SnapshotRepository(local_reader(out), digest)
    for day, metadata in release["days"].items():
        for league in metadata["leagues"]:
            repo.league(date.fromisoformat(day), league)
    return {"manifest_sha256": digest, "archive_data_sha256": release["data_sha256"],
            "rows": len(rows), "days": list(release["days"]), "object_count": len(objects),
            "total_bytes": sum(objects.values()), "manifest_bytes": len(body),
            "largest_league_bytes": max((size for name, size in objects.items() if name != key), default=0)}


def main():
    import json

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--day", type=date.fromisoformat, default=datetime.now(ISTANBUL).date())
    parser.add_argument("--days", type=int, choices=range(1, 5), default=4)
    args = parser.parse_args()
    start = perf_counter()
    rows, coverage = load_archive()
    downloaded = perf_counter()
    report = build(args.output, rows, coverage, args.day, days=args.days)
    print(json.dumps({**report, "archive_seconds": round(downloaded - start, 3),
                      "build_seconds": round(perf_counter() - downloaded, 3)}, ensure_ascii=False))


if __name__ == "__main__":
    main()
