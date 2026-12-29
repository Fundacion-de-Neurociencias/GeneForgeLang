#!/usr/bin/env python3
"""Focused unit tests for geneforgelang.governance.architectural_audit."""

import sys
from pathlib import Path

import pytest

# Make the package importable whether tests run from the repo root, from tests/,
# or from inside src/.
_HERE = Path(__file__).resolve().parent
for _candidate in (_HERE, _HERE / "src", _HERE.parent, _HERE.parent / "src"):
    if (_candidate / "geneforgelang").exists() and str(_candidate) not in sys.path:
        sys.path.insert(0, str(_candidate))

from geneforgelang.governance.architectural_audit import ArchitecturalAudit  # noqa: E402


FORBIDDEN_CORE_ZONES = (
    "geneforgelang.semantic.lattice",
    "geneforgelang.semantic.conflict",
    "geneforgelang.semantic.runtime",
)


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #
def _write(path: Path, content: str = "") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    return path


def _project(tmp_path: Path, files: dict[str, str]) -> Path:
    """Create ``tmp_path/proj/src/<files>`` and return the resolved project root."""
    root = (tmp_path / "proj").resolve()
    for rel, content in files.items():
        _write(root / "src" / rel, content)
    return root


def _core_files() -> dict[str, str]:
    """A minimal, syntactically valid Constitutional Core."""
    return {
        "geneforgelang/__init__.py": "",
        "geneforgelang/semantic/__init__.py": "",
        "geneforgelang/semantic/lattice.py": "class Lattice:\n    pass\n",
        "geneforgelang/semantic/conflict.py": "class Conflict:\n    pass\n",
        "geneforgelang/semantic/runtime.py": "class Runtime:\n    pass\n",
    }


def _extension_files(ext_name: str, module_bodies: dict[str, str]) -> dict[str, str]:
    """Write the same extension under both plausible extension layouts."""
    files: dict[str, str] = {}
    for base in ("geneforgelang/extensions", "extensions"):
        files[f"{base}/{ext_name}/__init__.py"] = ""
        for rel, body in module_bodies.items():
            files[f"{base}/{ext_name}/{rel}"] = body
    return files


# --------------------------------------------------------------------------- #
# construction / directory resolution
# --------------------------------------------------------------------------- #
def test_init_resolves_root_and_prefers_src_directory(tmp_path):
    root = (tmp_path / "proj").resolve()
    (root / "src").mkdir(parents=True)

    audit = ArchitecturalAudit(root)

    assert audit.root_dir == root
    assert audit.src_dir == root / "src"
    assert audit.violations == []
    assert audit.escalations == []
    assert audit.import_graph == {}
    assert audit.module_to_file == {}


def test_init_falls_back_to_package_root_when_no_src(tmp_path):
    root = (tmp_path / "proj").resolve()
    (root / "geneforgelang").mkdir(parents=True)

    audit = ArchitecturalAudit(root)

    assert audit.src_dir == root


def test_init_defaults_to_src_when_neither_layout_exists(tmp_path):
    root = (tmp_path / "empty").resolve()
    root.mkdir(parents=True)

    audit = ArchitecturalAudit(root)

    assert audit.src_dir == root / "src"


# --------------------------------------------------------------------------- #
# _path_to_module
# --------------------------------------------------------------------------- #
def test_path_to_module_maps_relative_paths_to_dotted_names(tmp_path):
    root = (tmp_path / "proj").resolve()
    audit = ArchitecturalAudit(root)

    assert (
        audit._path_to_module(root / "src" / "geneforgelang" / "parser" / "lexer.py")
        == "geneforgelang.parser.lexer"
    )
    assert audit._path_to_module(root / "src" / "top.py") == "top"


def test_path_to_module_falls_back_to_stem_for_foreign_paths(tmp_path):
    root = (tmp_path / "proj").resolve()
    audit = ArchitecturalAudit(root)

    foreign = _write(tmp_path / "elsewhere" / "strange_name.py", "X = 1\n")

    assert audit._path_to_module(foreign) == "strange_name"


# --------------------------------------------------------------------------- #
# _build_import_graph
# --------------------------------------------------------------------------- #
def test_build_import_graph_collects_absolute_and_relative_imports(tmp_path):
    root = _project(
        tmp_path,
        {
            "pkg/__init__.py": "",
            "pkg/core.py": "import os\nfrom pkg import util\n",
            "pkg/util.py": "VALUE = 1\n",
            "pkg/sub/__init__.py": "",
            "pkg/sub/deep.py": (
                "from ..core import thing\n"
                "from .util import VALUE\n"
                "from ...top import thing\n"
            ),
        },
    )

    audit = ArchitecturalAudit(root)
    audit._build_import_graph()

    # Absolute imports are recorded verbatim.
    assert audit.import_graph["pkg.core"] == {"os", "pkg"}
    assert audit.import_graph["pkg.util"] == set()

    # Relative imports are resolved against the importing module's package.
    assert audit.import_graph["pkg.sub.deep"] == {"pkg.core", "pkg.sub.util", "top"}

    # Every discovered file is registered against its dotted module name.
    assert audit.module_to_file["pkg.core"] == root / "src" / "pkg" / "core.py"
    assert audit.module_to_file["pkg.sub.deep"] == root / "src" / "pkg" / "sub" / "deep.py"
    assert audit.violations == []


