from django.test import TestCase
from django.utils import timezone

from tournaments.forms import MatchResultForm
from tournaments.models import Match, Tournament
from users.models import Group


class MatchResultFormTests(TestCase):
    def setUp(self):
        self.tournament = Tournament.objects.create(
            name="World Cup",
            group=Group.objects.create(name="Test Group"),
            start_date=timezone.now(),
        )
        self.match = Match.objects.create(
            tournament=self.tournament,
            home_team="Alpha",
            away_team="Beta",
            kickoff=timezone.now() + timezone.timedelta(days=1),
        )

    def _form(self, **data):
        payload = {
            "home_score": "",
            "away_score": "",
            "status": "scheduled",
            "home_penalties": "",
            "away_penalties": "",
        }
        payload.update(data)
        return MatchResultForm(payload, instance=self.match)

    def assertSingleError(self, form, message):
        self.assertFalse(form.is_valid())
        self.assertEqual(len(form.non_field_errors()), 1)
        self.assertEqual(form.non_field_errors(), [message])

    def test_finished_without_scores_has_single_error(self):
        form = self._form(status="finished")
        self.assertSingleError(
            form, "Finished matches must have both home and away scores set."
        )

    def test_scores_on_scheduled_match_has_single_error(self):
        form = self._form(home_score=1, away_score=1)
        self.assertSingleError(form, "Only finished matches can have scores set.")

    def test_single_shootout_score_has_single_error(self):
        form = self._form(
            home_score=1, away_score=1, status="finished", home_penalties=4
        )
        self.assertSingleError(
            form, "Penalty shootout scores must have both home and away values."
        )

    def test_shootout_scores_on_scheduled_match_have_single_error(self):
        form = self._form(home_penalties=4, away_penalties=2)
        self.assertSingleError(
            form, "Only finished matches can have penalty shootout scores."
        )

    def test_finished_with_scores_and_shootout_is_valid_and_saves(self):
        form = self._form(
            home_score=1,
            away_score=1,
            status="finished",
            home_penalties=4,
            away_penalties=2,
        )
        self.assertTrue(form.is_valid())
        form.save()
        self.match.refresh_from_db()
        self.assertEqual(self.match.home_penalties, 4)
        self.assertEqual(self.match.away_penalties, 2)

    def test_scheduled_with_everything_empty_is_valid(self):
        form = self._form()
        self.assertTrue(form.is_valid())
