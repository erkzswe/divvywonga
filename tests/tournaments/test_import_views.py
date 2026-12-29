from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import httpx
from django.contrib.auth.models import User
from django.core.cache import cache
from django.test import Client, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone as dj_timezone

from tournaments.models import (
    TBD_TEAM,
    Match,
    Prediction,
    Tournament,
    TournamentParticipation,
    TournamentSource,
)
from users.models import Group, Membership

from .football_data_mocks import api_patch, failing_api, load_fixture, serve_fixtures

WC_KICKOFF = datetime(2022, 12, 1, 19, 0, tzinfo=timezone.utc)
CONFIGURED = override_settings(FOOTBALL_DATA_API_KEY="testtoken")


def known_team(team_id, name):
    return {"id": team_id, "name": name, "shortName": name, "tla": name[:3].upper(), "crest": None}


def team_now_known(payload):
    for match in payload["matches"]:
        if match["id"] == 391910:
            match["homeTeam"] = known_team(1, "Costa Rica")


def competitions_but_matches_fail(request):
    if request.url.path == "/v4/competitions":
        return httpx.Response(200, json=load_fixture("competitions"))
    return httpx.Response(403, json={"error": "Not available in your subscription"})


class ImportTestCase(TestCase):
    """A group with a football tournament, an admin and a plain member."""

    def setUp(self):
        self.client = Client()
        cache.clear()
        self.admin = User.objects.create_user(
            username="admin", email="admin@example.com", password="adminpass123"
        )
        self.member = User.objects.create_user(
            username="member", email="member@example.com", password="memberpass123"
        )
        self.group = Group.objects.create(name="Test Group")
        Membership.objects.create(user=self.admin, group=self.group, role="admin")
        Membership.objects.create(user=self.member, group=self.group, role="member")
        self.tournament = Tournament.objects.create(
            name="World Cup",
            group=self.group,
            sport_type="football",
            tournament_type="knockout",
            start_date=dj_timezone.now(),
        )
        TournamentParticipation.objects.create(
            user=self.admin, tournament=self.tournament, group=self.group, role="admin"
        )
        TournamentParticipation.objects.create(
            user=self.member, tournament=self.tournament, group=self.group, role="member"
        )

    def tearDown(self):
        cache.clear()

    def _url(self, name, match=None):
        kwargs = {"group_id": self.group.id, "tournament_id": self.tournament.id}
        if match is not None:
            kwargs["match_id"] = match.id
        return reverse(f"tournaments:{name}", kwargs=kwargs)

    def _login_admin(self):
        self.client.force_login(self.admin)

    def _login_member(self):
        self.client.force_login(self.member)

    def _create_source(self):
        return TournamentSource.objects.create(
            tournament=self.tournament,
            competition_id=2000,
            competition_name="FIFA World Cup",
            season=2022,
        )

    def _imported_match(self, external_id, **overrides):
        defaults = {
            "tournament": self.tournament,
            "external_id": external_id,
            "home_team": "Japan",
            "away_team": "Spain",
            "kickoff": WC_KICKOFF,
        }
        defaults.update(overrides)
        return Match.objects.create(**defaults)


