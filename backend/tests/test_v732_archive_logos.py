from app.api import local_archive
from app.jobs.v732_archive_audit import historical_key, pair, key


def test_identification_logo_only_for_verified_positive_integer(monkeypatch):
    monkeypatch.setattr(local_archive, "profile", lambda rows, target, side, now: {"name": "Test", "samples": {}})
    for bad in (None, True, -1, "70", 2**31):
        assert "logo_url" not in local_archive._display_profile([], {"home_provider_team_id": bad}, "home", None, bzzoiro=True)
    target = {"home_provider_team_id": 70}
    assert "logo_url" not in local_archive._display_profile([], target, "home", None)
    assert local_archive._display_profile([], target, "home", None, bzzoiro=True)["logo_url"] == "https://sports.bzzoiro.com/img/team/70/"


def test_exact_ordered_identity_only_no_name_guess():
    row = {"league": "it.1", "date": "2025-01-05", "home_identity": '["bzzoiro",65]', "away_identity": '["bzzoiro",70]'}
    assert historical_key(row) == ("it.1", "2025-01-05", 65, 70)
    assert historical_key({**row, "home_identity": '["name","Roma"]'}) is None
    assert historical_key({**row, "away_identity": '["bzzoiro",65]'}) is None
    assert historical_key({**row, "date": "invalid"}) is None
    assert key("it.1", "2025-01-05", 65, 70) != key("it.1", "2025-01-05", 70, 65)


def test_technical_zero_not_missing():
    assert pair({"home_corners": 0, "away_corners": 5}, "corners") == (0, 5)
    assert pair({"first_half_home_corners": 0, "first_half_away_corners": 0}, "first_half_corners") == (0, 0)
    assert pair({"home_corners": None, "away_corners": 5}, "corners") is None
    assert pair({"home_score": True, "away_score": 2}, "score") is None
