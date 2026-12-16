"""
Application configuration.

This module is the single place that decides:

- **which database** the application uses (PostgreSQL in production,
  SQLite for development and tests),
- **which environment** the application runs in, and
- **which date format** is used everywhere in the application.

The configuration is read from environment variables. A small ``.env``
file in the project root is also supported for local development; real
credentials must never be committed to Git (``.env`` is ignored).
"""

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError

from app.core.exceptions import ConfigurationError

#: The one date format used everywhere: ``2024-01-31`` (ISO 8601).
DATE_FORMAT = "%Y-%m-%d"

#: Name of the default SQLite database file, stored inside ``data/``.
DEFAULT_DATABASE_FILENAME = "it_asset_management.db"

#: Environment variable that holds the full SQLAlchemy database URL.
DATABASE_URL_ENVIRONMENT_VARIABLE = "DATABASE_URL"

#: Environment variable that selects development/testing/production.
ENVIRONMENT_VARIABLE = "APP_ENV"

#: Old (Milestone 01) variable for the SQLite file path. It is still
#: supported so existing local setups keep working.
LEGACY_DATABASE_PATH_VARIABLE = "IT_ASSET_MANAGEMENT_DB"

#: Environments the application understands.
DEVELOPMENT_ENVIRONMENT = "development"
TESTING_ENVIRONMENT = "testing"
PRODUCTION_ENVIRONMENT = "production"
ALLOWED_ENVIRONMENTS = (
    DEVELOPMENT_ENVIRONMENT,
    TESTING_ENVIRONMENT,
    PRODUCTION_ENVIRONMENT,
)

#: The environment used when ``APP_ENV`` is not set.
DEFAULT_ENVIRONMENT = DEVELOPMENT_ENVIRONMENT


@dataclass(frozen=True)
class AppConfig:
    """Small configuration object that travels through the application.

    Attributes:
        database_url: SQLAlchemy URL, for example
            ``sqlite:///C:/project/data/it_asset_management.db`` or
            ``postgresql+psycopg://user:password@host/database``.
        environment: ``development``, ``testing`` or ``production``.
    """

    database_url: str
    environment: str = DEFAULT_ENVIRONMENT

    @property
    def is_production(self) -> bool:
        """Return ``True`` when the application runs in production."""
        return self.environment == PRODUCTION_ENVIRONMENT

    @property
    def database_backend(self) -> Optional[str]:
        """Return the SQLAlchemy backend name, or ``None`` for an invalid URL."""
        try:
            return make_url(self.database_url).get_backend_name()
        except (ArgumentError, ValueError):
            # An invalid URL is reported by Database.__init__ with a
            # clearer message when a connection is first opened.
            return None

    @property
    def is_sqlite(self) -> bool:
        """Return ``True`` when the configured database is SQLite."""
        return self.database_backend == "sqlite"

    @property
    def is_postgresql(self) -> bool:
        """Return ``True`` when the configured database is PostgreSQL."""
        return self.database_backend == "postgresql"

    def __repr__(self) -> str:
        """Hide the database password when a config object is printed.

        Printing a configuration object is common during debugging. The
        SQLAlchemy URL helper replaces the password with ``***`` so that
        credentials do not end up in logs.
        """
        try:
            safe_url = make_url(self.database_url).render_as_string(
                hide_password=True
            )
        except (ArgumentError, ValueError):
            safe_url = "<invalid database URL>"
        return (
            f"AppConfig(environment={self.environment!r}, "
            f"database_url={safe_url!r})"
        )


def default_database_path() -> Path:
    """Return the default SQLite file path inside ``<project>/data/``.

    The project root is calculated from this file's location
    (``app/core/config.py`` is three folders below the project root), so
    the path is correct no matter which working directory the program is
    started from.
    """
    project_root = Path(__file__).resolve().parents[2]
    return project_root / "data" / DEFAULT_DATABASE_FILENAME


def sqlite_url(database_path: Path) -> str:
    """Build a SQLAlchemy URL for a SQLite file path."""
    return "sqlite:///" + Path(database_path).as_posix()


def _load_dotenv_file(path: Path) -> None:
    """Load simple ``KEY=value`` lines from ``.env`` if the file exists.

    Existing environment variables always win; the file is only a
    convenience for local development. The parser deliberately supports
    only the simple format the project documents:

    - one ``KEY=value`` pair per line,
    - blank lines and lines starting with ``#`` are ignored,
    - optional single or double quotes around the value are removed.
    """
    if not path.is_file():
        return

    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue

        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
            value = value[1:-1]

        # setdefault keeps a real process environment variable stronger
        # than a value written in the local .env file.
        if key:
            os.environ.setdefault(key, value)


def load_config() -> AppConfig:
    """Return the active configuration from environment variables.

    Resolution order for the database:

    1. ``DATABASE_URL`` (recommended, required in production),
    2. legacy ``IT_ASSET_MANAGEMENT_DB`` SQLite path,
    3. the default SQLite file in ``data/``.

    Production is protected: a production configuration that would use
    anything other than PostgreSQL raises ``ConfigurationError`` instead
    of silently running the central application on a local file or an
    unsupported database backend.
    """
    project_root = Path(__file__).resolve().parents[2]
    _load_dotenv_file(project_root / ".env")

    environment = os.environ.get(
        ENVIRONMENT_VARIABLE, DEFAULT_ENVIRONMENT
    ).strip().lower()
    if environment not in ALLOWED_ENVIRONMENTS:
        raise ConfigurationError(
            f"APP_ENV must be one of: {', '.join(ALLOWED_ENVIRONMENTS)} "
            f"(got: {environment!r})."
        )

    database_url = os.environ.get(DATABASE_URL_ENVIRONMENT_VARIABLE, "").strip()
    if not database_url:
        legacy_path = os.environ.get(LEGACY_DATABASE_PATH_VARIABLE, "").strip()
        database_path = Path(legacy_path) if legacy_path else default_database_path()
        database_url = sqlite_url(database_path)

    config = AppConfig(database_url=database_url, environment=environment)

    if config.is_production and not config.is_postgresql:
        raise ConfigurationError(
            "Production requires PostgreSQL. Set DATABASE_URL to a "
            "postgresql+psycopg:// URL; SQLite and other database "
            "backends are only allowed for development and tests."
        )

    return config
