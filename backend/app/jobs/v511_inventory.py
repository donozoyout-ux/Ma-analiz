"""Read-only inventory of heterogeneous archive observations, not FINAL verification."""
from collections import Counter, defaultdict
from datetime import date, datetime
from decimal import Decimal
import hashlib
import io
import re
import unicodedata
from zoneinfo import ZoneInfo

from app.archive.team_identity import resolve_verified_team_id

PARTITION = re.compile(r"(?:^|/)season=(\d{4}-\d{4})/league=([^/]+)(?:/|$)")
FIELDS = ("score", "corners", "yellow_cards", "red_cards")
ISTANBUL = ZoneInfo("Europe/Istanbul")
STAT_NAMES = {"Corner Kicks": "corners", "Yellow Cards": "yellow_cards", "Red Cards": "red_cards"}
# Only actual match observations; other datasets remain visible in object inventory.
MATCH_PREFIXES = {"bzzoiro", "matches", "results", "statistics", "source_matches",
                  "source_results", "season-bulk"}


def norm(value):
    if not isinstance(value, str) or not value.strip():
        raise ValueError("TEAM_NAME_MISSING")
    return " ".join(unicodedata.normalize("NFKC", value).casefold().split())


def integral(value):
    if type(value) is int:
        return value if value >= 0 else None
    if isinstance(value, (float, Decimal)):
        try:
            if value >= 0 and value == int(value):
                return int(value)
        except (ValueError, OverflowError, ArithmeticError):
            pass
    return None


def pair(value, *, numeric=False):
    if not isinstance(value, (tuple, list)) or len(value) != 2:
        return None
    if numeric:
        result = tuple(integral(v) for v in value)
        return result if None not in result else None
    return tuple(value) if all(type(v) is int and v >= 0 for v in value) else None


def row_day(row):
    for field in ("date", "source_date"):
        value = row.get(field)
        if value is not None:
            return date.fromisoformat(str(value)[:10]).isoformat()
    for field in ("kickoff_utc", "start_time", "start_time_utc"):
        value = row.get(field)
        if value is not None:
            dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
            if dt.tzinfo is None or dt.utcoffset() is None:
                raise ValueError("KICKOFF_TIMEZONE_MISSING")
            return dt.astimezone(ISTANBUL).date().isoformat()
    raise ValueError("MATCH_DATE_MISSING")


def team(league, row, side):
    value = norm(row.get(side+"_team"))
    mapped = resolve_verified_team_id(league, value)
    # Only Bzzoiro IDs share the namespace of the reviewed mapping.
    explicit = row.get(side+"_provider_team_id") if row.get("provider") == "bzzoiro" else None
    if type(explicit) is int and explicit > 0:
        if mapped is not None and mapped != explicit:
            raise ValueError("TEAM_ID_CONFLICT")
        return ("bzzoiro", explicit)
    return ("bzzoiro", mapped) if mapped is not None else ("name", value)


def observation(row, league, season, prefix):
    for field in ("league", "league_id"):
        actual = row.get(field)
        if actual and not (prefix == "bzzoiro" and field == "league_id") and str(actual) != league:
            raise ValueError("ROW_LEAGUE_CONFLICT")
    actual = row.get("season")
    if actual and prefix != "bzzoiro" and str(actual) != season:
        raise ValueError("ROW_SEASON_CONFLICT")
    day = row_day(row)
    home, away = team(league,row,"home"), team(league,row,"away")
    if home == away:
        raise ValueError("SAME_TEAM")
    key = (league, season, day, home, away)
    values = {}
    # A statistic row cannot contribute a match score. A fixture row may carry a
    # score observation, but this inventory never certifies finality.
    if prefix != "statistics":
        values["score"] = pair(row.get("regulation")) or pair([row.get("home_score"),row.get("away_score")])
        if values["score"] is None:
            values["score"] = pair(row.get("reported_score")) or pair(row.get("source_score_ft"))
        for field in FIELDS[1:]:
            values[field] = pair(row.get(field)) or pair([row.get("home_"+field),row.get("away_"+field)])
    elif row.get("name") in STAT_NAMES and str(row.get("period","")).upper() in {"FT","FULL_TIME","FULLTIME","MATCH"}:
        values[STAT_NAMES[row["name"]]] = pair([row.get("home_value"),row.get("away_value")],numeric=True)
    source = row.get("provider")
    mid = row.get("provider_match_id")
    identity = (str(source),str(mid)) if source and mid is not None and str(mid).strip() else None
    return key, values, identity


