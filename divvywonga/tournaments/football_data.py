"""football-data.org v4 client and mapping of its matches to MatchDraft.

TODO: integrate more match providers behind the same MatchDraft/apply_drafts
contract (tournaments.imports), each in a module like this one.
"""
import logging
from dataclasses import dataclass
from datetime import datetime, timezone

import httpx
from django.conf import settings
from django.core.cache import cache

from .imports import MatchDraft
from .models import TBD_TEAM

logger = logging.getLogger(__name__)

COMPETITIONS_CACHE_KEY = "football_data_competitions"

FINISHED_STATUSES = {"FINISHED", "AWARDED"}
CANCELLED_STATUS = "CANCELLED"

STAGE_LABELS = {
    "FINAL": "Final",
    "THIRD_PLACE": "Third place",
    "SEMI_FINALS": "Semi-finals",
    "QUARTER_FINALS": "Quarter-finals",
    "LAST_64": "Round of 64",
    "LAST_32": "Round of 32",
    "LAST_16": "Round of 16",
    "ROUND_1": "Round 1",
    "ROUND_2": "Round 2",
    "ROUND_3": "Round 3",
    "ROUND_4": "Round 4",
    "GROUP_STAGE": "Group stage",
    "REGULAR_SEASON": "Regular season",
    "QUALIFICATION": "Qualification",
    "PLAYOFFS": "Play-offs",
}

PROVIDER_STATUS_LABELS = {
    "IN_PLAY": "Live, imported as scheduled",
    "PAUSED": "Live, imported as scheduled",
    "EXTRA_TIME": "Live, imported as scheduled",
    "PENALTY_SHOOTOUT": "Live, imported as scheduled",
    "POSTPONED": "Postponed, imported as scheduled",
    "SUSPENDED": "Suspended, imported as scheduled",
}


class FootballDataError(Exception):
    """An API failure whose message is safe to show to users."""

    def __init__(self, message):
        super().__init__(message)
        self.message = message


@dataclass
class MatchesResult:
    matches: list
    season: int | None = None
    truncated: bool = False
    total: int | None = None


def is_configured():
    return bool(settings.FOOTBALL_DATA_API_KEY)


def _client():
    return httpx.Client(
        base_url=settings.FOOTBALL_DATA_BASE_URL,
        timeout=settings.FOOTBALL_DATA_TIMEOUT,
        headers={"X-Auth-Token": settings.FOOTBALL_DATA_API_KEY},
    )


def _error_message(response):
    try:
        detail = response.json().get("error", "")
    except ValueError:
        detail = ""
    status = response.status_code
    if status == 429:
        reset = response.headers.get("X-RequestCounter-Reset")
        wait = f" Retry in {reset} s." if reset else " Please try again later."
        return "football-data.org rate limit reached." + wait
    if status == 403:
        return "football-data.org denied access: " + (
            detail or "check your API key and subscription."
        )
    if status == 404:
        return "football-data.org does not know this competition."
    return f"football-data.org error {status}: {detail}" if detail else f"football-data.org error {status}"


def _get_json(path, params=None):
    try:
        with _client() as client:
            response = client.get(path, params=params)
    except httpx.RequestError as exc:
        logger.warning("football-data.org request failed: %s", type(exc).__name__)
        raise FootballDataError(
            "Could not reach football-data.org. Please try again later."
        ) from exc

    if response.status_code != 200:
        logger.warning(
            "football-data.org returned HTTP %s for %s", response.status_code, path
        )
        raise FootballDataError(_error_message(response))

    try:
        return response.json()
    except ValueError as exc:
        logger.warning("football-data.org returned non-JSON for %s", path)
        raise FootballDataError(
            "football-data.org returned an unexpected response."
        ) from exc


def list_competitions():
    """Competitions available to the configured API key (cached for a day)."""
    competitions = cache.get(COMPETITIONS_CACHE_KEY)
    if competitions is None:
        competitions = _get_json("/competitions").get("competitions") or []
        cache.set(
            COMPETITIONS_CACHE_KEY,
            competitions,
            settings.FOOTBALL_DATA_COMPETITIONS_CACHE_TTL,
        )
    return competitions


