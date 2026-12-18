"""Explicitly pinned day revisions. No discovery or implicit upload."""
from contextlib import closing
from copy import deepcopy
from datetime import date, datetime, timezone
from hashlib import sha256
import json
import re

from botocore.exceptions import ClientError

from app.analysis import v10_primary
from app.jobs.v667_transfer import BUCKET
from app.storage.r2 import InMemoryObjectStore
from app.storage.r2_daily import canonical, instant
from app.storage.r2_prediction_ledger import digest, write, settle, validate_probabilities, require_hash
from app.storage.v6610 import HISTORY_SHA, INDEX_SHA

LIMIT = 16_000_000
PREFIX = "v671/daily/"


def key(day, pin):
    if date.fromisoformat(day).isoformat() != day or not re.fullmatch("[a-f0-9]{64}", pin):
        raise ValueError("REVISION_SCOPE")
    return f"{PREFIX}{day}/{pin}.json"


def package(state, day):
    rows = state["days"][day]
    ids = {r["id"] for r in rows}
    doc = dict(schema="v671", day=day, matches=rows, history=HISTORY_SHA, seed=INDEX_SHA,
               publishable=False, analysis_version="V6.7")
    for field in ("predictions", "analyses", "settlements", "outcomes", "schedule_changes"):
        doc[field] = {k: v for k, v in state.get(field, {}).items() if k in ids}
    decisions = {k: v for k, v in state.get("primary_v10", {}).items() if k in ids}
    if decisions:
        doc["primary_v10"] = decisions
        v10_primary.validate(doc)
    refs = {p["payload"]["forecast"]["bulletin_sha256"] for p in doc["predictions"].values()}
    doc["evidence"] = {k: v for k, v in state.get("evidence", {}).items() if k in refs}
    return canonical(doc)


def validate(raw, day, pin):
    key(day, pin)
    if not 0 < len(raw) <= LIMIT or sha256(raw).hexdigest() != pin:
        raise ValueError("REVISION_HASH")
    doc = json.loads(raw)
    if (doc["schema"] != "v671" or doc["day"] != day or doc["history"] != HISTORY_SHA
            or doc["seed"] != INDEX_SHA or doc["publishable"] is not False or canonical(doc) != raw):
        raise ValueError("REVISION_HEADER")
    rows = {r["id"]: r for r in doc["matches"]}
    if len(rows) != len(doc["matches"]) or any(r["date"] != day or r["league_id"] == "tr.1"
                                              for r in rows.values()):
        raise ValueError("REVISION_ROWS")
    preds = doc["predictions"]
    if (not preds.keys() <= rows.keys() or not doc["analyses"].keys() <= preds.keys()
            or not doc["settlements"].keys() <= preds.keys()
            or doc["outcomes"].keys() != doc["settlements"].keys()
            or any(digest(v) != k for k, v in doc["evidence"].items())):
        raise ValueError("REVISION_LINKS")
    scratch = InMemoryObjectStore()
    now = datetime.now(timezone.utc)
    for mid, saved in preds.items():
        p = saved["payload"]
        f = p["forecast"]
        r = rows[mid]
        validate_probabilities(f["output"])
        for field in ("archive_sha256", "model_sha256", "history_sha256", "bulletin_sha256"):
            require_hash(f[field])
        if (not f["model"] or [t["id"] for t in f["teams"]] !=
                [str(r[s+"_provider_team_id"]) for s in ("home", "away")]):
            raise ValueError("REVISION_TEAMS")
        if (p["match_id"] != mid or p["league"] != r["league_id"] or f["publishable"] is not False
                or instant(p["created_at"]) >= instant(p["kickoff"]) or instant(p["created_at"]) > now
                or any(p[s+"_team"] != r[s+"_team"] for s in ("home", "away"))
                or write(scratch, "prediction", p)[1] != saved):
            raise ValueError("REVISION_PREDICTION")
        if mid in doc["analyses"]:
            a = doc["analyses"][mid]
            if (a["match_id"] != mid or a["original"] != saved["sha256"] or a["publishable"] is not False
                    or a["kickoff"] != p["kickoff"] or len(a["cards"]) != 13
                    or not instant(p["created_at"]) <= instant(a["created_at"]) < instant(p["kickoff"])
                    or instant(a["created_at"]) > now):
                raise ValueError("REVISION_ANALYSIS")
            if {c["key"] for c in a["cards"]} != {
                    "1x2", "o15", "o25", "o35", "btts", "scores", "asian", "cornersNone",
                    "corners0", "corners1", "first_half_cornersNone", "yellow_cardsNone", "red_cardsNone"}:
                raise ValueError("REVISION_MARKETS")
            for card in a["cards"]:
                values = card["values"]
                if values is not None and (len(values) != len(card["labels"]) or min(card["samples"]) < 5
                                           or any(not 0 <= v <= 1 for v in values) or abs(sum(values)-1) > 1e-8):
                    raise ValueError("REVISION_VALUES")
        if mid in doc["settlements"]:
            outcome = doc["outcomes"][mid]
            if (r["status"] != "FINISHED" or r["score"] != outcome["score"]
                    or settle(scratch, mid, outcome, now=now)[1] != doc["settlements"][mid]):
                raise ValueError("REVISION_RESULT")
    v10_primary.validate(doc)
    return doc


