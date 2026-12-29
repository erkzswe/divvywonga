# DivvyWonga - AI Coding Agent Instructions

You are an expert Python software engineer with extensive web development experience working on DivvyWonga, a match betting application.

## Tech Stack

- **Framework:** Django 5.2.4
- **Python:** 3.13
- **Database:** SQLite3 (configurable via `DATABASE_PATH` env var)
- **Frontend:** Bootstrap 5 (Bootswatch "morph" theme), Bootstrap Icons
- **Forms:** Django Crispy Forms with Bootstrap 5 template pack
- **Rich Text:** django-tinymce
- **Testing:** pytest, pytest-django, pytest-cov
- **Linting:** ruff (`E4`, `E7`, `E9`, `F`, `I`; first-party modules = `core`, `users`, `tournaments`, `tests`)
- **HTTP client:** httpx (sync `Client`; football-data.org integration)
- **Dependencies:** managed by uv (`uv add <pkg>` updates `pyproject.toml` + `uv.lock`; Docker builds with `uv sync --locked`)

## Project Structure

```
divvywonga/                      # Django project root (manage.py lives here)
├── core/                        # Core app (homepage, nav) + Django settings
│   ├── settings.py              # All configuration (module: core.settings)
│   ├── views.py                 # Index view
│   ├── templatetags/            # Custom template tags (ascii_art.py)
│   ├── templates/core/          # Templates
│   │   ├── base.html            # Base template
│   │   ├── index.html           # Homepage
│   │   ├── nav.html             # Navigation
│   │   └── components/          # Reusable partials
│   └── static/css/              # Custom CSS
├── divvywonga/                  # Project package
│   ├── urls.py                  # Root URL routing (includes users.urls, tournaments.urls, tinymce.urls)
│   ├── wsgi.py                  # WSGI application
│   └── asgi.py                  # ASGI application
├── users/                       # Users & groups app
│   ├── models.py                # Group, Membership models
│   ├── views.py                 # All group views
│   ├── forms.py                 # User forms
│   ├── urls.py                  # User URL patterns
│   ├── templates/users/         # User templates
│   └── management/commands/seed_test_user.py  # Dev-only `test` superuser (DEBUG only)
├── tournaments/                 # Tournaments app (app_name = "tournaments")
│   ├── models.py                # Tournament, TournamentParticipation, Match, Prediction, TournamentSource models
│   ├── views.py                 # Tournament views
│   ├── import_views.py          # Import wizard (pick → preview → confirm) & sync views
│   ├── forms.py                 # Tournament create/invite, match, competition-select forms
│   ├── urls.py                  # Namespaced URL patterns (tournaments:*)
│   ├── services.py              # Betting/scoring logic (score_prediction, settle_match)
│   ├── imports.py               # Provider-agnostic import: MatchDraft, apply_drafts (idempotent)
│   ├── football_data.py         # football-data.org v4 client + API-match → MatchDraft mapping
│   └── templates/tournaments/   # Tournament templates
├── conftest.py                  # pytest bootstrap (DJANGO_SETTINGS_MODULE + sys.path; mirrors pytest.ini)
└── manage.py
tests/                           # External test suite (pytest, not in-app tests)
├── conftest.py
├── core/                        # test_views.py (index, auth, group views), test_settings.py (env-var parsing)
├── users/                       # conftest fixtures only (no tests yet)
├── tournaments/                 # tests/tournaments/ (fixtures/football_data/*.json, football_data_mocks.py)
└── integration/                 # tests/integration/
pytest.ini                       # testpaths=tests, pythonpath=divvywonga,
                                 # DJANGO_SETTINGS_MODULE=core.settings
Dockerfile                       # python:3.13-slim + uv (`uv sync --locked`)
entrypoint.sh                    # runs migrate + seed_test_user, then the CMD
docker-compose.yaml              # env passthrough (${VAR:-}), db_data volume on /app/data
.env.example                     # Template for ~/.config/divvywonga/env (tracked, no real secrets)
opencode.json                    # Agent permission denies (secrets, docker compose config/inspect, env/printenv)
```

- Settings module is `divvywonga/core/settings.py` (imported as `core.settings`).
- Tests live in the top-level `tests/` directory (pytest). The old in-app
  `tests.py` / `tests/` dirs are no longer used.
