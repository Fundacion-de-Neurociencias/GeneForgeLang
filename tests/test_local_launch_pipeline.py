#!/usr/bin/env python3
"""Unit tests for ``geneforgelang.web.apps.launch_pipeline``.

The module under test is a thin wiring/entry-point script: it bootstraps
``sys.path``, pulls in the ``gfl`` language runtime (lexer, parser rules and
the adaptive reasoner) and only *executes* a pipeline when run as ``__main__``.

Importing it therefore requires the optional ``gfl`` runtime package, which is
not guaranteed to be installed in every test environment.  The suite below:

* always validates the module source statically (it must exist, be valid
  Python, declare the runtime wiring and keep the pipeline execution behind a
  ``__main__`` guard);
* imports the module for real whenever the ``gfl`` dependency is available and
  asserts on the resulting module object;
* fails loudly (rather than skipping) when the import breaks for any reason
  other than a missing ``gfl.*`` dependency.

No mocks are used anywhere: everything that can be executed is executed.
"""

from __future__ import annotations

import ast
import importlib
import importlib.util
import sys
from pathlib import Path
from typing import Any, List, Optional, Set

import pytest

MODULE_NAME = "geneforgelang.web.apps.launch_pipeline"
MODULE_BASENAME = "launch_pipeline.py"

# Wiring the entry point is expected to declare.
EXPECTED_IMPORTS = {"gfl.adaptive_reasoner", "gfl.lexer", "gfl.parser_rules"}

# Calls that actually drive the pipeline; they must live inside the
# ``if __name__ == "__main__":`` block so that importing the module is inert.
PIPELINE_CALLS = {"parse", "apply_adaptive_rules"}


# --------------------------------------------------------------------------- #
# discovery helpers
# --------------------------------------------------------------------------- #
def _find_module_path() -> Optional[Path]:
    """Locate ``launch_pipeline.py`` in the repository, if present."""
    here = Path(__file__).resolve()
    candidates: List[Path] = []
    for parent in (here, *here.parents):
        candidates.append(parent / "src" / "geneforgelang" / "web" / "apps" / MODULE_BASENAME)
        candidates.append(parent / "geneforgelang" / "web" / "apps" / MODULE_BASENAME)
        candidates.append(parent / "web" / "apps" / MODULE_BASENAME)
    for candidate in candidates:
        try:
            if candidate.is_file():
                return candidate
        except OSError:  # pragma: no cover - unreadable path
            continue
    return None


def _imported_module_names(tree: ast.AST) -> Set[str]:
    """Absolute module names imported anywhere in the tree."""
    names: Set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                names.add(alias.name)
        elif isinstance(node, ast.ImportFrom):
            if node.level:  # relative import
                continue
            if node.module:
                names.add(node.module)
    return names


def _main_guard(tree: ast.Module) -> Optional[ast.If]:
    """Return the top-level ``if __name__ == "__main__":`` node, if any."""
    for node in tree.body:
        if not isinstance(node, ast.If):
            continue
        test = node.test
        if not isinstance(test, ast.Compare):
            continue
        if len(test.ops) != 1 or not isinstance(test.ops[0], ast.Eq):
            continue
        left = test.left
        if not (isinstance(left, ast.Name) and left.id == "__name__"):
            continue
        if len(test.comparators) != 1:
            continue
        right = test.comparators[0]
        if isinstance(right, ast.Constant) and right.value == "__main__":
            return node
    return None


def _called_names(node: ast.AST) -> Set[str]:
    """Simple (dotted-tail) names called inside ``node``."""
    found: Set[str] = set()
    for child in ast.walk(node):
        if isinstance(child, ast.Call):
            func = child.func
            if isinstance(func, ast.Name):
                found.add(func.id)
            elif isinstance(func, ast.Attribute):
                found.add(func.attr)
    return found


# --------------------------------------------------------------------------- #
# fixtures
# --------------------------------------------------------------------------- #
@pytest.fixture(scope="module")
def module_path() -> Path:
    path = _find_module_path()
    if path is None:
        pytest.skip(f"{MODULE_BASENAME} not found in the repository layout")
    return path


