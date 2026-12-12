from datetime import date, timedelta
import json

import pytest

from app.archive.v6_production import project
from app.archive.v6_snapshot import (
    SnapshotRepository, SnapshotUnavailable, league_key, local_reader, manifest_key, snapshot_pin,
)
from app.archive.v6_snapshot_analysis import FixtureSnapshot
from app.jobs.v6_model_snapshot import build


def rows():
    return [
        project({"league": league, "date": when, "season": "2026-2027",
                 "home_team": home, "away_team": away, "home_score": 1, "away_score": 0}, "CC0_PACKAGE")
        for league, when, home, away in (
            ("en.pl", "2026-12-09", "Arsenal", "Fulham"),
            ("en.pl", "2026-12-11", "Arsenal", "Fulham"),
            ("de.bl1", "2026-12-09", "Hamburger SV", "Schalke 04"),
        )
    ]


def test_snapshot_fetches_only_needed_league_and_enforces_asof(tmp_path):
    today = date(2026, 12, 12)
    source = rows()
    receipt = build(tmp_path, source, {}, today, days=2)
    assert receipt == build(tmp_path, source, {}, today, days=2)
    used = []
    read_local = local_reader(tmp_path)

    def read(key, limit):
        used.append(key)
        return read_local(key, limit)

    repo = SnapshotRepository(read, receipt["manifest_sha256"])
    summary = repo.day(today)["summary"]
    assert summary["rows"] == 3 and summary["publishable"] is False
    assert len(used) == 1
    cut = date(2026, 12, 11)
    fixture = {"competition": "en.pl", "teams": [{"team": "Arsenal"}, {"team": "Fulham"}]}
    prepared = FixtureSnapshot(repo, cut, fixture)
    assert prepared.public()["teams"][0]["windows"]["5"]["matches"] == 1
    assert all(row["probabilities"] is None for row in prepared.public()["hybrid"].values())
    assert len(used) == 2 and used[-1] == league_key(repo.day(cut)["leagues"]["en.pl"])
    FixtureSnapshot(repo, cut, fixture).experimental()
    assert len(used) == 2
    with pytest.raises(SnapshotUnavailable, match="V6_SNAPSHOT_CUTOFF_UNAVAILABLE"):
        repo.day(date(2026, 12, 10))


def test_manifest_and_league_hashes_and_channel_in_isolated_s3(tmp_path, s3):
    today = date(2026, 12, 12)
    receipt = build(tmp_path, rows(), {}, today, days=1)
    digest = receipt["manifest_sha256"]
    for path in tmp_path.rglob("*.gz"):
        s3.put_object_if_absent(path.relative_to(tmp_path).as_posix(), path.read_bytes(),
                                content_type="application/gzip")
    repo = SnapshotRepository(s3.get_object_bounded, digest)
    key = league_key(repo.day(today)["leagues"]["en.pl"])
    assert repo.league(today, "en.pl")["teams"]
    s3.put_object(key, b"tampered slice", content_type="application/octet-stream")
    with pytest.raises(SnapshotUnavailable, match="V6_SNAPSHOT_HASH_MISMATCH"):
        SnapshotRepository(s3.get_object_bounded, digest).league(today, "en.pl")
    s3.put_object(manifest_key(digest), b"tampered manifest", content_type="application/octet-stream")
    with pytest.raises(SnapshotUnavailable, match="V6_SNAPSHOT_HASH_MISMATCH"):
        SnapshotRepository(s3.get_object_bounded, digest).day(today)

    channel = tmp_path / "analysis/v6-snapshots/channels/lab.json"
    channel.parent.mkdir(parents=True)
    channel.write_text(json.dumps({"version": 1, "manifest_sha256": digest}))
    assert snapshot_pin("", "lab", str(tmp_path)) == digest
    with pytest.raises(SnapshotUnavailable, match="V6_SNAPSHOT_CHANNEL"):
        snapshot_pin("", "../lab", str(tmp_path))


def test_snapshot_model_reuses_frozen_pair_inputs(tmp_path):
    from app.analysis.local_hybrid import HybridState
    from app.analysis.local_model_selection import tournament

    today = date(2026, 12, 12)
    source = [
        project({"league": "en.pl", "date": (today - timedelta(days=i)).isoformat(),
                 "season": "2026-2027", "home_team": "Arsenal", "away_team": "Fulham",
                 "home_score": i % 4, "away_score": i % 3}, "CC0_PACKAGE")
        for i in range(1, 65)
    ]
    receipt = build(tmp_path, source, {}, today, days=1)
    repo = SnapshotRepository(local_reader(tmp_path), receipt["manifest_sha256"])
    fixture = {"competition": "en.pl", "teams": [{"team": "Arsenal"}, {"team": "Fulham"}]}
    prepared = FixtureSnapshot(repo, today, fixture)
    cutoff = today.isoformat()
    expected = HybridState(source, cutoff).predict(*prepared.keys, tournament(source, cutoff), cutoff)
    assert any(market["status"] == "EXPERIMENTAL" for market in expected.values())
    assert prepared.experimental() == expected
    assert all(market["probabilities"] is None for market in prepared.public()["hybrid"].values())


# Use the same real local S3-compatible HTTP service as the pipeline tests.
from test_v6_daily_pipeline import s3  # noqa: E402,F401