@CONFIGURED
class MatchListImportControlsTests(ImportTestCase):
    def test_admin_sees_import_button(self):
        self._login_admin()
        response = self.client.get(self._url("match_list"))
        self.assertContains(response, "Import from football-data.org")
        self.assertContains(response, self._url("import_matches"))
        self.assertNotContains(response, self._url("sync_matches"))

    def test_member_sees_no_import_button(self):
        self._login_member()
        response = self.client.get(self._url("match_list"))
        self.assertNotContains(response, "Import from football-data.org")
        self.assertNotContains(response, self._url("sync_matches"))

    @override_settings(FOOTBALL_DATA_API_KEY="")
    def test_import_button_hidden_without_api_key(self):
        self._login_admin()
        response = self.client.get(self._url("match_list"))
        self.assertNotContains(response, "Import from football-data.org")

    def test_import_button_hidden_for_non_football(self):
        self.tournament.sport_type = "basketball"
        self.tournament.save()
        self._login_admin()
        response = self.client.get(self._url("match_list"))
        self.assertNotContains(response, "Import from football-data.org")

    def test_sync_button_replaces_import_once_sourced(self):
        self._create_source()
        self._login_admin()
        response = self.client.get(self._url("match_list"))
        self.assertContains(response, self._url("sync_matches"))
        self.assertContains(response, "Imported from FIFA World Cup")
        self.assertNotContains(response, "Import from football-data.org")

    @override_settings(FOOTBALL_DATA_API_KEY="")
    def test_sync_button_hidden_without_api_key(self):
        self._create_source()
        self._login_admin()
        response = self.client.get(self._url("match_list"))
        self.assertNotContains(response, self._url("sync_matches"))
        self.assertNotContains(response, "Sync")
        self.assertContains(response, "Imported from FIFA World Cup")

    def test_tbd_match_is_not_predictable(self):
        match = Match.objects.create(
            tournament=self.tournament,
            home_team=TBD_TEAM,
            away_team="Germany",
            kickoff=dj_timezone.now() + timedelta(days=1),
        )
        self._login_member()
        response = self.client.get(self._url("match_list"))
        self.assertContains(response, "Teams not decided yet")
        self.assertNotContains(response, self._url("predict", match))

    def test_finished_match_shows_shootout_score_and_stage(self):
        Match.objects.create(
            tournament=self.tournament,
            home_team="Croatia",
            away_team="Brazil",
            kickoff=WC_KICKOFF,
            status="finished",
            home_score=1,
            away_score=1,
            home_penalties=4,
            away_penalties=2,
            stage="QUARTER_FINALS",
        )
        self._login_member()
        response = self.client.get(self._url("match_list"))
        self.assertContains(response, "(4&ndash;2 pens)")
        self.assertContains(response, "Quarter-finals")


