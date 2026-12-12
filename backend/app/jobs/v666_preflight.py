"""Read-only comparison against pinned, locally verified Bzzoiro partitions."""
import json
from hashlib import sha256

from local_archive import PIN, archive


def verified_local(root):
    matches, partitions = archive(root)
    body = (root / "v573-transfer-manifest.json").read_bytes()
    if sha256(body).hexdigest() != PIN:
        raise ValueError("MANIFEST_HASH_MISMATCH")
    entries = [e for e in json.loads(body)["entries"] if e["transfer_eligible"]]
    if {(p["league"], p["season"]) for p in partitions if not p.get("blocked")} != {
            (e["league"], e["season"]) for e in entries}:
        raise ValueError("PARTITION_SCOPE")
    return matches, entries


RECOVERY = "dd608f126a9c9ee262ab6ec1f155bdeb5e4bc84f38ccfc92763e3f72c4389375"


def check_remote(remote, entries, root):
    body = (root / "v581-recovered-manifest.json").read_bytes()
    if sha256(body).hexdigest() != RECOVERY:
        raise ValueError("RECOVERY_PIN")
    recovered = {e["r2_key"]: e for e in json.loads(body)["entries"]}
    verified = []
    for entry in entries:
        raw = remote.get_object_bounded(entry["r2_manifest_key"], 65536)
        manifest = json.loads(raw)
        pin = manifest.get("source_manifest_sha256")
        if pin == RECOVERY:
            entry = recovered[entry["r2_key"]]
        fields = ("league", "season", "sha256", "size_bytes", "row_count", "policy", "quarantined_rows")
        expected = {k: entry[k] for k in fields}
        expected.update(provider="bzzoiro", key=entry["r2_key"], source_manifest_sha256=RECOVERY if pin == RECOVERY else PIN)
        if any(manifest.get(k) != value for k, value in expected.items()):
            raise ValueError("REMOTE_MANIFEST_CONFLICT")
        data = remote.get_object_bounded(entry["r2_key"], entry["size_bytes"])
        if len(data) != entry["size_bytes"] or sha256(data).hexdigest() != entry["sha256"]:
            raise ValueError("REMOTE_PARQUET_CONFLICT")
        verified.append({**expected, "manifest_sha256": sha256(raw).hexdigest()})
    return verified


def upload_plan(remote, files):
    """Only propose new keys. Any future uploader must also use If-None-Match: *."""
    prefix = "v666/isolated/"
    existing = {i.key for i in remote.list_objects_bounded(prefix, 1000)}
    proposed = []
    for path, body in sorted(files.items()):
        digest = sha256(body).hexdigest()
        key = prefix + digest + "/" + path
        if key in existing:
            raise ValueError("REMOTE_KEY_EXISTS")
        proposed.append(dict(key=key, size_bytes=len(body), sha256=digest))
    return dict(files=proposed, bytes=sum(f["size_bytes"] for f in proposed),
                estimated_put=len(proposed), estimated_verify_get=len(proposed),
                precondition="If-None-Match: *", writes=0, deletes=0, approval_required=True)
