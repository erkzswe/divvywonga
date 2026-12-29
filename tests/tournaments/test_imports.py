from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from django.core.exceptions import ValidationError
from django.test import TestCase
from django.utils import timezone as dj_timezone

from tournaments.imports import MatchDraft, apply_drafts, fills_tbd
from tournaments.models import TBD_TEAM, Match, Tournament
from users.models import Group

KICKOFF = datetime(2026, 6, 1, 18, 0, tzinfo=timezone.utc)
LATER = KICKOFF + timedelta(hours=3)


def draft(external_id, home="Alpha", away="Beta", kickoff=KICKOFF, **overrides):
    defaults = {
        "external_id": external_id,
        "home_team": home,
        "away_team": away,
        "kickoff": kickoff,
    }
    defaults.update(overrides)
    return MatchDraft(**defaults)


class ApplyDraftsTests(TestCase):
    def setUp(self):
        self.tournament = Tournament.objects.create(
            name="World Cup", group=Group.objects.create(name="G"), start_date=dj_timezone.now()
        )

    def test_creates_matches_with_all_draft_fields(self):
        summary = apply_drafts(
            self.tournament,
            [
                draft(1),
                draft(
                    2,
                    kickoff=LATER,
                    status="finished",
                    home_score=1,
                    away_score=1,
                    home_penalties=4,
                    away_penalties=3,
                    stage="QUARTER_FINALS",
                    matchday=None,
                ),
            ],
        )
        self.assertEqual(summary.created, 2)
        self.assertEqual(summary.created_ids, {1, 2})
        match = Match.objects.get(tournament=self.tournament, external_id=2)
        self.assertEqual((match.home_team, match.away_team), ("Alpha", "Beta"))
        self.assertEqual(match.kickoff, LATER)
        self.assertEqual(match.status, "finished")
        self.assertEqual((match.home_score, match.away_score), (1, 1))
        self.assertEqual((match.home_penalties, match.away_penalties), (4, 3))
        self.assertEqual(match.stage, "QUARTER_FINALS")
        self.assertIsNone(match.matchday)

    def test_duplicate_external_id_in_one_batch_is_skipped(self):
        summary = apply_drafts(self.tournament, [draft(1), draft(1)])
        self.assertEqual((summary.created, summary.skipped), (1, 1))
        self.assertEqual(summary.created_ids, {1})
        self.assertEqual(self.tournament.matches.count(), 1)

    def test_colliding_draft_does_not_stop_neighbouring_drafts(self):
        summary = apply_drafts(
            self.tournament, [draft(2), draft(1), draft(1), draft(3)]
        )
        self.assertEqual((summary.created, summary.skipped), (3, 1))
        self.assertEqual(summary.created_ids, {1, 2, 3})
        self.assertEqual(self.tournament.matches.filter(external_id=1).count(), 1)
        self.assertEqual(self.tournament.matches.count(), 3)

    def test_other_errors_while_creating_still_propagate(self):
        with patch.object(Match.objects, "create", side_effect=ValueError), self.assertRaises(ValueError):
            apply_drafts(self.tournament, [draft(1)])
        self.assertFalse(self.tournament.matches.exists())

    def test_existing_match_with_known_teams_is_left_alone(self):
        Match.objects.create(
            tournament=self.tournament, external_id=1, home_team="Alpha", away_team="Beta", kickoff=KICKOFF
        )
        summary = apply_drafts(
            self.tournament,
            [draft(1, status="finished", home_score=7, away_score=0, home_penalties=9, away_penalties=8)],
        )
        match = Match.objects.get(external_id=1)
        self.assertEqual((summary.created, summary.skipped), (0, 1))
        self.assertEqual(match.status, "scheduled")
        self.assertIsNone(match.home_score)
        self.assertIsNone(match.home_penalties)

    def test_manual_results_survive_sync(self):
        Match.objects.create(
            tournament=self.tournament,
            external_id=1,
            home_team="Alpha",
            away_team="Beta",
            kickoff=KICKOFF,
            status="finished",
            home_score=5,
            away_score=5,
        )
        apply_drafts(self.tournament, [draft(1, status="finished", home_score=2, away_score=0)])
        match = Match.objects.get(external_id=1)
        self.assertEqual((match.status, match.home_score, match.away_score), ("finished", 5, 5))

    def test_fills_tbd_sides_once_known(self):
        Match.objects.create(
            tournament=self.tournament, external_id=1, home_team=TBD_TEAM, away_team="Beta", kickoff=KICKOFF
        )
        Match.objects.create(
            tournament=self.tournament, external_id=2, home_team=TBD_TEAM, away_team="tbd", kickoff=KICKOFF
        )
        summary = apply_drafts(self.tournament, [draft(1, home="Alpha"), draft(2, home="Gamma", away="Delta")])
        self.assertEqual(summary.filled_tbd, 2)
        self.assertEqual(Match.objects.get(external_id=1).home_team, "Alpha")
        self.assertEqual(Match.objects.get(external_id=2).away_team, "Delta")
        self.assertEqual(Match.objects.get(external_id=2).home_team, "Gamma")

    def test_known_team_is_never_overwritten(self):
        Match.objects.create(
            tournament=self.tournament, external_id=1, home_team="Alpha", away_team="Beta", kickoff=KICKOFF
        )
        apply_drafts(self.tournament, [draft(1, home="Gamma", away=TBD_TEAM)])
        match = Match.objects.get(external_id=1)
        self.assertEqual((match.home_team, match.away_team), ("Alpha", "Beta"))

    def test_still_tbd_in_provider_is_left_tbd(self):
        Match.objects.create(
            tournament=self.tournament, external_id=1, home_team=TBD_TEAM, away_team="Beta", kickoff=KICKOFF
        )
        summary = apply_drafts(self.tournament, [draft(1, home=TBD_TEAM)])
        self.assertEqual((summary.filled_tbd, summary.skipped), (0, 1))
        self.assertEqual(Match.objects.get(external_id=1).home_team, TBD_TEAM)

    def test_refreshes_kickoff_only(self):
        Match.objects.create(
            tournament=self.tournament, external_id=1, home_team="Alpha", away_team="Beta", kickoff=KICKOFF
        )
        summary = apply_drafts(self.tournament, [draft(1, kickoff=LATER, home="Other", status="finished", home_score=1)])
        match = Match.objects.get(external_id=1)
        self.assertEqual(summary.updated_kickoff, 1)
        self.assertEqual(match.kickoff, LATER)
        self.assertEqual((match.home_team, match.status), ("Alpha", "scheduled"))

    def test_fill_and_kickoff_counted_together(self):
        Match.objects.create(
            tournament=self.tournament, external_id=1, home_team=TBD_TEAM, away_team="Beta", kickoff=KICKOFF
        )
        summary = apply_drafts(self.tournament, [draft(1, home="Alpha", kickoff=LATER)])
        self.assertEqual((summary.filled_tbd, summary.updated_kickoff, summary.skipped), (1, 1, 0))

    def test_same_tournament_only(self):
        other = Tournament.objects.create(
            name="Other", group=self.tournament.group, start_date=dj_timezone.now()
        )
        Match.objects.create(tournament=other, external_id=1, home_team="Zeta", away_team="Eta", kickoff=KICKOFF)
        summary = apply_drafts(self.tournament, [draft(1)])
        self.assertEqual(summary.created, 1)
        self.assertEqual(Match.objects.filter(external_id=1).count(), 2)

    def test_matches_without_external_id_are_untouched(self):
        Match.objects.create(tournament=self.tournament, home_team="Alpha", away_team="Beta", kickoff=KICKOFF)
        summary = apply_drafts(self.tournament, [draft(1, kickoff=LATER)])
        self.assertEqual(summary.created, 1)
        self.assertEqual(self.tournament.matches.filter(kickoff=KICKOFF).count(), 1)

    def test_empty_drafts(self):
        summary = apply_drafts(self.tournament, [])
        self.assertFalse(summary.changed)
        self.assertEqual(summary.describe(), "")

    def test_describe(self):
        summary = apply_drafts(self.tournament, [draft(1), draft(2)])
        summary.filled_tbd = 1
        summary.updated_kickoff = 1
        self.assertEqual(summary.describe(), "2 matches imported · 1 TBD slot filled · 1 kickoff updated")
        self.assertEqual(summary.describe("added"), "2 matches added · 1 TBD slot filled · 1 kickoff updated")

    def test_describe_singular(self):
        summary = apply_drafts(self.tournament, [draft(1)])
        self.assertEqual(summary.describe(), "1 match imported")

    def test_fills_tbd_helper(self):
        match = Match(home_team=TBD_TEAM, away_team="Beta")
        self.assertTrue(fills_tbd(match, draft(1, home="Alpha")))
        self.assertFalse(fills_tbd(match, draft(1, home=TBD_TEAM)))
        self.assertFalse(fills_tbd(Match(home_team="Alpha", away_team="Beta"), draft(1)))


