import importlib
import os
from unittest.mock import patch

from django.core.exceptions import ImproperlyConfigured
from django.test import SimpleTestCase

from core import settings as settings_module

FOOTBALL_DATA_VARS = [
    "FOOTBALL_DATA_API_KEY",
    "FOOTBALL_DATA_BASE_URL",
    "FOOTBALL_DATA_TIMEOUT",
    "FOOTBALL_DATA_MATCHES_LIMIT",
    "FOOTBALL_DATA_COMPETITIONS_CACHE_TTL",
]


def load_settings(env):
    """Reload core.settings with the given env vars replacing the real ones."""
    with patch.dict(os.environ, env, clear=True):
        return importlib.reload(settings_module)


class FootballDataEnvTests(SimpleTestCase):
    def tearDown(self):
        importlib.reload(settings_module)

    def test_defaults_when_unset(self):
        loaded = load_settings({})
        self.assertEqual(loaded.FOOTBALL_DATA_API_KEY, "")
        self.assertEqual(loaded.FOOTBALL_DATA_BASE_URL, "https://api.football-data.org/v4")
        self.assertEqual(loaded.FOOTBALL_DATA_TIMEOUT, 10.0)
        self.assertEqual(loaded.FOOTBALL_DATA_MATCHES_LIMIT, 500)
        self.assertEqual(loaded.FOOTBALL_DATA_COMPETITIONS_CACHE_TTL, 86400)

    def test_defaults_when_blank(self):
        loaded = load_settings(dict.fromkeys(FOOTBALL_DATA_VARS, ""))
        self.assertEqual(loaded.FOOTBALL_DATA_BASE_URL, "https://api.football-data.org/v4")
        self.assertEqual(loaded.FOOTBALL_DATA_TIMEOUT, 10.0)
        self.assertEqual(loaded.FOOTBALL_DATA_MATCHES_LIMIT, 500)
        self.assertEqual(loaded.FOOTBALL_DATA_COMPETITIONS_CACHE_TTL, 86400)

    def test_env_vars_are_parsed(self):
        loaded = load_settings(
            {
                "FOOTBALL_DATA_API_KEY": "secret",
                "FOOTBALL_DATA_BASE_URL": " http://localhost:9000/v4 ",
                "FOOTBALL_DATA_TIMEOUT": "3.5",
                "FOOTBALL_DATA_MATCHES_LIMIT": "100",
                "FOOTBALL_DATA_COMPETITIONS_CACHE_TTL": "0",
            }
        )
        self.assertEqual(loaded.FOOTBALL_DATA_API_KEY, "secret")
        self.assertEqual(loaded.FOOTBALL_DATA_BASE_URL, "http://localhost:9000/v4")
        self.assertEqual(loaded.FOOTBALL_DATA_TIMEOUT, 3.5)
        self.assertEqual(loaded.FOOTBALL_DATA_MATCHES_LIMIT, 100)
        self.assertEqual(loaded.FOOTBALL_DATA_COMPETITIONS_CACHE_TTL, 0)

    def test_non_numeric_values_fail_startup(self):
        for name in (
            "FOOTBALL_DATA_TIMEOUT",
            "FOOTBALL_DATA_MATCHES_LIMIT",
            "FOOTBALL_DATA_COMPETITIONS_CACHE_TTL",
        ):
            with self.subTest(name=name):
                with self.assertRaisesMessage(ImproperlyConfigured, name):
                    load_settings({name: "soon"})
