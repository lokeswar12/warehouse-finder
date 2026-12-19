"""Project style rules, enforced on every .py file we own.

1. Every name we choose (variable, argument, function, class, import alias,
   exception name) is at least 4 characters long.
2. Every indent is a multiple of 4 spaces, never a tab.
"""
import ast
import io
import tokenize
from pathlib import Path

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[1]
MINIMUM_NAME_LENGTH = 4
SKIPPED_FOLDERS = {".venv", ".git", "__pycache__"}


def project_python_files() -> list[Path]:
    return sorted(
        source_path
        for source_path in PROJECT_ROOT.rglob("*.py")
        if not SKIPPED_FOLDERS.intersection(source_path.relative_to(PROJECT_ROOT).parts)
    )


def chosen_names(syntax_tree: ast.AST):
    for node in ast.walk(syntax_tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            yield node.name, node.lineno
        elif isinstance(node, ast.arg):
            yield node.arg, node.lineno
        elif isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
            yield node.id, node.lineno
        elif isinstance(node, ast.alias) and node.asname:
            yield node.asname, node.lineno
        elif isinstance(node, ast.ExceptHandler) and node.name:
            yield node.name, node.lineno
        elif isinstance(node, ast.TypeVar):
            yield node.name, node.lineno


def short_names_in(source_path: Path, root_folder: Path = PROJECT_ROOT) -> list[str]:
    syntax_tree = ast.parse(source_path.read_text(encoding="utf-8"))
    return [
        f"{source_path.relative_to(root_folder)}:{line_number} '{name}'"
        for name, line_number in chosen_names(syntax_tree)
        if len(name) < MINIMUM_NAME_LENGTH and name != "_"
    ]


def bad_indents_in(source_path: Path, root_folder: Path = PROJECT_ROOT) -> list[str]:
    source_text = source_path.read_text(encoding="utf-8")
    problems = []
    for token in tokenize.generate_tokens(io.StringIO(source_text).readline):
        if token.type == tokenize.INDENT and ("\t" in token.string or len(token.string) % 4):
            problems.append(f"{source_path.relative_to(root_folder)}:{token.start[0]}")
    return problems


@pytest.mark.parametrize("source_path", project_python_files(), ids=lambda path: path.name)
def test_names_are_at_least_four_characters(source_path):
    assert short_names_in(source_path) == []


@pytest.mark.parametrize("source_path", project_python_files(), ids=lambda path: path.name)
def test_indents_are_multiples_of_four_spaces(source_path):
    assert bad_indents_in(source_path) == []


def test_rules_catch_violations(tmp_path):
    sample_file = tmp_path / "sample.py"
    sample_file.write_text(
        "import os as so\n\ndef load(id):\n  for row in []:\n        pass\n", encoding="utf-8"
    )
    assert short_names_in(sample_file, tmp_path) == [
        "sample.py:1 'so'",
        "sample.py:3 'id'",
        "sample.py:4 'row'",
    ]
    assert bad_indents_in(sample_file, tmp_path) == ["sample.py:4"]
