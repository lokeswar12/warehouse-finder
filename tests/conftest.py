import os
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config

TEST_DATABASE_URL = os.environ.get("TEST_DATABASE_URL")
needs_database = pytest.mark.skipif(
    not TEST_DATABASE_URL, reason="TEST_DATABASE_URL not set (crm_owner URL of a scratch wh_finder)"
)


def alembic_config() -> Config:
    config = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
    config.attributes["url"] = TEST_DATABASE_URL
    return config

# crm_app login for the same scratch database, used to test what the app may do.
TEST_APP_DATABASE_URL = os.environ.get("TEST_APP_DATABASE_URL")
needs_app_database = pytest.mark.skipif(
    not (TEST_DATABASE_URL and TEST_APP_DATABASE_URL),
    reason="TEST_DATABASE_URL and TEST_APP_DATABASE_URL (crm_app) not both set",
)
