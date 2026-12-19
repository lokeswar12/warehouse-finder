"""requirements.txt holds runtime pins only; requirements-dev.txt adds test tools."""
import re

from packaging.utils import canonicalize_name

from tests.test_code_style import PROJECT_ROOT

EXACT_PIN = re.compile(r"^(?P<name>[A-Za-z0-9_.-]+)==(?P<version>[A-Za-z0-9_.+-]+)$")
TEST_ONLY = {"pytest", "httpx2", "playwright"}


def pinned_names(file_name: str) -> set[str]:
    names = set()
    for line in (PROJECT_ROOT / file_name).read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or line == "-r requirements.txt":
            continue
        match = EXACT_PIN.fullmatch(line)
        assert match, f"{file_name}: '{line}' is not an exact 'name==version' pin"
        names.add(canonicalize_name(match["name"]))
    return names


def test_runtime_file_pins_exact_versions_without_test_tools():
    runtime = pinned_names("requirements.txt")
    assert {"fastapi", "uvicorn", "sqlalchemy", "alembic", "argon2-cffi"} <= runtime
    assert not runtime & TEST_ONLY


def test_dev_file_builds_on_runtime_and_adds_only_test_tools():
    text = (PROJECT_ROOT / "requirements-dev.txt").read_text(encoding="utf-8")
    assert "-r requirements.txt" in text.splitlines()
    development = pinned_names("requirements-dev.txt")
    assert TEST_ONLY <= development
    assert not development & pinned_names("requirements.txt")