def test_build_import_graph_records_syntax_errors_and_keeps_going(tmp_path):
    root = _project(
        tmp_path,
        {
            "pkg/__init__.py": "",
            "pkg/broken.py": "def (:\n",
            "pkg/good.py": "import os\n",
        },
    )

    audit = ArchitecturalAudit(root)
    audit._build_import_graph()

    assert any("Syntax error" in v and "broken.py" in v for v in audit.violations)
    # The broken module is still registered, but with no resolved dependencies.
    assert "pkg.broken" in audit.module_to_file
    assert audit.import_graph["pkg.broken"] == set()
    # Analysis continued past the failure.
    assert audit.import_graph["pkg.good"] == {"os"}


def test_build_import_graph_skips_tests_docs_and_venv_directories(tmp_path):
    root = _project(
        tmp_path,
        {
            "pkg/__init__.py": "",
            "pkg/mod.py": "import os\n",
            "pkg/tests/test_mod.py": "import sys\n",
            "docs/conf.py": "import os\n",
            ".venv/lib/site.py": "import os\n",
        },
    )

    audit = ArchitecturalAudit(root)
    audit._build_import_graph()

    assert audit.import_graph["pkg.mod"] == {"os"}
    assert not any("test_mod" in name for name in audit.import_graph)
    assert not any("conf" in name for name in audit.import_graph)
    assert not any("site" in name for name in audit.import_graph)


# --------------------------------------------------------------------------- #
# _find_path
# --------------------------------------------------------------------------- #
def test_find_path_matches_start_node_and_returns_empty_when_unreachable(tmp_path):
    root = _project(
        tmp_path,
        {
            "a.py": "import b\n",
            "b.py": "import c\n",
            "c.py": "VALUE = 1\n",
            "isolated.py": "VALUE = 2\n",
        },
    )

    audit = ArchitecturalAudit(root)
    audit._build_import_graph()

    # The start node itself satisfies the predicate -> single element path.
    assert audit._find_path("a", lambda module: module == "a") == ["a"]

    # Transitive reachability returns the full BFS path.
    assert audit._find_path("a", lambda module: module == "c") == ["a", "b", "c"]

    # No path from an isolated node to the chain.
    assert audit._find_path("isolated", lambda module: module in {"a", "b", "c"}) == []

    # Unknown start node with an unsatisfiable predicate.
    assert audit._find_path("missing.module", lambda module: module == "a") == []


# --------------------------------------------------------------------------- #
# contamination audits
# --------------------------------------------------------------------------- #
def test_orthogonal_extensions_produce_no_violations(tmp_path):
    files = _core_files()
    files.update(
        _extension_files(
            "shadow",
            {"engine.py": "import json\n\nPAYLOAD = json.dumps({'ok': True})\n"},
        )
    )
    root = _project(tmp_path, files)

    audit = ArchitecturalAudit(root)
    audit._build_import_graph()
    audit._audit_core_contamination()
    audit._audit_reverse_contamination()

    assert audit.violations == []


def test_extension_importing_forbidden_core_is_flagged(tmp_path):
    files = _core_files()
    files.update(
        _extension_files(
            "shadow",
            {"engine.py": "from geneforgelang.semantic.lattice import Lattice\n"},
        )
    )
    root = _project(tmp_path, files)

    audit = ArchitecturalAudit(root)
    audit._build_import_graph()
    audit._audit_core_contamination()

    assert audit.violations, "extension importing a core zone must be flagged"
    assert any(
        "shadow" in violation or "geneforgelang.semantic.lattice" in violation
        for violation in audit.violations
    )


def test_transitive_contamination_through_a_helper_module_is_flagged(tmp_path):
    files = _core_files()
    files.update(
        _extension_files(
            "shadow",
            {
                "engine.py": "from .helper import leak\n\nRESULT = leak\n",
                "helper.py": "from geneforgelang.semantic.runtime import Runtime\n",
            },
        )
    )
    root = _project(tmp_path, files)

    audit = ArchitecturalAudit(root)
    audit._build_import_graph()
    audit._audit_core_contamination()

    assert audit.violations, "transitive contamination must be flagged"
    assert any(
        "shadow" in violation or "geneforgelang.semantic.runtime" in violation
        for violation in audit.violations
    )


@pytest.mark.parametrize("zone", FORBIDDEN_CORE_ZONES)
def test_every_forbidden_core_zone_is_enforced(tmp_path, zone):
    files = _core_files()
    files.update(
        _extension_files("shadow", {"engine.py": f"from {zone} import thing\n"})
    )
    root = _project(tmp_path, files)

    audit = ArchitecturalAudit(root)
    audit._build_import_graph()
    audit._audit_core_contamination()

    assert audit.violations, f"importing {zone} from an extension must be flagged"
    assert any(zone in violation or "shadow" in violation for violation in audit.violations)


# --------------------------------------------------------------------------- #
# excision simulation
# --------------------------------------------------------------------------- #
def test_excision_simulation_always_restores_the_extension_directory(tmp_path):
    root = _project(
        tmp_path,
        {
            "extensions/alpha/__init__.py": "",
            "extensions/alpha/engine.py": "VALUE = 1\n",
            "geneforgelang/extensions/beta/__init__.py": "",
            "geneforgelang/extensions/beta/engine.py": "VALUE = 2\n",
        },
    )

    audit = ArchitecturalAudit(root)
    audit._build_import_graph()
    audit._simulate_physical_excision()

    # Both extension directories must be back exactly where they started.
    assert (root / "src" / "extensions" / "alpha" / "engine.py").is_file()
    assert (root / "src" / "geneforgelang" / "extensions" / "beta" / "engine.py").is_file()
    assert not list((root / "src").rglob("*_EXCISED"))
    assert not list((root / "src").rglob("*_EXCISED*"))
