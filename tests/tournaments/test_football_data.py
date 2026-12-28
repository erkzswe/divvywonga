import copy
from datetime import datetime, timezone

import httpx
from django.core.cache import cache
from django.test import SimpleTestCase, override_settings

from tournaments import football_data
from tournaments.football_data import (
    FootballDataError,
    build_drafts,
    competition_label,
    fetch_matches,
    list_competitions,
    round_label,
    scheduled_status_label,
    stage_label,
    to_match_draft,
)
from tournaments.imports import MatchDraft
from tournaments.models import TBD_TEAM

from .football_data_mocks import api_patch, load_fixture, serve_fixtures


def wc_match(match_id):
    return copy.deepcopy(
        next(m for m in load_fixture("wc_matches")["matches"] if m["id"] == match_id)
    )


class ToMatchDraftTests(SimpleTestCase):
    def test_tbd_home_team_uses_placeholder(self):
        draft = to_match_draft(wc_match(391910))
        self.assertEqual(draft.external_id, 391910)
        self.assertEqual(draft.home_team, TBD_TEAM)
        self.assertEqual(draft.away_team, "Germany")
        self.assertEqual(draft.status, "scheduled")
        self.assertIsNone(draft.home_score)
        self.assertIsNone(draft.away_score)
        self.assertEqual(
            draft.kickoff, datetime(2022, 12, 1, 19, 0, tzinfo=timezone.utc)
        )
        self.assertEqual(draft.provider_status, "TIMED")

    def test_both_teams_tbd(self):
        draft = to_match_draft(wc_match(391915))
        self.assertEqual(draft.home_team, TBD_TEAM)
        self.assertEqual(draft.away_team, TBD_TEAM)
        self.assertEqual(draft.stage, "FINAL")
        self.assertIsNone(draft.matchday)

    def test_finished_match_takes_full_time_score(self):
        draft = to_match_draft(wc_match(391911))
        self.assertEqual(draft.status, "finished")
        self.assertEqual((draft.home_score, draft.away_score), (2, 1))
        self.assertIsNone(draft.home_penalties)
        self.assertEqual((draft.stage, draft.matchday), ("GROUP_STAGE", 3))

    def test_shootout_match_uses_90_minute_score(self):
        draft = to_match_draft(wc_match(391912))
        self.assertEqual(draft.status, "finished")
        self.assertEqual((draft.home_score, draft.away_score), (1, 1))
        self.assertEqual((draft.home_penalties, draft.away_penalties), (4, 2))

    def test_awarded_match_is_finished(self):
        draft = to_match_draft(wc_match(391918))
        self.assertEqual(draft.status, "finished")
        self.assertEqual((draft.home_score, draft.away_score), (0, 2))

    def test_live_match_imported_as_scheduled_without_scores(self):
        draft = to_match_draft(wc_match(391914))
        self.assertEqual(draft.status, "scheduled")
        self.assertIsNone(draft.home_score)
        self.assertEqual(draft.provider_status, "IN_PLAY")

    def test_postponed_and_suspended_imported_as_scheduled(self):
        for match_id in (391916, 391922):
            draft = to_match_draft(wc_match(match_id))
            self.assertEqual(draft.status, "scheduled")
            self.assertIsNone(draft.home_score, match_id)

    def test_cancelled_match(self):
        draft = to_match_draft(wc_match(391917))
        self.assertEqual(draft.status, "cancelled")
        self.assertIsNone(draft.home_score)

    def test_finished_without_score_imported_as_scheduled_with_note(self):
        draft = to_match_draft(wc_match(391919))
        self.assertEqual(draft.status, "scheduled")
        self.assertIn("Mexico vs Poland finished without a score", draft.note)

    def test_naive_utc_date_is_made_aware(self):
        api_match = wc_match(391911)
        api_match["utcDate"] = "2022-12-01T19:00:00"
        self.assertEqual(to_match_draft(api_match).kickoff.utcoffset(), timezone.utc.utcoffset(None))

    def test_missing_kickoff_raises(self):
        with self.assertRaises(ValueError):
            to_match_draft(wc_match(391921))

    def test_team_name_fallbacks(self):
        api_match = wc_match(391911)
        api_match["homeTeam"] = {"id": 5, "name": None, "shortName": None, "tla": "ABC"}
        self.assertEqual(to_match_draft(api_match).home_team, "ABC")
        api_match["homeTeam"] = {"id": 5, "name": "Real Name", "shortName": "RN", "tla": "ABC"}
        self.assertEqual(to_match_draft(api_match).home_team, "Real Name")
        api_match["homeTeam"] = {"id": 5, "name": None, "shortName": None, "tla": None}
        self.assertEqual(to_match_draft(api_match).home_team, "Team 5")

    def test_pens_ignored_when_not_finished(self):
        api_match = wc_match(391914)
        api_match["score"]["penalties"] = {"home": 4, "away": 3}
        draft = to_match_draft(api_match)
        self.assertIsNone(draft.home_penalties)


