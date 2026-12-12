"""One frozen V6.6.6 batch. Local preparation and R2 inspection never call PUT."""
import csv
import io
import json
import os
import re
from argparse import ArgumentParser
from contextlib import closing
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from urllib.parse import urlsplit

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError
from dotenv.parser import parse_stream

from app.storage.r2_daily import canonical, instant
from app.storage.r2_persistent_store import PersistentObjectStore
from app.storage.r2_prediction_ledger import read, validate_probabilities, write

BUCKET = "sdfgdsgdg"
PREFIX = "v666/isolated/"
REPORT = "48681658dd954a670d135ff62991225687d0a4c22982357510806551d53c4a87"
CSV = "db1cb543ceb924d2fe4db77a1b1b2939806e45ccf7117d473f2b9b4da2cbf720"
PLAN = "aktarim-plani.csv"
# Retain the previous target's immutable index as historical evidence.
INDEX = f"read-index.{BUCKET}.json"
PATH = re.compile(r"(?:daily/2026-12-1[23]\.(?:json|parquet)|evidence/[a-f0-9]{64}\.json|"
                  r"predictions/[a-f0-9-]{36}\.json)")


def digest(data):
    return sha256(data).hexdigest()


@dataclass(frozen=True)
class Object:
    path: str
    size: int
    sha: str

    @property
    def key(self):
        return PREFIX + self.sha + "/" + self.path

    def check(self, body):
        if len(body) != self.size or digest(body) != self.sha:
            raise ValueError("CONTENT_CONFLICT " + self.path)
        return body


def pinned(root):
    report = (root / "report.json").read_bytes()
    csv_data = (root / PLAN).read_bytes()
    if digest(report) != REPORT or digest(csv_data) != CSV:
        raise ValueError("UNAPPROVED_PLAN")
    if (root / "report.json.sha256").read_text().strip() != REPORT:
        raise ValueError("REPORT_SIDECAR")
    rows = list(csv.DictReader(io.StringIO(csv_data.decode("utf-8-sig"))))
    plan = json.loads(report)["plan"]
    objects = []
    for row, item in zip(rows, plan["files"], strict=True):
        obj = Object(row["dosya"], int(row["bayt"]), row["sha256"])
        if (not PATH.fullmatch(obj.path) or not re.fullmatch("[a-f0-9]{64}", obj.sha)
                or row["hedef"] != obj.key or obj.size <= 0
                or item != dict(key=obj.key, sha256=obj.sha, size_bytes=obj.size)):
            raise ValueError("PLAN_ITEM")
        objects.append(obj)
    if (len(objects) != 37 or len({obj.path for obj in objects}) != 37
            or sum(obj.size for obj in objects) != 163072 or plan["bytes"] != 163072
            or sum(obj.path.startswith("predictions/") for obj in objects) != 31):
        raise ValueError("PLAN_SCOPE")
    return tuple(objects)


def index_bytes(objects):
    return canonical(dict(bucket=BUCKET, prefix=PREFIX, report_sha256=REPORT, csv_sha256=CSV,
                          publishable=False, status="EXPECTED_ONLY",
                          files={o.path: dict(key=o.key, sha256=o.sha, size_bytes=o.size)
                                 for o in objects}))


def load(root):
    objects = pinned(root)
    bodies = {}
    for obj in objects:
        path = (root / obj.path).resolve()
        if not path.is_relative_to(root.resolve()):
            raise ValueError("PATH_ESCAPE")
        if path.with_suffix(path.suffix + ".sha256").read_text().strip() != obj.sha:
            raise ValueError("CANDIDATE_SIDECAR")
        body = obj.check(path.read_bytes())
        if obj.path.startswith("predictions/"):
            saved = json.loads(body)
            p = saved["payload"]
            if (saved["kind"] != "prediction" or saved["publishable"] is not False
                    or p["forecast"]["publishable"] is not False
                    or digest(canonical(p)) != saved["sha256"]
                    or obj.path != f'predictions/{p["match_id"]}.json'
                    or instant(p["created_at"]) >= instant(p["kickoff"])):
                raise ValueError("PREDICTION_CONFLICT")
            validate_probabilities(p["forecast"]["output"])
        bodies[obj] = body
    return bodies


