"""Prepare and execute separately approved, create-only V6 CC0 staging transfers."""
from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path
from urllib.parse import urlsplit

from app.archive import v6_cc0
from app.jobs.dynamic_team_history import write_isolated

PACKAGE_SHA256 = "38f54400c0444b38413001059ca965dcf1658c215af6d4d3b42d44d4a9b85c72"
DEFAULT_ROOT = Path(".local/v6-final")
DEFAULT_MANIFEST = DEFAULT_ROOT / "r2-package-integrated/cc0/manifests" / (PACKAGE_SHA256 + ".json")
PARQUET = "application/vnd.apache.parquet"


def load_package(path, expected_sha256):
    raw_manifest = path.read_bytes()
    package = v6_cc0._manifest(raw_manifest, expected_sha256)
    root = path.resolve().parent.parent / "partitions"
    bodies = {}

    def read(key, receipt):
        source = (root / (receipt["sha256"] + ".parquet")).resolve()
        if source.parent != root or source.stat().st_size != receipt["bytes"]:
            raise ValueError("CC0_PARTITION_PATH")
        bodies[key] = source.read_bytes()
        return bodies[key]

    v6_cc0._read(package, read)
    return package, bodies, raw_manifest


def target_fingerprint(endpoint, bucket):
    location = urlsplit(endpoint or "")
    if (location.scheme != "https" or not location.hostname or location.username or location.password
            or location.query or location.fragment or location.port is not None or location.path not in ("", "/")
            or not location.hostname.endswith(".r2.cloudflarestorage.com") or not bucket):
        raise ValueError("R2_TRANSFER_TARGET")
    return sha256(f"{location.hostname}/{bucket}".encode()).hexdigest()


def make_plan(package, raw_manifest, target):
    manifest_sha = sha256(raw_manifest).hexdigest()
    objects = sorted(package["objects"], key=lambda obj: (obj["bytes"], obj["proposed_key"]))
    pilot, *rest = objects
    return {"schema": "v6-cc0-transfer-plan", "manifest_sha256": manifest_sha, "target_sha256": target,
            "pilot": pilot, "remaining": rest,
            "stage_manifest_after_all_readbacks": f"{v6_cc0.PREFIX}manifests/{manifest_sha}.json",
            "rows": package["cc0_rows"], "partitions": package["partitions"], "bytes": package["bytes"],
            "production_activation": False, "overwrite": False, "delete": False}


def approval_id(plan, phase):
    scope = json.dumps({"plan": plan, "phase": phase}, sort_keys=True, separators=(",", ":"))
    return sha256(scope.encode()).hexdigest()


def verify_remote(store, key, expected, rows=None):
    head = store.head_object(key)
    if head is None or head.size != len(expected):
        raise ValueError(f"R2_READBACK_SIZE: {key}")
    expected_sha = sha256(expected).hexdigest()
    body = store.get_object_bounded(key, len(expected))
    if (head.metadata or {}).get("sha256") != expected_sha or sha256(body).hexdigest() != expected_sha:
        raise ValueError(f"R2_READBACK_SHA256: {key}")
    if rows is not None:
        from app.storage.r2 import parquet_row_count
        if (head.metadata or {}).get("row-count") != str(rows) or parquet_row_count(body) != rows:
            raise ValueError(f"R2_READBACK_ROWS: {key}")


def create_verified(store, key, body, content_type, rows=None):
    metadata = {"sha256": sha256(body).hexdigest()}
    if rows is not None:
        metadata["row-count"] = str(rows)
    try:
        store.put_object_if_absent(key, body, content_type=content_type, metadata=metadata)
        result = "CREATED"
    except FileExistsError:
        result = "IDENTICAL_EXISTS"
    verify_remote(store, key, body, rows)
    return result


