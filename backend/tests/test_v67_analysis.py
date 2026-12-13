from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest

from app.analysis.complete import grid, record
from app.analysis.local_model_selection import distribution


@pytest.mark.parametrize("a,b", [(1.1, 1.2), (0., 9.), (3., .1)])
def test_score_grid_matches_existing_model(a, b):
    scores = grid(a, b)
    assert sum(scores.values()) == pytest.approx(1)
    assert sum(p for (x,y), p in scores.items() if x > y) == pytest.approx(distribution(a,b)["1X2"][0])
    assert sum(p for pair, p in scores.items() if sum(pair)>2) == pytest.approx(distribution(a,b)["OVER_2_5"])


def test_capture_pre_kickoff_only(tmp_path):
    now = datetime.now(timezone.utc)
    payload = dict(match_id=str(uuid4()), original="f"*64,
                   kickoff=(now+timedelta(seconds=1)).isoformat(), publishable=False)
    assert record(payload, now, tmp_path) is None
    late = now+timedelta(seconds=1)
    assert record(payload, late, tmp_path, capture=True) is None
    saved = record(payload, now, tmp_path, capture=True)
    assert saved == record(payload, late, tmp_path, capture=True)
    with pytest.raises(ValueError, match="CONFLICT"):
        record(dict(payload, cards=[]), now, tmp_path, capture=True)
    assert len(list(tmp_path.glob("*.json"))) == 1