@CONFIGURED
class ImportMatchesViewTests(ImportTestCase):
    def test_get_requires_login(self):
        response = self.client.get(self._url("import_matches"))
        self.assertEqual(response.status_code, 302)

    @patch("tournaments.import_views.messages")
    def test_member_cannot_import(self, mock_messages):
        self._login_member()
        response = self.client.get(self._url("import_matches"))
        self.assertRedirects(
            response,
            reverse(
                "tournaments:tournament_detail",
                kwargs={"group_id": self.group.id, "tournament_id": self.tournament.id},
            ),
        )
        mock_messages.error.assert_called()

    @patch("tournaments.import_views.messages")
    def test_non_football_tournament_refused(self, mock_messages):
        self.tournament.sport_type = "basketball"
        self.tournament.save()
        self._login_admin()
        response = self.client.get(self._url("import_matches"))
        self.assertRedirects(response, self._url("match_list"))
        self.assertIn("football", mock_messages.error.call_args[0][1])

    @override_settings(FOOTBALL_DATA_API_KEY="")
    @patch("tournaments.import_views.messages")
    def test_unconfigured_refused(self, mock_messages):
        self._login_admin()
        response = self.client.get(self._url("import_matches"))
        self.assertRedirects(response, self._url("match_list"))
        self.assertIn("FOOTBALL_DATA_API_KEY", mock_messages.error.call_args[0][1])

    @patch("tournaments.import_views.messages")
    def test_tournament_with_source_is_sent_to_sync(self, mock_messages):
        self._create_source()
        self._login_admin()
        response = self.client.get(self._url("import_matches"))
        self.assertRedirects(response, self._url("match_list"))
        mock_messages.warning.assert_called()

    def test_get_lists_competitions_alphabetically(self):
        self._login_admin()
        with api_patch(serve_fixtures()):
            response = self.client.get(self._url("import_matches"))
        self.assertEqual(response.status_code, 200)
        labels = [label for _, label in response.context["form"].fields["competition"].choices]
        self.assertEqual(
            labels,
            ["FIFA World Cup (World)", "Premier League (England)", "UEFA Champions League (Europe)"],
        )
        self.assertContains(response, "UEFA Champions League (Europe)")

    @patch("tournaments.import_views.messages")
    def test_get_redirects_when_api_fails(self, mock_messages):
        self._login_admin()
        with api_patch(failing_api()):
            response = self.client.get(self._url("import_matches"))
        self.assertRedirects(response, self._url("match_list"))
        self.assertIn("denied access", mock_messages.error.call_args[0][1])

    def test_post_with_unknown_competition_rerenders_form(self):
        self._login_admin()
        with api_patch(serve_fixtures()):
            response = self.client.post(self._url("import_matches"), {"competition": "9999"})
        self.assertEqual(response.status_code, 200)
        self.assertTrue(response.context["form"].errors)

    def test_post_shows_preview(self):
        self._login_admin()
        with api_patch(serve_fixtures()):
            response = self.client.post(self._url("import_matches"), {"competition": "2000"})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "FIFA World Cup (World)")
        self.assertContains(response, "TBD")
        self.assertContains(response, "Germany")
        self.assertContains(response, "Quarter-finals")
        self.assertContains(response, "Finished 2–1")
        self.assertContains(response, "(4–2 pens)")
        self.assertContains(response, "Live, imported as scheduled")
        self.assertContains(response, "Mexico vs Poland finished without a score")
        self.assertContains(response, "Match 391921 skipped")
        self.assertContains(response, 'name="competition" value="2000"')
        self.assertContains(response, self._url("import_confirm"))
        self.assertContains(response, 'value="391911"')
        self.assertNotContains(response, 'value="391921"')
        self.assertEqual(self.tournament.matches.count(), 0)

    def test_preview_marks_existing_matches(self):
        self._imported_match(391911)
        self._imported_match(391910, home_team=TBD_TEAM, away_team="Germany")
        self._login_admin()
        with api_patch(serve_fixtures(mutate=team_now_known)):
            response = self.client.post(self._url("import_matches"), {"competition": "2000"})
        self.assertContains(response, "Imported")
        self.assertContains(response, "Updates TBD slot")
        self.assertEqual(response.context["importable_count"], 10)

    def test_preview_warns_about_truncation(self):
        self._login_admin()

        def mutate(payload):
            payload["resultSet"]["count"] = 999

        with api_patch(serve_fixtures(mutate=mutate)):
            response = self.client.post(self._url("import_matches"), {"competition": "2000"})
        self.assertTrue(response.context["truncated"])
        self.assertEqual(response.context["total"], 999)
        self.assertContains(response, "football-data.org returned only 11 of 999 matches")
        self.assertContains(response, "add any missing fixtures with Add Match")
        self.assertNotContains(response, "Sync")

    @patch("tournaments.import_views.messages")
    def test_post_rerenders_form_when_matches_cannot_be_fetched(self, mock_messages):
        self._login_admin()
        with api_patch(competitions_but_matches_fail):
            response = self.client.post(self._url("import_matches"), {"competition": "2000"})
        self.assertEqual(response.status_code, 200)
        mock_messages.error.assert_called()
        self.assertIsNone(response.context.get("rows"))


