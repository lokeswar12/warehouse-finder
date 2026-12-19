"""Tests refuse to touch any database except wh_finder_test."""
import os
import subprocess
import sys

import pytest

from tests.conftest import PROJECT_ROOT, require_test_database

REAL_DATABASE_URL = "postgresql+psycopg://crm_owner:CHANGE_ME@localhost:5432/wh_finder"
SCRATCH_DATABASE_URL = "postgresql+psycopg://crm_owner:CHANGE_ME@localhost:5432/wh_finder_test"


def test_guard_rejects_real_database():
    with pytest.raises(pytest.UsageError, match="wh_finder"):
        require_test_database("TEST_DATABASE_URL", REAL_DATABASE_URL)


def test_guard_accepts_scratch_database():
    assert require_test_database("TEST_DATABASE_URL", SCRATCH_DATABASE_URL) == SCRATCH_DATABASE_URL


@pytest.mark.parametrize("variable_name", ["TEST_DATABASE_URL", "TEST_APP_DATABASE_URL"])
def test_pytest_refuses_to_start_when_test_url_points_at_real_database(variable_name):
    # A shell value wins over .env, so this simulates a misconfigured .env without editing it.
    environment = os.environ | {variable_name: REAL_DATABASE_URL}
    result = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "tests/test_code_style.py"],
        cwd=PROJECT_ROOT,
        env=environment,
        capture_output=True,
        text=True,
        timeout=120,
    )
    combined_output = result.stdout + result.stderr
    assert result.returncode == pytest.ExitCode.USAGE_ERROR, combined_output
    assert f"{variable_name} points at database 'wh_finder'" in combined_output
    assert "passed" not in combined_output