- Env vars: each falls back to its default when unset or blank; Compose passes every one through as `${VAR:-}`.

  | Variable | Default | Notes |
  |----------|---------|-------|
  | `DEBUG` | `False` (`True` in compose) | `1`/`true`/`yes`; also gates the dev-user seed |
  | `SECRET_KEY` | committed dev-only key | |
  | `ALLOWED_HOSTS` | `[]` | comma-separated |
  | `DATABASE_PATH` | `/app/data/db.sqlite3` | set a local file for non-Docker `manage.py` |
  | `FOOTBALL_DATA_API_KEY` | `""` | football-data.org key; empty disables match import |
  | `FOOTBALL_DATA_BASE_URL` | `https://api.football-data.org/v4` | |
  | `FOOTBALL_DATA_TIMEOUT` | `10.0` s | non-numeric → `ImproperlyConfigured` at startup |
  | `FOOTBALL_DATA_MATCHES_LIMIT` | `500` | non-numeric → `ImproperlyConfigured` at startup |
  | `FOOTBALL_DATA_COMPETITIONS_CACHE_TTL` | `86400` s | non-numeric → `ImproperlyConfigured` at startup |

  - Parse them in `core/settings.py` with the strip-or-default pattern (`_env_number` for numerics).
  - App code reads them via `settings.*` at call time, never as module constants, so `override_settings` works in tests.
  - Adding or changing one is a five-file change: `core/settings.py`, `docker-compose.yaml`, `.env.example`, this file, `tests/core/test_settings.py`.
  - Secrets never live in the repo: keep them in `~/.config/divvywonga/env` (copy `.env.example` there) and start with `docker compose --env-file ~/.config/divvywonga/env up`.

## Commands

Run all tests (canonical, from repo root):
```bash
source .venv/bin/activate && python -m pytest
```

Run a subset of tests:
```bash
source .venv/bin/activate && python -m pytest tests/tournaments -q
```
Note: `python manage.py test ...` is not used — pytest is the only test runner.

Run linter:
```bash
source .venv/bin/activate && ruff check
```

Run Django system check:
```bash
cd divvywonga && source ../.venv/bin/activate && python manage.py check
```

Make migrations and check for drift (models live under `divvywonga/`):
```bash
cd divvywonga && source ../.venv/bin/activate && python manage.py makemigrations
cd divvywonga && source ../.venv/bin/activate && DATABASE_PATH=/tmp/divvywonga.sqlite3 python manage.py migrate
cd divvywonga && source ../.venv/bin/activate && python manage.py makemigrations --check --dry-run
```
- `--check --dry-run` is the no-drift guard: run it after any model change and commit the generated migrations together with it.
- `entrypoint.sh` runs `migrate` then `seed_test_user` on every container start; never ship a database file.
- Outside Docker, `manage.py` commands that touch the database need `DATABASE_PATH=<local file>` — the default `/app/data/db.sqlite3` does not exist locally.

## Code Conventions

### Python
- Use Django class-based views (`View`, `TemplateView`, `CreateView`, etc.)
- Always use `LoginRequiredMixin` for views requiring authentication
- Use `select_related()` for foreign key queries to avoid N+1 problems
- Import order: stdlib → third-party (Django included) → first-party → local, enforced by ruff's `I` rule
- No network I/O inside `transaction.atomic()` — fetch first, then write in one transaction
- External-service failures: raise a domain error carrying a user-safe message (`FootballDataError`), log the technical detail, write nothing

### Templates
- Use `{% load static %}` in templates that need static files
- Custom template tags go in `core/templatetags/`
- Template partials go in `core/templates/core/components/`
- Bootstrap 5 classes for styling

### Models (users/models.py)
- **Group:** name (globally unique), description, is_active, created_at, updated_at
- **Membership:** user (FK), group (FK), points (0-10000), joined_at, is_active, role (admin/moderator/member)
- Access user groups via `request.user.membership_set.select_related("group")`

