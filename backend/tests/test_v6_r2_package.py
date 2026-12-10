"""The package, legacy TXT, analysis and lifecycle protocols run without live writers."""
from datetime import datetime, timezone
import json
from pathlib import Path

import pytest

from app.analysis.r2_match_analysis import read_snapshot
from app.archive import v6_cc0
from app.jobs import v512_history as source, v514_history as txt, v6_r2_package_fix as pack
from app.jobs.dynamic_team_history import write_isolated
from app.jobs.v6_daily import collect_bulletin, run_bulletin_rehearsal
from app.jobs.v6_r2_legacy_review import resolve_json
from app.storage.r2 import InMemoryObjectStore


def test_package_build_read_repeat_and_integrity(monkeypatch, tmp_path):
    row = {"league": "ad.1", "season": "2024-2025", "date": "2025-01-10",
           "home_team": "Club A", "away_team": "Club B", "home_identity": '["name", "club a"]',
           "away_identity": '["name", "club b"]', "home_score": 0, "away_score": 0,
           "sources": ["openfootball"], "receipts": ["source row"],
           "home_corners": 7, "away_corners": 0, "promotion": "NO_GO",
           "independent_final_verified": False, "regulation_verified": False}
    proof = {"source": "openfootball", "url": source.ROOT + "2024-25/ad.1.json",
             "match_index": 0, **pack.license_proof("football.json", source.REVISION)}
    monkeypatch.setattr(pack.pre, "audit", lambda *_: ({"blockers": []}, [row], {}))
    monkeypatch.setattr(pack, "ledger_report", lambda: {"predictions": 0})
    monkeypatch.setattr(pack, "source_index", lambda: ({pack.nk(row): [((0, 0), proof)]}, []))
    output = tmp_path / "package"
    report = pack.build_package(tmp_path / "archive", tmp_path / "plan", output)
    assert report["cc0_rows"] == report["partitions"] == 1
    assert report["rehearsal"]["repeat_creates"] == 0
    manifest = Path(report["package_manifest"]["path"])
    candidate, = v6_cc0.read_local(manifest)
    assert candidate["home_score"] == 0 and candidate["home_corners"] is None
    assert json.loads(candidate["receipts"][0])["match_index"] == 0
    assert pack.build_package(tmp_path / "archive", tmp_path / "plan", output) == report

    store = InMemoryObjectStore()
    digest = manifest.stem
    object_receipt, = json.loads(manifest.read_bytes())["objects"]
    partition = next((output / "cc0" / "partitions").glob("*.parquet"))
    store.put_object(f"{v6_cc0.PREFIX}manifests/{digest}.json", manifest.read_bytes(), content_type="application/json")
    store.put_object(object_receipt["proposed_key"], partition.read_bytes(), content_type="application/parquet")
    preview, = read_snapshot(store, "ad.1", "2024-2025", cc0_manifest_sha256=digest)
    assert preview["reported_score"] == [0, 0] and preview["regulation"] is None
    assert preview["observed_at"] is None and preview["corners"] is None
    qualified = {**preview, "home_team": "FC Club A", "regulation": [0, 0], "corners": [7, 0]}
    assert v6_cc0.add_candidates([qualified], [candidate, candidate]) == [qualified]
    assert v6_cc0.add_candidates([], [candidate], seen_rows=[qualified]) == []
    partition.write_bytes(b"!" + partition.read_bytes()[1:])
    with pytest.raises(ValueError, match="CC0_PARTITION_HASH"):
        v6_cc0.read_local(manifest)


def test_package_fails_closed_on_unproved_scores(monkeypatch, tmp_path):
    monkeypatch.setattr(pack.pre, "audit", lambda *_: ({"blockers": []}, [], {}))
    monkeypatch.setattr(pack, "source_index", lambda: ({}, []))
    with pytest.raises(ValueError, match="EMPTY_PACKAGE"):
        pack.build_package("archive", "plan", tmp_path)
    assert not list(tmp_path.iterdir())


