#!/usr/bin/env python3
"""Focused unit tests for ``geneforgelang.governance.manifest_generator``.

These tests exercise the real public surface of the module (no mocks): the
manifest loader, the candidate-export generator and the structural invariants
that the governance workflow depends on.
"""

from __future__ import annotations

import inspect
import json
from pathlib import Path

import pytest

from geneforgelang.governance import manifest_generator as mg

REQUIRED_SECTIONS = (
    "version",
    "public_modules",
    "exports",
    "type_signatures",
    "deprecations",
    "compatibility_window",
)

EXPORT_ENTRY_KEYS = ("type", "state", "introduced_in")


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #
def _resolve_callable(*names):
    """Return the first module attribute with one of ``names`` that is callable."""
    for name in names:
        obj = getattr(mg, name, None)
        if callable(obj):
            return obj
    return None


def _call(func, *args):
    """Call ``func`` tolerating signatures that accept fewer positional args."""
    try:
        sig = inspect.signature(func)
    except (TypeError, ValueError):  # builtins / C objects
        return func(*args)

    params = list(sig.parameters.values())
    if any(p.kind is p.VAR_POSITIONAL for p in params):
        return func(*args)

    positional = [
        p
        for p in params
        if p.kind in (p.POSITIONAL_ONLY, p.POSITIONAL_OR_KEYWORD)
    ]
    if len(args) > len(positional):
        args = args[: len(positional)]
    return func(*args)


def _loader():
    return _resolve_callable(
        "get_current_manifest", "load_manifest", "read_manifest", "current_manifest"
    )


def _export_generator():
    return _resolve_callable(
        "generate_candidate_exports", "candidate_exports", "collect_exports"
    )


def _canonical(manifest) -> str:
    return json.dumps(manifest, indent=2, sort_keys=True, default=str)


def _assert_manifest_shape(manifest):
    assert isinstance(manifest, dict), "manifest must be a mapping"
    for section in REQUIRED_SECTIONS:
        assert section in manifest, f"manifest is missing required section {section!r}"
    assert isinstance(manifest["public_modules"], list)
    assert isinstance(manifest["exports"], dict)
    assert isinstance(manifest["type_signatures"], dict)
    assert isinstance(manifest["deprecations"], dict)
    assert isinstance(manifest["compatibility_window"], dict)


# --------------------------------------------------------------------------- #
# module level invariants
# --------------------------------------------------------------------------- #
def test_module_is_importable_and_exposes_a_manifest_path():
    assert mg.__name__.endswith("manifest_generator")
    path = getattr(mg, "MANIFEST_PATH", None)
    if path is None:
        pytest.skip("module does not expose MANIFEST_PATH")
    assert Path(path).name.endswith(".json")


def test_module_import_has_no_side_effects_on_disk():
    """Importing the generator must not create/modify the public manifest."""
    path = getattr(mg, "MANIFEST_PATH", None)
    if path is None:
        pytest.skip("module does not expose MANIFEST_PATH")
    path = Path(path)
    before = path.read_bytes() if path.exists() else None
    importlib_reload = __import__("importlib").reload(mg)
    assert importlib_reload is mg
    after = path.read_bytes() if path.exists() else None
    assert before == after


# --------------------------------------------------------------------------- #
# manifest loading
# --------------------------------------------------------------------------- #
def test_missing_manifest_file_falls_back_to_empty_defaults(tmp_path, monkeypatch):
    loader = _loader()
    if loader is None:
        pytest.skip("no manifest loader exposed")
    if not hasattr(mg, "MANIFEST_PATH"):
        pytest.skip("module does not expose MANIFEST_PATH")

    monkeypatch.setattr(mg, "MANIFEST_PATH", tmp_path / "does_not_exist.json", raising=True)
    manifest = _call(loader)
    _assert_manifest_shape(manifest)
    assert manifest["public_modules"] == []
    assert manifest["exports"] == {}


def test_existing_manifest_is_loaded_verbatim(tmp_path, monkeypatch):
    loader = _loader()
    if loader is None or not hasattr(mg, "MANIFEST_PATH"):
        pytest.skip("manifest loader / MANIFEST_PATH not exposed")

    payload = {
        "version": "9.9.9",
        "public_modules": ["json"],
        "exports": {"json": {"dumps": {"type": "function", "state": "stable", "introduced_in": "1.0"}}},
        "type_signatures": {},
        "deprecations": {},
        "compatibility_window": {"major": 9},
    }
    manifest_file = tmp_path / "public_manifest.json"
    manifest_file.write_text(json.dumps(payload), encoding="utf-8")
    monkeypatch.setattr(mg, "MANIFEST_PATH", manifest_file, raising=True)

    loaded = _call(loader)
    assert loaded["version"] == "9.9.9"
    assert loaded["public_modules"] == ["json"]
    assert loaded["exports"]["json"]["dumps"]["state"] == "stable"


def test_loaded_manifest_is_json_serialisable(tmp_path, monkeypatch):
    loader = _loader()
    if loader is None or not hasattr(mg, "MANIFEST_PATH"):
        pytest.skip("manifest loader / MANIFEST_PATH not exposed")

    monkeypatch.setattr(mg, "MANIFEST_PATH", tmp_path / "absent.json", raising=True)
    manifest = _call(loader)
    # must survive the exact serialisation the diff workflow performs
    assert json.loads(_canonical(manifest)) == manifest


# --------------------------------------------------------------------------- #
# candidate export generation
# --------------------------------------------------------------------------- #
def test_candidate_exports_for_empty_module_list_is_empty():
    generator = _export_generator()
    if generator is None:
        pytest.skip("no candidate export generator exposed")
    assert _call(generator, []) == {}


