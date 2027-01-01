"""Signed, immutable R2 release manifests. Only the separate publisher signs."""
from contextlib import closing
from datetime import datetime, timezone
from hashlib import sha256
import json
import logging
from time import monotonic
from threading import Thread
from uuid import NAMESPACE_URL, uuid5

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from app.archive.versioned_archive import scope
from app.storage.r2_daily import canonical, instant
from app.storage.v6610 import HISTORY_SHA, INDEX_SHA
from app.storage.v671 import BUCKET, validate, key, transfer, restore_versions

PREFIX = "v68/releases/"
MAX = 10**16-1
MODEL = "8e698e7403ee518a28962f25b4d0ded49e308ce46ec1c1cceedf8d1f808582de"


def inspect(doc):
    for r in doc["matches"]:
        league = r["league_id"]
        # Licence gate = resolvable identity: the league/season pair must exist
        # in the licensed archive maps (core seven, V10.8, V110, UEFA cups).
        # This replaces the raw OpenFootball source_block check, which raised
        # UNSUPPORTED_SCOPE for the expansion leagues the V110 tick now carries.
        # A row without a season key fails the gate (never a KeyError crash).
        try:
            scope(league, r["season"])
        except (ValueError, KeyError):
            licensed = False
        else:
            licensed = True
        if (r["source"] != "bzzoiro" or not r["licence"] or not r["source_match_id"].isdecimal()
                or str(uuid5(NAMESPACE_URL, "ma-analiz/bzzoiro/match/"+r["source_match_id"])) != r["id"]
                or not licensed):
            raise ValueError("UNLICENSED_OR_INVALID_FIXTURE")
    for mid, saved in doc["predictions"].items():
        p = saved["payload"]
        f = p["forecast"]
        if (f["model_sha256"] != MODEL or f["model"] != "V66_ARCHIVE_ELO_POISSON_NB_V1"
                or instant(f["evidence_observed_at"]) > instant(p["created_at"])
                or (p["day"] != doc["day"] and mid not in doc["schedule_changes"])):
            raise ValueError("MODEL_OR_EVIDENCE_CONFLICT")
    if doc["analysis_version"] != "V6.7":
        raise ValueError("ANALYSIS_VERSION")


def index_key(version, raw):
    if type(version) is not int or not 0 < version <= MAX:
        raise ValueError("VERSION")
    return f"{PREFIX}{MAX-version:016d}-{sha256(raw).hexdigest()}.json"


def manifest(folder, pins, version, signer, *, supplement=None):
    if not 1 <= len(pins) <= 92:
        raise ValueError("INDEX_SIZE")
    if version > int(datetime.now(timezone.utc).timestamp()*1000000)+60000000:
        raise ValueError("FUTURE_INDEX")
    for day, pin in pins.items():
        inspect(validate((folder/key(day, pin)).read_bytes(), day, pin))
    body = dict(schema=1, bucket=BUCKET, seed=INDEX_SHA, history=HISTORY_SHA, version=version, pins=pins)
    if supplement is not None:
        body["v79"] = supplement
    raw = canonical(dict(body=body, signature=signer.sign(canonical(body)).hex()))
    return index_key(version, raw), raw


def read_index(client, path, public):
    obj = client.get_object(Bucket=BUCKET, Key=path)
    with closing(obj["Body"]) as stream:
        if not 0 < obj["ContentLength"] <= 16384:
            raise ValueError("INDEX_LENGTH")
        raw = stream.read(16385)
    doc = json.loads(raw)
    b = doc["body"]
    public.verify(bytes.fromhex(doc["signature"]), canonical(b))
    if (len(raw) != obj["ContentLength"] or path != index_key(b["version"], raw)
            or b["schema"] != 1 or b["bucket"] != BUCKET or b["seed"] != INDEX_SHA
            or b["history"] != HISTORY_SHA or not 1 <= len(b["pins"]) <= 92
            or b["version"] > int(datetime.now(timezone.utc).timestamp()*1000000)+60000000):
        raise ValueError("INDEX_INVALID")
    return b


def publish(client, folder, pins, version, signer, *, approval=None):
    """One isolated run. Default is a read-only plan, approval binds all bytes."""
    path, raw = manifest(folder, pins, version, signer)
    plan = transfer(client, folder, pins)
    token = sha256(canonical([plan["plan_sha256"], path])).hexdigest()
    if approval is None:
        return dict(index=path, plan=plan, approval=token)
    if approval != token:
        raise PermissionError("RELEASE_NOT_APPROVED")
    transfer(client, folder, pins, approved=plan["plan_sha256"])
    from botocore.exceptions import ClientError
    try:
        client.put_object(Bucket=BUCKET, Key=path, Body=raw, ContentType="application/json", IfNoneMatch="*")
    except ClientError as exc:
        if exc.response["ResponseMetadata"]["HTTPStatusCode"] != 412:
            raise
    return read_index(client, path, signer.public_key())


class Reader:
    def __init__(self, base, public_hex):
        self.base = self.current = base
        self.public = Ed25519PublicKey.from_public_bytes(bytes.fromhex(public_hex))
        self.version = self.next_poll = 0
        self.thread = None

    def poll(self, client):
        listing = client.list_objects_v2(Bucket=BUCKET, Prefix=PREFIX, MaxKeys=8)
        for item in listing.get("Contents", []):
            try:
                path = item["Key"]
                if not path.startswith(PREFIX) or len(path) != len(PREFIX)+86:
                    continue
                if int(path[len(PREFIX):][:16]) >= MAX-self.version:
                    break
                body = read_index(client, path, self.public)
                candidate = restore_versions(client, self.base, body["pins"], check=inspect)
                for mid in candidate.get("primary_v10", {}):
                    if mid in self.current["predictions"] and mid not in self.current.get("primary_v10", {}):
                        raise ValueError("RETROACTIVE_PRIMARY")
                for field in ("predictions", "analyses", "settlements", "primary_v10"):
                    for mid, value in self.current.get(field, {}).items():
                        existing = candidate.get(field, {}).get(mid)
                        # Days outside the published window may expire. Within the
                        # window a forecast, analysis or settlement is immutable.
                        day = self.current["predictions"][mid]["payload"]["day"]
                        if (existing is not None or day in body["pins"]) and existing != value:
                            raise ValueError("IMMUTABLE_RECORD_CHANGED")
                candidate["release_time"] = datetime.fromtimestamp(body["version"]/1e6, timezone.utc).isoformat()
                candidate["release_count"] = len(body["pins"])
                candidate["worker_snapshot"] = body.get("v79", {}).get("quota")
                self.current, self.version = candidate, body["version"]
                break
            except Exception as exc:
                logging.warning("R2 release rejected (%s)", type(exc).__name__)
        return self.current

    def _load(self, factory):
        try:
            with closing(factory()) as client:
                self.poll(client)
        except Exception as exc:
            logging.warning("R2 refresh unavailable (%s)", type(exc).__name__)

    def refresh(self, factory):
        # batch() serializes calls. Serve the verified snapshot during slow GETs.
        if monotonic() >= self.next_poll and not (self.thread and self.thread.is_alive()):
            self.next_poll = monotonic()+60
            self.thread = Thread(target=self._load, args=(factory,), daemon=True)
            self.thread.start()
        return self.current