def competition_label(competition):
    area = (competition.get("area") or {}).get("name")
    name = competition.get("name") or f'Competition {competition.get("id")}'
    return f"{name} ({area})" if area else name


def fetch_matches(competition_id, season=None):
    """All matches of a competition; the current season unless one is given."""
    params = {"limit": settings.FOOTBALL_DATA_MATCHES_LIMIT}
    if season:
        params["season"] = season
    payload = _get_json(f"/competitions/{int(competition_id)}/matches", params=params)
    matches = payload.get("matches") or []
    count = _int_or_none((payload.get("resultSet") or {}).get("count"))
    return MatchesResult(
        matches=matches,
        season=_season_year(payload, matches),
        truncated=bool(count and count > len(matches)),
        total=count,
    )


def _int_or_none(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _season_year(payload, matches):
    filters = payload.get("filters") or {}
    value = filters.get("season")
    if value is None and matches:
        value = (matches[0].get("season") or {}).get("id")
    if value is None:
        start_date = (
            (payload.get("competition") or {}).get("currentSeason") or {}
        ).get("startDate", "")
        value = start_date[:4]
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _pair(node):
    home, away = node.get("home"), node.get("away")
    return (home, away) if home is not None and away is not None else (None, None)


def _regular_time_score(score):
    for key in ("regularTime", "fullTime"):
        home, away = _pair(score.get(key) or {})
        if home is not None:
            return home, away
    return None, None


def _team_name(team):
    if team.get("id") is None:
        return TBD_TEAM
    return team.get("name") or team.get("shortName") or team.get("tla") or f'Team {team["id"]}'


def _map_status(api_status, score):
    if api_status == CANCELLED_STATUS:
        return "cancelled", None, None, ""
    if api_status in FINISHED_STATUSES:
        home, away = _regular_time_score(score)
        if home is None:
            return "scheduled", None, None, "finished without a score, imported as scheduled"
        return "finished", home, away, ""
    return "scheduled", None, None, ""


def scheduled_status_label(provider_status):
    """Label for a provider status whose match is imported as scheduled."""
    return PROVIDER_STATUS_LABELS.get(provider_status, "Scheduled")


def to_match_draft(api_match):
    """Map one API match to a MatchDraft. Raises ValueError if unusable.

    Scores are the 90-minute result; shootout tallies are stored separately.
    """
    utc_date = api_match.get("utcDate")
    if not utc_date:
        raise ValueError("has no kickoff date")

    kickoff = datetime.fromisoformat(utc_date.replace("Z", "+00:00"))
    if kickoff.tzinfo is None:
        kickoff = kickoff.replace(tzinfo=timezone.utc)

    score = api_match.get("score") or {}
    home_team = api_match.get("homeTeam") or {}
    away_team = api_match.get("awayTeam") or {}
    api_status = api_match.get("status")
    status, home_score, away_score, note = _map_status(api_status, score)
    home_penalties, away_penalties = _pair(score.get("penalties") or {})

    if note:
        note = f"{_team_name(home_team)} vs {_team_name(away_team)} {note}"
    if status != "finished":
        home_penalties = away_penalties = None

    return MatchDraft(
        external_id=api_match["id"],
        home_team=_team_name(home_team),
        away_team=_team_name(away_team),
        kickoff=kickoff,
        status=status,
        provider_status=api_status or "",
        home_score=home_score,
        away_score=away_score,
        home_penalties=home_penalties,
        away_penalties=away_penalties,
        stage=api_match.get("stage"),
        matchday=api_match.get("matchday"),
        note=note,
    )


def build_drafts(api_matches):
    """Map API matches to drafts; unusable ones are skipped with a note."""
    drafts, notes = [], []
    for api_match in api_matches:
        try:
            drafts.append(to_match_draft(api_match))
        except (KeyError, ValueError) as exc:
            notes.append(f"Match {api_match.get('id')} skipped: {exc}")
    return drafts, notes


def stage_label(stage):
    if not stage:
        return ""
    if stage in STAGE_LABELS:
        return STAGE_LABELS[stage]
    return stage.replace("_", " ").title()


def round_label(stage, matchday):
    label = stage_label(stage)
    if matchday:
        label = f"{label} · Matchday {matchday}" if label else f"Matchday {matchday}"
    return label
