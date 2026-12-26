#!/usr/bin/env python3
"""Unit tests for ``geneforgelang.governance.upstream_audit``.

These tests exercise the real audit logic (manifest loading, symbol
comparison, ``__all__`` inspection and exit-code signalling) against real
on-disk modules and real manifest files.  Only the manifest location and
``sys.path`` are redirected so the audit runs against a controlled workspace.
"""

import json
import sys
import textwrap
from pathlib import Path

import pytest

from geneforgelang.governance import upstream_audit
from geneforgelang.governance.upstream_audit import audit_upstream, load_manifest


# ---------------------------------------------------------------------------
# Fixtures / helpers
# ---------------------------------------------------------------------------


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    """An isolated workspace: temp dir on sys.path + redirected manifest path."""
    monkeypatch.syspath_prepend(str(tmp_path))
    monkeypatch.setattr(
        upstream_audit, "MANIFEST_PATH", tmp_path / "public_manifest.json"
    )
    yield tmp_path
    # Drop any modules the audit imported so tests stay independent.
    for name in list(sys.modules):
        if name.startswith("audit_"):
            del sys.modules[name]


def write_manifest(workspace, manifest):
    """Write ``manifest`` as the public_manifest.json used by the audit."""
    path = Path(workspace) / "public_manifest.json"
    path.write_text(json.dumps(manifest), encoding="utf-8")
    return path


def write_module(workspace, module_name, source):
    """Write a real importable module into the workspace."""
    path = Path(workspace) / f"{module_name}.py"
    path.write_text(textwrap.dedent(source), encoding="utf-8")
    return path


def run_audit():
    """Run the audit and return (exit_code, stdout)."""
    with pytest.raises(SystemExit) as excinfo:
        audit_upstream()
    return excinfo.value.code, sys.stdout  # placeholder, unused


# ---------------------------------------------------------------------------
# load_manifest
# ---------------------------------------------------------------------------


def test_load_manifest_reads_json_from_manifest_path(workspace):
    write_manifest(workspace, {"exports": {"audit_mod": ["alpha"]}})

    manifest = load_manifest()

    assert manifest == {"exports": {"audit_mod": ["alpha"]}}


def test_load_manifest_returns_plain_dict_for_empty_object(workspace):
    write_manifest(workspace, {})

    assert load_manifest() == {}


def test_load_manifest_raises_when_manifest_file_is_missing(workspace):
    assert not (workspace / "public_manifest.json").exists()

    with pytest.raises(FileNotFoundError):
        load_manifest()


def test_load_manifest_raises_on_malformed_json(workspace):
    (workspace / "public_manifest.json").write_text("{not valid json", encoding="utf-8")

    with pytest.raises(json.JSONDecodeError):
        load_manifest()


# ---------------------------------------------------------------------------
# audit_upstream - happy paths
# ---------------------------------------------------------------------------


def test_audit_passes_when_surface_matches_manifest(workspace, capsys):
    write_module(
        workspace,
        "audit_ok_module",
        """
        __all__ = ["alpha", "beta"]

        alpha = 1
        beta = 2
        _internal_helper = 3
        """,
    )
    write_manifest(workspace, {"exports": {"audit_ok_module": ["alpha", "beta"]}})

    with pytest.raises(SystemExit) as excinfo:
        audit_upstream()

    out = capsys.readouterr().out
    assert excinfo.value.code == 0
    assert "[OK] Upstream API strictly matches public manifest." in out
    assert "UPSTREAM AUDIT FAILED" not in out


def test_audit_passes_for_module_with_empty_public_surface(workspace, capsys):
    write_module(
        workspace,
        "audit_empty_module",
        """
        __all__ = []

        secret = "not public"
        """,
    )
    write_manifest(workspace, {"exports": {"audit_empty_module": []}})

    with pytest.raises(SystemExit) as excinfo:
        audit_upstream()

    assert excinfo.value.code == 0
    assert "[OK]" in capsys.readouterr().out


def test_audit_passes_when_manifest_declares_no_exports(workspace, capsys):
    write_manifest(workspace, {"version": "1.0.0"})

    with pytest.raises(SystemExit) as excinfo:
        audit_upstream()

    out = capsys.readouterr().out
    assert excinfo.value.code == 0
    assert "Running Upstream API Boundary Audit..." in out


def test_audit_checks_every_declared_module(workspace, capsys):
    write_module(
        workspace,
        "audit_module_one",
        """
        __all__ = ["one"]
        one = 1
        """,
    )
    write_module(
        workspace,
        "audit_module_two",
        """
        __all__ = ["two"]
        two = 2
        """,
    )
    write_manifest(
        workspace,
        {"exports": {"audit_module_one": ["one"], "audit_module_two": ["two"]}},
    )

    with pytest.raises(SystemExit) as excinfo:
        audit_upstream()

    assert excinfo.value.code == 0


# ---------------------------------------------------------------------------
# audit_upstream - missing declared symbols
# ---------------------------------------------------------------------------


