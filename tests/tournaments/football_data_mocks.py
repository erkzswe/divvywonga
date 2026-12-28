"""Helpers for faking the football-data.org API in tests (no network)."""
import json
from functools import partial
from pathlib import Path
from unittest.mock import patch

import httpx

FIXTURES = Path(__file__).parent / "fixtures" / "football_data"


def load_fixture(name):
    return json.loads((FIXTURES / f"{name}.json").read_text())


def api_patch(handler):
    """Serve football-data.org requests through httpx.MockTransport(handler)."""
    transport = httpx.MockTransport(handler)
    return patch(
        "tournaments.football_data.httpx.Client",
        partial(httpx.Client, transport=transport),
    )


def serve_fixtures(requests_log=None, mutate=None, status=None):
    """Handler answering with the saved fixtures; mutate(payload) touches match payloads."""

    def handler(request):
        if requests_log is not None:
            requests_log.append(request)
        if request.url.path == "/v4/competitions":
            payload = load_fixture("competitions")
        elif request.url.path == "/v4/competitions/2000/matches":
            payload = load_fixture("wc_matches")
            if mutate is not None:
                mutate(payload)
        elif request.url.path == "/v4/competitions/2021/matches":
            payload = load_fixture("pl_matches")
            if mutate is not None:
                mutate(payload)
        else:
            return httpx.Response(404, json={"error": "Not found"})
        return httpx.Response(status or 200, json=payload)

    return handler


def failing_api(status=403, error="Not available in your subscription"):
    """Handler answering every request with an API error."""

    def handler(request):
        return httpx.Response(status, json={"error": error})

    return handler
