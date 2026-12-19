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


def test_championship_cache_keeps_measurements_live(monkeypatch):
    from app.api import season_display as sd
    from app.api.v9_detail import stats
    from datetime import datetime

    today = str(datetime.now(sd.IST).date())
    games = [Game(f"2026-11-0{i}", "en.2", "A", "B", (1, 0), 1, 2, str(i),
                  "2026-2027", "") for i in range(7, 0, -1)]
    item = dict(day=today, home="A", away="B", _context=(games, [1, 2], "12", "1111", "99"))
    calls, sizes, extra = [], [], {}

    def view(samples):
        sizes.append(list(map(len, samples)))
        return extra, "IDLE" if extra else "LOADING"

    monkeypatch.setattr(DETAIL, "view", view)
    monkeypatch.setattr(sd, "assess", lambda *args: calls.append(1) or {})
    assert sd.detail("99", "en.2", item, {}, False)["technical"] == "LOADING"
    assert sizes == [[6, 6]]
    first = sd.detail("99", "en.2", item, {}, True)
    side = dict(corners=0, yellow_card_count=1, red_cards=0)
    for g in games:
        extra[g.event] = stats(dict(event_id=g.event, stats=dict(home=side, away=side)), g.event)
    second = sd.detail("99", "en.2", item, {}, True)
    assert len(calls) == 1 and "corners" not in first["metrics"][0]
    assert second["metrics"][0]["corners"]["own"] == 0
    assert second["metrics"][1]["cards"]["total"] == 2
    sd.detail("99", "en.2", item, {"size": 5}, True)
    assert len(calls) == 2
    assert "corners" not in stats(dict(event_id="1", stats=dict(home=dict(side, corner_kicks=3), away=side)), "1")
