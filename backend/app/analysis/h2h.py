"""Head-to-head (H2H) history analysis over verified, point-in-time match rows.

Design rules (V7.1.3):
* Teams are matched by VERIFIED provider_team_id only - never fuzzy name matching,
  never name fallback.
* Only matches that finished at-or-before ``as_of`` are included (point-in-time).
  A match never sees H2H rows from itself or the future.
* Missing technical fields are reported with their REAL sample count - never
  coerced to zero. A field with no data shows ``sample: 0`` and ``avg: None``.
* Windows: 5 / 10 / 20 most-recent matches plus "all". Filters: venue
  (home/away from the analyzed match's home-team perspective), competition,
  season and date range.
* technical_observed_at is respected: a row only counts for a technical field
  when that field was observed at-or-before ``as_of``.
* Results are informational only; prediction-model weights are untouched.
* Supports domestic league and European cup history together (league filter is a
  key, not a single competition type).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Iterable

from uuid import NAMESPACE_URL, uuid5
from app.archive.team_identity import resolve_verified_team_id


def _parse_utc(value: Any) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    else:
        return None
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        return None
    return parsed.astimezone(timezone.utc)


def _match_date(row: dict[str, Any]) -> str | None:
    parsed = _parse_utc(row.get("kickoff_utc") or row.get("date") or row.get("start_time"))
    return parsed.date().isoformat() if parsed else None


def _side_id(row: dict[str, Any], side: str, league: str | None) -> int | None:
    existing = row.get(f"{side}_provider_team_id")
    return resolve_verified_team_id(league, row.get(f"{side}_team"), existing)


def _score_pair(row: dict[str, Any]) -> tuple[int, int] | None:
    home = row.get("home_score")
    away = row.get("away_score")
    if home is None and away is None:
        reg = row.get("regulation")
        if isinstance(reg, (tuple, list)) and len(reg) == 2:
            home, away = reg[0], reg[1]
    if isinstance(home, bool) or isinstance(away, bool):
        return None
    if not isinstance(home, int) or not isinstance(away, int) or home < 0 or away < 0:
        return None
    return (home, away)


def _int_pair_none(row: dict[str, Any], home_field: str, away_field: str, pair_field: str | None = None,
                   observed_field: str | None = None, as_of: datetime | None = None):
    """Return (home, away) from split fields or a combined pair - never invent 0.

    If ``observed_field`` and ``as_of`` are given, the pair only counts when the
    observation timestamp is at-or-before ``as_of`` (technical_observed_at check).
    """
    home = row.get(home_field)
    away = row.get(away_field)
    if home is None and away is None and pair_field:
        pair = row.get(pair_field)
        if isinstance(pair, (tuple, list)) and len(pair) == 2:
            home, away = pair[0], pair[1]
    if home is None or away is None:
        return None
    if isinstance(home, bool) or isinstance(away, bool):
        return None
    if not isinstance(home, int) or not isinstance(away, int) or home < 0 or away < 0:
        return None
    if observed_field is not None and as_of is not None:
        obs = _parse_utc(row.get(observed_field))
        if obs is None or obs > as_of:
            return None
    return (home, away)


@dataclass
class H2HWindow:
    """Aggregate stats for one H2H window (sample counts are real, never zero-filled)."""
    played: int = 0
    team_a_wins: int = 0
    draws: int = 0
    team_b_wins: int = 0
    goals_for: int = 0
    goals_against: int = 0
    over_15: int = 0
    over_35: int = 0
    over_25: int = 0
    under_25: int = 0
    btts: int = 0
    corners_total: int | None = None
    corners_samples: int = 0
    corners_avg: float | None = None
    first_half_corners_total: int | None = None
    first_half_corners_samples: int = 0
    first_half_corners_avg: float | None = None
    yellow_total: int | None = None
    yellow_samples: int = 0
    yellow_avg: float | None = None
    red_total: int | None = None
    red_samples: int = 0
    red_avg: float | None = None
    referees: list[str] = field(default_factory=list)

    def to_dict(self, team_a: str, team_b: str) -> dict[str, Any]:
        return {
            "played": self.played,
            "team_a_wins": self.team_a_wins,
            "draws": self.draws,
            "team_b_wins": self.team_b_wins,
            "team_a": team_a,
            "team_b": team_b,
            "goals_for": self.goals_for,
            "goals_against": self.goals_against,
            "avg_goals_for": (self.goals_for / self.played) if self.played else None,
            "avg_goals_against": (self.goals_against / self.played) if self.played else None,
            "over_15": self.over_15, "over_35": self.over_35,
            "referee_samples": len(self.referees),
            "over_25": self.over_25,
            "under_25": self.under_25,
            "btts": self.btts,
            "corners": {
                "total": self.corners_total,
                "samples": self.corners_samples,
                "avg": self.corners_avg,
            },
            "first_half_corners": {
                "total": self.first_half_corners_total,
                "samples": self.first_half_corners_samples,
                "avg": self.first_half_corners_avg,
            },
            "yellow_cards": {
                "total": self.yellow_total,
                "samples": self.yellow_samples,
                "avg": self.yellow_avg,
            },
            "red_cards": {
                "total": self.red_total,
                "samples": self.red_samples,
                "avg": self.red_avg,
            },
            "referees": sorted({r for r in self.referees if r}),
        }


@dataclass
class H2HMatch:
    kickoff_utc: str | None
    date: str | None
    home_team: str
    away_team: str
    home_id: int | None
    away_id: int | None
    home_score: int | None
    away_score: int | None
    status: str
    competition: str | None
    season: str | None
    league: str | None
    venue: str
    corners: dict[str, int] | None
    first_half_corners: dict[str, int] | None
    yellow_cards: dict[str, int] | None
    red_cards: dict[str, int] | None
    referee: str | None
    source_url: str | None

    def to_dict(self) -> dict[str, Any]:
        return {
            "kickoff_utc": self.kickoff_utc,
            "date": self.date,
            "home_team": self.home_team,
            "away_team": self.away_team,
            "home_id": self.home_id,
            "away_id": self.away_id,
            "home_score": self.home_score,
            "away_score": self.away_score,
            "status": self.status,
            "competition": self.competition,
            "season": self.season,
            "league": self.league,
            "venue": self.venue,
            "corners": self.corners,
            "first_half_corners": self.first_half_corners,
            "yellow_cards": self.yellow_cards,
            "red_cards": self.red_cards,
            "referee": self.referee,
            "source_url": self.source_url,
        }


def _completed_before(rows: Iterable[dict[str, Any]], as_of: datetime) -> list[dict[str, Any]]:
    """Point-in-time: finished matches with scores, available at-or-before as_of.

    Excludes the analyzed match itself by provider_match_id when provided via
    ``exclude_id`` on the row.

    A row is only included if its score was observed (observed_at) at-or-before
    as_of, preventing future-corrected scores from leaking into historical H2H.
    """
    if as_of.tzinfo is None or as_of.utcoffset() is None:
        raise ValueError("as_of must include a timezone")
    cutoff = as_of.astimezone(timezone.utc)
    out = []
    for row in rows:
        stamp = _parse_utc(row.get("kickoff_utc") or row.get("date") or row.get("start_time"))
        if stamp is None or stamp >= cutoff:
            continue
        if _score_pair(row) is None:
            continue
        if str(row.get("status", "FINISHED")).upper() not in {"FINISHED", "FT", "FINAL", "AET", "PEN"}:
            continue
        observed = _parse_utc(row.get("score_observed_at") or row.get("observed_at"))
        if observed is None or observed > cutoff:
            continue
        item = dict(row)
        technical = _parse_utc(row.get("technical_observed_at"))
        if not technical or technical > cutoff:
            item["referee"] = None
        out.append(item)
    out.sort(key=lambda r: _parse_utc(r.get("kickoff_utc") or r.get("date") or r.get("start_time")) or datetime.min.replace(tzinfo=timezone.utc))
    return out


def _window_stats(rows: list[dict[str, Any]], team_a_id: int | None, team_b_id: int | None,
                  as_of: datetime | None = None) -> H2HWindow:
    w = H2HWindow()
    c_total = c_samples = 0
    fh_total = fh_samples = 0
    y_total = y_samples = 0
    r_total = r_samples = 0
    for row in rows:
        score = _score_pair(row)
        if score is None:
            continue
        home_score, away_score = score
        home_id = row.get("_resolved_home_id")
        away_id = row.get("_resolved_away_id")
        is_home_a = (home_id == team_a_id)
        is_away_a = (away_id == team_a_id)
        if not (is_home_a or is_away_a):
            continue
        home_is_b = (home_id == team_b_id)
        away_is_b = (away_id == team_b_id)
        if not ((is_home_a and away_is_b) or (is_away_a and home_is_b)):
            continue
        w.played += 1
        if home_score > away_score:
            if is_home_a:
                w.team_a_wins += 1
            else:
                w.team_b_wins += 1
        elif home_score < away_score:
            if is_home_a:
                w.team_b_wins += 1
            else:
                w.team_a_wins += 1
        else:
            w.draws += 1
        w.goals_for += home_score if is_home_a else away_score
        w.goals_against += away_score if is_home_a else home_score
        total_goals = home_score + away_score
        w.over_15 += total_goals > 1
        w.over_35 += total_goals > 3
        if total_goals > 2:
            w.over_25 += 1
        else:
            w.under_25 += 1
        if home_score > 0 and away_score > 0:
            w.btts += 1
        obs_field = "technical_observed_at"
        corners = _int_pair_none(row, "home_corners", "away_corners", "corners", obs_field, as_of)
        if corners is not None:
            c_samples += 1
            c_total += corners[0] + corners[1]
        fhc = _int_pair_none(row, "first_half_home_corners", "first_half_away_corners",
                             "first_half_corners", obs_field, as_of)
        if fhc is not None:
            fh_samples += 1
            fh_total += fhc[0] + fhc[1]
        yc = _int_pair_none(row, "home_yellow_cards", "away_yellow_cards", "yellow_cards", obs_field, as_of)
        if yc is not None:
            y_samples += 1
            y_total += yc[0] + yc[1]
        rc = _int_pair_none(row, "home_red_cards", "away_red_cards", "red_cards", obs_field, as_of)
        if rc is not None:
            r_samples += 1
            r_total += rc[0] + rc[1]
        referee = row.get("referee")
        if referee:
            w.referees.append(str(referee))
    if c_samples:
        w.corners_total = c_total
        w.corners_samples = c_samples
        w.corners_avg = c_total / c_samples
    if fh_samples:
        w.first_half_corners_total = fh_total
        w.first_half_corners_samples = fh_samples
        w.first_half_corners_avg = fh_total / fh_samples
    if y_samples:
        w.yellow_total = y_total
        w.yellow_samples = y_samples
        w.yellow_avg = y_total / y_samples
    if r_samples:
        w.red_total = r_total
        w.red_samples = r_samples
        w.red_avg = r_total / r_samples
    return w


def h2h_history(
    home_team: str,
    away_team: str,
    home_id: int | None,
    away_id: int | None,
    matches: Iterable[dict[str, Any]],
    *,
    league: str | None = None,
    as_of: datetime,
    window: int | None = None,
    venue: str | None = None,
    competition: str | None = None,
    season: str | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    exclude_match_id: str | None = None,
) -> dict[str, Any]:
    """Return rich H2H history between two verified teams before ``as_of``.

    Teams matched by verified provider_team_id only (no name fallback). Never
    zero-fills missing technical fields. technical_observed_at is respected.
    Supports domestic league and cup history together via the ``league`` key.
    """
    if window is not None and window not in (5, 10, 20):
        raise ValueError("window must be 5, 10, 20 or None")

    rows = _completed_before(matches, as_of)
    prepared: list[dict[str, Any]] = []
    seen = set()
    for row in rows:
        mid = str(row.get("provider_match_id")) if row.get("provider_match_id") else None
        identity = (row.get("provider", "bzzoiro"), mid or (str(row.get("kickoff_utc")), row.get("home_team"), row.get("away_team")))
        if identity in seen or (mid and mid == exclude_match_id):
            continue
        seen.add(identity)
        if mid and exclude_match_id == str(uuid5(NAMESPACE_URL, "ma-analiz/bzzoiro/match/" + mid)):
            continue
        row_league = row.get("league") or league
        hid = _side_id(row, "home", row_league)
        aid = _side_id(row, "away", row_league)
        row["_resolved_home_id"] = hid
        row["_resolved_away_id"] = aid
        if home_id is None or away_id is None:
            continue
        same = ((hid == home_id and aid == away_id)
                or (hid == away_id and aid == home_id))
        if not same:
            continue
        if venue:
            is_home_a = (hid == home_id)
            if venue == "home" and not is_home_a:
                continue
            if venue == "away" and is_home_a:
                continue
        if competition and (row.get("competition") or row.get("league") or "") != competition:
            continue
        if season and (row.get("season") or "") != season:
            continue
        d = _match_date(row)
        if date_from and (not d or d < date_from):
            continue
        if date_to and (not d or d > date_to):
            continue
        prepared.append(row)

    prepared.reverse()  # most recent first
    all_stats = _window_stats(prepared, home_id, away_id, as_of=as_of)

    windows: dict[str, Any] = {"all": all_stats.to_dict(home_team, away_team)}
    for w in (5, 10, 20):
        slice_rows = prepared[:w]
        windows[str(w)] = _window_stats(slice_rows, home_id, away_id, as_of=as_of).to_dict(home_team, away_team)

    matches_out: list[dict[str, Any]] = []
    for row in prepared[:window]:
        score = _score_pair(row)
        hid = row.get("_resolved_home_id")
        aid = row.get("_resolved_away_id")
        is_home_a = (hid == home_id)
        obs_field = "technical_observed_at"
        corners = _int_pair_none(row, "home_corners", "away_corners", "corners", obs_field, as_of)
        fhc = _int_pair_none(row, "first_half_home_corners", "first_half_away_corners",
                             "first_half_corners", obs_field, as_of)
        yc = _int_pair_none(row, "home_yellow_cards", "away_yellow_cards", "yellow_cards", obs_field, as_of)
        rc = _int_pair_none(row, "home_red_cards", "away_red_cards", "red_cards", obs_field, as_of)
        ko = row.get("kickoff_utc")
        ko_iso = ko.isoformat() if isinstance(ko, datetime) else ko
        matches_out.append(H2HMatch(
            kickoff_utc=ko_iso,
            date=_match_date(row),
            home_team=row.get("home_team", ""),
            away_team=row.get("away_team", ""),
            home_id=hid,
            away_id=aid,
            home_score=score[0] if score else None,
            away_score=score[1] if score else None,
            status=str(row.get("status", "UNKNOWN")),
            competition=row.get("competition") or row.get("league"),
            season=row.get("season"),
            league=row.get("league"),
            venue="home" if is_home_a else ("away" if (aid == home_id) else "neutral"),
            corners={"home": corners[0], "away": corners[1]} if corners else None,
            first_half_corners={"home": fhc[0], "away": fhc[1]} if fhc else None,
            yellow_cards={"home": yc[0], "away": yc[1]} if yc else None,
            red_cards={"home": rc[0], "away": rc[1]} if rc else None,
            referee=row.get("referee"),
            source_url=row.get("source_url"),
        ).to_dict())

    return {
        "team_a": {"name": home_team, "id": home_id},
        "team_b": {"name": away_team, "id": away_id},
        "as_of": as_of.astimezone(timezone.utc).isoformat(),
        "total_h2h": len(prepared),
        "windows": windows,
        "matches": matches_out,
        "note": "Karşılıklı maç geçmişi yalnızca bilgi amaçlıdır. Model ağırlıklarını etkilemez.",
    }