class MatchTbdAndPenaltiesTests(TestCase):
    def test_is_predictable_false_for_tbd_teams(self):
        match = Match(home_team=" tbd ", away_team="Beta", kickoff=dj_timezone.now() + timedelta(days=1))
        self.assertTrue(match.has_tbd_teams())
        self.assertFalse(match.is_predictable())

    def test_is_predictable_true_for_known_teams(self):
        match = Match(home_team="Alpha", away_team="Beta", kickoff=dj_timezone.now() + timedelta(days=1))
        self.assertTrue(match.is_predictable())

    def test_clean_rejects_single_penalty_score(self):
        match = Match(
            home_team="Alpha", away_team="Beta", kickoff=KICKOFF,
            status="finished", home_score=1, away_score=1, home_penalties=4,
        )
        with self.assertRaises(ValidationError):
            match.clean()

    def test_clean_rejects_penalties_on_unfinished_match(self):
        match = Match(
            home_team="Alpha", away_team="Beta", kickoff=KICKOFF, home_penalties=4, away_penalties=3
        )
        with self.assertRaises(ValidationError):
            match.clean()

    def test_clean_accepts_penalty_shootout(self):
        match = Match(
            home_team="Alpha", away_team="Beta", kickoff=KICKOFF,
            status="finished", home_score=1, away_score=1, home_penalties=4, away_penalties=3,
        )
        match.clean()
        self.assertEqual(match.get_outcome(), "draw")
