"""Provider-agnostic logic for importing external matches into a tournament."""
from dataclasses import dataclass, field
from datetime import datetime

from django.db import IntegrityError, transaction

from .models import Match, is_tbd_team


@dataclass
class MatchDraft:
    """A match as supplied by an import provider, before it is persisted."""

    external_id: int
    home_team: str
    away_team: str
    kickoff: datetime
    status: str = "scheduled"
    provider_status: str = ""
    home_score: int | None = None
    away_score: int | None = None
    home_penalties: int | None = None
    away_penalties: int | None = None
    stage: str | None = None
    matchday: int | None = None
    note: str = ""


@dataclass
class ImportSummary:
    """Counts of what apply_drafts changed."""

    created: int = 0
    filled_tbd: int = 0
    updated_kickoff: int = 0
    skipped: int = 0
    created_ids: set = field(default_factory=set)

    @property
    def changed(self):
        return bool(self.created or self.filled_tbd or self.updated_kickoff)

    def describe(self, created_verb="imported"):
        parts = []
        if self.created:
            parts.append(f"{_plural(self.created, 'match')} {created_verb}")
        if self.filled_tbd:
            parts.append(f"{_plural(self.filled_tbd, 'TBD slot')} filled")
        if self.updated_kickoff:
            parts.append(f"{_plural(self.updated_kickoff, 'kickoff')} updated")
        return " · ".join(parts)


_IRREGULAR_PLURALS = {"match": "matches"}


def _plural(count, noun):
    if count == 1:
        return f"{count} {noun}"
    return f"{count} {_IRREGULAR_PLURALS.get(noun, noun + 's')}"


def _fills_side(current_team, draft_team):
    return is_tbd_team(current_team) and not is_tbd_team(draft_team)


def fills_tbd(match, draft):
    """True if the draft names a team where the match still has a TBD placeholder."""
    return _fills_side(match.home_team, draft.home_team) or _fills_side(
        match.away_team, draft.away_team
    )


def apply_drafts(tournament, drafts):
    """Idempotently apply provider drafts to a tournament.

    Unknown external ids are created from their draft. For an existing match a
    "TBD" team is filled once the provider knows it and the kickoff is refreshed
    when it changed; status and scores of existing matches are never modified.
    A draft that collides on (tournament, external_id) is skipped.
    """
    drafts = list(drafts)
    summary = ImportSummary()

    with transaction.atomic():
        existing = {
            match.external_id: match
            for match in tournament.matches.filter(
                external_id__in=[draft.external_id for draft in drafts]
            )
        }

        for draft in drafts:
            match = existing.get(draft.external_id)
            if match is None:
                try:
                    with transaction.atomic():
                        Match.objects.create(
                            tournament=tournament,
                            external_id=draft.external_id,
                            home_team=draft.home_team,
                            away_team=draft.away_team,
                            kickoff=draft.kickoff,
                            status=draft.status,
                            home_score=draft.home_score,
                            away_score=draft.away_score,
                            home_penalties=draft.home_penalties,
                            away_penalties=draft.away_penalties,
                            stage=draft.stage,
                            matchday=draft.matchday,
                        )
                except IntegrityError:
                    summary.skipped += 1
                    continue
                summary.created += 1
                summary.created_ids.add(draft.external_id)
                continue

            filled = False
            if _fills_side(match.home_team, draft.home_team):
                match.home_team = draft.home_team
                filled = True
            if _fills_side(match.away_team, draft.away_team):
                match.away_team = draft.away_team
                filled = True

            kickoff_changed = match.kickoff != draft.kickoff
            if kickoff_changed:
                match.kickoff = draft.kickoff
                summary.updated_kickoff += 1
            if filled:
                summary.filled_tbd += 1

            if filled or kickoff_changed:
                match.save(update_fields=["home_team", "away_team", "kickoff"])
            else:
                summary.skipped += 1

    return summary
