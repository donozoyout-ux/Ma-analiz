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


class TechnicalReplay(unittest.TestCase):
    def game(self, i, **kwargs):
        from app.analysis.v9 import Game
        data = dict(day=f"2026-09-{i:02}", league="be.1", season="2026-2027",
                    home="A", away="B", home_id=1, away_id=2, event=str(i),
                    kickoff="", score=(2, 0), tech={"corners": (4, 5),
                    "half_corners": (2, 3), "half_goals": (1, 0),
                    "yellow": (2, 2), "red": (0, 0)})
        return Game(**{**data, **kwargs})

    def run_report(self, rows):
        from app.analysis.v10_technical import technical_replay
        return technical_replay(rows, "2026-09-08")

    def test_boundaries_missing_and_real_zeros(self):
        from app.analysis.v10_technical import totals
        game = self.game(1, tech={"corners": (4, None), "red": (0, 0), "half_goals": (0, 1)})
        self.assertEqual(totals(game), {"red": 0})
        self.assertEqual(totals(self.game(2))["cards"], 4)
        rows = [self.game(i) for i in range(1, 9)]
        report = self.run_report(rows)
        self.assertEqual(report["coverage"][0]["scored"], 7)
        tests = {r["market"]: r for r in report["tests"]}
        for key in ["corners_over_8.5", "half_corners_over_4.5", "red_over_0.5",
                    "cards_over_3.5", "half_goals_over_0.5", "second_goals_over_0.5"]:
            self.assertEqual(tests[key]["hits"], 2)
        self.assertNotIn("half_yellow_over_0.5", tests)

    def test_incomplete_team_history_is_not_imputed(self):
        rows = [self.game(i) for i in range(1, 5)] + [self.game(5, tech={}), self.game(6)]
        report = self.run_report(rows)
        self.assertFalse(report["tests"])
        self.assertEqual(report["coverage"][0]["missing"]["yellow"], 1)

    def test_no_same_day_or_cross_season_leakage(self):
        rows = [self.game(i) for i in range(1, 5)] + [self.game(5), self.game(5, away_id=3)]
        rows += [self.game(6, season="other")]
        self.assertFalse(self.run_report(rows)["tests"])
        self.assertEqual(self.run_report(rows), self.run_report(rows[::-1]))
        with self.assertRaises(ValueError):
            self.run_report(rows + [rows[0]])


class ReadBudget(unittest.TestCase):
    def test_scope_and_size_before_download(self):
        from unittest.mock import Mock
        from app.analysis.v10_read_audit import Budget
        client = Mock()
        budget = Budget(client)
        with self.assertRaises(ValueError):
            budget.read("other/unknown")
        client.get_object.assert_not_called()
        body = Mock()
        client.get_object.return_value = {"Body": body, "ContentLength": 2}
        budget.used = 127999999
        with self.assertRaises(ValueError):
            budget.read("v75/history/en.2/2024-2025/" + "a"*64 + ".parquet")
        body.read.assert_not_called()
        body.close.assert_called_once()


class SkillTests(unittest.TestCase):
    def test_window_requires_full_sample_and_evicts_oldest(self):
        from app.analysis.v10_metrics import Metrics
        m = Metrics()
        m.add("a", (1, 0), (.5, .5), 1)
        for _ in range(448):
            m.add("b", (.8, .2), (.5, .5), 0)
        self.assertIsNone(m.report()["skill_last_450_pct"])
        m.add("c", (.8, .2), (.5, .5), 0)
        self.assertLess(m.report()["skill_last_450_pct"], 84)
        m.add("d", (.8, .2), (.5, .5), 0)
        report = m.report()
        self.assertEqual(report["skill_last_450_pct"], 84)
        self.assertLess(report["skill_pct"], 84)
        self.assertEqual((report["hits"], report["misses"]), (450, 1))
        self.assertEqual(report["latest"]["fair_odds"], 1.25)

    def test_zero_reference_and_negative_skill(self):
        from app.analysis.v10_metrics import Metrics
        m = Metrics()
        m.add("a", (.7, .3), (0, 1), 1)
        self.assertIsNone(m.report()["skill_pct"])
        m.add("b", (.7, .3), (.5, .5), 1)
        self.assertLess(m.report()["skill_pct"], 0)

    def test_aggregate_keeps_markets_separate(self):
        from collections import defaultdict
        from app.analysis.v10_metrics import Metrics
        summary = defaultdict(Metrics)
        row = ("2026-09-01", "nl.1", "a", "b", 2, 0, 7, 3, 9, 2, 4, 6)
        replay([row, (row[0], "en.2", *row[2:])], "2026-09-02", summary=summary)
        self.assertEqual(len(summary), 5)
        self.assertEqual(summary["1X2"].report()["n"], 2)
        self.assertAlmostEqual(summary["1X2"].report()["league_brier"], 2/3, places=4)


