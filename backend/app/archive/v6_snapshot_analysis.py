"""Read only the snapshot leagues needed for one fixture."""
from collections import Counter, defaultdict
from datetime import date

from app.analysis import local_rating
from app.analysis.local_europe import Europe
from app.analysis.local_hybrid import HybridState
from app.analysis.local_model_selection import GOALS, MARKETS
from app.archive.v6_production import team_identity
from app.archive.v6_snapshot import team_token

TECHNICAL_MARKETS = {f"{field.upper()}_OVER_{line}.5": field for field, line in MARKETS.items()}


def restore_europe(payload):
    """Restore state required by the existing European inference functions."""
    europe = Europe.__new__(Europe)
    for name in ("count", "cup_count", "edges"):
        setattr(europe, name, Counter({tuple(key): val for key, val in payload[name]}))
    europe.ratings = defaultdict(lambda: 1500.0, {tuple(key): val for key, val in payload["ratings"]})
    europe.domestic = defaultdict(set, {key: {tuple(v) for v in vals} for key, vals in payload["domestic"]})
    europe.name_index = defaultdict(set, {key: {tuple(v) for v in vals} for key, vals in payload["name_index"]})
    europe.league_matches = Counter(payload["league_matches"])
    europe.league_ratings = defaultdict(lambda: 1500.0, payload["league_ratings"])
    europe.cup_totals = Counter(dict(payload["cup_totals"]))
    europe.goal_sum = payload["goal_sum"]
    return europe


class FixtureSnapshot:
    def __init__(self, repo, day, fixture):
        self.day = day
        self.metadata = repo.day(day)
        self.europe = restore_europe(self.metadata["europe"])
        self.fixture = fixture
        self.keys = []
        self.entries = []
        self.frequency = {}
        league = fixture["competition"]
        bundles = {}
        for item in fixture["teams"]:
            name = item["team"]
            known = team_identity(league, name)
            domestic = self.europe.resolve({"league": league, "home_team": name,
                                            "home_identity": team_token(known)}, "home") if league.startswith("uefa.") else None
            scope, kind, identity = (domestic[0], "bzzoiro", domestic[1]) if domestic else (league, *known)
            if scope not in bundles:
                bundles[scope] = repo.league(day, scope)
            bundle = bundles[scope]
            token = team_token((kind, identity))
            if token not in bundle["teams"] and not domestic:
                token = bundle["aliases"].get(token, token)
            self.keys.append((scope, *self._identity(token)))
            self.entries.append(bundle["teams"].get(token))
            self.frequency[scope] = bundle["frequency"]

    @staticmethod
    def _identity(value):
        from json import loads

        return loads(value)

    def public(self):
        teams = []
        for entry, team in zip(self.entries, self.fixture["teams"], strict=True):
            profile = entry["profile"] if entry else self.metadata["empty"]
            teams.append({**profile, "team": team["team"]})
        home, away = self.keys
        markets = {}
        for name in (*GOALS, *TECHNICAL_MARKETS):
            market = {"probabilities": None}
            if home == away or home[0] != away[0]:
                market["status"] = "INCOMPARABLE_LEAGUES_OR_IDENTITY"
            else:
                field = TECHNICAL_MARKETS.get(name)
                counts = [
                    len(entry["technical"][field] if field else entry["goals"]) if entry else 0
                    for entry in self.entries
                ]
                samples = sum(count for outcome, count in self.frequency[home[0]].get(name, ()))
                market.update(status="INSUFFICIENT_DATA", model=None, team_samples=counts, league_samples=samples,
                              uncertainty="EXPLORATORY_NOT_CALIBRATED_AS_OF", test=None)
                if min(counts) >= 5 and samples >= 30:
                    market = {"status": "MODEL_PUBLICATION_THRESHOLD_NOT_MET", "probabilities": None}
            markets[name] = market
        return {**self.fixture, "teams": teams, "hybrid": markets, "model_cutoff": self.day.isoformat(),
                "bot": {str(n): local_rating.comment(teams, n) for n in (5, 10, 20)},
                "europe_elo": self.europe.compare(home, away), "europe_diagnostics": self.europe.diagnose(home, away)}

    def experimental(self):
        """Run small pair-only inference on a separate worker, using the frozen model state."""
        home, away = self.keys
        summary = self.metadata["summary"]
        if self.fixture["competition"].startswith("uefa."):
            return self.europe.predict(home, away, summary["european_test"])
        hybrid = HybridState.__new__(HybridState)
        hybrid.cutoff = self.day.isoformat()
        hybrid.model = local_rating.Replay()
        hybrid.history = defaultdict(list)
        hybrid.tech = defaultdict(list)
        hybrid.freq = defaultdict(Counter)
        for scope, markets in self.frequency.items():
            for market, counts in markets.items():
                hybrid.freq[scope, market].update(dict(counts))
        for key, row in zip(self.keys, self.entries, strict=True):
            if row:
                hybrid.model.rating[key] = row["rating"]
                hybrid.history[key] = [(date.fromisoformat(stamp), *values) for stamp, *values in row["goals"]]
                for field, observations in row["technical"].items():
                    hybrid.tech[key, field] = [(date.fromisoformat(stamp), total) for stamp, total in observations]
        return hybrid.predict(home, away, summary["model_tournament"], hybrid.cutoff)
