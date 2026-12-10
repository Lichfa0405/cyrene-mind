"""Boundary guards for the dependency-free core.

These tests fail loudly if the kernel starts leaning on an external memory /
agent framework, on the host SDK, or on a runtime dependency:

* no import of ``mem0`` / ``letta`` / ``llmlingua`` / ``langgraph`` / ``graphiti``
  anywhere under ``src/cyrene_mind``;
* ``pyproject.toml`` declares an empty runtime ``dependencies`` list;
* no direct ``astrbot`` import under ``src/`` (host types stay in the adapter
  boundary, and the core never imports the host SDK).
"""

from __future__ import annotations

import ast
import tomllib
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]
SRC_ROOT = REPO_ROOT / "src"
PACKAGE_ROOT = SRC_ROOT / "cyrene_mind"
FORBIDDEN_MODULES = frozenset({"mem0", "letta", "llmlingua", "langgraph", "graphiti"})


def _iter_python_files(root: Path) -> list[Path]:
    return sorted(root.rglob("*.py"))


def _imported_roots(tree: ast.AST) -> set[str]:
    """Return the root module name of every absolute import in ``tree``."""
    roots: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            roots.update(alias.name.split(".", 1)[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            if node.level == 0 and node.module:
                roots.add(node.module.split(".", 1)[0])
    return roots


def _violations(root: Path, forbidden: frozenset[str]) -> list[str]:
    found: list[str] = []
    for path in _iter_python_files(root):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for name in _imported_roots(tree):
            if name in forbidden:
                found.append(f"{path}: import {name}")
    return found


def test_no_forbidden_framework_imports() -> None:
    violations = _violations(PACKAGE_ROOT, FORBIDDEN_MODULES)
    assert violations == [], "core must not import external frameworks: " + ", ".join(violations)


def test_no_direct_astrbot_import_in_src() -> None:
    violations = _violations(SRC_ROOT, frozenset({"astrbot"}))
    assert violations == [], "core must not import the host SDK: " + ", ".join(violations)


def test_runtime_dependencies_are_empty() -> None:
    with (REPO_ROOT / "pyproject.toml").open("rb") as handle:
        project = tomllib.load(handle)["project"]
    assert project.get("dependencies", []) == [], "runtime must stay zero-dependency"


@pytest.mark.parametrize("module", sorted(FORBIDDEN_MODULES))
def test_guard_detects_a_planted_import(module: str, tmp_path: Path) -> None:
    """Self-check: the scanner really catches each forbidden import."""
    planted = tmp_path / "planted.py"
    planted.write_text(f"import {module}\n", encoding="utf-8")
    assert _violations(tmp_path, frozenset({module}))