### Models (tournaments/models.py)
- **Tournament:** name, description, group (FK, related_name="tournaments"), sport_type, tournament_type, start_date, end_date, is_active, created_at, updated_at; unique together name+group
- **TournamentParticipation:** user (FK), tournament (FK), group (FK), points (0-10000), joined_at, is_active, role (admin/moderator/member/predictor); unique together user+tournament
- **Match:** tournament (FK, related_name="matches"), home_team, away_team, kickoff, home_score/away_score (nullable), home_penalties/away_penalties (nullable, shootout tally), status (scheduled/finished/cancelled), external_id (provider match id; unique with tournament), stage, matchday (nullable), created_at/updated_at; `clean()` enforces scores iff finished and shootout scores both-or-neither and only when finished; `is_predictable()` returns True if scheduled, kickoff not passed and neither team is the `TBD_TEAM` placeholder; `has_tbd_teams()`; `get_outcome()` returns home/draw/away or None. Shootout scores never affect the outcome.
- **Prediction:** user (FK), match (FK, related_name="predictions"), tournament (FK, denormalized), predicted_home_score, predicted_away_score, points_awarded, created_at/updated_at; unique together (user, match).
- **TournamentSource:** tournament (OneToOne, related_name="source"), provider ("football_data"), competition_id, competition_name, season (starting year), last_synced_at. At most one source per tournament.
- Access tournaments via `group.tournaments` and participants via `tournament.tournamentparticipation_set`

### Tournaments
- Permission pattern: views check group-role OR tournament-role (e.g. group admin/moderator OR tournament admin/moderator), with superuser bypass (`request.user.is_superuser`)
- Creating a tournament also creates the creator's `TournamentParticipation` with `role="admin"` in the same transaction
- Tournament invites require the invitee to already be an active member of the group; non-members are skipped with a warning
- **Betting:** scoring lives in `tournaments/services.py` (score_prediction: exact=3, outcome=1; settle_match: idempotent delta-based, called when a match result is set to finished); predictions lock at kickoff (`Match.is_predictable()`); PredictView requires active TournamentParticipation.
- **Importing matches:**
  - Flow: a moderator picks a competition (current season) → preview with checkboxes → confirm re-fetches, applies the selected ids and saves the `TournamentSource` in one transaction. Once a `TournamentSource` exists the wizard is replaced by a **Sync** button, which applies its drafts and updates `last_synced_at` in one transaction.
  - Seam: `football_data.py` owns everything provider-specific (auth header, `limit` from `FOOTBALL_DATA_MATCHES_LIMIT`, status mapping, 90-minute score via `score.regularTime`, TBD = `homeTeam.id is None` → `"TBD"`); `imports.apply_drafts()` is provider-agnostic — a new provider is a module of its own that maps to `MatchDraft`.
  - Idempotency: a new `external_id` is created; an existing match only gets a still-`TBD` side filled and its `kickoff` refreshed; status and scores are never touched; a (tournament, external_id) collision is skipped.
  - Guards: group-or-tournament moderator, `sport_type="football"`, `FOOTBALL_DATA_API_KEY` set.
  - Failures: the HTTP call always happens outside any transaction; API errors raise `FootballDataError` with a user-safe message and write nothing.

### URL Naming
| URL | Name |
|-----|------|
| `/` | index |
| `/login/` | login |
| `/logout/` | logout |
| `/register/` | register |
| `/admin/` | admin (Django admin) |
| `/groups/` | groups |
| `/groups/create/` | create_group |
| `/groups/<id>/` | group_detail |
| `/groups/<id>/delete/` | delete_group |
| `/groups/<id>/leave/` | leave_group |
| `/groups/<id>/invite/` | invite_to_group |
| `/groups/<id>/tournaments/` | tournaments:group_tournaments |
| `/groups/<id>/tournaments/create/` | tournaments:create_tournament |
| `/groups/<id>/tournaments/<id>/` | tournaments:tournament_detail |
| `/groups/<id>/tournaments/<id>/delete/` | tournaments:delete_tournament |
| `/groups/<id>/tournaments/<id>/leave/` | tournaments:leave_tournament |
| `/groups/<id>/tournaments/<id>/invite/` | tournaments:invite_to_tournament |
| `/groups/<id>/tournaments/<id>/matches/` | tournaments:match_list |
| `/groups/<id>/tournaments/<id>/matches/create/` | tournaments:create_match |
| `/groups/<id>/tournaments/<id>/matches/import/` | tournaments:import_matches (GET pick competition, POST preview) |
| `/groups/<id>/tournaments/<id>/matches/import/confirm/` | tournaments:import_confirm (POST) |
| `/groups/<id>/tournaments/<id>/matches/sync/` | tournaments:sync_matches (POST) |
| `/groups/<id>/tournaments/<id>/matches/<mid>/result/` | tournaments:set_match_result |
| `/groups/<id>/tournaments/<id>/matches/<mid>/predict/` | tournaments:predict |

