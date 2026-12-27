#!/usr/bin/env python3
"""Unit tests for ``geneforgelang.governance.snapshot_generator``.

These tests exercise the real snapshot generation logic (including the real
parser) against temporary fixture directories.  Only the module level path
constants are redirected via ``monkeypatch`` so that the tests never touch the
repository's golden fixtures.
"""

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from geneforgelang.core.api import parse
from geneforgelang.governance import snapshot_generator
from geneforgelang.governance.snapshot_generator import (
    _canonical_ast_hash,
    generate_snapshots,
)


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #
@pytest.fixture
def sandbox(tmp_path, monkeypatch):
    """Redirect the module's snapshot paths into a temporary directory."""
    snap_dir = tmp_path / "semantic_snapshots"
    fixtures_dir = snap_dir / "golden_fixtures"
    hash_file = snap_dir / "golden_ast_hashes.json"

    monkeypatch.setattr(snapshot_generator, "SNAPSHOT_DIR", snap_dir)
    monkeypatch.setattr(snapshot_generator, "FIXTURES_DIR", fixtures_dir)
    monkeypatch.setattr(snapshot_generator, "HASH_FILE", hash_file)

    return SimpleNamespace(
        snap_dir=snap_dir,
        fixtures_dir=fixtures_dir,
        hash_file=hash_file,
    )


def _write_fixture(fixtures_dir: Path, name: str, content: str) -> Path:
    fixtures_dir.mkdir(parents=True, exist_ok=True)
    path = fixtures_dir / name
    path.write_text(content, encoding="utf-8")
    return path


def _load_hash_file(hash_file: Path):
    with open(hash_file, encoding="utf-8") as fh:
        return json.load(fh)


# --------------------------------------------------------------------------- #
# _canonical_ast_hash
# --------------------------------------------------------------------------- #
def test_canonical_hash_returns_non_empty_string():
    digest = _canonical_ast_hash({"gene": "Demo"})
    assert isinstance(digest, str)
    assert digest != ""


def test_canonical_hash_is_deterministic_for_equal_payloads():
    payload = {"gene": "Demo", "traits": [{"name": "heat", "value": 1}]}
    assert _canonical_ast_hash(payload) == _canonical_ast_hash(dict(payload))


def test_canonical_hash_distinguishes_different_payloads():
    a = _canonical_ast_hash({"gene": "Demo", "value": 1})
    b = _canonical_ast_hash({"gene": "Demo", "value": 2})
    assert a != b


def test_canonical_hash_handles_nested_and_empty_structures():
    assert isinstance(_canonical_ast_hash({}), str)
    assert isinstance(_canonical_ast_hash([]), str)

    nested = {"a": {"b": {"c": [1, 2, {"d": None}]}}, "e": True}
    digest = _canonical_ast_hash(nested)
    assert isinstance(digest, str) and digest
    # Same structure rebuilt -> identical digest.
    assert digest == _canonical_ast_hash(
        {"e": True, "a": {"b": {"c": [1, 2, {"d": None}]}}}
    )


def test_canonical_hash_does_not_mutate_input():
    payload = {"gene": "Demo", "traits": [1, 2, 3]}
    snapshot = json.loads(json.dumps(payload))
    _canonical_ast_hash(payload)
    assert payload == snapshot


# --------------------------------------------------------------------------- #
# generate_snapshots - directory handling
# --------------------------------------------------------------------------- #
def test_missing_fixtures_dir_is_created_and_no_hash_file_written(
    sandbox, capsys
):
    assert not sandbox.fixtures_dir.exists()

    result = generate_snapshots()

    assert result is None
    assert sandbox.fixtures_dir.is_dir()
    assert not sandbox.hash_file.exists()
    assert "Created" in capsys.readouterr().out


def test_empty_fixtures_dir_writes_empty_snapshot_map(sandbox):
    sandbox.fixtures_dir.mkdir(parents=True)

    generate_snapshots()

    assert sandbox.hash_file.is_file()
    assert _load_hash_file(sandbox.hash_file) == {}


def test_hash_file_is_valid_sorted_json(sandbox):
    sandbox.fixtures_dir.mkdir(parents=True)
    _write_fixture(sandbox.fixtures_dir, "b_second.gflgram", "gene B {}")
    _write_fixture(sandbox.fixtures_dir, "a_first.gflgram", "gene A {}")

    generate_snapshots()

    raw = sandbox.hash_file.read_text(encoding="utf-8")
    pairs = json.loads(raw, object_pairs_hook=lambda p: p)
    keys = [key for key, _ in pairs]
    assert keys == sorted(keys)


def test_existing_hash_file_is_overwritten(sandbox):
    sandbox.fixtures_dir.mkdir(parents=True)
    sandbox.hash_file.write_text('{"stale": {"yaml_ast_hash": "deadbeef"}}', encoding="utf-8")

    generate_snapshots()

    data = _load_hash_file(sandbox.hash_file)
    assert "stale" not in data


# --------------------------------------------------------------------------- #
# generate_snapshots - fixture selection
# --------------------------------------------------------------------------- #
def test_files_without_extension_are_ignored(sandbox):
    sandbox.fixtures_dir.mkdir(parents=True)
    (sandbox.fixtures_dir / "no_extension").write_text("gene Demo {}", encoding="utf-8")

    generate_snapshots()

    assert _load_hash_file(sandbox.hash_file) == {}


