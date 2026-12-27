#!/usr/bin/env python3
"""Unit tests for geneforgelang.utils.schema_validator."""

import pytest

from geneforgelang.core.gftypes import ValidationError, ValidationResult
from geneforgelang.utils import schema_validator as sv
from geneforgelang.utils.schema_validator import (
    HAS_JSONSCHEMA,
    comprehensive_validate,
    get_schema_path,
    load_schema,
    validate_gfl_format,
    validate_with_schema,
)


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------

def _codes(result: ValidationResult, kind: str = "errors") -> list[str]:
    return [item.code for item in getattr(result, kind)]


def _messages(result: ValidationResult, kind: str = "errors") -> list[str]:
    return [item.message for item in getattr(result, kind)]


COMPLETE_DESIGN = {
    "entity": "promoter",
    "model": "rbs",
    "objective": {"maximize": "expression"},
    "count": 5,
    "output": "dna_sequence",
}


# ---------------------------------------------------------------------------
# get_schema_path / load_schema
# ---------------------------------------------------------------------------

def test_get_schema_path_points_at_gfl_schema_file():
    path = get_schema_path()

    assert path.name == "gfl.schema.json"
    assert path.parent.name == "schema"
    # schema lives next to the package's schema directory
    assert path.parent.parent.name == "utils" or path.parent.parent.exists()


def test_load_schema_returns_dict_or_none():
    schema = load_schema()

    assert schema is None or isinstance(schema, dict)
    if schema is not None:
        assert get_schema_path().exists()


def test_load_schema_returns_none_when_file_missing(monkeypatch, tmp_path):
    monkeypatch.setattr(sv, "get_schema_path", lambda: tmp_path / "does_not_exist.json")

    assert load_schema() is None


def test_load_schema_returns_none_for_malformed_json(monkeypatch, tmp_path):
    broken = tmp_path / "broken.schema.json"
    broken.write_text("{ this is not json", encoding="utf-8")
    monkeypatch.setattr(sv, "get_schema_path", lambda: broken)

    assert load_schema() is None


def test_load_schema_reads_real_file(monkeypatch, tmp_path):
    good = tmp_path / "good.schema.json"
    good.write_text('{"type": "object", "title": "demo"}', encoding="utf-8")
    monkeypatch.setattr(sv, "get_schema_path", lambda: good)

    schema = load_schema()

    assert schema == {"type": "object", "title": "demo"}


# ---------------------------------------------------------------------------
# validate_with_schema
# ---------------------------------------------------------------------------

def test_validate_with_schema_default_schema_diagnostics():
    result = validate_with_schema({})
    codes = _codes(result) + _codes(result, "warnings")

    if not HAS_JSONSCHEMA:
        assert "SCHEMA_VALIDATOR_UNAVAILABLE" in codes
    elif not get_schema_path().exists():
        assert "SCHEMA_NOT_FOUND" in codes
    else:
        assert all(
            code in {"SCHEMA_VALIDATION", "SCHEMA_NOT_FOUND", "SCHEMA_VALIDATION_ERROR"}
            for code in codes
        )


@pytest.mark.skipif(not HAS_JSONSCHEMA, reason="jsonschema not installed")
def test_validate_with_schema_reports_missing_required_property():
    schema = {
        "type": "object",
        "required": ["name"],
        "properties": {"name": {"type": "string"}},
    }

    result = validate_with_schema({}, schema)

    assert any(e.code == "SCHEMA_VALIDATION" for e in result.errors)
    assert any("name" in msg for msg in _messages(result))
    assert any(e.location == "root" for e in result.errors)


@pytest.mark.skipif(not HAS_JSONSCHEMA, reason="jsonschema not installed")
def test_validate_with_schema_accepts_conforming_data():
    schema = {
        "type": "object",
        "required": ["name"],
        "properties": {"name": {"type": "string"}},
    }

    result = validate_with_schema({"name": "gfl-doc"}, schema)

    assert not result.errors
    assert not result.warnings


@pytest.mark.skipif(not HAS_JSONSCHEMA, reason="jsonschema not installed")
def test_validate_with_schema_nested_error_location():
    schema = {
        "type": "object",
        "properties": {
            "experiment": {
                "type": "object",
                "properties": {"tool": {"type": "string"}},
            }
        },
    }

    result = validate_with_schema({"experiment": {"tool": 42}}, schema)

    assert any(e.location == "experiment.tool" for e in result.errors)