class BuildDraftsTests(SimpleTestCase):
    def test_unusable_matches_are_skipped_with_a_note(self):
        drafts, notes = build_drafts(load_fixture("wc_matches")["matches"])
        self.assertEqual(len(drafts), 11)
        self.assertEqual(len(notes), 1)
        self.assertIn("Match 391921 skipped", notes[0])

    def test_match_without_id_is_skipped(self):
        drafts, notes = build_drafts([{"utcDate": "2022-12-01T19:00:00Z"}])
        self.assertEqual(drafts, [])
        self.assertIn("Match None skipped", notes[0])


class LabelTests(SimpleTestCase):
    def test_stage_label(self):
        self.assertEqual(stage_label("QUARTER_FINALS"), "Quarter-finals")
        self.assertEqual(stage_label("REGULAR_SEASON"), "Regular season")
        self.assertEqual(stage_label("SOME_NEW_STAGE"), "Some New Stage")
        self.assertEqual(stage_label(None), "")
        self.assertEqual(stage_label(""), "")

    def test_round_label(self):
        self.assertEqual(round_label("REGULAR_SEASON", 8), "Regular season · Matchday 8")
        self.assertEqual(round_label("FINAL", None), "Final")
        self.assertEqual(round_label(None, 3), "Matchday 3")

    def test_competition_label(self):
        self.assertEqual(
            competition_label({"id": 1, "name": "PL", "area": {"name": "England"}}),
            "PL (England)",
        )
        self.assertEqual(competition_label({"id": 1, "name": "PL", "area": None}), "PL")
        self.assertEqual(competition_label({"id": 1, "name": None}), "Competition 1")

    def test_scheduled_status_label(self):
        self.assertEqual(scheduled_status_label("IN_PLAY"), "Live, imported as scheduled")
        self.assertEqual(scheduled_status_label("PAUSED"), "Live, imported as scheduled")
        self.assertEqual(scheduled_status_label("EXTRA_TIME"), "Live, imported as scheduled")
        self.assertEqual(scheduled_status_label("PENALTY_SHOOTOUT"), "Live, imported as scheduled")
        self.assertEqual(scheduled_status_label("POSTPONED"), "Postponed, imported as scheduled")
        self.assertEqual(scheduled_status_label("SUSPENDED"), "Suspended, imported as scheduled")

    def test_scheduled_status_label_defaults(self):
        self.assertEqual(scheduled_status_label("TIMED"), "Scheduled")
        self.assertEqual(scheduled_status_label("SOME_NEW_STATUS"), "Scheduled")
        self.assertEqual(scheduled_status_label(""), "Scheduled")
        self.assertEqual(scheduled_status_label(None), "Scheduled")


