""".env.example must list every variable the code reads, with no real secrets."""
import ast
from pathlib import Path

from dotenv import dotenv_values
from sqlalchemy.engine import make_url

from tests.test_code_style import PROJECT_ROOT, project_python_files

PLACEHOLDER_PASSWORD = "CHANGE_ME"
SECRET_NAME_PARTS = ("KEY", "SECRET", "TOKEN", "PASSWORD")


def is_environ(node: ast.AST) -> bool:
    return isinstance(node, ast.Attribute) and node.attr == "environ"


def variables_read_in(source_path: Path) -> set[str]:
    found = set()
    for node in ast.walk(ast.parse(source_path.read_text(encoding="utf-8"))):
        name_node = None
        if isinstance(node, ast.Subscript) and is_environ(node.value):
            name_node = node.slice
        elif isinstance(node, ast.Call) and node.args:
            function = node.func
            reads_environ = isinstance(function, ast.Attribute) and (
                function.attr == "getenv" or (function.attr == "get" and is_environ(function.value))
            )
            if reads_environ:
                name_node = node.args[0]
        if isinstance(name_node, ast.Constant) and isinstance(name_node.value, str):
            found.add(name_node.value)
    return found


def example_values() -> dict[str, str]:
    return dotenv_values(PROJECT_ROOT / ".env.example")


def test_every_variable_the_code_reads_is_in_env_example():
    read_by_code = set().union(*(variables_read_in(path) for path in project_python_files()))
    assert {"DATABASE_URL", "DATABASE_ADMIN_URL", "TEST_DATABASE_URL"} <= read_by_code
    assert read_by_code - example_values().keys() == set()


def test_database_urls_use_placeholder_passwords():
    url_values = {
        name: value for name, value in example_values().items() if value and value.startswith("postgresql")
    }
    assert url_values, "expected database URLs in .env.example"
    for name, value in url_values.items():
        assert make_url(value).password == PLACEHOLDER_PASSWORD, name


def test_secret_settings_are_empty():
    for name, value in example_values().items():
        if any(part in name for part in SECRET_NAME_PARTS):
            assert not value, f"{name} must be empty in .env.example"


def test_finder_reads_environment_access_patterns(tmp_path):
    sample_file = tmp_path / "sample.py"
    sample_file.write_text(
        "import os\nfirst = os.environ['ALPHA']\nsecond = os.environ.get('BETA')\nthird = os.getenv('GAMMA')\n",
        encoding="utf-8",
    )
    assert variables_read_in(sample_file) == {"ALPHA", "BETA", "GAMMA"}