class ChallengerTests(unittest.TestCase):
    row = ("2026-07-01", "nl.1", "a", "b", 2, 0, 7, 3, 9, 2, 4, 6)

    def compare(self, rows, cutoff="2026-07-03"):
        from app.analysis.v10_challenger import compare
        return {(r["period"], r["market"], r["model"]): r for r in compare(rows, cutoff)}

    def test_matched_samples_and_boundaries(self):
        rows = [("2026-06-30", *self.row[1:]), self.row, ("2026-07-03", *self.row[1:])]
        result = self.compare(rows)
        self.assertEqual(len(result), 20)
        for (scope, market, model), item in result.items():
            self.assertEqual(item["n"], 2 if scope == "all" else 1)
            self.assertEqual(item["league_brier"], result[scope, market, "original"]["league_brier"])
            if model == "original" and scope == "all":
                old = next(r for r in replay(rows, "2026-07-03") if r["market"] == market)
                self.assertEqual(item["brier"], old["brier"])

    def test_no_same_day_or_future_results(self):
        second = (*self.row[:2], "c", "d", *self.row[4:])
        changed = (*self.row[:4], 0, 8, *self.row[6:])
        before = self.compare([self.row, second])
        after = self.compare([second, changed, ("2026-07-03", *changed[1:])])
        for key in before:
            self.assertEqual(before[key]["latest"], after[key]["latest"])

    def test_league_isolation_and_team_seed(self):
        from app.analysis.v10_challenger import Season
        season = Season()
        first = season.rates(self.row)
        season.record(self.row)
        self.assertNotEqual(first, season.rates(self.row))
        self.assertEqual(season.teams["a"].games, 6)
        self.assertEqual(season.teams["a"].scored, 9)
        other = ("2026-06-30", "en.2", *self.row[2:])
        self.assertEqual(self.compare([other, self.row])["recent", "1X2", "candidate"],
                         self.compare([self.row])["recent", "1X2", "candidate"])

    def test_reset_venue_and_team_rates_at_july_boundary(self):
        # Same labels keep the empirical league reference identical.
        a = ("2026-06-30", *self.row[1:])
        b = (*a[:4], 8, 0, *a[6:])
        key = ("recent", "1X2", "candidate")
        self.assertEqual(self.compare([a, self.row])[key], self.compare([b, self.row])[key])


class ProjectionTests(unittest.TestCase):
    def test_live_matches_replay_and_excludes_future(self):
        from app.analysis.v9 import Game, examples
        from app.analysis.v10_challenger import projection, compare
        games = [Game(f"2026-08-{i:02}", "nl.1", "A", "B", (i%3, 1), 1, 2,
                      str(i), "2026-2027", "") for i in range(1, 12)]
        rows = list(examples([(g.day, g.home, g.away, *g.score, 1, 2) for g in games], "nl.1"))
        def run(source, ids=(1, 2)):
            return projection(source, rows, "nl.1", "2026-08-10", ids)
        self.assertIsNone(run(games[:4]))
        self.assertIsNone(run(games, (1, 3)))
        self.assertIsNone(run(games + games[:1]))
        live = run(games)
        self.assertEqual(live, run(games[:9][::-1]))
        self.assertEqual(live["sample"], [9, 9])
        for result in compare(rows, "2026-08-11"):
            if result["model"] == "candidate":
                dist = live["probabilities"][result["market"]]
                self.assertAlmostEqual(sum(dist), 1)
                self.assertEqual(result["latest"]["probability_pct"], round(max(dist)*100, 3))


class DiagnosticTests(unittest.TestCase):
    def test_bins_and_nonoverlapping_windows(self):
        from app.analysis.v10_metrics import Metrics
        stats = Metrics()
        for i in range(900):
            stats.add("day", (.6,.4), (.5,.5), int(i>=450))
        r = stats.report(diagnostic=True)
        self.assertEqual([v["n"] for v in r["trend"]], [450,900])
        self.assertEqual(r["calibration"], [dict(lower=60, n=900, expected=60, observed=50)])
        self.assertLess(r["trend"][1]["skill_pct"], 0)
        self.assertNotIn("calibration", stats.report())


class DailySnapshotTests(unittest.TestCase):
    def test_create_only_today_and_verify(self):
        from app.jobs.v10_snapshot import collect, persist, IST
        from datetime import datetime, timedelta
        from io import BytesIO
        from unittest.mock import Mock
        now = datetime(2026,12,18,15,tzinfo=IST)
        day = "2026-12-18"
        def get(path):
            if path=="home-calendar":
                return dict(day=day, leagues={"tr.1":[dict(day="2026-12-19")]})
            return dict(matches=[dict(id="one", date=day, private="not stored")])
        doc = collect(now,get)
        self.assertEqual(doc["fixtures"],[{"id":"one"}])
        self.assertEqual(doc["calendar"]["tr.1"],[])
        client = Mock()
        def read(**kwargs):
            req=client.put_object.call_args.kwargs
            return dict(Body=BytesIO(req["Body"]), Metadata=req["Metadata"])
        client.get_object.side_effect=read
        self.assertEqual(persist(client,doc,now),"CREATED_VERIFIED")
        self.assertEqual(client.put_object.call_args.kwargs["IfNoneMatch"],"*")
        self.assertEqual(client.put_object.call_args.kwargs["Key"],"v10/daily/2026-12-18/1.json.gz")
        conflict=RuntimeError()
        conflict.response={"ResponseMetadata":{"HTTPStatusCode":412}}
        client.put_object.side_effect=conflict
        self.assertEqual(persist(client,doc,now),"EXISTING_UNCHANGED")
        with self.assertRaises(ValueError):
            persist(client,doc,now+timedelta(days=1))
        self.assertEqual(client.put_object.call_count,2)
        client.delete_object.assert_not_called()