@CONFIGURED
class ImportConfirmViewTests(ImportTestCase):
    def test_confirm_requires_login(self):
        response = self.client.post(self._url("import_confirm"), {"competition": "2000"})
        self.assertEqual(response.status_code, 302)

    @patch("tournaments.import_views.messages")
    def test_member_cannot_confirm(self, mock_messages):
        self._login_member()
        response = self.client.post(
            self._url("import_confirm"), {"competition": "2000", "selected": ["391911"]}
        )
        self.assertRedirects(
            response,
            reverse(
                "tournaments:tournament_detail",
                kwargs={"group_id": self.group.id, "tournament_id": self.tournament.id},
            ),
        )
        mock_messages.error.assert_called()
        self.assertEqual(self.tournament.matches.count(), 0)

    @patch("tournaments.import_views.messages")
    def test_confirm_creates_selected_matches_and_source(self, mock_messages):
        self._login_admin()
        with api_patch(serve_fixtures()):
            response = self.client.post(
                self._url("import_confirm"),
                {"competition": "2000", "selected": ["391911", "391912"]},
            )
        self.assertRedirects(response, self._url("match_list"))
        self.assertEqual(self.tournament.matches.count(), 2)
        shootout = Match.objects.get(external_id=391912)
        self.assertEqual(
            (shootout.home_team, shootout.away_team, shootout.stage), ("Croatia", "Brazil", "QUARTER_FINALS")
        )
        self.assertEqual(
            (shootout.home_score, shootout.away_score, shootout.home_penalties, shootout.away_penalties),
            (1, 1, 4, 2),
        )
        source = TournamentSource.objects.get(tournament=self.tournament)
        self.assertEqual(
            (source.provider, source.competition_id, source.competition_name, source.season),
            ("football_data", 2000, "FIFA World Cup", 2022),
        )
        self.assertIsNotNone(source.last_synced_at)
        self.assertIn("2 matches imported", mock_messages.success.call_args[0][1])

    def test_confirm_writes_nothing_when_saving_source_fails(self):
        self._login_admin()
        with api_patch(serve_fixtures()), patch(
            "tournaments.import_views._save_source", side_effect=RuntimeError
        ), self.assertRaises(RuntimeError):
            self.client.post(
                self._url("import_confirm"),
                {"competition": "2000", "selected": ["391911", "391912"]},
            )
        self.assertFalse(self.tournament.matches.filter(external_id__isnull=False).exists())
        self.assertFalse(TournamentSource.objects.exists())

    @patch("tournaments.import_views.messages")
    def test_notes_are_only_reported_for_new_matches(self, mock_messages):
        self._login_admin()
        with api_patch(serve_fixtures()):
            self.client.post(self._url("import_confirm"), {"competition": "2000", "selected": ["391919"]})
            self.assertIn("Mexico vs Poland", mock_messages.warning.call_args[0][1])
            mock_messages.warning.reset_mock()
            self.client.post(self._url("sync_matches"))
            self.assertEqual(Match.objects.get(external_id=391919).status, "scheduled")
        reported = [call.args[1] for call in mock_messages.warning.call_args_list]
        self.assertFalse(any("Mexico vs Poland" in note for note in reported), reported)

    @patch("tournaments.import_views.messages")
    def test_confirm_without_selection_redirects_to_wizard(self, mock_messages):
        self._login_admin()
        with api_patch(serve_fixtures()):
            response = self.client.post(self._url("import_confirm"), {"competition": "2000"})
        self.assertRedirects(response, self._url("import_matches"))
        mock_messages.warning.assert_called()
        self.assertEqual(self.tournament.matches.count(), 0)
        self.assertFalse(TournamentSource.objects.exists())

    @patch("tournaments.import_views.messages")
    def test_confirm_with_unknown_competition_redirects_to_wizard(self, mock_messages):
        self._login_admin()
        with api_patch(serve_fixtures()):
            response = self.client.post(
                self._url("import_confirm"), {"competition": "424242", "selected": ["391911"]}
            )
        self.assertRedirects(response, self._url("import_matches"))
        mock_messages.error.assert_called()
        self.assertEqual(self.tournament.matches.count(), 0)

    @patch("tournaments.import_views.messages")
    def test_confirm_writes_nothing_when_api_fails(self, mock_messages):
        self._login_admin()
        with api_patch(competitions_but_matches_fail):
            response = self.client.post(
                self._url("import_confirm"), {"competition": "2000", "selected": ["391911"]}
            )
        self.assertRedirects(response, self._url("import_matches"))
        mock_messages.error.assert_called()
        self.assertEqual(self.tournament.matches.count(), 0)
        self.assertFalse(TournamentSource.objects.exists())

    @patch("tournaments.import_views.messages")
    def test_tournament_with_source_cannot_import_again(self, mock_messages):
        self._create_source()
        self._login_admin()
        with api_patch(serve_fixtures()):
            response = self.client.post(
                self._url("import_confirm"), {"competition": "2000", "selected": ["391911"]}
            )
        self.assertRedirects(response, self._url("match_list"))
        mock_messages.warning.assert_called()
        self.assertEqual(self.tournament.matches.count(), 0)

    @patch("tournaments.import_views.messages")
    def test_non_football_tournament_refused(self, mock_messages):
        self.tournament.sport_type = "tennis"
        self.tournament.save()
        self._login_admin()
        response = self.client.post(self._url("import_confirm"), {"competition": "2000"})
        self.assertRedirects(response, self._url("match_list"))
        mock_messages.error.assert_called()


