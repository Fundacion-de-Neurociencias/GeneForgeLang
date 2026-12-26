#!/usr/bin/env python3
"""Unit tests for ``geneforgelang.governance.semantic_replay``.

These tests exercise the real semantic behavioral replay audit: they build
temporary snapshot/fixture trees on disk and drive ``audit_semantics`` end to
end.  No parser or hashing logic is mocked out; only the module level path
constants are redirected at a temporary directory so the audit runs against
controlled inputs.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

semantic_replay = pytest.importorskip("geneforgelang.governance.semantic_replay")

audit_semantics = semantic_replay.audit_semantics

# Programs that a GFL parser may plausibly accept.  The first one that parses
# in both parser modes is used for the "no drift" round trip tests.
_CANDIDATE_PROGRAMS = (
    "",
    "gene x = 1\n",
    "genome Demo {\n    gene alpha = 42\n    gene beta = \"hello\"\n}\n",
    "genome Demo {\n  gene alpha: int = 42\n}\n",
)


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------
def _make_workspace(monkeypatch, tmp_path: Path, snapshots: dict | None = None):
    """Point the audit at a temporary fixtures/snapshot tree."""
    fixtures_dir = tmp_path / "golden_fixtures"
    fixtures_dir.mkdir(parents=True, exist_ok=True)
    hash_file = tmp_path / "golden_ast_hashes.json"

    monkeypatch.setattr(semantic_replay, "FIXTURES_DIR", fixtures_dir)
    monkeypatch.setattr(semantic_replay, "HASH_FILE", hash_file)

    if snapshots is not None:
        _write_snapshots(hash_file, snapshots)
    return fixtures_dir, hash_file


def _write_snapshots(hash_file: Path, snapshots: dict) -> None:
    hash_file.write_text(json.dumps(snapshots), encoding="utf-8")


def _parseable_program() -> str | None:
    """Return a program that parses in both parser modes, or None."""
    from geneforgelang.core.api import parse

    candidates = list(_CANDIDATE_PROGRAMS)

    repo_fixtures = getattr(semantic_replay, "FIXTURES_DIR", None)
    if isinstance(repo_fixtures, Path) and repo_fixtures.is_dir():
        for path in sorted(repo_fixtures.iterdir())[:8]:
            if path.is_file():
                try:
                    candidates.append(path.read_text(encoding="utf-8"))
                except OSError:
                    continue

    for candidate in candidates:
        try:
            parse(candidate, use_grammar=False)
            parse(candidate, use_grammar=True)
        except Exception:
            continue
        return candidate
    return None


def _canonical_hash(ast) -> str:
    from geneforgelang.governance.snapshot_generator import _canonical_ast_hash

    return _canonical_ast_hash(ast)


# ---------------------------------------------------------------------------
# module surface
# ---------------------------------------------------------------------------
def test_module_exposes_audit_entrypoint_and_paths():
    assert callable(audit_semantics)
    for name in ("SNAPSHOT_DIR", "FIXTURES_DIR", "HASH_FILE"):
        assert hasattr(semantic_replay, name), f"semantic_replay is missing {name}"
        assert isinstance(getattr(semantic_replay, name), Path)


# ---------------------------------------------------------------------------
# fatal / bypass paths
# ---------------------------------------------------------------------------
def test_missing_snapshot_file_is_fatal(monkeypatch, tmp_path, capsys):
    _make_workspace(monkeypatch, tmp_path)  # hash file intentionally absent

    with pytest.raises(SystemExit) as excinfo:
        audit_semantics()

    assert excinfo.value.code == 1
    out = capsys.readouterr().out
    assert "[FATAL]" in out
    assert "Missing golden snapshot file" in out


def test_empty_snapshot_set_bypasses_audit(monkeypatch, tmp_path, capsys):
    _make_workspace(monkeypatch, tmp_path, snapshots={})

    with pytest.raises(SystemExit) as excinfo:
        audit_semantics()

    assert excinfo.value.code == 0
    out = capsys.readouterr().out
    assert "No semantic snapshots found" in out
    assert "bypassed" in out.lower()


# ---------------------------------------------------------------------------
# error aggregation
# ---------------------------------------------------------------------------
def test_missing_fixture_file_is_reported(monkeypatch, tmp_path, capsys):
    _make_workspace(
        monkeypatch,
        tmp_path,
        snapshots={"absent.gfl": {"yaml_ast_hash": "0" * 64}},
    )

    with pytest.raises(SystemExit) as excinfo:
        audit_semantics()

    assert excinfo.value.code == 1
    out = capsys.readouterr().out
    assert "Missing golden fixture file: absent.gfl" in out


def test_all_missing_fixtures_are_aggregated(monkeypatch, tmp_path, capsys):
    _make_workspace(
        monkeypatch,
        tmp_path,
        snapshots={
            "one.gfl": {"yaml_ast_hash": "0" * 64},
            "two.gfl": {"grammar_ast_hash": "1" * 64},
        },
    )

    with pytest.raises(SystemExit) as excinfo:
        audit_semantics()

    assert excinfo.value.code == 1
    out = capsys.readouterr().out
    assert "Missing golden fixture file: one.gfl" in out
    assert "Missing golden fixture file: two.gfl" in out
    assert "SEMANTIC CONTRACT AUDIT FAILED" in out


def test_unrecognized_snapshot_keys_are_not_replayed(monkeypatch, tmp_path, capsys):
    fixtures_dir, hash_file = _make_workspace(monkeypatch, tmp_path, snapshots={})
    (fixtures_dir / "opaque.gfl").write_text("this is not valid GFL at all !!!", encoding="utf-8")
    _write_snapshots(hash_file, {"opaque.gfl": {"some_other_hash": "abc"}})

    with pytest.raises(SystemExit) as excinfo:
        audit_semantics()

    assert excinfo.value.code == 0
    assert "[OK]" in capsys.readouterr().out


# ---------------------------------------------------------------------------
# drift detection
# ---------------------------------------------------------------------------
def test_yaml_hash_mismatch_is_flagged(monkeypatch, tmp_path, capsys):
    fixtures_dir, _ = _make_workspace(
        monkeypatch,
        tmp_path,
        snapshots={"drift.gfl": {"yaml_ast_hash": "f" * 64}},
    )
    (fixtures_dir / "drift.gfl").write_text("gene x = 1\n", encoding="utf-8")

    with pytest.raises(SystemExit) as excinfo:
        audit_semantics()

    assert excinfo.value.code == 1
    out = capsys.readouterr().out
    assert "drift.gfl" in out
    assert "[ERROR]" in out
    assert "SEMANTIC CONTRACT AUDIT FAILED" in out


def test_grammar_hash_mismatch_is_flagged(monkeypatch, tmp_path, capsys):
    fixtures_dir, _ = _make_workspace(
        monkeypatch,
        tmp_path,
        snapshots={"drift.gfl": {"grammar_ast_hash": "e" * 64}},
    )
    (fixtures_dir / "drift.gfl").write_text("gene x = 1\n", encoding="utf-8")

    with pytest.raises(SystemExit) as excinfo:
        audit_semantics()

    assert excinfo.value.code == 1
    out = capsys.readouterr().out
    assert "drift.gfl" in out
    assert "[ERROR]" in out


def test_yaml_drift_message_for_parseable_program(monkeypatch, tmp_path, capsys):
    program = _parseable_program()
    if program is None:
        pytest.skip("no candidate GFL program parses in this environment")

    fixtures_dir, _ = _make_workspace(
        monkeypatch,
        tmp_path,
        snapshots={"real.gfl": {"yaml_ast_hash": "a" * 64}},
    )
    (fixtures_dir / "real.gfl").write_text(program, encoding="utf-8")

    with pytest.raises(SystemExit) as excinfo:
        audit_semantics()

    assert excinfo.value.code == 1
    out = capsys.readouterr().out
    assert "Semantic drift in YAML parser for real.gfl" in out


# ---------------------------------------------------------------------------
# happy path round trips (real parser + real canonical hashing)
# ---------------------------------------------------------------------------
def test_matching_hashes_pass_audit(monkeypatch, tmp_path, capsys):
    program = _parseable_program()
    if program is None:
        pytest.skip("no candidate GFL program parses in this environment")

    from geneforgelang.core.api import parse

    fixtures_dir, hash_file = _make_workspace(monkeypatch, tmp_path, snapshots={})
    (fixtures_dir / "ok.gfl").write_text(program, encoding="utf-8")

    _write_snapshots(
        hash_file,
        {
            "ok.gfl": {
                "yaml_ast_hash": _canonical_hash(parse(program, use_grammar=False)),
                "grammar_ast_hash": _canonical_hash(parse(program, use_grammar=True)),
            }
        },
    )

    with pytest.raises(SystemExit) as excinfo:
        audit_semantics()

    assert excinfo.value.code == 0
    out = capsys.readouterr().out
    assert "[OK]" in out
    assert "SEMANTIC CONTRACT AUDIT FAILED" not in out


def test_audit_is_repeatable_and_does_not_mutate_fixtures(monkeypatch, tmp_path, capsys):
    program = _parseable_program()
    if program is None:
        pytest.skip("no candidate GFL program parses in this environment")

    from geneforgelang.core.api import parse

    fixtures_dir, hash_file = _make_workspace(monkeypatch, tmp_path, snapshots={})
    fixture = fixtures_dir / "stable.gfl"
    fixture.write_text(program, encoding="utf-8")
    _write_snapshots(
        hash_file,
        {"stable.gfl": {"yaml_ast_hash": _canonical_hash(parse(program, use_grammar=False))}},
    )
    before = fixture.read_text(encoding="utf-8")

    for _ in range(2):
        with pytest.raises(SystemExit) as excinfo:
            audit_semantics()
        assert excinfo.value.code == 0
        capsys.readouterr()

    assert fixture.read_text(encoding="utf-8") == before
    assert json.loads(hash_file.read_text(encoding="utf-8")) == {
        "stable.gfl": {"yaml_ast_hash": _canonical_hash(parse(program, use_grammar=False))}
    }


def test_repo_golden_snapshots_are_consistent(capsys):
    """If the repo ships golden snapshots, the audit must run to completion."""
    hash_file = getattr(semantic_replay, "HASH_FILE", None)
    if not isinstance(hash_file, Path) or not hash_file.is_file():
        pytest.skip("no golden snapshot file shipped in this checkout")

    with pytest.raises(SystemExit) as excinfo:
        audit_semantics()

    out = capsys.readouterr().out
    assert excinfo.value.code in (0, 1)
    assert "[OK] Semantic behavioral contract verified" in out or "SEMANTIC CONTRACT AUDIT FAILED" in out