def test_uefa_manifest_reconciles_txt_and_parquet(monkeypatch, tmp_path):
    data = b"= Champions League 2024/25\nTue Sep 17\nClub A (AAA) v Club B (BBB)  0-0\n"
    entry = {"repo": "champions-league", "revision": "a" * 40, "path": "2024-25/cl.txt",
             "blob": source.git_blob(data), "season": "2024-25", "league": "uefa.cl", "qualifier": False}
    monkeypatch.setattr(txt, "CATALOG", [entry])
    row = {"league": "uefa.cl", "season": "2024-2025", "date": "2024-09-17",
           "home_team": "Club A (AAA)", "away_team": "Club B (BBB)", "regulation": [0, 0],
           "licence": "CC0-1.0", "verification": "SOURCE_REPORTED", "source_url": txt.url(entry)}
    part = source.parquet([row], tmp_path)
    scope = "season-bulk/openfootball/season=2024-2025/league=uefa.cl"
    digest = source.sha(data)
    raw = {"key": f"{scope}/raw/{digest}.txt", "sha256": digest, "size": len(data)}
    matches = {"key": f"{scope}/matches/{part['sha256']}.parquet", "sha256": part["sha256"],
               "size": part["bytes"], "row_count": 1}
    manifest = {"fixtures": 1, "regulation_scores": 1, "licence": "CC0-1.0", "provider": "openfootball",
                "league": "uefa.cl", "season": "2024-2025", "sql_imported": False,
                "revision": entry["revision"], "source_url": txt.url(entry), "raw": raw, "matches": matches}
    receipt = write_isolated(manifest, tmp_path)
    key = f"{scope}/manifests/{receipt['sha256']}.json"
    store = InMemoryObjectStore()
    for name, body in ((key, Path(receipt["path"]).read_bytes()), (raw["key"], data),
                       (matches["key"], Path(part["path"]).read_bytes()), ("folder/", b"")):
        store.put_object(name, body, content_type="application/octet-stream")
    listed = pack.snapshot(store)
    js, observed = pack.scan_json(store, listed, {})
    js, observed, others = resolve_json(store, listed, js, observed)
    assert js["counts"]["recognized"] == js["counts"]["listed"] == 1
    assert observed[0][1]["score"] == (0, 0)
    assert observed[0][3]["home_team"] == "Club A"
    assert {i["kind"] for i in others["receipts"]} == {"UEFA_TXT", "EMPTY_FOLDER_MARKER"}
    assert not others["issues"]
    store.put_object(raw["key"], b"!" + data[1:], content_type="text/plain")
    js, observed = pack.scan_json(store, listed, {})
    js, observed, others = resolve_json(store, listed, js, observed)
    assert js["issues"][0]["reason"] == "REFERENCE_SHA_MISMATCH"
    assert not observed


def test_bulletin_rehearsal_creates_verified_archive_and_never_deletes():
    now = datetime(2026, 12, 9, 22, tzinfo=timezone.utc)
    fixture = {"id": "openligadb:12", "provider_match_id": "12", "league_id": "de.bl1",
               "league_name": "Bundesliga", "source": "OpenLigaDB", "home_team": "Home",
               "away_team": "Away", "start_time": "2026-12-09T16:00:00Z", "status": "FINISHED",
               "source_observed_at": "2026-12-09T20:00:00Z", "score": [0, 0]}
    evidence = {
        "source_match_id": "12", "provider": "openligadb", "league": "de.bl1", "home_team": "Home",
        "away_team": "Away", "start_time": fixture["start_time"], "observed_at": fixture["source_observed_at"],
        "reported_score": [0, 0], "source_status": "FINISHED", "final_confirmed": True, "issues": [],
        "licence": "ODbL-1.0", "source_url": "https://api.openligadb.de/getmatchdata/bl1/2026",
    }
    held = run_bulletin_rehearsal({"matches": [fixture], "failures": []}, now=now)
    assert held["finals_held"] == 1 and held["results_written"] == 0
    conflict = {**evidence, "reported_score": [2, 0]}
    held = run_bulletin_rehearsal({"matches": [fixture], "final_observations": [conflict]}, now=now)
    assert held["finals_held"] == 1 and held["results_written"] == 0
    result = run_bulletin_rehearsal({"matches": [fixture], "failures": [], "final_observations": [evidence]}, now=now)
    assert result["fixtures_written"] == result["results_written"] == 1 and result["finals_held"] == 0
    assert result["archive_written"] == 2 and result["archive_held"] == 0
    assert result["deleted"] == result["eligible_before"] == result["eligible_after"] == 0
    result = run_bulletin_rehearsal({"matches": [{**fixture, "score": None}]}, now=now)
    assert result["results_written"] == 0
    scheduled = [{**fixture, "provider_match_id": str(i), "id": f"openligadb:{i}",
                  "status": "SCHEDULED", "score": None, "home_team": f"Home {i}",
                  "start_time": "2026-12-10T16:00:00Z"}
                 for i in range(26)]
    result = run_bulletin_rehearsal({"matches": scheduled}, now=now)
    assert result["fixtures_written"] == result["archive_written"] == len(scheduled)



def test_daily_source_capture_has_hash_and_partial_feed_fails_closed(tmp_path):
    day = datetime(2026, 12, 9).date()
    bulletin = {"day": day.isoformat(), "source": "OpenLigaDB", "available_leagues": ["uefa.cl"],
                "failures": [], "matches": []}
    receipt = collect_bulletin(day, tmp_path, loader=lambda _: bulletin)
    data = txt.checked_json(receipt["path"])
    assert data["day"] == day.isoformat() and data["promotion"] == "NO_GO"
    assert collect_bulletin(day, tmp_path, loader=lambda _: bulletin) == receipt
    with pytest.raises(ValueError, match="BULLETIN_INCOMPLETE"):
        collect_bulletin(day, tmp_path, loader=lambda _: {**bulletin, "failures": [{"reason": "timeout"}]})


def test_daily_preview_writes_snapshot(monkeypatch, tmp_path, capsys):
    import sys
    from app.jobs import v6_preview

    summary = {"missing": [], "ranking": {}, "calibration": {}, "model_tournament": {}, "cross_league": {}}
    monkeypatch.setattr(v6_preview, "ROOT", tmp_path)
    monkeypatch.setattr(v6_preview, "build", lambda *args, **kwargs: (summary, []))
    monkeypatch.setattr(sys, "argv", ["v6_preview", "--daily"])
    v6_preview.main()
    daily = json.loads(capsys.readouterr().out.splitlines()[-1])["daily_snapshot"]
    assert txt.checked_json(daily["path"])["day"]
