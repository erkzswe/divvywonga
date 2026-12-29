#!/bin/sh
set -e

uv run python /app/divvywonga/manage.py migrate
uv run python /app/divvywonga/manage.py seed_test_user

exec "$@"
