"""Shared test settings.

Test database URLs come from TEST_DATABASE_URL (crm_owner) and
TEST_APP_DATABASE_URL (crm_app): first from the shell, then from the project
.env file. They must point at the scratch database wh_finder_test. Tests never
fall back to DATABASE_URL or DATABASE_ADMIN_URL, and refuse to start if a
TEST_ URL names any other database.
"""
import os
from pathlib import Path

import pytest
from alembic.config import Config
from dotenv import load_dotenv
from sqlalchemy.engine import make_url

PROJECT_ROOT = Path(__file__).resolve().parents[1]
TEST_DATABASE_NAME = "wh_finder_test"

# Explicit path, so loading never depends on the current folder or import order.
# Values already set in the shell win over .env.
load_dotenv(PROJECT_ROOT / ".env")


def require_test_database(variable_name: str, database_url: str | None) -> str | None:
    """Return the URL unchanged, or stop pytest if it names a non-test database."""
    if not database_url:
        return None
    database_name = make_url(database_url).database
    if database_name != TEST_DATABASE_NAME:
        raise pytest.UsageError(
            f"{variable_name} points at database '{database_name}'. "
            f"Tests only run against '{TEST_DATABASE_NAME}'; fix {variable_name} in .env or the shell."
        )
    return database_url


TEST_DATABASE_URL = require_test_database("TEST_DATABASE_URL", os.environ.get("TEST_DATABASE_URL"))
needs_database = pytest.mark.skipif(
    not TEST_DATABASE_URL, reason=f"TEST_DATABASE_URL not set (crm_owner URL of {TEST_DATABASE_NAME})"
)

# crm_app login for the same scratch database, used to test what the app may do.
TEST_APP_DATABASE_URL = require_test_database(
    "TEST_APP_DATABASE_URL", os.environ.get("TEST_APP_DATABASE_URL")
)
needs_app_database = pytest.mark.skipif(
    not (TEST_DATABASE_URL and TEST_APP_DATABASE_URL),
    reason="TEST_DATABASE_URL and TEST_APP_DATABASE_URL (crm_app) not both set",
)


def alembic_config() -> Config:
    config = Config(str(PROJECT_ROOT / "alembic.ini"))
    config.attributes["url"] = TEST_DATABASE_URL
    return config


def pytest_report_header(config):
    database_urls = {"migrations": TEST_DATABASE_URL, "app": TEST_APP_DATABASE_URL}
    described = [
        f"{role}={make_url(database_url).username}@{make_url(database_url).database}"
        if database_url
        else f"{role}=not set"
        for role, database_url in database_urls.items()
    ]
    return "test databases: " + ", ".join(described)
