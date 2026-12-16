"""Tests for environment-based configuration."""

import os
import unittest
from unittest.mock import patch

from app.core.config import (
    AppConfig,
    load_config,
    sqlite_url,
)
from app.core.exceptions import ConfigurationError


class LoadConfigTests(unittest.TestCase):
    """Tests for load_config(); no real database connection is opened."""

    def load_with_environment(self, **values):
        """Call load_config with an isolated environment and no .env file."""
        with patch.dict(os.environ, values, clear=True):
            with patch("app.core.config._load_dotenv_file"):
                return load_config()

    def test_default_is_development_sqlite(self):
        config = self.load_with_environment()
        self.assertEqual(config.environment, "development")
        self.assertTrue(config.is_sqlite)
        self.assertFalse(config.is_postgresql)
        self.assertFalse(config.is_production)
        self.assertIn("it_asset_management.db", config.database_url)

    def test_legacy_sqlite_path_variable_is_supported(self):
        config = self.load_with_environment(
            IT_ASSET_MANAGEMENT_DB="C:/temp/custom.db"
        )
        self.assertTrue(config.is_sqlite)
        self.assertIn("C:/temp/custom.db", config.database_url)

    def test_database_url_takes_precedence(self):
        config = self.load_with_environment(
            DATABASE_URL="postgresql+psycopg://user:pass@localhost/testdb",
            IT_ASSET_MANAGEMENT_DB="C:/temp/custom.db",
        )
        self.assertFalse(config.is_sqlite)
        self.assertEqual(config.environment, "development")

    def test_production_without_database_url_is_rejected(self):
        with self.assertRaises(ConfigurationError):
            self.load_with_environment(APP_ENV="production")

    def test_production_with_sqlite_is_rejected(self):
        with self.assertRaises(ConfigurationError):
            self.load_with_environment(
                APP_ENV="production",
                DATABASE_URL="sqlite:///C:/temp/production.db",
            )

    def test_production_with_non_postgresql_backend_is_rejected(self):
        with self.assertRaises(ConfigurationError):
            self.load_with_environment(
                APP_ENV="production",
                DATABASE_URL="mysql://user:pass@db.example.com/app",
            )

    def test_production_with_invalid_database_url_is_rejected(self):
        with self.assertRaises(ConfigurationError):
            self.load_with_environment(
                APP_ENV="production", DATABASE_URL="not-a-database-url"
            )

    def test_production_with_postgresql_is_accepted(self):
        config = self.load_with_environment(
            APP_ENV="production",
            DATABASE_URL="postgresql+psycopg://user:pass@db.example.com/app",
        )
        self.assertTrue(config.is_production)
        self.assertFalse(config.is_sqlite)
        self.assertTrue(config.is_postgresql)

    def test_unknown_environment_is_rejected(self):
        with self.assertRaises(ConfigurationError):
            self.load_with_environment(APP_ENV="staging")

    def test_app_config_repr_hides_the_password(self):
        config = AppConfig(
            database_url="postgresql+psycopg://user:top-secret@host/db"
        )
        shown = repr(config)
        self.assertNotIn("top-secret", shown)
        self.assertIn("***", shown)

    def test_sqlite_url_uses_a_posix_path(self):
        from pathlib import Path

        url = sqlite_url(Path("C:/data/app.db"))
        self.assertEqual(url, "sqlite:///C:/data/app.db")


if __name__ == "__main__":
    unittest.main()
