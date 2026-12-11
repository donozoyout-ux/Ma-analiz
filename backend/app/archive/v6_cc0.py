"""Integrity-checked reader for the score-only V6 CC0 candidate format."""
from datetime import date
from hashlib import sha256
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5
import io
import json
import re

from app.archive.team_identity import resolve_verified_team_id

APPROVED_MANIFEST_SHA256 = "38f54400c0444b38413001059ca965dcf1658c215af6d4d3b42d44d4a9b85c72"
SCHEMA = "v6-cc0-package-v1"
PREFIX = "staging/v6-cc0/"
HEX = re.compile(r"[0-9a-f]{64}")
TECHNICAL = ("corners", "first_half_corners", "yellow_cards", "red_cards")


def object_key(league, season, digest):
    if not (re.fullmatch(r"[a-z0-9.]+", league) and re.fullmatch(r"[0-9]{4}(?:-[0-9]{4})?", season)
            and HEX.fullmatch(digest)):
        raise ValueError("CC0_OBJECT_SCOPE")
    return f"{PREFIX}season={season}/league={league}/{digest}.parquet"


def _manifest(data, expected):
    if not HEX.fullmatch(expected) or sha256(data).hexdigest() != expected:
        raise ValueError("CC0_MANIFEST_HASH")
    return json.loads(data)


def _read(package, read, scope=None, *, project=None):
    from pyarrow.parquet import ParquetFile

    if (package.get("schema"), package.get("licence"), package.get("promotion")) != (SCHEMA, "CC0-1.0", "NO_GO"):
        raise ValueError("CC0_MANIFEST_SCHEMA")
    objects = package["objects"]
    groups, seen, rows = set(), set(), []
    if (not objects or len(objects) != package["partitions"]
            or sum(obj["bytes"] for obj in objects) != package["bytes"]
            or sum(obj["rows"] for obj in objects) != package["cc0_rows"]):
        raise ValueError("CC0_MANIFEST_TOTALS")
    for obj in objects:
        league, season, digest = obj["league"], obj["season"], obj["sha256"]
        group = (league, season)
        key = object_key(*group, digest)
        if (key != obj["proposed_key"] or group in groups
                or type(obj["bytes"]) is not int or not 0 < obj["bytes"] <= 8_000_000
                or type(obj["rows"]) is not int or not 0 < obj["rows"] <= 50_000):
            raise ValueError("CC0_PARTITION_RECEIPT")
        groups.add(group)
        if scope is not None and scope != group:
            continue
        data = read(key, obj)
        if len(data) != obj["bytes"] or sha256(data).hexdigest() != digest:
            raise ValueError("CC0_PARTITION_HASH")
        part = ParquetFile(io.BytesIO(data))
        if part.metadata.num_rows != obj["rows"]:
            raise ValueError("CC0_PARTITION_ROWS")
        for row in part.read().to_pylist():
            slot = (*group, date.fromisoformat(row["date"]), *(_name(row[side + "_team"]) for side in ("home", "away")))
            unordered = (*slot[:3], *sorted(slot[3:]))
            year = int(season[:4])
            day = slot[2]
            start, end = (date(year, 1, 1), date(year + 1, 1, 1)) if len(season) == 4 else (
                date(year, 7, 1), date(year + 1, 7, 1))
            if ((row["league"], row["season"]) != group or not start <= day < end or slot[3] == slot[4]
                    or unordered in seen or not row["receipts"] or not row["sources"]
                    or set(row["sources"]) - {"openfootball", "openfootball_txt"}
                    or row.get("regulation_verified") is not False
                    or row.get("independent_final_verified") is not False
                    or row.get("promotion") != "NO_GO"
                    or any(type(row[side + "_score"]) is not int or row[side + "_score"] < 0 for side in ("home", "away"))
                    or any(row.get(side + "_" + field) is not None for side in ("home", "away") for field in TECHNICAL)):
                raise ValueError("CC0_PARTITION_ROW")
            seen.add(unordered)
            rows.append(project(row) if project is not None else row)
    return rows


def read_local(manifest_path):
    path = Path(manifest_path)
    package = _manifest(path.read_bytes(), path.stem)
    root = path.resolve().parent.parent / "partitions"

    def read(key, obj):
        source = (root / (obj["sha256"] + ".parquet")).resolve()
        if source.parent != root or source.stat().st_size != obj["bytes"]:
            raise ValueError("CC0_PARTITION_PATH")
        return source.read_bytes()

    return _read(package, read)


def read_objects(store, expected_sha256, *, scope=None, project=None, executor=None):
    if not HEX.fullmatch(expected_sha256):
        raise ValueError("CC0_MANIFEST_HASH")
    key = f"{PREFIX}manifests/{expected_sha256}.json"
    package = _manifest(store.get_object_bounded(key, 1_000_000), expected_sha256)
    pending = {}

    def read(key, obj):
        if executor is None:
            return store.get_object_bounded(key, obj["bytes"])
        # Schedule small batches only after the content-addressed manifest was checked.
        if not pending:
            start = object_positions[key]
            for item in objects[start:start + 8]:
                checked_key = object_key(item["league"], item["season"], item["sha256"])
                if item["proposed_key"] != checked_key or not 0 < item["bytes"] <= 8_000_000:
                    raise ValueError("CC0_PARTITION_RECEIPT")
                pending[checked_key] = executor.submit(store.get_object_bounded, checked_key, item["bytes"])
        return pending.pop(key).result()

    if executor is not None:
        objects = [obj for obj in package["objects"] if scope is None or (obj["league"], obj["season"]) == scope]
        object_positions = {obj["proposed_key"]: index for index, obj in enumerate(objects)}
    return _read(package, read, scope, project=project)


def _name(value):
    from app.jobs.v511_inventory import norm
    return norm(value)


def add_candidates(base, candidates, *, seen_rows=()):
    """Keep the already verified row on a match, including when source names differ."""
    from app.jobs.v515_archive import hint

    def keys(row):
        sides = ("home", "away")
        names = [hint(row[s + "_team"]) for s in sides]
        league = row["league"]
        players = [resolve_verified_team_id(league, row[s + "_team"], row.get(s + "_provider_team_id")) for s in sides]
        prefix = (league, row["date"])
        yield (*prefix, "names", *sorted(names))
        if all(x is not None for x in players):
            yield (*prefix, "ids", *sorted(players))

    result = list(base)
    used = {key for row in result for key in keys(row)}
    used.update(key for row in seen_rows for key in keys(row))
    for row in candidates:
        slot = set(keys(row))
        if used.isdisjoint(slot):
            result.append(row)
            used.update(slot)
    return result


def as_observation(row):
    proof = json.loads(row["receipts"][0])
    return {**row, "id": str(uuid5(NAMESPACE_URL, repr((row["league"], row["date"],
            _name(row["home_team"]), _name(row["away_team"]))))),
            "archive_evidence": "CC0_SOURCE_REPORTED",
            "regulation": None, "reported_score": [row["home_score"], row["away_score"]],
            "observed_at": None, "technical_observed_at": None, "source_url": proof["url"],
            "source_licence": "CC0-1.0", **dict.fromkeys(TECHNICAL)}
