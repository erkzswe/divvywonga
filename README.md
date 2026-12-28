# DivvyWonga

A Django-based group trounament betting application.

## Features

- **Group-based betting:** Groups host tournaments; members join tournaments.
- **Match predictions:** Admins create matches; members predict scores before kickoff.
- **Automated scoring:** Results settle points (exact=3, outcome=1); leaderboard updates via tournament participants.

## Quick Start

```bash
# Start the application (migrations and the local dev user are applied automatically)
docker compose up --build

# Access at http://localhost:8000
```

Local development only: Compose sets `DEBUG=True`, and the entrypoint seeds a superuser with
username `test`, password `test`, and email `test@test.com` if the user does not already exist.
`DEBUG` defaults to `False` outside Compose, which disables the seed.

## Development

### Running Tests

```bash
# Run all tests
docker compose exec api uv run python divvywonga/manage.py test

# Run with coverage report
docker compose exec api uv run pytest --cov=divvywonga --cov-report=term-missing
```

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
divvywonga/
├── core/           # Main app with index view
├── users/          # User authentication and group management
├── tournaments/     # Tournaments, matches & predictions (betting)
├── data/           # SQLite database (persisted via Docker volume)
└── manage.py       # Django management script

tests/              # Test suite
├── core/           # Core app tests
├── users/          # Users app tests
├── tournaments/    # Tournaments app tests
└── integration/   # Integration tests
```

## Database

The SQLite database is stored in a Docker volume for persistence. To reset:

```bash
docker compose down -v
docker compose up --build
```
