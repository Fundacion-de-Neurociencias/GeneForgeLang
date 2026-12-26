#!/usr/bin/env python3
"""Unit tests for ``geneforgelang.core.advanced_validator``.

The module exposes a single public entry point, ``validate_with_rules(ast)``,
which validates a list of ``(operation, args)`` entries against a JSON rules
file that is resolved *relative to the module file itself*
(``Path(__file__).parent.parent.parent / "rules.json"``).

Because the rules file location is derived from ``__file__``, the tests below
redirect the module's ``__file__`` to a temporary package layout containing a
real ``rules.json``.  No part of the validator is mocked: the real function
runs against a real JSON file on disk, so genuine bugs (wrong path handling,
BOM handling, early returns, missing-key detection, ...) are still caught.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from geneforgelang.core import advanced_validator as advanced_validator

validate_with_rules = advanced_validator.validate_with_rules


# --------------------------------------------------------------------------- #
# Rules used by the temporary (redirected) package layout
# --------------------------------------------------------------------------- #

RULES = {
    "create_gene": {
        "name": "string",  # scalar rule -> only presence is enforced
        "organism": ["Homo sapiens", "Mus musculus"],  # list rule -> membership
    },
    "align": {
        "method": ["needleman_wunsch", "smith_waterman"],
        "threshold": "number",
    },
}


def _real_rules_path() -> Path:
    module_file = getattr(advanced_validator, "__file__", None)
    if not module_file:  # pragma: no cover - defensive
        return Path.cwd() / "rules.json"
    path = Path(module_file).resolve()
    parents = path.parents
    base = parents[2] if len(parents) >= 3 else (parents[-1] if parents else path.parent)
    return base / "rules.json"


REAL_RULES_PATH = _real_rules_path()


@pytest.fixture
def rules_env(tmp_path, monkeypatch):
    """Create ``<tmp>/geneforgelang/core/advanced_validator.py`` + ``<tmp>/rules.json``.

    The module resolves the rules file as ``__file__`` -> up three levels, so
    pointing ``__file__`` at the stub makes the real code read the real file.
    """
    package_dir = tmp_path / "geneforgelang" / "core"
    package_dir.mkdir(parents=True)
    stub = package_dir / "advanced_validator.py"
    stub.write_text("", encoding="utf-8")

    rules_file = tmp_path / "rules.json"
    rules_file.write_text(json.dumps(RULES), encoding="utf-8")

    monkeypatch.setattr(advanced_validator, "__file__", str(stub), raising=False)
    return rules_file


def valid_entry(operation: str, rules: dict | None = None) -> tuple:
    """Build an entry that satisfies every rule declared for ``operation``."""
    rules = RULES if rules is None else rules
    args = {}
    for key, expected in rules[operation].items():
        args[key] = expected[0] if isinstance(expected, list) else "some-value"
    return (operation, args)


# --------------------------------------------------------------------------- #
# Public API
# --------------------------------------------------------------------------- #

def test_module_imports_and_exposes_public_validation_api():
    assert callable(validate_with_rules)
    assert validate_with_rules.__name__ == "validate_with_rules"


def test_empty_ast_is_valid(rules_env):
    assert validate_with_rules([]) is True


def test_valid_entries_are_accepted(rules_env):
    entries = [valid_entry("create_gene"), valid_entry("align")]
    assert validate_with_rules(entries) is True


def test_entries_may_be_sequences_other_than_tuples(rules_env):
    entries = [["create_gene", {"name": "BRCA1", "organism": "Homo sapiens"}]]
    assert validate_with_rules(entries) is True


def test_unknown_operation_has_no_rules_and_is_accepted(rules_env):
    assert validate_with_rules([("not_a_known_operation", {"anything": 1})]) is True


def test_extra_arguments_are_ignored(rules_env):
    entry = ("create_gene", {"name": "BRCA1", "organism": "Homo sapiens", "extra": 3})
    assert validate_with_rules([entry]) is True


def test_scalar_rule_only_enforces_presence(rules_env):
    entry = ("align", {"method": "smith_waterman", "threshold": None})
    assert validate_with_rules([entry]) is True


# --------------------------------------------------------------------------- #
# Rejection paths
# --------------------------------------------------------------------------- #

def test_missing_required_argument_is_rejected(rules_env, capsys):
    entry = ("create_gene", {"organism": "Homo sapiens"})  # 'name' missing
    assert validate_with_rules([entry]) is False
    out = capsys.readouterr().out
    assert "name" in out
    assert "create_gene" in out


def test_value_outside_allowed_list_is_rejected(rules_env, capsys):
    entry = ("create_gene", {"name": "BRCA1", "organism": "SARS-CoV-2"})
    assert validate_with_rules([entry]) is False
    out = capsys.readouterr().out
    assert "organism" in out
    assert "SARS-CoV-2" in out


def test_every_required_key_is_checked_independently(rules_env):
    for missing in RULES["create_gene"]:
        args = {"name": "BRCA1", "organism": "Homo sapiens"}
        args.pop(missing)
        assert validate_with_rules([("create_gene", args)]) is False, missing


def test_validation_stops_at_first_failing_entry(rules_env, capsys):
    entries = [("align", {}), ("create_gene", {})]
    assert validate_with_rules(entries) is False
    out = capsys.readouterr().out
    assert "align" in out
    assert "create_gene" not in out


def test_entry_without_two_fields_raises_value_error(rules_env):
    with pytest.raises(ValueError):
        validate_with_rules([("create_gene", {}, "unexpected")])


# --------------------------------------------------------------------------- #
# Rules-file handling (real file on disk)
# --------------------------------------------------------------------------- #

def test_rules_file_with_bom_is_parsed(rules_env):
    rules_env.write_text(json.dumps(RULES), encoding="utf-8-sig")
    assert validate_with_rules([valid_entry("create_gene")]) is True


def test_malformed_rules_file_raises_json_error(rules_env):
    rules_env.write_text("{not valid json", encoding="utf-8")
    with pytest.raises(json.JSONDecodeError):
        validate_with_rules([])


def test_missing_rules_file_raises_file_not_found(tmp_path, monkeypatch):
    package_dir = tmp_path / "geneforgelang" / "core"
    package_dir.mkdir(parents=True)
    stub = package_dir / "advanced_validator.py"
    stub.write_text("", encoding="utf-8")
    monkeypatch.setattr(advanced_validator, "__file__", str(stub), raising=False)
    with pytest.raises(FileNotFoundError):
        validate_with_rules([])


def test_rules_are_reloaded_on_every_call(rules_env):
    assert validate_with_rules([valid_entry("create_gene")]) is True

    # 'name' is no longer required by the (rewritten) rules file.
    rules_env.write_text(
        json.dumps({"create_gene": {"organism": ["Homo sapiens"]}}), encoding="utf-8"
    )
    assert validate_with_rules([("create_gene", {"organism": "Homo sapiens"})]) is True


# --------------------------------------------------------------------------- #
# Robustness
# --------------------------------------------------------------------------- #

def test_module_remains_usable_after_repeated_invalid_input(rules_env, capsys):
    for _ in range(5):
        assert validate_with_rules([("align", {"method": "needleman_wunsch"})]) is False
    capsys.readouterr()
    assert validate_with_rules([valid_entry("align")]) is True
    assert validate_with_rules([("align", {"method": "unknown"})]) is False


def test_return_value_is_always_a_bool(rules_env):
    assert isinstance(validate_with_rules([]), bool)
    assert isinstance(validate_with_rules([("align", {})]), bool)


# --------------------------------------------------------------------------- #
# Repository rules file (only when it ships with the checkout)
# --------------------------------------------------------------------------- #

requires_real_rules = pytest.mark.skipif(
    not REAL_RULES_PATH.is_file(),
    reason="repository rules.json is not present at the resolved module path",
)


@requires_real_rules
def test_repository_rules_file_is_usable():
    rules = json.loads(REAL_RULES_PATH.read_text(encoding="utf-8-sig"))
    assert isinstance(rules, dict)
    assert validate_with_rules([]) is True

    for operation, op_rules in rules.items():
        if not isinstance(op_rules, dict) or not op_rules:
            continue
        # An operation that declares required keys must reject empty arguments.
        assert validate_with_rules([(operation, {})]) is False, operation


@requires_real_rules
def test_repository_rules_entries_with_full_arguments_are_accepted():
    rules = json.loads(REAL_RULES_PATH.read_text(encoding="utf-8-sig"))
    entries = []
    for operation, op_rules in rules.items():
        if not isinstance(op_rules, dict):
            continue
        args = {}
        for key, expected in op_rules.items():
            args[key] = expected[0] if isinstance(expected, list) and expected else "value"
        entries.append((operation, args))
    assert validate_with_rules(entries) is True
