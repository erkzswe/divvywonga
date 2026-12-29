from dataclasses import dataclass

from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views import View

from users.models import Group

from . import football_data
from .football_data import FootballDataError
from .forms import CompetitionSelectForm
from .imports import MatchDraft, apply_drafts, fills_tbd
from .models import Match, Tournament, TournamentSource
from .views import _user_is_tournament_moderator


@dataclass
class PreviewRow:
    draft: MatchDraft
    label: str
    status_label: str
    existing: Match | None
    will_fill: bool

    @property
    def locked(self):
        return self.existing is not None and not self.will_fill

    @property
    def badge_class(self):
        if self.draft.status == "finished":
            return "bg-success"
        if self.draft.status == "cancelled":
            return "bg-warning text-dark"
        return "bg-secondary"


def _match_list_redirect(group, tournament):
    return redirect(
        "tournaments:match_list", group_id=group.id, tournament_id=tournament.id
    )


def _import_redirect(request, group, tournament):
    """Redirect response when matches may not be imported here, else None."""
    if not _user_is_tournament_moderator(request.user, group, tournament):
        messages.error(request, "You don't have permission to import matches.")
        return redirect(
            "tournaments:tournament_detail",
            group_id=group.id,
            tournament_id=tournament.id,
        )
    if tournament.sport_type != "football":
        messages.error(request, "Matches can only be imported into football tournaments.")
        return _match_list_redirect(group, tournament)
    if not football_data.is_configured():
        messages.error(
            request, "Match import is not configured: FOOTBALL_DATA_API_KEY is unset."
        )
        return _match_list_redirect(group, tournament)
    return None


def _wizard_redirect(request, group, tournament):
    """Import wizard guard: a tournament imports from at most one competition."""
    error = _import_redirect(request, group, tournament)
    if error is not None:
        return error
    if TournamentSource.objects.filter(tournament=tournament).exists():
        messages.warning(
            request, "This tournament already imports from a competition. Use Sync."
        )
        return _match_list_redirect(group, tournament)
    return None


def _competitions(request, group, tournament):
    """(competitions, None), or (None, redirect) when the API is unavailable."""
    try:
        return football_data.list_competitions(), None
    except FootballDataError as exc:
        messages.error(request, exc.message)
        return None, _match_list_redirect(group, tournament)


def _draft_status_label(draft):
    if draft.status == "finished":
        label = f"Finished {draft.home_score}–{draft.away_score}"
        if draft.home_penalties is not None:
            label += f" ({draft.home_penalties}–{draft.away_penalties} pens)"
        return label
    if draft.status == "cancelled":
        return "Cancelled"
    return football_data.scheduled_status_label(draft.provider_status)


def _build_preview_rows(tournament, drafts):
    existing = {
        match.external_id: match
        for match in tournament.matches.filter(
            external_id__in=[draft.external_id for draft in drafts]
        )
    }
    return [
        PreviewRow(
            draft=draft,
            label=football_data.round_label(draft.stage, draft.matchday),
            status_label=_draft_status_label(draft),
            existing=existing.get(draft.external_id),
            will_fill=draft.external_id in existing
            and fills_tbd(existing[draft.external_id], draft),
        )
        for draft in drafts
    ]


def _selected_ids(request):
    return {int(value) for value in request.POST.getlist("selected") if value.isdigit()}


def _save_source(tournament, competition, season):
    TournamentSource.objects.update_or_create(
        tournament=tournament,
        defaults={
            "provider": TournamentSource.PROVIDER_FOOTBALL_DATA,
            "competition_id": competition["id"],
            "competition_name": competition.get("name")
            or f'Competition {competition["id"]}',
            "season": season,
            "last_synced_at": timezone.now(),
        },
    )


def _flash_summary(request, summary, created_verb):
    if summary.changed:
        messages.success(request, summary.describe(created_verb) + ".")
    else:
        messages.info(request, "Everything is already up to date.")


def _flash_notes(request, notes):
    for note in notes:
        messages.warning(request, note)


def _created_notes(drafts, summary):
    return [
        draft.note
        for draft in drafts
        if draft.note and draft.external_id in summary.created_ids
    ]