@pytest.mark.skipif(not HAS_JSONSCHEMA, reason="jsonschema not installed")
def test_validate_with_schema_additional_properties_become_warnings():
    schema = {
        "type": "object",
        "additionalProperties": False,
        "properties": {"a": {"type": "string"}},
    }

    result = validate_with_schema({"a": "ok", "b": 1}, schema)

    assert any(
        w.code == "SCHEMA_VALIDATION" and "additional" in w.message.lower()
        for w in result.warnings
    )
    assert not any("additional" in m.lower() for m in _messages(result))


@pytest.mark.skipif(not HAS_JSONSCHEMA, reason="jsonschema not installed")
def test_validate_with_schema_invalid_schema_is_reported_not_raised():
    result = validate_with_schema({}, {"properties": "not-a-dict"})

    assert any(e.code == "SCHEMA_VALIDATION_ERROR" for e in result.errors)
    assert any("Schema validation failed" in m for m in _messages(result))


# ---------------------------------------------------------------------------
# validate_gfl_format - top level blocks
# ---------------------------------------------------------------------------

def test_validate_gfl_format_requires_a_known_top_level_block():
    result = validate_gfl_format({})

    assert any(e.code == "MISSING_REQUIRED_BLOCK" for e in result.errors)
    assert any(e.location == "root" for e in result.errors)


def test_validate_gfl_format_unknown_block_is_still_missing_required_block():
    result = validate_gfl_format({"not_a_block": {"x": 1}})

    assert "MISSING_REQUIRED_BLOCK" in _codes(result)


@pytest.mark.parametrize(
    "block",
    ["experiment", "analyze", "design", "optimize", "simulate", "branch"],
)
def test_validate_gfl_format_accepts_each_top_level_block(block):
    result = validate_gfl_format({block: {}})

    assert "MISSING_REQUIRED_BLOCK" not in _codes(result)


def test_validate_gfl_format_returns_validation_result_objects():
    result = validate_gfl_format({})

    assert isinstance(result, ValidationResult)
    assert all(isinstance(e, ValidationError) for e in result.errors)
    assert all(isinstance(w, ValidationError) for w in result.warnings)


# ---------------------------------------------------------------------------
# validate_gfl_format - experiment block
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "tool,exp_type",
    [
        ("CRISPR_cas9", "sequencing"),
        ("CRISPR_cas12", "analysis"),
        ("RNAseq", "gene_editing"),
        ("ChIPseq", "gene_editing"),
        ("ATACseq", "synthesis"),
    ],
)
def test_validate_gfl_format_warns_on_tool_type_mismatch(tool, exp_type):
    result = validate_gfl_format({"experiment": {"tool": tool, "type": exp_type}})

    assert any(w.code == "TOOL_TYPE_MISMATCH" for w in result.warnings)
    assert any(w.location == "experiment" for w in result.warnings)
    assert not any(e.code == "TOOL_TYPE_MISMATCH" for e in result.errors)


@pytest.mark.parametrize(
    "tool,exp_type",
    [
        ("CRISPR_cas9", "gene_editing"),
        ("CRISPR_cas12", "gene_editing"),
        ("RNAseq", "sequencing"),
        ("ChIPseq", "analysis"),
        ("ATACseq", "sequencing"),
    ],
)
def test_validate_gfl_format_no_warning_for_compatible_tool_type(tool, exp_type):
    result = validate_gfl_format({"experiment": {"tool": tool, "type": exp_type}})

    assert "TOOL_TYPE_MISMATCH" not in _codes(result, "warnings")


def test_validate_gfl_format_unknown_tool_is_not_checked():
    result = validate_gfl_format({"experiment": {"tool": "QuantumSeq", "type": "anything"}})

    assert "TOOL_TYPE_MISMATCH" not in _codes(result, "warnings")


def test_validate_gfl_format_empty_experiment_block_is_accepted():
    result = validate_gfl_format({"experiment": {}})

    assert "TOOL_TYPE_MISMATCH" not in _codes(result, "warnings")
    assert "MISSING_REQUIRED_BLOCK" not in _codes(result)


# ---------------------------------------------------------------------------
# validate_gfl_format - design block
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "field", ["entity", "model", "objective", "count", "output"]
)
def test_validate_gfl_format_reports_each_missing_design_field(field):
    design = {k: v for k, v in COMPLETE_DESIGN.items() if k != field}

    result = validate_gfl_format({"design": design})

    missing = [
        e for e in result.errors if e.code == "MISSING_REQUIRED_FIELD" and e.location == "design"
    ]
    assert len(missing) == 1
    assert f"'{field}'" in missing[0].message