def fetch(client, day, pin):
    result = client.get_object(Bucket=BUCKET, Key=key(day, pin))
    with closing(result["Body"]) as stream:
        size = result["ContentLength"]
        if not 0 < size <= LIMIT:
            raise ValueError("REVISION_SIZE")
        raw = stream.read(size+1)
    if len(raw) != size:
        raise ValueError("REVISION_TRUNCATED")
    return validate(raw, day, pin), size


def restore_versions(client, seed, pins, *, check=None):
    state = deepcopy(seed)
    for day, pin in sorted(pins.items()):
        doc, size = fetch(client, day, pin)
        if check:
            check(doc)
        fields = ("predictions", "analyses", "settlements", "outcomes", "evidence", "schedule_changes")
        if "primary_v10" in doc:
            fields += ("primary_v10",)
        for field in fields:
            target = state.setdefault(field, {})
            for mid, saved in doc[field].items():
                if mid in target and target[mid] != saved:
                    raise ValueError("REVISION_CONFLICT")
                target[mid] = saved
        state["days"][day] = doc["matches"]
        state["usage"]["get"] += 1
        state["usage"]["bytes"] += size
    ids = [r["id"] for rows in state["days"].values() for r in rows]
    if len(set(ids)) != len(ids) or not state["predictions"].keys() <= set(ids):
        raise ValueError("REVISION_FIXTURES")
    return state


def transfer(client, folder, pins, *, approved=None):
    """Approval must bind the exact plan. An omitted approval runs GET only."""
    plan = []
    for day, pin in sorted(pins.items()):
        path = key(day, pin)
        raw = (folder/path).read_bytes()
        validate(raw, day, pin)
        plan.append(dict(bucket=BUCKET, key=path, bytes=len(raw), sha256=pin, day=day))
    if approved is not None and approved != digest(plan):
        raise PermissionError("PLAN_APPROVAL_REQUIRED")
    missing = []
    for item in plan:
        try:
            fetch(client, item["day"], item["sha256"])
        except ClientError as exc:
            if (exc.response["Error"]["Code"] != "NoSuchKey"
                    or exc.response["ResponseMetadata"]["HTTPStatusCode"] != 404):
                raise
            missing.append(item)
    if approved is not None:
        for item in missing:
            raw = (folder/item["key"]).read_bytes()
            validate(raw, item["day"], item["sha256"])
            client.put_object(Bucket=BUCKET, Key=item["key"], Body=raw,
                              ContentType="application/json", IfNoneMatch="*")
            fetch(client, item["day"], item["sha256"])
    return dict(plan=plan, plan_sha256=digest(plan), missing=len(missing), writes=0 if approved is None else len(missing))