## Three-Tier Boundaries

### Always Do
- Run `python manage.py check` after modifying settings or URLs, and `makemigrations --check --dry-run` after model changes
- Run tests after any model, view, or template changes
- Use `select_related()` on foreign key queries
- Use `LoginRequiredMixin` for authenticated views
- Use `{% load static %}` in templates that reference static files
- Run `ruff check` before committing

### Ask First
- Modifying `settings.py` configuration
- Adding new dependencies to `pyproject.toml`
- Changing URL patterns
- Modifying authentication flow
- Database schema changes (model modifications)
- Editing `opencode.json` permissions
- Changing `Dockerfile` / `docker-compose.yaml` / `entrypoint.sh`

### Never Do
- Commit secrets, API keys, or credentials to the repository (exception: the local-dev-only `test`/`test` seed superuser created by `seed_test_user` when `DEBUG=True`, enabled in `docker-compose.yaml`)
- Read or print secrets: `.env*` files other than `.env.example`, anything under `~/.config/divvywonga/`, `docker compose config`, `docker inspect`, or `env`/`printenv` output. Local secrets live outside the repo (see Env vars); `opencode.json` denies these to agents.
- Modify the `.venv/` directory
- Delete test files or modify test assertions
- Hardcode database paths outside of environment variables
- Modify the `db.sqlite3` file directly

## Code Examples

### Correct: View with user groups query
```python
class Index(LoginRequiredMixin, View):
    def get(self, request):
        user_groups = (
            request.user.membership_set
            .select_related("group")
            .filter(is_active=True)
            .order_by("-joined_at")
        )
        return render(request, "core/index.html", {"user_groups": user_groups})
```

### Wrong: Missing select_related (N+1 query)
```python
def get(self, request):
    user_groups = request.user.membership_set.filter(is_active=True)
    return render(request, "core/index.html", {"user_groups": user_groups})
```

### Correct: read settings at call time (so `override_settings` works)
```python
def _client():
    return httpx.Client(
        base_url=settings.FOOTBALL_DATA_BASE_URL,
        timeout=settings.FOOTBALL_DATA_TIMEOUT,
    )
```

### Wrong: module constant frozen at import time
```python
BASE_URL = settings.FOOTBALL_DATA_BASE_URL
```

### Correct: Template with static files
```django
{% extends 'core/base.html' %}
{% load static %}
{% load ascii_art %}

{% block content %}
<link rel="stylesheet" href="{% static 'css/homepage.css' %}">
{% endblock %}
```

### Wrong: Missing load static
```django
{% extends 'core/base.html' %}
<link rel="stylesheet" href="{% static 'css/homepage.css' %}">
```

## Testing Guidelines

- All view tests must login the user first when using `LoginRequiredMixin`
- Use `assertContains(response, ...)` for template content
- Test both authenticated and anonymous access patterns
- Group-related tests need both admin and member users
- Never hit football-data.org in tests: wrap the call in `with api_patch(handler):` (`tests/tournaments/football_data_mocks.py` routes `httpx.Client` through `httpx.MockTransport`; `serve_fixtures()` answers from `tests/tournaments/fixtures/football_data/*.json`). Use `@override_settings(FOOTBALL_DATA_API_KEY="testtoken")` and call `cache.clear()` in setUp/tearDown — the competitions list is cached (default 24h, `FOOTBALL_DATA_COMPETITIONS_CACHE_TTL`).
- Settings/env-var tests live in `tests/core/test_settings.py`: reload `core.settings` under `patch.dict(os.environ, {...}, clear=True)`, assert on the reloaded module, and `importlib.reload` it again in `tearDown` so later tests see the real environment (`SimpleTestCase`)

## Git Workflow

- Use conventional commits: `feat:`, `fix:`, `docs:`, `refactor:`, `test:`
- Example: `feat: add user profile page`
- Always run tests before pushing
- Never commit to main directly

## Maintenance

Update this file when:
- New dependencies are added
- URL patterns change
- Directory structure changes
- New conventions are established
- Environment variables are added or changed (all five places above move together)
- `opencode.json` permissions change (keep the Never-Do list in sync)
