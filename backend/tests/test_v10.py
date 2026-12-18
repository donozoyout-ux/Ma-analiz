from datetime import datetime
import unittest
from unittest.mock import patch

from app.analysis.v10_audit import replay, season_input
from app.analysis.v10_primary import freeze, summarize, validate


class MainPick(unittest.TestCase):
    def setUp(self):
        payload = dict(match_id="m", league="be.1", created_at="2026-12-17T08:00:00Z",
                       kickoff="2026-12-17T20:00:00Z",
                       forecast=dict(output={"1X2": [.5, .3, .2], "BTTS": [.2, .8],
                                             "OVER_2_5": [.6, .4], "RED_CARDS_OVER_0.5": [.7, .3]}))
        self.state = dict(predictions={"m": dict(payload=payload, sha256="test")})
        self.now = datetime.fromisoformat("2026-12-17T08:01:00Z")
        self.result = dict(status="incorrect", verified=True, pick=1, actual=0)
        self.records = {"m": {"BTTS": self.result, "1X2": dict(status="correct", verified=True)}}

    def summary(self):
        return summarize(self.state, self.records)["overall"]

    def test_legacy_and_late_are_never_scored(self):
        freeze(self.state, "m", self.now.replace(hour=20))
        self.assertEqual(self.summary()["legacy"], 1)
        self.assertIsNone(self.summary()["accuracy"])

    def test_one_loss_despite_correct_alternative(self):
        freeze(self.state, "m", self.now)
        self.assertEqual(len(self.state["primary_v10"]["m"]["alternatives"]), 2)
        self.assertEqual(self.summary()["incorrect"], 1)
        self.assertEqual(self.summary()["accuracy"], 0)
        self.assertEqual(self.summary()["measured"], 1)

    def test_verified_only(self):
        freeze(self.state, "m", self.now)
        self.result.update(status="correct", actual=1, verified=False)
        self.assertEqual(self.summary()["pending"], 1)
        self.result.update(verified=True)
        self.assertEqual(self.summary()["accuracy"], 100)
        self.state["schedule_changes"] = {"m": {}}
        self.assertEqual(self.summary()["excluded"], 1)
        self.assertIsNone(self.summary()["accuracy"])

    def test_conflict(self):
        freeze(self.state, "m", self.now)
        with self.assertRaises(ValueError):
            freeze(self.state, "m", self.now.replace(minute=2))
        self.state["primary_v10"]["m"]["primary"]["pick"] = 0
        with self.assertRaises(ValueError):
            validate(self.state)


class Audit(unittest.TestCase):
    def test_prior_days_only(self):
        row = ("2026-09-01", "nl.1", "a", "b", 2, 0, 7, 3, 9, 2, 4, 6)
        data = [row, (*row[:2], "c", "d", *row[4:]), ("2026-09-02", *row[1:])]
        results = replay(data, "2026-09-02")
        self.assertEqual(len(results), 5)
        self.assertTrue(all(r["n"] == 2 for r in results))
        self.assertAlmostEqual(results[0]["league_brier"], 2/3, places=4)
        self.assertEqual(results, replay(data[::-1], "2026-09-02"))

    def test_missing_is_not_zero(self):
        with patch.dict("app.analysis.v10_audit.OPEN", {"nl.1": ("demo", 3)}):
            rows = [dict(date="2026-08-01", team1="a", team2=str(i), score=s)
                    for i, s in enumerate([None, [0, 0], {"ft": [0, 0]}])]
            body = dict(name="demo", matches=rows)
            report, pool = season_input("nl.1", body, "2026-12-18")
            self.assertEqual(report["scored"], 1)
            self.assertEqual(report["missing_or_unresolved"], 2)
            self.assertFalse(pool)
            rows[1] = rows[0]
            with self.assertRaises(ValueError):
                season_input("nl.1", body, "2026-12-18")
