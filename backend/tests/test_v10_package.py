import json
from datetime import datetime
from unittest.mock import patch

import pytest

from app.analysis.v10_primary import freeze
from app.storage import v671


def test_package_and_restore_primary():
    day = "2026-12-17"
    seed = dict(days={}, predictions={}, usage={"get": 0, "bytes": 0})
    p = dict(match_id="m", created_at=day+"T10:00:00Z", kickoff=day+"T20:00:00Z",
             forecast=dict(bulletin_sha256="x", output={"BTTS": [.4, .6]}))
    state = dict(days={day: [{"id": "m"}]}, predictions={"m": dict(payload=p, sha256="s")})
    legacy = v671.package(state, day)
    assert "primary_v10" not in json.loads(legacy)
    freeze(state, "m", datetime.fromisoformat(day+"T11:00:00Z"))
    raw = v671.package(state, day)
    doc = json.loads(raw)
    assert doc["primary_v10"] == state["primary_v10"]
    with patch.object(v671, "fetch", return_value=(doc, len(raw))):
        restored = v671.restore_versions(None, seed, {day: "pin"})
    assert restored["primary_v10"] == state["primary_v10"]
    restored["primary_v10"]["m"]["primary"]["pick"] = 0
    with pytest.raises(ValueError, match="PRIMARY_CHANGED"):
        v671.package(restored, day)
    assert "primary_v10" not in seed
