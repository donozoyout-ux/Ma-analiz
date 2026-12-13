"""Separate publisher. A dry run never writes to R2 or creates a schedule."""
import argparse
from contextlib import closing
import json
import os
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from app.jobs.v6610_daily import read_file
from app.storage.v6610 import open_client
from app.storage.v68 import publish


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state", type=Path, required=True)
    parser.add_argument("--version", type=int, required=True, help="fixed UTC microsecond timestamp")
    parser.add_argument("--approve-release")
    args = parser.parse_args()
    if os.getenv("MA_ANALIZ_WEB_READ_ONLY") == "true" or os.getenv("MA_ANALIZ_R2_READ_ONLY") == "1":
        parser.error("Use a separate publisher process")
    signer = Ed25519PrivateKey.from_private_bytes(bytes.fromhex(os.environ["MA_ANALIZ_INDEX_PRIVATE_KEY"]))
    if signer.public_key().public_bytes_raw().hex() != os.environ["MA_ANALIZ_INDEX_PUBLIC_KEY"]:
        parser.error("Index signing key does not match the configured reader")
    pins = read_file(args.state/"pins.json")
    with closing(open_client()) as client:
        result = publish(client, args.state/"outbox", pins, args.version, signer, approval=args.approve_release)
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