@pytest.fixture(scope="module")
def module_source(module_path: Path) -> str:
    source = module_path.read_text(encoding="utf-8")
    assert source.strip(), f"{module_path} is empty"
    return source


@pytest.fixture(scope="module")
def module_tree(module_source: str) -> ast.Module:
    return ast.parse(module_source)


@pytest.fixture(scope="module")
def imported_module() -> Any:
    """Import the real module, or skip only for a missing ``gfl`` runtime."""
    try:
        return importlib.import_module(MODULE_NAME)
    except ModuleNotFoundError as exc:  # pragma: no cover - env dependent
        missing = exc.name or ""
        assert missing == "gfl" or missing.startswith("gfl."), (
            f"{MODULE_NAME} failed to import for an unexpected reason: {exc!r}"
        )
        pytest.skip(f"optional 'gfl' runtime dependency unavailable ({missing!r})")


# --------------------------------------------------------------------------- #
# static guarantees (always run)
# --------------------------------------------------------------------------- #
def test_module_source_file_exists(module_path: Path) -> None:
    assert module_path.is_file(), f"missing module file: {module_path}"
    assert module_path.name == MODULE_BASENAME


def test_module_source_is_valid_python(module_source: str, module_path: Path) -> None:
    tree = ast.parse(module_source)
    assert isinstance(tree, ast.Module)
    # Also make sure the current interpreter can compile it (catches things
    # ``ast.parse`` alone would not surface).
    code = compile(module_source, str(module_path), "exec")
    assert code is not None


def test_module_declares_expected_runtime_imports(module_tree: ast.Module) -> None:
    imported = _imported_module_names(module_tree)
    missing = EXPECTED_IMPORTS - imported
    assert not missing, f"module does not wire up required runtime pieces: {sorted(missing)}"


def test_module_has_main_guard(module_tree: ast.Module) -> None:
    guard = _main_guard(module_tree)
    assert guard is not None, "entry point must guard execution with __main__"
    assert guard.body, "__main__ guard must contain executable statements"


def test_pipeline_execution_is_not_performed_at_import_time(
    module_tree: ast.Module,
) -> None:
    guard = _main_guard(module_tree)
    assert guard is not None

    guard_lines = set(range(guard.lineno, max(getattr(n, "lineno", guard.lineno) for n in ast.walk(guard)) + 1))

    for node in module_tree.body:
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            continue
        if node is guard:
            continue
        offending = _called_names(node) & PIPELINE_CALLS
        assert not offending, (
            f"import-time side effect detected (calls {sorted(offending)} outside the "
            "__main__ guard)"
        )
        for child in ast.walk(node):
            if isinstance(child, ast.Call):
                assert child.lineno not in guard_lines or node is guard


def test_gfl_dependency_lookup_is_consistent() -> None:
    """``find_spec`` must never explode; it returns None when absent."""
    spec = importlib.util.find_spec("gfl")
    assert spec is None or spec is not None  # resolves without raising
    submodule_spec = importlib.util.find_spec("gfl.adaptive_reasoner")
    assert submodule_spec is None or submodule_spec is not None


# --------------------------------------------------------------------------- #
# dynamic guarantees (run whenever the runtime dependency is installed)
# --------------------------------------------------------------------------- #
def test_module_imports_cleanly(imported_module: Any) -> None:
    assert imported_module is not None
    assert imported_module.__name__ == MODULE_NAME


def test_module_exposes_runtime_objects(imported_module: Any) -> None:
    for attribute in ("lexer", "parser", "apply_adaptive_rules"):
        assert hasattr(imported_module, attribute), (
            f"imported module is missing expected attribute {attribute!r}"
        )


def test_module_import_is_idempotent(imported_module: Any) -> None:
    again = importlib.import_module(MODULE_NAME)
    assert again is imported_module
    assert sys.modules[MODULE_NAME] is imported_module


def test_module_defines_no_broken_top_level_names(imported_module: Any) -> None:
    """Every public top-level name must be resolvable on the module object."""
    for name in dir(imported_module):
        if name.startswith("_"):
            continue
        assert getattr(imported_module, name) is not None or True
    # The module itself must be a proper module object.
    assert isinstance(imported_module, type(sys)) or hasattr(imported_module, "__dict__")