@CONFIGURED
class SyncMatchesViewTests(ImportTestCase):
    def test_sync_requires_login(self):
        response = self.client.post(self._url("sync_matches"))
        self.assertEqual(response.status_code, 302)

    @patch("tournaments.import_views.messages")
    def test_member_cannot_sync(self, mock_messages):
        self._create_source()
        self._login_member()
        response = self.client.post(self._url("sync_matches"))
        self.assertRedirects(
            response,
            reverse(
                "tournaments:tournament_detail",
                kwargs={"group_id": self.group.id, "tournament_id": self.tournament.id},
            ),
        )
        mock_messages.error.assert_called()
        self.assertEqual(self.tournament.matches.count(), 0)

    @patch("tournaments.import_views.messages")
    def test_sync_without_source_refused(self, mock_messages):
        self._login_admin()
        response = self.client.post(self._url("sync_matches"))
        self.assertRedirects(response, self._url("match_list"))
        mock_messages.error.assert_called()

    @patch("tournaments.import_views.messages")
    def test_sync_adds_fills_and_refreshes_without_touching_results(self, mock_messages):
        source = self._create_source()
        source.last_synced_at = dj_timezone.now() - timedelta(days=1)
        source.save()
        synced_before = source.last_synced_at

        manual_result = self._imported_match(
            391911, home_team="Japan", status="finished", home_score=5, away_score=5
        )
        self._imported_match(391910, home_team=TBD_TEAM, away_team="Germany")
        final = self._imported_match(
            391915,
            home_team=TBD_TEAM,
            away_team=TBD_TEAM,
            kickoff=datetime(2022, 12, 18, 15, 0, tzinfo=timezone.utc),
        )
        manual = Match.objects.create(
            tournament=self.tournament, home_team="Manual FC", away_team="Other FC", kickoff=WC_KICKOFF
        )

        def mutate(payload):
            team_now_known(payload)
            for match in payload["matches"]:
                if match["id"] == 391915:
                    match["utcDate"] = "2022-12-18T16:00:00Z"
                    match["homeTeam"] = known_team(762, "Argentina")
                    match["awayTeam"] = known_team(773, "France")

        self._login_admin()
        with api_patch(serve_fixtures(mutate=mutate)):
            response = self.client.post(self._url("sync_matches"))

        self.assertRedirects(response, self._url("match_list"))
        self.assertEqual(self.tournament.matches.count(), 4 + 8)
        self.assertEqual(Match.objects.get(external_id=391910).home_team, "Costa Rica")
        final.refresh_from_db()
        self.assertEqual((final.home_team, final.away_team), ("Argentina", "France"))
        self.assertEqual(final.kickoff, datetime(2022, 12, 18, 16, 0, tzinfo=timezone.utc))
        self.assertEqual((final.status, final.home_score), ("scheduled", None))
        manual_result.refresh_from_db()
        self.assertEqual((manual_result.status, manual_result.home_score), ("finished", 5))
        manual.refresh_from_db()
        self.assertEqual((manual.home_team, manual.external_id), ("Manual FC", None))
        source.refresh_from_db()
        self.assertGreater(source.last_synced_at, synced_before)
        text = mock_messages.success.call_args[0][1]
        self.assertIn("8 matches added", text)
        self.assertIn("2 TBD slots filled", text)

    @patch("tournaments.import_views.messages")
    def test_sync_with_nothing_to_do_says_so(self, mock_messages):
        self._create_source()
        self._login_admin()
        with api_patch(serve_fixtures()):
            self.client.post(self._url("sync_matches"))
            mock_messages.success.reset_mock()
            response = self.client.post(self._url("sync_matches"))
        self.assertRedirects(response, self._url("match_list"))
        mock_messages.success.assert_not_called()
        self.assertIn("already up to date", mock_messages.info.call_args[0][1])
        self.assertEqual(self.tournament.matches.count(), 11)

    @patch("tournaments.import_views.messages")
    def test_sync_uses_stored_season(self, mock_messages):
        source = self._create_source()
        source.season = 1998
        source.save()
        requests = []
        self._login_admin()
        with api_patch(serve_fixtures(requests)):
            self.client.post(self._url("sync_matches"))
        self.assertEqual(requests[0].url.params["season"], "1998")

    @patch("tournaments.import_views.messages")
    def test_sync_writes_nothing_when_api_fails(self, mock_messages):
        self._create_source()
        self._imported_match(391911, home_team=TBD_TEAM)
        self._login_admin()
        with api_patch(competitions_but_matches_fail):
            response = self.client.post(self._url("sync_matches"))
        self.assertRedirects(response, self._url("match_list"))
        mock_messages.error.assert_called()
        self.assertEqual(Match.objects.get(external_id=391911).home_team, TBD_TEAM)
        self.assertEqual(self.tournament.matches.count(), 1)


