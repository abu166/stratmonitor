import os
import subprocess
import sys

from django.conf import settings
from django.test import SimpleTestCase


class StartupSettingsTests(SimpleTestCase):
    def load_settings(self, **overrides):
        env = {key: value for key, value in os.environ.items() if key not in {"DEBUG", "SECRET_KEY"}}
        return subprocess.run(
            [sys.executable, "-c", (
                "from unittest.mock import patch\n"
                "with patch('config.env.load_env'):\n"
                "    from config import settings\n"
                "    print(settings.DEBUG)\n"
            )],
            cwd=settings.BASE_DIR, env=env | overrides, capture_output=True, text=True, check=False,
        )

    def test_debug_requires_opt_in(self):
        result = self.load_settings(SECRET_KEY="012345abcdefghijKLMNOPQRSTUVWXYZ!@#$%^&*()qrstuvwxyz")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "False")
        result = self.load_settings(DEBUG="True", SECRET_KEY="change-me")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), "True")

    def test_production_rejects_missing_and_placeholder_secrets(self):
        for env in ({}, {"SECRET_KEY": ""}, {"SECRET_KEY": "replace-with-generated-django-secret-key"},
                    {"SECRET_KEY": "Django-Insecure-abcdefghijklmnopqrstuvwxyz0123456789!"},
                    {"SECRET_KEY": "CHANGE_ME_before_production_abcdefghijklmnopqrstuvwxyz0123456789!"},
                    {"SECRET_KEY": "production-change_me-abcdefghijklmnopqrstuvwxyz0123456789!"}):
            with self.subTest(env=env):
                result = self.load_settings(DEBUG="False", **env)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("ImproperlyConfigured", result.stderr)
                self.assertIn("SECRET_KEY", result.stderr)
