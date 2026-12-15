from time import time_ns
import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from app.jobs.v79_outbox import build, rehearse, transfer
from app.jobs.v6610_daily import verified_pair
from test_v671_daily import seed, DAY


def test_signed_restart_conflict(tmp_path):
    signer = Ed25519PrivateKey.generate()
    source, remote = tmp_path/"source", tmp_path/"remote"
    plan = build(source, dict(days={DAY: []}), signer, time_ns()//1000)
    assert plan["objects"][-1]["key"].startswith("v68/releases/")
    with pytest.raises(PermissionError):
        transfer(None, source, plan, signer.public_key(), seed())
    first = plan["objects"][0]["key"]
    (remote/first).parent.mkdir(parents=True)
    (remote/first).write_bytes((source/first).read_bytes())
    args = remote, source, plan, signer.public_key(), seed()
    assert rehearse(*args)[0] == 2
    assert rehearse(*args)[0] == 0
    (remote/first).write_bytes(b"conflict")
    with pytest.raises(ValueError, match="REMOTE_CONFLICT"):
        rehearse(*args)


def test_secondary_identity():
    row = dict(league_id="en.pl", provider="openligadb", season="2026-2027",
               home_team="FC Arsenal", away_team="FC Liverpool", home_source_id=2617, away_source_id=370)
    assert verified_pair(row) == (18, 1)
    with pytest.raises(ValueError):
        verified_pair(dict(row, home_source_id=370))
    with pytest.raises(ValueError):
        verified_pair(dict(row, league_id="uefa.cl"))
