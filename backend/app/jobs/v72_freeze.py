"""Offline only. python -m app.jobs.v72_freeze BULK NEW_OUTPUT"""
from collections import defaultdict, Counter
from datetime import datetime, timezone
from pathlib import Path
import json
import sys
import pyarrow as pa
import pyarrow.parquet as pq
from app.archive.versioned_archive import Archive, PREFIX, digest, encode, fingerprint, require, scope

SIDES = ("home", "away")
IDS = [side + "_provider_team_id" for side in SIDES]
FIELDS = IDS + ["referee", "referee_id", "observed_at", "technical_observed_at",
                "source_licence", "kickoff_utc", "status", "provider"] + [
    prefix + side + suffix for side in SIDES for prefix, suffix in
    [("", "_score"), ("first_half_", "_score"), ("", "_corners"),
     ("first_half_", "_corners"), ("", "_yellow_cards"), ("", "_red_cards")]]


def coverage(rows):
    return {k: sum(r.get(k) is not None for r in rows) for k in FIELDS}


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with path.open("xb") as out:
            out.write(data)
    except FileExistsError:
        require(path.read_bytes() == data)


def evidence(folder):
    events = {}
    if not folder:
        return events
    for path in sorted(folder.glob("*.json")):
        raw = path.read_bytes()
        doc = json.loads(raw)
        for event in doc.get("results", [doc]):
            mid = str(event["id"])
            require(mid not in events or events[mid][0] == event)
            events[mid] = event, digest(raw)
    return events


def attach_identity(row, proof):
    """Only exact Bzzoiro event matches. Never infer UEFA identities from names."""
    event, checksum = proof
    if not (row["provider"] == "bzzoiro"
            and str(event["id"]) == row["provider_match_id"]
            and str(event["league_id"]) == row["league_id"]
            and str(event["season_id"]) == row["provider_season"]
            and event.get("competition", row["league"]) == row["league"]
            and event["status"].upper() == row["status"] == "FINISHED"
            and datetime.fromisoformat(event["event_date"]) == row["kickoff_utc"]
            and all(event[k] == row[k] for k in ("home_team","away_team","home_score","away_score"))):
        return False
    pair = [event[s+"_team_id"] for s in SIDES]
    if not all(type(i) is int and i > 0 for i in pair) or pair[0] == pair[1]:
        return False
    if any(row.get(k) not in (None, i) for k,i in zip(IDS,pair)):
        return False
    row.update(zip(IDS, pair))
    row["identity_receipt_sha256"] = checksum
    return True


def freeze(base, dest, proof_dir=None):
    events = evidence(proof_dir)
    now = datetime.now(timezone.utc)
    groups = defaultdict(list)
    stats = {}
    for name in ("archive", "collected_v711_p1", "recovered_candidates"):
        rows = []
        for f in sorted((base/name).glob("season=*/league=*/data.parquet")):
            for r in pq.ParquetFile(f).read().to_pylist():
                r.update(league=f.parent.name.split("=")[1], provider_season=r["season"],
                         season=f.parent.parent.name.split("=")[1],
                         technical_observed_at=r.get("statistics_cache_observed_at"))
                rows.append(r)
                groups[r["provider"], r["provider_match_id"]].append(r)
        stats[name] = dict(rows=len(rows), coverage=coverage(rows))
    reasons = defaultdict(list)
    parts = defaultdict(list)
    for (provider, mid), candidates in groups.items():
        r = candidates[0]
        fields = ["league","season","league_id","provider_season","home_team","away_team",
                  "home_score","away_score","kickoff_utc"] + IDS
        if any(len({x.get(k) for x in candidates if x.get(k) is not None}) > 1 for k in fields):
            reasons["conflict"].append(mid)
            continue
        if any(x["status"] != "FINISHED" for x in candidates) or not r["kickoff_utc"] or r["kickoff_utc"] >= now:
            reasons["not_final"].append(mid)
            continue
        # tr.1 2026-2027 is no longer blocked here: scope() enforces the
        # account-holder-approved Bzzoiro licence exception (see
        # european_league_r2.BZZOIRO_LICENSE_EXCEPTIONS). Every other gate
        # (source_block, bulletins, raw partition reader) stays unchanged.
        require(scope(r["league"],r["season"]) == (r["league_id"], r["provider_season"]))
        require(provider == r["source_licence"] == "bzzoiro" and str(mid).isdecimal())
        if mid in events and not attach_identity(r, events[mid]):
            reasons["identity_conflict"].append(mid)
            continue
        if not all(type(r.get(k)) is int and r[k] > 0 for k in IDS) or r[IDS[0]] == r[IDS[1]]:
            reasons["identity"].append(mid)
            continue
        if not r["observed_at"] or not r["kickoff_utc"] < r["observed_at"] <= now or any(
                type(r[s+"_score"]) is not int or r[s+"_score"] < 0 for s in SIDES):
            reasons["evidence"].append(mid)
            continue
        observed = r["technical_observed_at"]
        if isinstance(observed,str):
            observed = datetime.fromisoformat(observed)
            require(observed.tzinfo and observed <= now)
            r["technical_observed_at"] = observed
        parts[r["league"],r["season"]].append(r)
    objects = []
    for (lg, season), rows in sorted(parts.items()):
        rows.sort(key=lambda r:r["provider_match_id"])
        buf = pa.BufferOutputStream()
        # Preserve nullable columns even when the first row came from a sparse source.
        cols = sorted(set().union(*(r.keys() for r in rows)))
        pq.write_table(pa.table({k:[r.get(k) for r in rows] for k in cols}),buf)
        raw = buf.getvalue().to_pybytes()
        key = PREFIX + digest(raw) + ".parquet"
        write(dest/key, raw)
        objects.append(dict(key=key, sha256=digest(raw), bytes=len(raw), rows=len(rows), league=lg,
                            season=season, license="bzzoiro", coverage=coverage(rows),
                            updated=max(r["observed_at"] for r in rows).isoformat(),
                            index=[[r["provider_match_id"],r["kickoff_utc"].isoformat()] for r in rows],
                            teams=sorted({r[k] for r in rows for k in IDS})))
    flat = [r for rows in parts.values() for r in rows]
    manifest = dict(schema="bzzoiro/v72", license="bzzoiro", parts=objects, rows=len(flat),
                    fingerprint=fingerprint(objects),coverage=coverage(flat))
    data = encode(manifest)
    pin = digest(data)
    key = PREFIX + pin + ".json"
    write(dest/key,data)
    items = [dict(p,path=str(dest/p["key"])) for p in objects]
    items.append(dict(key=key,path=str(dest/key),sha256=pin,bytes=len(data),rows=len(flat),license="bzzoiro"))
    write(dest/"plan.json",encode(items))
    write(dest/"audit.json",encode(dict(inputs=stats,reasons=reasons,unique=len(groups))))
    for item in items:
        write(dest/"isolated"/item["key"], Path(item["path"]).read_bytes())
    reader = Archive(lambda k:(dest/"isolated"/k).read_bytes(),pin)
    ids = [r["provider_match_id"] for i in range(len(objects)) for r in reader.partition(i)]
    require(len(set(ids)) == len(ids) == len(flat))
    print(len(groups), {k:len(v) for k,v in reasons.items()},len(flat),len(items),sum(i["bytes"] for i in items))
    print(pin,manifest["fingerprint"],digest(encode(items)))


if __name__ == "__main__":
    freeze(Path(sys.argv[1]),Path(sys.argv[2]),Path(sys.argv[3]) if len(sys.argv)>3 else None)
