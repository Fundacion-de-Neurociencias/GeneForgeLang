#!/usr/bin/env python3
"""Unit tests for geneforgelang.governance.api_boundary_audit."""

import json

import pytest

from geneforgelang.governance.api_boundary_audit import audit_directory, load_manifest


MANIFEST = {
    "public_modules": ["geneforgelang.core.api"],
    "exports": {
        "geneforgelang.core.api": {
            "parse": {"state": "stable"},
            "validate": {"state": "experimental"},
            "legacy": {"state": "deprecated"},
            "undocumented": {},
        }
    },
}


def _write(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(content, bytes):
        path.write_bytes(content)
    else:
        path.write_text(content, encoding="utf-8")
    return path


# ---------------------------------------------------------------------------
# load_manifest
# ---------------------------------------------------------------------------


def test_load_manifest_reads_json_file(tmp_path):
    manifest_path = _write(tmp_path / "public_manifest.json", json.dumps(MANIFEST))

    result = load_manifest(manifest_path)

    assert result == MANIFEST
    assert result["public_modules"] == ["geneforgelang.core.api"]


def test_load_manifest_missing_file_exits_with_fatal(tmp_path, capsys):
    missing = tmp_path / "does_not_exist.json"

    with pytest.raises(SystemExit) as excinfo:
        load_manifest(missing)

    assert excinfo.value.code == 1
    out = capsys.readouterr().out
    assert "[FATAL]" in out
    assert str(missing) in out


def test_load_manifest_empty_object_is_returned_as_empty_dict(tmp_path):
    manifest_path = _write(tmp_path / "empty.json", "{}")

    assert load_manifest(manifest_path) == {}


def test_load_manifest_invalid_json_raises_decode_error(tmp_path):
    manifest_path = _write(tmp_path / "broken.json", "{not json")

    with pytest.raises(json.JSONDecodeError):
        load_manifest(manifest_path)


# ---------------------------------------------------------------------------
# audit_directory - target validation
# ---------------------------------------------------------------------------


def test_audit_directory_missing_target_exits(tmp_path, capsys):
    missing = tmp_path / "nope"

    with pytest.raises(SystemExit) as excinfo:
        audit_directory(str(missing), MANIFEST)

    assert excinfo.value.code == 1
    out = capsys.readouterr().out
    assert "[FATAL]" in out
    assert "does not exist" in out


def test_audit_directory_target_is_a_file_exits(tmp_path, capsys):
    a_file = _write(tmp_path / "not_a_dir.py", "import os\n")

    with pytest.raises(SystemExit) as excinfo:
        audit_directory(str(a_file), MANIFEST)

    assert excinfo.value.code == 1
    assert "[FATAL]" in capsys.readouterr().out


def test_audit_directory_accepts_path_object(tmp_path, capsys):
    target = tmp_path / "downstream"
    target.mkdir()

    with pytest.raises(SystemExit) as excinfo:
        audit_directory(target, MANIFEST)

    assert excinfo.value.code == 0
    assert "[PASSED]" in capsys.readouterr().out


# ---------------------------------------------------------------------------
# audit_directory - compliant code
# ---------------------------------------------------------------------------


def test_audit_directory_passes_on_clean_target(tmp_path, capsys):
    target = tmp_path / "downstream"
    _write(
        target / "app.py",
        "import os\n"
        "from json import loads\n"
        "from geneforgelang.core.api import parse\n",
    )

    with pytest.raises(SystemExit) as excinfo:
        audit_directory(str(target), MANIFEST)

    assert excinfo.value.code == 0
    out = capsys.readouterr().out
    assert "[PASSED]" in out
    assert "Errors: 0 | Warnings: 0 | Notices: 0" in out


def test_audit_directory_empty_target_passes(tmp_path, capsys):
    target = tmp_path / "empty"
    target.mkdir()

    with pytest.raises(SystemExit) as excinfo:
        audit_directory(str(target), MANIFEST)

    assert excinfo.value.code == 0
    assert "[PASSED]" in capsys.readouterr().out


def test_audit_directory_ignores_non_geneforgelang_imports(tmp_path, capsys):
    target = tmp_path / "downstream"
    _write(
        target / "app.py",
        "import os\n"
        "import geneforgelang\n"
        "from geneforgelang import core\n"
        "from . import sibling\n"
        "from .core import thing\n",
    )

    with pytest.raises(SystemExit) as excinfo:
        audit_directory(str(target), MANIFEST)

    assert excinfo.value.code == 0
    assert "[ERROR]" not in capsys.readouterr().out


def test_audit_directory_finds_files_in_nested_subdirectories(tmp_path, capsys):
    target = tmp_path / "downstream"
    _write(target / "pkg" / "deep" / "bad.py", "from geneforgelang.core.internal import x\n")

    with pytest.raises(SystemExit) as excinfo:
        audit_directory(str(target), MANIFEST)

    assert excinfo.value.code == 1
    assert "bad.py" in capsys.readouterr().out


# ---------------------------------------------------------------------------
# audit_directory - violations
# ---------------------------------------------------------------------------


def test_audit_directory_flags_prohibited_import_module(tmp_path, capsys):
    target = tmp_path / "downstream"
    _write(target / "bad.py", "import os\nimport geneforgelang.core.internal as internals\n")

    with pytest.raises(SystemExit) as excinfo:
        audit_directory(str(target), MANIFEST)

    assert excinfo.value.code == 1
    out = capsys.readouterr().out
    assert "[ERROR]" in out
    assert "bad.py:2" in out
    assert "geneforgelang.core.internal" in out
    assert "[FAILED]" in out
    assert "Errors: 1" in out


def test_audit_directory_flags_prohibited_import_from_internal_module(tmp_path, capsys):
    target = tmp_path / "downstream"
    _write(target / "bad.py", "from geneforgelang.governance.api_boundary_audit import audit_directory\n")

    with pytest.raises(SystemExit) as excinfo:
        audit_directory(str(target), MANIFEST)

    assert excinfo.value.code == 1
    out = capsys.readouterr().out
    assert "Prohibited import from internal module: 'geneforgelang.governance.api_boundary_audit'" in out


def test_audit_directory_flags_internal_symbol_from_public_module(tmp_path, capsys):
    target = tmp_path / "downstream"
    _write(target / "bad.py", "from geneforgelang.core.api import parse, _hidden_helper\n")

    with pytest.raises(SystemExit) as excinfo:
        audit_directory(str(target), MANIFEST)

    assert excinfo.value.code == 1
    out = capsys.readouterr().out
    assert "Prohibited import of internal symbol: '_hidden_helper' from 'geneforgelang.core.api'" in out
    assert "Errors: 1" in out


def test_audit_directory_flags_symbol_when_module_has_no_exports_entry(tmp_path, capsys):
    target = tmp_path / "downstream"
    _write(target / "bad.py", "from geneforgelang.core.api import parse\n")
    manifest = {"public_modules": ["geneforgelang.core.api"]}

    with pytest.raises(SystemExit) as excinfo:
        audit_directory(str(target), manifest)

    assert excinfo.value.code == 1
    assert "Prohibited import of internal symbol: 'parse'" in capsys.readouterr().out


def test_audit_directory_star_import_from_public_module_is_not_flagged(tmp_path, capsys):
    target = tmp_path / "downstream"
    _write(target / "ok.py", "from geneforgelang.core.api import *\n")

    with pytest.raises(SystemExit) as excinfo:
        audit_directory(str(target), MANIFEST)

    assert excinfo.value.code == 0
    assert "[ERROR]" not in capsys.readouterr().out


def test_audit_directory_star_import_from_internal_module_is_flagged(tmp_path, capsys):
    target = tmp_path / "downstream"
    _write(target / "bad.py", "from geneforgelang.core.internal import *\n")

    with pytest.raises(SystemExit) as excinfo:
        audit_directory(str(target), MANIFEST)

    assert excinfo.value.code == 1
    assert "Prohibited import from internal module: 'geneforgelang.core.internal'" in capsys.readouterr().out


def test_audit_directory_counts_multiple_violations(tmp_path, capsys):
    target = tmp_path / "downstream"
    _write(target / "a.py", "import geneforgelang.core.internal\n")
    _write(target / "b.py", "from geneforgelang.core.api import nope\n")

    with pytest.raises(SystemExit) as excinfo:
        audit_directory(str(target), MANIFEST)

    assert excinfo.value.code == 1
    assert "Errors: 2" in capsys.readouterr().out


# ---------------------------------------------------------------------------
# audit_directory - warnings / notices
# ---------------------------------------------------------------------------


def test_audit_directory_warns_on_experimental_symbol(tmp_path, capsys):
    target = tmp_path / "downstream"
    _write(target / "app.py", "from geneforgelang.core.api import validate\n")

    with pytest.raises(SystemExit) as excinfo:
        audit_directory(str(target), MANIFEST)

    assert excinfo.value.code == 0
    out = capsys.readouterr().out
    assert "[WARNING]" in out
    assert "Importing experimental symbol: 'validate'" in out
    assert "Warnings: 1" in out
    assert "[PASSED]" in out


def test_audit_directory_notices_deprecated_symbol(tmp_path, capsys):
    target = tmp_path / "downstream"
    _write(target / "app.py", "from geneforgelang.core.api import legacy\n")

    with pytest.raises(SystemExit) as excinfo:
        audit_directory(str(target), MANIFEST)

    assert excinfo.value.code == 0
    out = capsys.readouterr().out
    assert "[NOTICE]" in out
    assert "Importing deprecated symbol: 'legacy'" in out
    assert "Notices: 1" in out


def test_audit_directory_treats_missing_state_as_stable(tmp_path, capsys):
    target = tmp_path / "downstream"
    _write(target / "app.py", "from geneforgelang.core.api import undocumented\n")

    with pytest.raises(SystemExit) as excinfo:
        audit_directory(str(target), MANIFEST)

    assert excinfo.value.code == 0
    out = capsys.readouterr().out
    assert "[WARNING]" not in out
    assert "[NOTICE]" not in out
    assert "Errors: 0 | Warnings: 0 | Notices: 0" in out


def test_audit_directory_errors_take_precedence_over_warnings(tmp_path, capsys):
    target = tmp_path / "downstream"
    _write(target / "app.py", "from geneforgelang.core.api import validate, secret\n")

    with pytest.raises(SystemExit) as excinfo:
        audit_directory(str(target), MANIFEST)

    assert excinfo.value.code == 1
    out = capsys.readouterr().out
    assert "Errors: 1 | Warnings: 1" in out
    assert "[FAILED]" in out


# ---------------------------------------------------------------------------
# audit_directory - skipped files
# ---------------------------------------------------------------------------


def test_audit_directory_skips_venv_and_node_modules(tmp_path, capsys):
    target = tmp_path / "downstream"
    _write(target / ".venv" / "lib" / "bad.py", "import geneforgelang.core.internal\n")
    _write(target / "node_modules" / "pkg" / "bad.py", "import geneforgelang.core.internal\n")
    _write(target / "app.py", "import os\n")

    with pytest.raises(SystemExit) as excinfo:
        audit_directory(str(target), MANIFEST)

    assert excinfo.value.code == 0
    assert "[ERROR]" not in capsys.readouterr().out


def test_audit_directory_skips_files_with_syntax_errors(tmp_path, capsys):
    target = tmp_path / "downstream"
    _write(target / "broken.py", "def broken(:\n    pass\n")
    _write(target / "ok.py", "from geneforgelang.core.api import parse\n")

    with pytest.raises(SystemExit) as excinfo:
        audit_directory(str(target), MANIFEST)

    assert excinfo.value.code == 0
    out = capsys.readouterr().out
    assert "[ERROR]" not in out
    assert "[PASSED]" in out


def test_audit_directory_handles_invalid_utf8_bytes(tmp_path, capsys):
    target = tmp_path / "downstream"
    _write(target / "weird.py", b"import os\nx = '\xff\xfe'\n")

    with pytest.raises(SystemExit) as excinfo:
        audit_directory(str(target), MANIFEST)

    assert excinfo.value.code == 0
    assert "[PASSED]" in capsys.readouterr().out


def test_audit_directory_ignores_non_python_files(tmp_path, capsys):
    target = tmp_path / "downstream"
    _write(target / "notes.txt", "import geneforgelang.core.internal\n")

    with pytest.raises(SystemExit) as excinfo:
        audit_directory(str(target), MANIFEST)

    assert excinfo.value.code == 0
    assert "[ERROR]" not in capsys.readouterr().out


# ---------------------------------------------------------------------------
# audit_directory - manifest edge cases
# ---------------------------------------------------------------------------


def test_audit_directory_manifest_without_public_modules_flags_all_internal_imports(tmp_path, capsys):
    target = tmp_path / "downstream"
    _write(target / "app.py", "from geneforgelang.core.api import parse\n")

    with pytest.raises(SystemExit) as excinfo:
        audit_directory(str(target), {})

    assert excinfo.value.code == 1
    assert "Prohibited import from internal module: 'geneforgelang.core.api'" in capsys.readouterr().out


def test_audit_directory_reports_line_numbers_for_multiple_imports_in_one_file(tmp_path, capsys):
    target = tmp_path / "downstream"
    _write(
        target / "app.py",
        "import os\n"
        "from geneforgelang.core.api import parse\n"
        "import geneforgelang.core.internal\n"
        "from geneforgelang.core.api import legacy\n",
    )

    with pytest.raises(SystemExit) as excinfo:
        audit_directory(str(target), MANIFEST)

    assert excinfo.value.code == 1
    out = capsys.readouterr().out
    assert "app.py:3" in out
    assert "app.py:4" in out
    assert "Errors: 1 | Warnings: 0 | Notices: 1" in out