@CONFIGURED
class SetMatchResultPenaltiesTests(ImportTestCase):
    def _post(self, data):
        self._login_admin()
        return self.client.post(self._url("set_match_result", self.match), data)

    def setUp(self):
        super().setUp()
        self.match = Match.objects.create(
            tournament=self.tournament, home_team="Alpha", away_team="Beta", kickoff=WC_KICKOFF
        )

    @patch("tournaments.views.messages")
    def test_shootout_score_is_saved_for_finished_match(self, mock_messages):
        response = self._post(
            {"home_score": 1, "away_score": 1, "status": "finished", "home_penalties": 4, "away_penalties": 3}
        )
        self.assertRedirects(response, self._url("match_list"))
        self.match.refresh_from_db()
        self.assertEqual((self.match.home_penalties, self.match.away_penalties), (4, 3))
        mock_messages.success.assert_called()

    @patch("tournaments.views.messages")
    def test_single_shootout_score_is_rejected(self, mock_messages):
        response = self._post(
            {"home_score": 1, "away_score": 1, "status": "finished", "home_penalties": 4}
        )
        self.assertRedirects(response, self._url("match_list"))
        self.match.refresh_from_db()
        self.assertEqual(self.match.status, "scheduled")
        self.assertIsNone(self.match.home_penalties)
        self.assertIn("shootout", mock_messages.error.call_args[0][1])

    @patch("tournaments.views.messages")
    def test_shootout_score_on_scheduled_match_is_rejected(self, mock_messages):
        response = self._post({"status": "scheduled", "home_penalties": 4, "away_penalties": 3})
        self.assertRedirects(response, self._url("match_list"))
        self.match.refresh_from_db()
        self.assertIsNone(self.match.home_penalties)
        mock_messages.error.assert_called()


class PredictTbdMatchTests(ImportTestCase):
    def setUp(self):
        super().setUp()
        self.match = Match.objects.create(
            tournament=self.tournament,
            home_team=TBD_TEAM,
            away_team="Germany",
            kickoff=dj_timezone.now() + timedelta(days=1),
        )

    @patch("tournaments.views.messages")
    def test_tbd_match_refuses_prediction_form(self, mock_messages):
        self._login_member()
        response = self.client.get(self._url("predict", self.match))
        self.assertRedirects(response, self._url("match_list"))
        self.assertIn("not decided", mock_messages.warning.call_args[0][1])

    @patch("tournaments.views.messages")
    def test_tbd_match_refuses_prediction_post(self, mock_messages):
        self._login_member()
        response = self.client.post(
            self._url("predict", self.match), {"predicted_home_score": 1, "predicted_away_score": 0}
        )
        self.assertRedirects(response, self._url("match_list"))
        self.assertFalse(Prediction.objects.exists())
