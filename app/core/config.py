"""
Application configuration.

This module is the single place that decides:

- **where** the SQLite database file lives (so the location is never
  hardcoded across the project), and
- **which** date format is used everywhere in the application.

If the database location ever needs to change, you change it here (or set
the `IT_ASSET_MANAGEMENT_DB` environment variable) and the whole
application follows. No other module is allowed to invent its own paths.

Only the Python standard library is used.
"""

import os
from dataclasses import dataclass
from pathlib import Path

#: The one date format used everywhere: ``2024-01-31`` (ISO 8601).
#: Validators import this constant instead of writing their own format.
DATE_FORMAT = "%Y-%m-%d"

#: Name of the SQLite database file, stored inside the ``data/`` folder.
DEFAULT_DATABASE_FILENAME = "it_asset_management.db"

#: Optional environment variable that can override the database location.
ENVIRONMENT_VARIABLE_NAME = "IT_ASSET_MANAGEMENT_DB"


@dataclass(frozen=True)
class AppConfig:
    """Small configuration object that travels through the application.

    Attributes:
        database_path: Absolute path of the SQLite database file.
    """

    database_path: Path


def default_config() -> AppConfig:
    """Return the default configuration of the application.

    The database file lives in ``<project root>/data/``. The project root is
    calculated from this file's location (``app/core/config.py`` is three
    folders below the project root), so the path is correct no matter which
    working directory the program is started from.
    """
    project_root = Path(__file__).resolve().parents[2]
    database_path = project_root / "data" / DEFAULT_DATABASE_FILENAME
    return AppConfig(database_path=database_path)


def load_config() -> AppConfig:
    """Return the active configuration.

    Takes the default configuration, unless the environment variable
    ``IT_ASSET_MANAGEMENT_DB`` is set with a custom database path.
    Tests never use this function; they pass their own temporary paths.
    """
    override = os.environ.get(ENVIRONMENT_VARIABLE_NAME)
    if override:
        return AppConfig(database_path=Path(override))
    return default_config()
