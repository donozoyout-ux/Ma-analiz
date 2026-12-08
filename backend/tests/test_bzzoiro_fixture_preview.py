from datetime import date, datetime, timezone
from app.jobs import bzzoiro_fixture_preview as job

DAY = date(2026, 12, 7)
POLICY = {"approved": True, "provider": "bzzoiro", "datasets": ["matches"],
          "reference": job.REFERENCE, "licence": job.LICENCE, "attribution": "Test"}
MAPPING = {"en.pl": {"reviewed": True, "league_id": "10", "season_id": "20", "season": "2026-2027"}}


class Provider:
    def list_events(self, **kwargs):
        return {"results": [{}], "next": None, "count": 1}
    def normalize_event(self, raw):
        return {"provider_match_id": "123", "league_id": "10", "season": "20",
                "kickoff_utc": datetime(2026,12,8,20,tzinfo=timezone.utc),
                "home_team": "A", "away_team": "B", "status": "SCHEDULED",
                "observed_at": datetime(2026,12,7,tzinfo=timezone.utc)}


def test_default_plan_never_calls_provider(monkeypatch):
    monkeypatch.setattr(job, "source_block", lambda *a: None)
    result = job.preview(DAY, MAPPING, POLICY)
    assert result["api_calls"] == 0 and len(result["coverage"]) == 10
    assert next(r for r in result["coverage"] if r["league_id"] == "en.pl")["status"] == "PLANNED"


def test_rehearsal_preserves_native_identity_and_never_fabricates_scores(monkeypatch):
    monkeypatch.setattr(job, "source_block", lambda *a: None)
    a = job.preview(DAY, MAPPING, POLICY, provider=Provider(), allow_requests=True)
    b = job.preview(DAY, MAPPING, POLICY, provider=Provider(), allow_requests=True)
    assert a["api_calls"] == 1 and len(a["matches"]) == 1
    assert a["matches"] == b["matches"]
    assert a["matches"][0]["score"] is None and a["matches"][0]["verified_at"] is None


def test_incomplete_source_is_not_empty_calendar(monkeypatch):
    monkeypatch.setattr(job, "source_block", lambda *a: None)
    class Broken(Provider):
        def list_events(self, **kwargs):
            return {"results": [], "next": None, "count": 1}
    result = job.preview(DAY, MAPPING, POLICY, provider=Broken(), allow_requests=True)
    row = next(r for r in result["coverage"] if r["league_id"] == "en.pl")
    assert row["status"] == "SOURCE_UNAVAILABLE" and row["matches"] is None


def test_missing_permission_never_calls_source():
    result = job.preview(DAY, MAPPING, {}, provider=Provider(), allow_requests=True)
    assert result["api_calls"] == 0 and not result["matches"]
