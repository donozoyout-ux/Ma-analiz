from app.analysis.v9 import Game
from app.api.season_display import profile
from app.api.v9_detail import DETAIL


def test_calendar_profile_uses_verified_technical_fields_without_inventing_zero(monkeypatch):
    games = [Game(f"2026-11-0{i}", "tr.1", "A", "B", (1, 0), 1, 2, str(i),
                  "2026-2027", "") for i in range(5, 0, -1)]
    monkeypatch.setattr(DETAIL, "cache", {})
    before = profile(games, 2, "B")["samples"]["away-10"]["metrics"]
    assert before["Kırmızı kart"] == {"average": None, "sample_size": 0}
    for g in games:
        DETAIL.cache[g.event] = dict(corners=(3, 6), half_corners=(2, 1),
                                     yellow=(1, 2), red=(0, 0))
    after = profile(games, 2, "B")["samples"]["away-10"]["metrics"]
    for key, value in [("Korner", 6), ("İlk yarı korner", 1), ("Sarı kart", 2),
                       ("Kırmızı kart", 0), ("Tüm kartlar", 3)]:
        assert after[key] == {"average": value, "sample_size": 5}
    del DETAIL.cache["1"]["yellow"]
    partial = profile(games, 2, "B")["samples"]["all-10"]["metrics"]
    assert partial["Sarı kart"] == {"average": None, "sample_size": 4}