def test_validate_gfl_format_empty_design_reports_all_required_fields():
    result = validate_gfl_format({"design": {}})

    missing_fields = {
        e.message for e in result.errors if e.code == "MISSING_REQUIRED_FIELD"
    }
    for field in ["entity", "model", "objective", "count", "output"]:
        assert any(f"'{field}'" in msg for msg in missing_fields)


def test_validate_gfl_format_complete_design_has_no_missing_field_errors():
    result = validate_gfl_format({"design": dict(COMPLETE_DESIGN)})

    assert "MISSING_REQUIRED_FIELD" not in _codes(result)


# ---------------------------------------------------------------------------
# validate_gfl_format - optimize block
# ---------------------------------------------------------------------------

def test_validate_gfl_format_budget_must_be_a_dictionary():
    result = validate_gfl_format({"optimize": {"budget": "24h"}})

    assert any(
        e.code == "INVALID_BUDGET_TYPE" and e.location == "optimize.budget"
        for e in result.errors
    )


@pytest.mark.parametrize("value", [-1, 0, "100", None, [10]])
def test_validate_gfl_format_max_cost_must_be_positive_number(value):
    result = validate_gfl_format({"optimize": {"budget": {"max_cost": value}}})

    assert any(
        e.code == "INVALID_BUDGET_VALUE" and e.location == "optimize.budget.max_cost"
        for e in result.errors
    )


@pytest.mark.parametrize("value", [-0.5, 0])
def test_validate_gfl_format_convergence_threshold_must_be_positive(value):
    result = validate_gfl_format({"optimize": {"budget": {"convergence_threshold": value}}})

    assert any(
        e.code == "INVALID_BUDGET_VALUE"
        and e.location == "optimize.budget.convergence_threshold"
        for e in result.errors
    )


def test_validate_gfl_format_valid_budget_has_no_budget_errors():
    result = validate_gfl_format(
        {"optimize": {"budget": {"max_cost": 250, "convergence_threshold": 0.01}}}
    )

    assert not any(
        e.code in {"INVALID_BUDGET_VALUE", "INVALID_BUDGET_TYPE"} for e in result.errors
    )


def test_validate_gfl_format_run_block_requires_nested_block():
    result = validate_gfl_format({"optimize": {"run": {}}})

    assert any(
        e.code == "MISSING_NESTED_BLOCK" and e.location == "optimize.run"
        for e in result.errors
    )


def test_validate_gfl_format_run_block_rejects_multiple_nested_blocks():
    result = validate_gfl_format(
        {"optimize": {"run": {"experiment": {}, "analyze": {}}}}
    )

    assert any(e.code == "MULTIPLE_NESTED_BLOCKS" for e in result.errors)


@pytest.mark.parametrize("nested", ["experiment", "analyze"])
def test_validate_gfl_format_run_block_accepts_single_nested_block(nested):
    result = validate_gfl_format({"optimize": {"run": {nested: {}}}})

    assert "MISSING_NESTED_BLOCK" not in _codes(result)
    assert "MULTIPLE_NESTED_BLOCKS" not in _codes(result)


def test_validate_gfl_format_run_block_must_be_a_dictionary():
    result = validate_gfl_format({"optimize": {"run": "quick"}})

    assert any(
        e.code == "INVALID_RUN_TYPE" and e.location == "optimize.run"
        for e in result.errors
    )


# ---------------------------------------------------------------------------
# comprehensive_validate
# ---------------------------------------------------------------------------

def test_comprehensive_validate_includes_format_errors():
    result = comprehensive_validate({})

    assert any(e.code == "MISSING_REQUIRED_BLOCK" for e in result.errors)


def test_comprehensive_validate_returns_all_result_lists():
    result = comprehensive_validate(
        {"experiment": {"tool": "CRISPR_cas9", "type": "gene_editing"}}
    )

    assert isinstance(result, ValidationResult)
    assert isinstance(result.errors, list)
    assert isinstance(result.warnings, list)
    assert isinstance(result.info, list)
    assert all(isinstance(e, ValidationError) for e in result.errors)
    assert all(isinstance(w, ValidationError) for w in result.warnings)


def test_comprehensive_validate_keeps_format_warnings():
    result = comprehensive_validate(
        {"experiment": {"tool": "CRISPR_cas9", "type": "sequencing"}}
    )

    assert any(w.code == "TOOL_TYPE_MISMATCH" for w in result.warnings)


def test_comprehensive_validate_does_not_mutate_input():
    data = {"experiment": {"tool": "CRISPR_cas9", "type": "gene_editing"}}
    snapshot = {"experiment": {"tool": "CRISPR_cas9", "type": "gene_editing"}}

    comprehensive_validate(data)

    assert data == snapshot