class ImportMatchesView(LoginRequiredMixin, View):
    """Pick a competition (GET) and preview its current-season matches (POST)."""

    def get(self, request, group_id, tournament_id):
        group = get_object_or_404(Group, id=group_id)
        tournament = get_object_or_404(Tournament, id=tournament_id, group=group)

        error = _wizard_redirect(request, group, tournament)
        if error is not None:
            return error

        competitions, error = _competitions(request, group, tournament)
        if error is not None:
            return error

        form = CompetitionSelectForm(competitions)
        return self._render_form(request, group, tournament, form)

    def post(self, request, group_id, tournament_id):
        group = get_object_or_404(Group, id=group_id)
        tournament = get_object_or_404(Tournament, id=tournament_id, group=group)

        error = _wizard_redirect(request, group, tournament)
        if error is not None:
            return error

        competitions, error = _competitions(request, group, tournament)
        if error is not None:
            return error

        form = CompetitionSelectForm(competitions, request.POST)
        if not form.is_valid():
            return self._render_form(request, group, tournament, form)

        competition = form.selected_competition()
        try:
            result = football_data.fetch_matches(competition["id"])
        except FootballDataError as exc:
            messages.error(request, exc.message)
            return self._render_form(request, group, tournament, form)

        drafts, notes = football_data.build_drafts(result.matches)
        rows = _build_preview_rows(tournament, drafts)
        context = {
            "group": group,
            "tournament": tournament,
            "competition": competition,
            "competition_label": football_data.competition_label(competition),
            "rows": rows,
            "notes": notes,
            "truncated": result.truncated,
            "total": result.total,
            "importable_count": sum(1 for row in rows if not row.locked),
        }
        return render(request, "tournaments/import_preview.html", context)

    def _render_form(self, request, group, tournament, form):
        return render(
            request,
            "tournaments/import_matches.html",
            {"form": form, "group": group, "tournament": tournament},
        )


class ImportConfirmView(LoginRequiredMixin, View):
    """Create the matches selected on the import preview (POST only)."""

    def post(self, request, group_id, tournament_id):
        group = get_object_or_404(Group, id=group_id)
        tournament = get_object_or_404(Tournament, id=tournament_id, group=group)

        error = _wizard_redirect(request, group, tournament)
        if error is not None:
            return error

        competitions, error = _competitions(request, group, tournament)
        if error is not None:
            return error

        competition = next(
            (
                c
                for c in competitions
                if str(c["id"]) == request.POST.get("competition")
            ),
            None,
        )
        if competition is None:
            messages.error(request, "Unknown competition. Pick one from the list.")
            return redirect(
                "tournaments:import_matches",
                group_id=group.id,
                tournament_id=tournament.id,
            )

        try:
            result = football_data.fetch_matches(competition["id"])
        except FootballDataError as exc:
            messages.error(request, exc.message)
            return redirect(
                "tournaments:import_matches",
                group_id=group.id,
                tournament_id=tournament.id,
            )

        drafts, notes = football_data.build_drafts(result.matches)
        selected = _selected_ids(request)
        chosen = [draft for draft in drafts if draft.external_id in selected]
        if not chosen:
            messages.warning(request, "No matches selected.")
            return redirect(
                "tournaments:import_matches",
                group_id=group.id,
                tournament_id=tournament.id,
            )

        with transaction.atomic():
            summary = apply_drafts(tournament, chosen)
            _save_source(tournament, competition, result.season)
        _flash_summary(request, summary, "imported")
        _flash_notes(request, notes + _created_notes(chosen, summary))
        return _match_list_redirect(group, tournament)


class SyncMatchesView(LoginRequiredMixin, View):
    """Pull new matches, fill TBD slots and refresh kickoffs (POST only)."""

    def post(self, request, group_id, tournament_id):
        group = get_object_or_404(Group, id=group_id)
        tournament = get_object_or_404(Tournament, id=tournament_id, group=group)

        error = _import_redirect(request, group, tournament)
        if error is not None:
            return error

        source = TournamentSource.objects.filter(tournament=tournament).first()
        if source is None:
            messages.error(
                request, "This tournament does not import from a competition."
            )
            return _match_list_redirect(group, tournament)

        try:
            result = football_data.fetch_matches(source.competition_id, source.season)
        except FootballDataError as exc:
            messages.error(request, exc.message)
            return _match_list_redirect(group, tournament)

        drafts, notes = football_data.build_drafts(result.matches)
        with transaction.atomic():
            summary = apply_drafts(tournament, drafts)
            source.last_synced_at = timezone.now()
            source.save(update_fields=["last_synced_at"])
        _flash_summary(request, summary, "added")
        _flash_notes(request, notes + _created_notes(drafts, summary))
        return _match_list_redirect(group, tournament)