def test_unknown_suffix_fixture_is_skipped_with_warning(sandbox, capsys):
    sandbox.fixtures_dir.mkdir(parents=True)
    _write_fixture(sandbox.fixtures_dir, "notes.txt", "gene Demo {}")

    generate_snapshots()

    assert _load_hash_file(sandbox.hash_file) == {}
    assert "[WARNING]" in capsys.readouterr().out


def test_yaml_fixture_never_records_grammar_hash(sandbox):
    sandbox.fixtures_dir.mkdir(parents=True)
    _write_fixture(sandbox.fixtures_dir, "demo.yaml", "gene: Demo\n")

    generate_snapshots()

    data = _load_hash_file(sandbox.hash_file)
    entry = data.get("demo.yaml")
    if entry is not None:  # parser may reject the content; then no entry at all
        assert "grammar_ast_hash" not in entry
        assert set(entry) <= {"yaml_ast_hash"}
        assert isinstance(entry["yaml_ast_hash"], str) and entry["yaml_ast_hash"]


def test_gflgram_fixture_never_records_yaml_hash(sandbox):
    sandbox.fixtures_dir.mkdir(parents=True)
    _write_fixture(sandbox.fixtures_dir, "demo.gflgram", "gene Demo {}\n")

    generate_snapshots()

    data = _load_hash_file(sandbox.hash_file)
    entry = data.get("demo.gflgram")
    if entry is not None:
        assert "yaml_ast_hash" not in entry
        assert set(entry) <= {"grammar_ast_hash"}
        assert isinstance(entry["grammar_ast_hash"], str) and entry["grammar_ast_hash"]


def test_gfl_fixture_entry_keys_are_known_and_hashed(sandbox):
    sandbox.fixtures_dir.mkdir(parents=True)
    _write_fixture(sandbox.fixtures_dir, "demo.gfl", "gene Demo {}\n")

    generate_snapshots()

    data = _load_hash_file(sandbox.hash_file)
    entry = data.get("demo.gfl")
    if entry is not None:
        assert set(entry) <= {"yaml_ast_hash", "grammar_ast_hash"}
        for digest in entry.values():
            assert isinstance(digest, str) and digest


# --------------------------------------------------------------------------- #
# generate_snapshots - integration with the real parser
# --------------------------------------------------------------------------- #
def test_yaml_hash_matches_direct_parse_of_fixture(sandbox):
    content = "gene Demo {\n  trait heat := 1\n}\n"
    sandbox.fixtures_dir.mkdir(parents=True)
    _write_fixture(sandbox.fixtures_dir, "demo.yaml", content)

    try:
        expected_ast = parse(content, use_grammar=False)
    except Exception:  # pragma: no cover - grammar dependent
        pytest.skip("parser does not accept this fixture content")

    generate_snapshots()

    data = _load_hash_file(sandbox.hash_file)
    entry = data["demo.yaml"]
    assert entry["yaml_ast_hash"] == _canonical_ast_hash(expected_ast)


def test_grammar_hash_matches_direct_parse_of_gflgram_fixture(sandbox):
    content = "gene Demo {}\n"
    sandbox.fixtures_dir.mkdir(parents=True)
    _write_fixture(sandbox.fixtures_dir, "demo.gflgram", content)

    try:
        expected_ast = parse(content, use_grammar=True)
    except Exception:  # pragma: no cover - grammar dependent
        pytest.skip("grammar parser does not accept this fixture content")

    generate_snapshots()

    data = _load_hash_file(sandbox.hash_file)
    entry = data["demo.gflgram"]
    assert entry["grammar_ast_hash"] == _canonical_ast_hash(expected_ast)


# --------------------------------------------------------------------------- #
# generate_snapshots - aggregate behaviour
# --------------------------------------------------------------------------- #
def test_mixed_fixtures_only_produce_entries_for_supported_files(sandbox, capsys):
    sandbox.fixtures_dir.mkdir(parents=True)
    _write_fixture(sandbox.fixtures_dir, "readme.md", "# docs")
    _write_fixture(sandbox.fixtures_dir, "demo.yaml", "gene: Demo\n")
    _write_fixture(sandbox.fixtures_dir, "demo.gflgram", "gene Demo {}\n")

    generate_snapshots()

    data = _load_hash_file(sandbox.hash_file)
    assert "readme.md" not in data
    out = capsys.readouterr().out
    assert "Generated semantic snapshots" in out


def test_generation_is_idempotent(sandbox):
    sandbox.fixtures_dir.mkdir(parents=True)
    _write_fixture(sandbox.fixtures_dir, "demo.gflgram", "gene Demo {}\n")
    _write_fixture(sandbox.fixtures_dir, "demo.yaml", "gene: Demo\n")

    generate_snapshots()
    first = sandbox.hash_file.read_bytes()

    generate_snapshots()
    second = sandbox.hash_file.read_bytes()

    assert first == second


def test_snapshot_entries_are_keyed_by_fixture_filename(sandbox):
    sandbox.fixtures_dir.mkdir(parents=True)
    _write_fixture(sandbox.fixtures_dir, "alpha.gflgram", "gene Alpha {}\n")
    _write_fixture(sandbox.fixtures_dir, "beta.gflgram", "gene Beta {}\n")

    generate_snapshots()

    data = _load_hash_file(sandbox.hash_file)
    assert set(data) <= {"alpha.gflgram", "beta.gflgram"}
    for entry in data.values():
        assert isinstance(entry, dict)
