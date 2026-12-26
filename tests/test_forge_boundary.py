"""Queue and port code imports no adapter and names no forge. Comments and docstrings may."""

from __future__ import annotations

import ast
import re
from pathlib import Path

PACKAGE = Path(__file__).resolve().parents[1] / "merge_guard"
FORGE = re.compile(r"github|forgejo|gitlab|gitea", re.IGNORECASE)
ADAPTERS = {"github", "forgejo"}
#: Modules that import an adapter today. Do not add one: take the port as an argument.
IMPORTS = {"cli": {"github", "forgejo"}, "doctor": {"github"}, "engine": {"github"}}
#: Modules that name a forge in their code today. Do not add one.
NAMES = ADAPTERS | {"cli", "dispatch", "doctor", "engine", "policy"}


def used(source: str) -> tuple[set[str], set[str]]:
    """The imported adapters, and every name or text outside a docstring that names a forge."""
    tree = ast.parse(source)
    imported, texts = set(), set()
    prose = {id(node.value) for node in ast.walk(tree) if isinstance(node, ast.Expr)}
    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            paths = [f"{getattr(node, 'module', None) or ''}.{alias.name}" for alias in node.names]
            imported |= {part for path in paths for part in path.split(".")} & ADAPTERS
        for value in (getattr(node, field, None) for field in ("id", "attr", "arg", "name", "module", "value")):
            if isinstance(value, str) and id(node) not in prose and FORGE.search(value):
                texts.add(value)
    return imported, texts


def test_only_the_known_modules_import_an_adapter_or_name_a_forge():
    found = {path.stem: used(path.read_text(encoding="utf-8")) for path in PACKAGE.glob("*.py")}
    assert {"operations", "forge", "queue_state"} <= found.keys()
    assert {name: imported for name, (imported, _) in found.items() if imported} == IMPORTS
    assert {name for name, (_, texts) in found.items() if texts} == NAMES


def test_the_check_sees_an_import_and_a_name():
    assert used("from .forgejo import Forgejo")[0] == {"forgejo"}
    assert used("from . import github")[0] == {"github"}
    assert used("import merge_guard.github")[0] == {"github"}
    assert used("if api.name == 'gitlab': pass")[1] == {"gitlab"}
    assert used("from .gitlab import Adapter")[1] == {"gitlab"}
    assert used('"""GitHub"""  # Forgejo') == (set(), set())