@override_settings(FOOTBALL_DATA_API_KEY="testtoken")
class ClientTests(SimpleTestCase):
    def setUp(self):
        cache.clear()

    def tearDown(self):
        cache.clear()

    def test_sends_auth_header(self):
        requests = []
        with api_patch(serve_fixtures(requests)):
            competitions = list_competitions()
        self.assertEqual(len(competitions), 3)
        self.assertEqual(requests[0].url.path, "/v4/competitions")
        self.assertEqual(requests[0].headers["X-Auth-Token"], "testtoken")

    def test_competitions_are_cached(self):
        requests = []
        with api_patch(serve_fixtures(requests)):
            list_competitions()
            list_competitions()
        self.assertEqual(len(requests), 1)

    @override_settings(FOOTBALL_DATA_API_KEY="")
    def test_is_configured_reflects_setting(self):
        self.assertFalse(football_data.is_configured())

    def test_fetch_matches_asks_for_current_season_with_limit(self):
        requests = []
        with api_patch(serve_fixtures(requests)):
            result = fetch_matches(2000)
        self.assertEqual(requests[0].url.path, "/v4/competitions/2000/matches")
        self.assertEqual(requests[0].url.params["limit"], "500")
        self.assertNotIn("season", requests[0].url.params)
        self.assertEqual(len(result.matches), 12)
        self.assertEqual(result.season, 2022)
        self.assertFalse(result.truncated)

    @override_settings(FOOTBALL_DATA_MATCHES_LIMIT=5)
    def test_fetch_matches_limit_comes_from_setting(self):
        requests = []
        with api_patch(serve_fixtures(requests)):
            fetch_matches(2000)
        self.assertEqual(requests[0].url.params["limit"], "5")

    @override_settings(FOOTBALL_DATA_BASE_URL="http://localhost:9000/v4")
    def test_requests_go_to_configured_base_url(self):
        requests = []
        with api_patch(serve_fixtures(requests)):
            list_competitions()
        self.assertEqual(str(requests[0].url), "http://localhost:9000/v4/competitions")

    @override_settings(FOOTBALL_DATA_TIMEOUT=2.5)
    def test_timeout_comes_from_setting(self):
        requests = []
        with api_patch(serve_fixtures(requests)):
            list_competitions()
        self.assertEqual(requests[0].extensions["timeout"]["read"], 2.5)

    @override_settings(FOOTBALL_DATA_COMPETITIONS_CACHE_TTL=0)
    def test_cache_ttl_comes_from_setting(self):
        requests = []
        with api_patch(serve_fixtures(requests)):
            list_competitions()
            list_competitions()
        self.assertEqual(len(requests), 2)

    def test_fetch_matches_passes_season(self):
        requests = []
        with api_patch(serve_fixtures(requests)):
            result = fetch_matches(2021, 2026)
        self.assertEqual(requests[0].url.params["season"], "2026")
        self.assertEqual(result.season, 2026)

    def test_season_falls_back_to_competition_current_season(self):
        payload = load_fixture("pl_matches")
        payload["filters"] = {}

        def handler(request):
            return httpx.Response(200, json=payload)

        with api_patch(handler):
            self.assertEqual(fetch_matches(2021).season, 2026)

    def test_truncated_when_more_matches_than_returned(self):
        def mutate(payload):
            payload["resultSet"]["count"] = 999

        with api_patch(serve_fixtures(mutate=mutate)):
            self.assertTrue(fetch_matches(2000).truncated)

    def test_fetch_matches_exposes_total_from_result_set(self):
        with api_patch(serve_fixtures()):
            self.assertEqual(fetch_matches(2000).total, 12)
            self.assertEqual(fetch_matches(2021).total, 3)

    def test_truncated_result_reports_total(self):
        def mutate(payload):
            payload["resultSet"]["count"] = 999

        with api_patch(serve_fixtures(mutate=mutate)):
            result = fetch_matches(2000)
        self.assertTrue(result.truncated)
        self.assertEqual(result.total, 999)

    def test_total_is_none_for_a_count_that_is_not_a_number(self):
        def mutate(payload):
            payload["resultSet"]["count"] = "many"

        with api_patch(serve_fixtures(mutate=mutate)):
            result = fetch_matches(2000)
        self.assertIsNone(result.total)
        self.assertFalse(result.truncated)

    def test_total_is_none_without_a_result_set(self):
        payload = load_fixture("wc_matches")
        payload.pop("resultSet")

        def handler(request):
            return httpx.Response(200, json=payload)

        with api_patch(handler):
            self.assertIsNone(fetch_matches(2000).total)

    def test_total_is_coerced_from_int_like_count(self):
        def mutate(payload):
            payload["resultSet"]["count"] = "12"

        with api_patch(serve_fixtures(mutate=mutate)):
            result = fetch_matches(2000)
        self.assertEqual(result.total, 12)
        self.assertFalse(result.truncated)

    def test_403_reports_api_detail(self):
        def handler(request):
            return httpx.Response(
                403, json={"error": "Not available in your subscription"}
            )

        with api_patch(handler), self.assertRaises(FootballDataError) as ctx:
            list_competitions()
        self.assertIn("Not available in your subscription", ctx.exception.message)

    def test_429_reports_reset_time(self):
        def handler(request):
            return httpx.Response(
                429, headers={"X-RequestCounter-Reset": "30"}, json={"error": "Slow down"}
            )

        with api_patch(handler), self.assertRaises(FootballDataError) as ctx:
            list_competitions()
        self.assertIn("Retry in 30 s.", ctx.exception.message)

    def test_404_message(self):
        def handler(request):
            return httpx.Response(404, json={"error": "Not found"})

        with api_patch(handler), self.assertRaises(FootballDataError) as ctx:
            list_competitions()
        self.assertIn("does not know this competition", ctx.exception.message)

    def test_non_json_response(self):
        def handler(request):
            return httpx.Response(200, text="<html>oops</html>")

        with api_patch(handler), self.assertRaises(FootballDataError) as ctx:
            list_competitions()
        self.assertIn("unexpected response", ctx.exception.message)

    def test_network_error(self):
        def handler(request):
            raise httpx.ConnectError("boom", request=request)

        with api_patch(handler), self.assertRaises(FootballDataError) as ctx:
            list_competitions()
        self.assertIn("Could not reach football-data.org", ctx.exception.message)

    def test_failed_competitions_call_is_not_cached(self):
        calls = []

        def handler(request):
            calls.append(request)
            return httpx.Response(403, json={"error": "nope"})

        with api_patch(handler):
            with self.assertRaises(FootballDataError):
                list_competitions()
            with self.assertRaises(FootballDataError):
                list_competitions()
        self.assertEqual(len(calls), 2)


class MatchDraftDefaultsTests(SimpleTestCase):
    def test_defaults(self):
        draft = MatchDraft(external_id=1, home_team="A", away_team="B", kickoff=datetime.now(timezone.utc))
        self.assertEqual(draft.status, "scheduled")
        self.assertEqual(draft.note, "")
        self.assertIsNone(draft.home_penalties)