def immutable(path, body):
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        with path.open("xb") as handle:
            handle.write(body)
            handle.flush()
            os.fsync(handle.fileno())
    except FileExistsError:
        pass
    if path.read_bytes() != body:
        raise ValueError("LOCAL_CONFLICT " + path.name)


def prepare(source, frozen):
    if source.resolve().is_relative_to(frozen.resolve()) or frozen.resolve().is_relative_to(source.resolve()):
        raise ValueError("SEPARATE_ROOTS_REQUIRED")
    bodies = load(source)
    for name in ("report.json", "report.json.sha256", PLAN):
        immutable(frozen / name, (source / name).read_bytes())
    for obj, body in bodies.items():
        immutable(frozen / obj.path, body)
        immutable(frozen / (obj.path + ".sha256"), obj.sha.encode())
    if load(frozen) != bodies:
        raise ValueError("FREEZE_READBACK")
    immutable(frozen / INDEX, index_bytes(bodies))
    return len(bodies)


def seed_next(frozen, target):
    """Copy the original ledger envelopes, evidence and day state to a new working root."""
    if (target.resolve().is_relative_to(frozen.resolve()) or frozen.resolve().is_relative_to(target.resolve())
            or (target / PLAN).exists()):
        raise ValueError("SEPARATE_ROOTS_REQUIRED")
    bodies = load(frozen)
    store = PersistentObjectStore(target)
    for obj, body in bodies.items():
        if obj.path.startswith("predictions/"):
            saved = json.loads(body)
            mid = saved["payload"]["match_id"]
            write(store, "prediction", saved["payload"])
            if canonical(read(store, "prediction", mid)) != body:
                raise ValueError("SEED_CONFLICT")
        immutable(target / obj.path, body)
        immutable(target / (obj.path + ".sha256"), obj.sha.encode())


def profile(path):
    # Each endpoint starts a distinct profile. Never mix keys across profiles.
    groups = []
    required = {"R2_ENDPOINT", "R2_BUCKET", "R2_ACCESS_KEY_ID", "R2_SECRET_ACCESS_KEY"}
    with path.open(encoding="utf-8-sig") as stream:
        for binding in parse_stream(stream):
            if binding.error:
                raise ValueError("INVALID_ENV")
            if binding.key not in required:
                continue
            if binding.key == "R2_ENDPOINT":
                groups.append({})
            if not groups or binding.key in groups[-1]:
                raise ValueError("AMBIGUOUS_PROFILE")
            groups[-1][binding.key] = binding.value
    matches = [g for g in groups if g.get("R2_BUCKET") == BUCKET]
    if len(matches) != 1 or any(not matches[0].get(k) for k in required):
        raise ValueError("TARGET_PROFILE_REQUIRED")
    group = matches[0]
    if not re.fullmatch(r"https://[0-9a-f]{32}(?:\.(?:eu|fedramp))?\.r2\.cloudflarestorage\.com/?",
                        group["R2_ENDPOINT"]):
        raise ValueError("INVALID_R2_ENDPOINT")
    return group


def client_for(group):
    return boto3.client("s3", endpoint_url=group["R2_ENDPOINT"], region_name="auto",
                        aws_access_key_id=group["R2_ACCESS_KEY_ID"],
                        aws_secret_access_key=group["R2_SECRET_ACCESS_KEY"],
                        config=Config(s3={"addressing_style": "path"}, retries={"total_max_attempts": 1},
                                      connect_timeout=8, read_timeout=20))


def get_verified(client, obj):
    try:
        result = client.get_object(Bucket=BUCKET, Key=obj.key)
    except ClientError as exc:
        if (exc.response["Error"]["Code"] == "NoSuchKey"
                and exc.response["ResponseMetadata"]["HTTPStatusCode"] == 404):
            return None
        raise
    with closing(result["Body"]) as stream:
        if result["ContentLength"] != obj.size:
            raise ValueError("REMOTE_SIZE " + obj.path)
        return obj.check(stream.read(obj.size + 1))


