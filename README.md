# DivvyWonga

A Django-based group tournament betting application.

## Features

- **Group-based betting:** Groups host tournaments; members join tournaments.
- **Match predictions:** Admins create matches; members predict scores before kickoff.
- **Automated scoring:** Results settle points (exact=3, outcome=1); leaderboard updates via tournament participants.
- **Match import:** Pull fixtures and results from football-data.org into a tournament, then keep them in sync.

## Quick Start

```bash
# One-time: keep secrets outside the repo (never create a .env inside it)
mkdir -p ~/.config/divvywonga && cp .env.example ~/.config/divvywonga/env

# Start the application (migrations and the local dev user are applied automatically)
docker compose --env-file ~/.config/divvywonga/env up --build

# Access at http://localhost:8000
```

Local development only: Compose defaults `DEBUG` to `True`, and the entrypoint seeds a superuser with
username `test`, password `test`, and email `test@test.com` if the user does not already exist.
`DEBUG` defaults to `False` outside Compose, which disables the seed.

## Configuration

Every setting is an environment variable with a safe default. `.env.example` is the template you copy
to `~/.config/divvywonga/env` and edit locally; [AGENTS.md](AGENTS.md) has the full table. Match import
from [football-data.org](https://www.football-data.org/) stays hidden until `FOOTBALL_DATA_API_KEY` is set.

## Development

### Running Tests

pytest is the only test runner — `manage.py test` is not used (the suite relies on pytest fixtures).

```bash
# Run all tests
docker compose exec api uv run pytest

# Run a subset
docker compose exec api uv run pytest tests/tournaments -q

# Run with coverage report
docker compose exec api uv run pytest --cov=divvywonga --cov-report=term-missing
```

Outside Docker, use the canonical commands in [AGENTS.md](AGENTS.md#commands).

### Test Coverage Report

```bash
# Generate HTML coverage report
docker compose exec api uv run pytest --cov=divvywonga --cov-report=html

# View report in browser (from host)
open htmlcov/index.html
```

### Code Quality

```bash
# Run linter
docker compose exec api uv run ruff check

# Run linter with auto-fix
docker compose exec api uv run ruff check --fix
```

## Project Structure

```
divvywonga/              # Django project root (manage.py lives here)
├── core/                # Homepage, navigation, settings
├── users/               # Authentication and group management
├── tournaments/         # Tournaments, matches, predictions & match import (betting)
├── divvywonga/          # URL routing, WSGI/ASGI
└── manage.py

tests/                   # pytest suite (configured in pytest.ini)
├── core/                # Homepage, auth and group views; settings env vars
├── users/               # Fixtures only (no tests yet)
├── tournaments/         # Betting, import and the football-data.org client
└── integration/
```

## Database

The SQLite database (`DATABASE_PATH`, default `/app/data/db.sqlite3`) lives in the container in a
Docker volume for persistence. To reset:

```bash
docker compose down -v
docker compose --env-file ~/.config/divvywonga/env up --build
```