def test_audit_fails_when_declared_symbol_is_missing(workspace, capsys):
    write_module(
        workspace,
        "audit_missing_symbol_module",
        """
        __all__ = ["alpha"]
        alpha = 1
        """,
    )
    write_manifest(
        workspace,
        {"exports": {"audit_missing_symbol_module": ["alpha", "gamma"]}},
    )

    with pytest.raises(SystemExit) as excinfo:
        audit_upstream()

    out = capsys.readouterr().out
    assert excinfo.value.code == 1
    assert "UPSTREAM AUDIT FAILED" in out
    assert (
        "Symbol 'gamma' is declared in manifest for 'audit_missing_symbol_module' "
        "but missing in code." in out
    )


def test_audit_fails_when_declared_module_cannot_be_imported(workspace, capsys):
    write_manifest(workspace, {"exports": {"audit_ghost_module": ["alpha"]}})

    with pytest.raises(SystemExit) as excinfo:
        audit_upstream()

    out = capsys.readouterr().out
    assert excinfo.value.code == 1
    assert (
        "[ERROR] Declared public module 'audit_ghost_module' could not be imported."
        in out
    )


def test_audit_treats_module_with_broken_import_as_unimportable(workspace, capsys):
    write_module(
        workspace,
        "audit_broken_import_module",
        """
        import audit_definitely_not_a_real_module_xyz  # noqa: F401

        __all__ = ["alpha"]
        alpha = 1
        """,
    )
    write_manifest(workspace, {"exports": {"audit_broken_import_module": ["alpha"]}})

    with pytest.raises(SystemExit) as excinfo:
        audit_upstream()

    out = capsys.readouterr().out
    assert excinfo.value.code == 1
    assert "could not be imported" in out


# ---------------------------------------------------------------------------
# audit_upstream - unauthorized surface expansion
# ---------------------------------------------------------------------------


def test_audit_fails_on_unauthorized_export(workspace, capsys):
    write_module(
        workspace,
        "audit_expanded_module",
        """
        __all__ = ["alpha", "surprise"]

        alpha = 1
        surprise = 2
        """,
    )
    write_manifest(workspace, {"exports": {"audit_expanded_module": ["alpha"]}})

    with pytest.raises(SystemExit) as excinfo:
        audit_upstream()

    out = capsys.readouterr().out
    assert excinfo.value.code == 1
    assert (
        "Unauthorized export: 'surprise' in 'audit_expanded_module'. "
        "Update the manifest via RFC to expose this." in out
    )
    assert "Public Contract Sovereignty violated." in out


def test_audit_fails_when_module_defines_no_dunder_all(workspace, capsys):
    write_module(
        workspace,
        "audit_no_dunder_all_module",
        """
        alpha = 1
        beta = 2
        """,
    )
    write_manifest(workspace, {"exports": {"audit_no_dunder_all_module": ["alpha"]}})

    with pytest.raises(SystemExit) as excinfo:
        audit_upstream()

    out = capsys.readouterr().out
    assert excinfo.value.code == 1
    assert (
        "[WARNING] Module 'audit_no_dunder_all_module' does not define __all__. "
        "This makes the public surface implicit." in out
    )


def test_audit_aggregates_multiple_violations(workspace, capsys):
    write_module(
        workspace,
        "audit_multi_module",
        """
        __all__ = ["alpha", "extra"]

        alpha = 1
        extra = 2
        """,
    )
    write_module(
        workspace,
        "audit_implicit_module",
        """
        alpha = 1
        """,
    )
    write_manifest(
        workspace,
        {
            "exports": {
                "audit_multi_module": ["alpha", "gone"],
                "audit_implicit_module": ["alpha"],
                "audit_absent_module": [],
            }
        },
    )

    with pytest.raises(SystemExit) as excinfo:
        audit_upstream()

    out = capsys.readouterr().out
    assert excinfo.value.code == 1
    assert "Symbol 'gone' is declared in manifest" in out
    assert "Unauthorized export: 'extra'" in out
    assert "does not define __all__" in out
    assert "Declared public module 'audit_absent_module' could not be imported." in out
    # Every violation is reported, not just the first one.
    assert out.count("[ERROR]") == 3


def test_audit_failure_output_ends_with_sovereignty_statement(workspace, capsys):
    write_manifest(workspace, {"exports": {"audit_ghost_module": ["alpha"]}})

    with pytest.raises(SystemExit):
        audit_upstream()

    out = capsys.readouterr().out
    assert out.rstrip().endswith(
        "Downstream convenience cannot justify upstream surface expansion."
    )


def test_audit_success_output_has_no_error_lines(workspace, capsys):
    write_module(
        workspace,
        "audit_clean_module",
        """
        __all__ = ["only_public"]
        only_public = object()
        """,
    )
    write_manifest(workspace, {"exports": {"audit_clean_module": ["only_public"]}})

    with pytest.raises(SystemExit) as excinfo:
        audit_upstream()

    out = capsys.readouterr().out
    assert excinfo.value.code == 0
    assert "[ERROR]" not in out
    assert "[WARNING]" not in out