def indexed_read(client, frozen, path):
    objects = pinned(frozen)
    if (frozen / INDEX).read_bytes() != index_bytes(objects):
        raise ValueError("INDEX_CONFLICT")
    by_path = {o.path: o for o in objects}
    if path not in by_path:
        raise ValueError("OUTSIDE_BATCH")
    data = get_verified(client, by_path[path])
    if data is None:
        raise FileNotFoundError(path)
    return data


def approval_id(endpoint):
    return digest(canonical([urlsplit(endpoint).hostname, BUCKET, PREFIX, CSV, REPORT, "If-None-Match: *"]))


def process(client, frozen, *, approval=None):
    bodies = load(frozen)
    if (frozen / INDEX).read_bytes() != index_bytes(bodies):
        raise ValueError("INDEX_CONFLICT")
    if approval is not None and approval != approval_id(client.meta.endpoint_url):
        raise PermissionError("EXPLICIT_BATCH_APPROVAL_REQUIRED")
    # Verify every existing body before the first mutation. NoSuchBucket is fatal.
    client.list_objects_v2(Bucket=BUCKET, Prefix=PREFIX, MaxKeys=1)
    missing = [obj for obj in bodies if get_verified(client, obj) is None]
    result = dict(bucket=BUCKET, prefix=PREFIX, objects=len(bodies),
                  total_bytes=sum(obj.size for obj in bodies), index_sha256=digest(index_bytes(bodies)),
                  verified_existing=len(bodies)-len(missing), missing_before=len(missing),
                  missing_bytes=sum(o.size for o in missing), created=0, raced=0, publishable=False)
    if approval is None:
        return result
    for obj in missing:
        kind = "application/vnd.apache.parquet" if obj.path.endswith(".parquet") else "application/json"
        try:
            client.put_object(Bucket=BUCKET, Key=obj.key, Body=bodies[obj], IfNoneMatch="*",
                              ContentType=kind, Metadata={"sha256": obj.sha})
            status = "created"
        except ClientError as exc:
            if exc.response["ResponseMetadata"]["HTTPStatusCode"] != 412:
                raise
            status = "raced"
        if get_verified(client, obj) is None:
            raise ValueError("MISSING_AFTER_PUT " + obj.path)
        result[status] += 1
    return result


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["prepare", "inspect", "transfer"])
    parser.add_argument("--frozen", type=Path, required=True)
    parser.add_argument("--source", type=Path)
    parser.add_argument("--next-root", type=Path)
    parser.add_argument("--env", type=Path)
    parser.add_argument("--approve-production-r2")
    args = parser.parse_args()
    if (args.action == "transfer") != bool(args.approve_production_r2):
        parser.error("Only transfer requires explicit approval for the exact batch and account")
    if args.action == "prepare":
        if not args.source:
            parser.error("--source required")
        count = prepare(args.source, args.frozen)
        if args.next_root:
            seed_next(args.frozen, args.next_root)
        return {"frozen": count, "production_puts": 0, "index_sha256": digest((args.frozen / INDEX).read_bytes())}
    if not args.env:
        parser.error("--env required")
    group = profile(args.env)
    token = approval_id(group["R2_ENDPOINT"])
    if args.action == "transfer" and args.approve_production_r2 != token:
        parser.error("Approval does not match the target and batch")
    with closing(client_for(group)) as client:
        result = process(client, args.frozen, approval=args.approve_production_r2)
    if args.action == "inspect":
        result.update(approval_scope_sha256=token, mode="READ_ONLY", production_puts=0,
                      production_deletes=0, approval_required=True)
    return result


if __name__ == "__main__":
    try:
        print(json.dumps(main()))
    except ClientError as exc:
        raise SystemExit("R2_BLOCKED " + exc.response["Error"]["Code"]) from None
    except BotoCoreError as exc:
        raise SystemExit("R2_BLOCKED " + type(exc).__name__) from None