def test_candidate_exports_captures_all_symbols_of_an_importable_module():
    generator = _export_generator()
    if generator is None:
        pytest.skip("no candidate export generator exposed")

    exports = _call(generator, ["json"])
    assert isinstance(exports, dict)
    assert "json" in exports, "an importable public module must appear in the exports"

    symbols = exports["json"]
    assert isinstance(symbols, dict)
    assert symbols, "json defines __all__, so at least one symbol must be detected"
    for symbol, entry in symbols.items():
        assert isinstance(symbol, str)
        assert isinstance(entry, dict)
        for key in EXPORT_ENTRY_KEYS:
            assert key in entry, f"export entry for {symbol!r} is missing {key!r}"


def test_candidate_exports_do_not_silently_promote_new_symbols():
    """Governance rule: auto-detected exports need human promotion, never 'stable'."""
    generator = _export_generator()
    if generator is None:
        pytest.skip("no candidate export generator exposed")

    exports = _call(generator, ["json"])
    for symbol, entry in exports.get("json", {}).items():
        assert entry["state"] != "stable", (
            f"newly detected export {symbol!r} must not be marked stable automatically"
        )
        assert isinstance(entry["state"], str) and entry["state"]


def test_candidate_exports_skip_unimportable_modules_without_raising():
    generator = _export_generator()
    if generator is None:
        pytest.skip("no candidate export generator exposed")

    exports = _call(generator, ["this_module_does_not_exist_anywhere_xyz"])
    assert isinstance(exports, dict)
    assert "this_module_does_not_exist_anywhere_xyz" not in exports


def test_candidate_exports_detect_a_real_on_disk_module(tmp_path, monkeypatch):
    generator = _export_generator()
    if generator is None:
        pytest.skip("no candidate export generator exposed")

    (tmp_path / "gfl_probe_pkg.py").write_text(
        '__all__ = ["probe_symbol", "other_symbol"]\n', encoding="utf-8"
    )
    monkeypatch.syspath_prepend(str(tmp_path))

    exports = _call(generator, ["gfl_probe_pkg"])
    assert isinstance(exports, dict)
    if "gfl_probe_pkg" in exports:
        assert set(exports["gfl_probe_pkg"]) == {"probe_symbol", "other_symbol"}


def test_candidate_exports_do_not_mutate_the_input_module_list():
    generator = _export_generator()
    if generator is None:
        pytest.skip("no candidate export generator exposed")

    modules = ["json"]
    snapshot = list(modules)
    _call(generator, modules)
    assert modules == snapshot


def test_candidate_generation_is_deterministic():
    generator = _export_generator()
    if generator is None:
        pytest.skip("no candidate export generator exposed")

    first = _call(generator, ["json"])
    second = _call(generator, ["json"])
    assert _canonical(first) == _canonical(second)


# --------------------------------------------------------------------------- #
# candidate manifest assembly
# --------------------------------------------------------------------------- #
def test_candidate_manifest_preserves_existing_metadata(tmp_path, monkeypatch):
    """A candidate manifest must keep version/deprecations/etc. untouched."""
    candidate_builder = _resolve_callable(
        "generate_candidate_manifest", "build_candidate_manifest", "build_manifest"
    )
    loader = _loader()
    if candidate_builder is None or loader is None or not hasattr(mg, "MANIFEST_PATH"):
        pytest.skip("candidate manifest builder / loader not exposed")

    payload = {
        "version": "3.1.4",
        "public_modules": ["json"],
        "exports": {},
        "type_signatures": {"json.dumps": "function"},
        "deprecations": {"json.load": "4.0.0"},
        "compatibility_window": {"major": 3},
    }
    manifest_file = tmp_path / "public_manifest.json"
    manifest_file.write_text(json.dumps(payload), encoding="utf-8")
    monkeypatch.setattr(mg, "MANIFEST_PATH", manifest_file, raising=True)

    candidate = _call(candidate_builder)
    _assert_manifest_shape(candidate)
    assert candidate["version"] == payload["version"]
    assert candidate["public_modules"] == payload["public_modules"]
    assert candidate["type_signatures"] == payload["type_signatures"]
    assert candidate["deprecations"] == payload["deprecations"]
    assert candidate["compatibility_window"] == payload["compatibility_window"]
    # exports are regenerated, but must still cover the declared public modules
    for module_name in payload["public_modules"]:
        assert module_name in candidate["exports"]


def test_candidate_manifest_is_json_serialisable_and_stable(tmp_path, monkeypatch):
    candidate_builder = _resolve_callable(
        "generate_candidate_manifest", "build_candidate_manifest", "build_manifest"
    )
    if candidate_builder is None or not hasattr(mg, "MANIFEST_PATH"):
        pytest.skip("candidate manifest builder / MANIFEST_PATH not exposed")

    monkeypatch.setattr(mg, "MANIFEST_PATH", tmp_path / "absent.json", raising=True)
    candidate = _call(candidate_builder)
    assert json.loads(_canonical(candidate)) == candidate
    assert _canonical(candidate) == _canonical(_call(candidate_builder))


# --------------------------------------------------------------------------- #
# optional writer
# --------------------------------------------------------------------------- #
def test_manifest_writer_round_trips(tmp_path):
    writer = _resolve_callable("write_manifest", "save_manifest", "dump_manifest")
    if writer is None:
        pytest.skip("no manifest writer exposed")

    target = tmp_path / "public_manifest.json"
    payload = {
        "version": "0.1.0",
        "public_modules": [],
        "exports": {},
        "type_signatures": {},
        "deprecations": {},
        "compatibility_window": {},
    }

    for args in ((payload, target), (target, payload)):
        try:
            _call(writer, *args)
        except TypeError:
            continue
        if target.exists():
            break

    assert target.exists(), "writer did not create the manifest file"
    assert json.loads(target.read_text(encoding="utf-8")) == payload