def run_phase(store, plan, bodies, raw_manifest, *, phase, approval, private_confirmed=False, emit=lambda event: None):
    if phase not in ("pilot", "remaining") or approval != approval_id(plan, phase):
        raise ValueError("PHASE_APPROVAL_REQUIRED")
    if private_confirmed is not True:
        raise ValueError("PRIVATE_BUCKET_CONFIRMATION_REQUIRED")
    pilot = plan["pilot"]
    pilot_key = pilot["proposed_key"]
    selection = [pilot] if phase == "pilot" else plan["remaining"]
    manifest_key = plan["stage_manifest_after_all_readbacks"]
    if phase == "remaining":
        verify_remote(store, pilot_key, bodies[pilot_key], pilot["rows"])
    # Detect conflicts across this phase before making its first write. An
    # object created concurrently still has to pass the atomic PUT and readback.
    existing = {o.key for o in store.list_objects_bounded(v6_cc0.PREFIX, 1000)}
    if manifest_key in existing:
        verify_remote(store, manifest_key, raw_manifest)
        if any(obj["proposed_key"] not in existing for obj in (pilot, *plan["remaining"])):
            raise ValueError("R2_STAGED_MANIFEST_INCOMPLETE")
    for obj in selection:
        key = obj["proposed_key"]
        if key in existing:
            verify_remote(store, key, bodies[key], obj["rows"])
    for obj in selection:
        key = obj["proposed_key"]
        status = create_verified(store, key, bodies[key], PARQUET, obj["rows"])
        emit({"key": key, "status": status, "bytes": obj["bytes"], "sha256": obj["sha256"], "rows": obj["rows"]})
    if phase == "remaining":
        status = create_verified(store, manifest_key, raw_manifest, "application/json")
        emit({"key": manifest_key, "status": status, "sha256": plan["manifest_sha256"]})


def main(argv=None):
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("plan", "pilot", "remaining"))
    parser.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST)
    parser.add_argument("--output", type=Path, default=DEFAULT_ROOT / "r2-transfer/plans")
    parser.add_argument("--inspect-r2", action="store_true", help="List only existing staging keys in plan mode")
    parser.add_argument("--approve", help="Approval digest for the selected phase")
    parser.add_argument("--confirm-private-bucket", action="store_true",
                        help="Confirm the exact bucket has r2.dev disabled and no enabled custom domains")
    args = parser.parse_args(argv)
    from app.core.config import get_settings

    settings = get_settings()
    target = target_fingerprint(settings.r2_endpoint, settings.r2_bucket)
    package, bodies, raw = load_package(args.manifest, PACKAGE_SHA256)
    plan = make_plan(package, raw, target)
    if args.phase == "plan":
        if args.approve or args.confirm_private_bucket:
            parser.error("Approval flags are only valid for an execution phase")
        receipt = write_isolated(plan, args.output)
        result = {"plan": receipt, "pilot": plan["pilot"], "remaining": len(plan["remaining"]),
                  "approval_digests": {phase: approval_id(plan, phase) for phase in ("pilot", "remaining")}}
        if args.inspect_r2:
            from app.storage.r2 import R2ObjectStore

            store = R2ObjectStore(settings=settings)
            try:
                planned = {obj["proposed_key"] for obj in package["objects"]}
                existing = {obj.key for obj in store.list_objects_bounded(v6_cc0.PREFIX, 1000)}
                result.update(staging_objects=len(existing), expected_keys_already_present=len(planned & existing),
                              manifest_already_present=plan["stage_manifest_after_all_readbacks"] in existing)
            finally:
                store.client.close()
        print(json.dumps(result))
        return
    if args.inspect_r2 or args.approve != approval_id(plan, args.phase) or not args.confirm_private_bucket:
        parser.error("Execution requires the approved digest for this phase and current bucket privacy confirmation")
    from app.storage.r2 import R2ObjectStore

    store = R2ObjectStore(settings=settings)
    try:
        run_phase(store, plan, bodies, raw, phase=args.phase, approval=args.approve,
                  private_confirmed=args.confirm_private_bucket, emit=lambda event: print(json.dumps(event), flush=True))
    finally:
        store.client.close()


if __name__ == "__main__":
    main()