def inventory(store, *, max_reads=1000, max_bytes=128_000_000, on_observation=None):
    objects = store.list_objects("")
    sizes, formats = Counter(), Counter()
    scopes = defaultdict(dict)
    errors, row_errors, identity_conflicts = [], [], []
    identities = defaultdict(set)
    reads = used = skipped = unscoped = ignored = 0
    for obj in sorted(objects, key=lambda o:o.key):
        prefix = obj.key.split("/")[0]
        sizes[prefix] += obj.size
        suffix = obj.key.rsplit(".",1)[-1] if "." in obj.key else "other"
        formats[suffix] += 1
        if suffix != "parquet":
            continue
        match = PARTITION.search(obj.key)
        if not match:
            unscoped += 1
            continue
        if reads >= max_reads or obj.size > max_bytes-used:
            skipped += 1
            continue
        reads += 1
        used += obj.size
        try:
            import pyarrow.parquet as pq
            data = store.get_object_bounded(obj.key,max(1,obj.size))
            if len(data) != obj.size:
                raise ValueError("SIZE_CHANGED")
            # Lifecycle objects carry their content SHA in the key. Do not
            # assert integrity of other formats lacking a verified receipt.
            digest = re.search(r"(?:slice=|[-/])([a-f0-9]{64})\.parquet$",obj.key)
            if digest and hashlib.sha256(data).hexdigest() != digest[1]:
                raise ValueError("CONTENT_HASH_MISMATCH")
            pf = pq.ParquetFile(io.BytesIO(data))
            if pf.metadata.num_rows > 50000:
                raise ValueError("ROW_LIMIT")
            rows = pf.read().to_pylist()
        except Exception as exc:
            errors.append({"key":obj.key,"error":type(exc).__name__,
                           "reason":str(exc) if type(exc) is ValueError else "READ_OR_DECODE_FAILED"})
            continue
        season, league = match.groups()
        if prefix not in MATCH_PREFIXES:
            ignored += 1
            continue
        for index,row in enumerate(rows):
            try:
                key,values,identity = observation(row,league,season,prefix)
            except (ValueError, TypeError, OverflowError) as exc:
                row_errors.append({"key":obj.key,"row":index,"reason":str(exc)})
                continue
            if on_observation is not None:
                on_observation(key, values, identity, row, obj.key, index, sha256=hashlib.sha256(data).hexdigest())
            item = scopes[(league,season)].setdefault(key,{"values":defaultdict(set),"rows":0,"identities":set(),"objects":set(),"fixture_rows":0})
            item["rows"] += 1
            item["objects"].add(obj.key)
            if prefix in {"matches","source_matches","season-bulk","bzzoiro"}:
                item["fixture_rows"] += 1
            if identity:
                item["identities"].add(identity)
                identities[identity].add(key)
            for field,value in values.items():
                if value is not None:
                    item["values"][field].add(value)
    conflicted = set()
    for identity,keys in identities.items():
        if len(keys)>1:
            conflicted.update(keys)
            identity_conflicts.append({"provider":identity[0],"provider_match_id":identity[1],"candidate_keys":len(keys)})
    report, duplicates = [], []
    for (league,season),rows in sorted(scopes.items()):
        # Same provider identity on different fixture keys must be reviewed, not
        # merged across dates. Same fixture with multiple IDs from one provider
        # is also ambiguous (could be two separate matches).
        for key,item in rows.items():
            by_provider = defaultdict(set)
            for provider,mid in item["identities"]:
                by_provider[provider].add(mid)
            if any(len(ids)>1 for ids in by_provider.values()):
                conflicted.add(key)
            if item["fixture_rows"]>1:
                duplicates.append({"league":league,"season":season,"date":key[2],
                                   "home":list(key[3]),"away":list(key[4]),
                                   "fixture_rows":item["fixture_rows"],"objects":len(item["objects"])})
        counts = {field:sum(key not in conflicted and len(item["values"][field])==1 for key,item in rows.items()) for field in FIELDS}
        report.append({"league":league,"season":season,"candidate_matches":len(rows),
                       "observed":counts,"missing_or_conflicting":{k:len(rows)-v for k,v in counts.items()},
                       "score_conflicts":sum(len(x["values"]["score"])>1 for x in rows.values()),
                       "identity_conflicts":sum(key in conflicted for key in rows),
                       "only_result_or_statistics":sum(x["fixture_rows"]==0 for x in rows.values())})
    total=sum(sizes.values())
    return {"status":"PARTIAL" if skipped or errors or row_errors or unscoped else "LISTED_AND_SCANNED",
            "bucket_listed_bytes":total,"objects":len(objects),"bytes_by_prefix":dict(sizes),"object_formats":dict(formats),
            "warning_5gb":total>=5_000_000_000,"review_7gb":total>=7_000_000_000,
            "future_publish_block_8gb":total>=8_000_000_000,"headroom_to_8gb":max(0,8_000_000_000-total),
            "read_objects":reads,"read_bytes_budgeted":used,"skipped_parquet":skipped,"unscoped_parquet":unscoped,
            "non_match_parquet_read":ignored,"errors":errors,"row_errors":row_errors,
            "identity_conflicts":identity_conflicts,"duplicate_fixture_groups":duplicates,
            "duplicate_fixture_rows":sum(x["fixture_rows"]-1 for x in duplicates),
            "scopes":report,"candidate_matches_not_verified_unique":sum(x["candidate_matches"] for x in report),
            "note":"Observed candidates only. Reviewed aliases or exact names; date/identity conflicts held for review. Non-Parquet listed, not decoded. No manifest/finality certification.",
            "promotion":"NO_GO","r2_writes":0,"postgresql_writes":0}
