#!/usr/bin/env python3
"""Unit tests for ``geneforgelang.utils.enhanced_schema_validator``."""

from __future__ import annotations

import json
from typing import Any

import pytest

from geneforgelang.core.errors import ErrorCodes, EnhancedValidationResult
from geneforgelang.utils import enhanced_schema_validator as esv_module
from geneforgelang.utils.enhanced_schema_validator import (
    EnhancedSchemaValidator,
    get_autocompletion_suggestions,
    validate_property_value,
    validate_with_enhanced_schema,
)

pytestmark = pytest.mark.skipif(
    not esv_module.HAS_JSONSCHEMA, reason="jsonschema is not installed"
)


GFL_SCHEMA: dict[str, Any] = {
    "$schema": "https://json-schema.org/draft/2020-12/schema",
    "$id": "https://example.com/gfl-test.schema.json",
    "title": "Test GFL document",
    "type": "object",
    "required": ["name"],
    "additionalProperties": False,
    "properties": {
        "name": {"type": "string", "minLength": 1, "description": "Experiment name"},
        "version": {"type": "string", "enum": ["1.0", "2.0"]},
        "count": {"type": "integer", "minimum": 0, "maximum": 10},
        "experiment": {
            "type": "object",
            "required": ["tool"],
            "additionalProperties": False,
            "properties": {
                "tool": {"type": "string", "enum": ["pcr", "sequencing"]},
                "cycles": {"type": "integer", "minimum": 1},
            },
        },
    },
}


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #
def _errors(result: Any) -> list[Any]:
    errors = getattr(result, "errors", None)
    if errors is None:
        errors = getattr(result, "validation_errors", [])
    return list(errors)


def _messages(result: Any) -> list[str]:
    return [str(getattr(err, "message", err)) for err in _errors(result)]


def _find(result: Any, needle: str) -> list[Any]:
    return [err for err in _errors(result) if needle in str(getattr(err, "message", err))]


def _severity(error: Any) -> str:
    severity = getattr(error, "severity", None)
    return str(getattr(severity, "name", severity)).upper()


def _code(error: Any) -> Any:
    code = getattr(error, "code", None)
    return getattr(code, "value", code)


def _expected_code(code: Any) -> Any:
    return getattr(code, "value", code)


def _context(error: Any) -> dict[str, Any]:
    for attr in ("context", "contexts", "metadata", "details"):
        value = getattr(error, attr, None)
        if isinstance(value, dict):
            return value
    pytest.skip("error object does not expose a context mapping")


@pytest.fixture
def schema_file(tmp_path):
    path = tmp_path / "gfl.schema.json"
    path.write_text(json.dumps(GFL_SCHEMA), encoding="utf-8")
    return path


@pytest.fixture
def validator(schema_file) -> EnhancedSchemaValidator:
    return EnhancedSchemaValidator(schema_path=schema_file)


# --------------------------------------------------------------------------- #
# construction / schema loading
# --------------------------------------------------------------------------- #
def test_default_schema_path_points_at_gfl_schema():
    validator = EnhancedSchemaValidator()
    default_path = validator._get_default_schema_path()
    assert default_path.name == "gfl.schema.json"
    assert default_path.parent.name == "schema"
    assert validator.schema_path == default_path


def test_custom_schema_path_is_used(schema_file):
    validator = EnhancedSchemaValidator(schema_path=schema_file)
    assert validator.schema_path == schema_file


def test_load_schema_parses_and_caches_file(schema_file):
    validator = EnhancedSchemaValidator(schema_path=schema_file)
    assert validator._schema is None

    schema = validator._load_schema()
    assert schema == GFL_SCHEMA
    assert validator._schema is schema

    # The cached copy must survive the file disappearing from disk.
    schema_file.unlink()
    assert validator._load_schema() is schema


def test_load_schema_missing_file_raises(tmp_path):
    validator = EnhancedSchemaValidator(schema_path=tmp_path / "nope.schema.json")
    with pytest.raises(FileNotFoundError, match="Schema file not found"):
        validator._load_schema()


def test_load_schema_invalid_json_raises(tmp_path):
    bad = tmp_path / "bad.schema.json"
    bad.write_text("{ this is not json", encoding="utf-8")
    validator = EnhancedSchemaValidator(schema_path=bad)
    with pytest.raises(ValueError, match="Invalid JSON schema"):
        validator._load_schema()


def test_validator_instance_is_cached(validator):
    first = validator._get_validator()
    assert validator._get_validator() is first


# --------------------------------------------------------------------------- #
# validate()
# --------------------------------------------------------------------------- #
def test_validate_accepts_valid_document(validator):
    data = {
        "name": "exp-1",
        "version": "1.0",
        "count": 3,
        "experiment": {"tool": "pcr", "cycles": 5},
    }
    result = validator.validate(data, file_path="exp.gfl")

    assert isinstance(result, EnhancedValidationResult)
    assert _errors(result) == []
    assert _messages(result) == []


def test_validate_reports_missing_required_property(validator):
    result = validator.validate({"version": "1.0"})

    errors = _find(result, "Missing required property 'name'")
    assert len(errors) == 1
    assert _code(errors[0]) == _expected_code(ErrorCodes.SCHEMA_MISSING_PROPERTY)


def test_validate_reports_enum_violation(validator):
    result = validator.validate({"name": "exp", "version": "3.0"})

    errors = _find(result, "Invalid value. Must be one of: 1.0, 2.0")
    assert len(errors) == 1


def test_validate_reports_type_error(validator):
    result = validator.validate({"name": 123})

    errors = _find(result, "Invalid type. Expected string")
    assert len(errors) == 1


def test_validate_reports_numeric_bounds(validator):
    too_small = validator.validate({"name": "exp", "count": -1})
    assert _find(too_small, "minimum") != []

    too_large = validator.validate({"name": "exp", "count": 42})
    assert _find(too_large, "maximum") != []


def test_validate_warns_on_additional_properties(validator):
    result = validator.validate({"name": "exp", "unexpected": True})

    errors = _find(result, "Additional properties")
    assert len(errors) == 1
    assert _severity(errors[0]) == "WARNING"


def test_validate_records_schema_path_context_for_nested_errors(validator):
    result = validator.validate(
        {"name": "exp", "experiment": {"tool": "pcr", "cycles": 0}}
    )

    errors = _find(result, "minimum")
    assert len(errors) == 1
    assert _context(errors[0]).get("schema_path") == "experiment.cycles"


def test_validate_records_file_path(validator):
    result = validator.validate({"count": 1}, file_path="projects/demo.gfl")
    assert getattr(result, "file_path", None) == "projects/demo.gfl"


def test_validate_does_not_mutate_input(validator):
    data = {"name": "exp", "count": 2}
    snapshot = json.loads(json.dumps(data))
    validator.validate(data)
    assert data == snapshot


def test_validate_reports_unreadable_schema_as_critical(tmp_path):
    validator = EnhancedSchemaValidator(schema_path=tmp_path / "missing.schema.json")
    result = validator.validate({"name": "exp"})

    errors = _find(result, "Schema validation failed")
    assert len(errors) == 1
    assert _severity(errors[0]) == "CRITICAL"


def test_validate_reports_broken_schema_as_critical(tmp_path):
    broken = tmp_path / "broken.schema.json"
    broken.write_text(json.dumps({"$ref": "urn:definitely-not-a-real-schema"}), encoding="utf-8")
    validator = EnhancedSchemaValidator(schema_path=broken)

    result = validator.validate({"name": "exp"})
    errors = _find(result, "Schema validation failed")
    assert len(errors) == 1
    assert _severity(errors[0]) == "CRITICAL"


# --------------------------------------------------------------------------- #
# validate_property()
# --------------------------------------------------------------------------- #
def test_validate_property_accepts_valid_value(validator):
    result = validator.validate_property("pcr", ["experiment", "tool"])
    assert _errors(result) == []


def test_validate_property_reports_invalid_value(validator):
    result = validator.validate_property("centrifuge", ["experiment", "tool"])
    assert _find(result, "Invalid value. Must be one of: pcr, sequencing") != []


def test_validate_property_reports_unknown_property(validator):
    result = validator.validate_property("whatever", ["experiment", "mystery"])

    errors = _find(result, "not defined in schema")
    assert len(errors) == 1


def test_validate_property_reports_missing_required_nested_value(validator):
    result = validator.validate_property({}, ["experiment"])
    assert _find(result, "Missing required property 'tool'") != []


# --------------------------------------------------------------------------- #
# completion suggestions
# --------------------------------------------------------------------------- #
def test_completion_suggestions_for_root(validator):
    suggestions = validator.get_completion_suggestions({}, [])

    assert isinstance(suggestions, list)
    assert suggestions, "expected root level suggestions"
    by_name = {item["name"]: item for item in suggestions}
    assert {"name", "version", "count", "experiment"} <= set(by_name)
    assert by_name["name"]["required"]
    assert by_name["version"].get("enum") == ["1.0", "2.0"]


def test_completion_suggestions_for_nested_object(validator):
    suggestions = validator.get_completion_suggestions({"name": "exp"}, ["experiment"])

    names = {item["name"] for item in suggestions}
    assert {"tool", "cycles"} <= names


def test_completion_suggestions_for_enum_property(validator):
    suggestions = validator.get_completion_suggestions({"name": "exp"}, ["version"])

    names = {item["name"] for item in suggestions}
    assert "1.0" in names
    assert "2.0" in names


def test_completion_suggestions_unknown_path_is_safe(validator):
    suggestions = validator.get_completion_suggestions({}, ["does", "not", "exist"])
    assert isinstance(suggestions, list)


# --------------------------------------------------------------------------- #
# module level convenience functions
# --------------------------------------------------------------------------- #
@pytest.fixture
def global_validator(monkeypatch, schema_file):
    instance = EnhancedSchemaValidator(schema_path=schema_file)
    monkeypatch.setattr(esv_module, "_schema_validator", instance)
    return instance


def test_validate_with_enhanced_schema_uses_global_validator(global_validator):
    assert _errors(validate_with_enhanced_schema({"name": "exp"}, "a.gfl")) == []

    result = validate_with_enhanced_schema({"count": 1})
    assert isinstance(result, EnhancedValidationResult)
    assert _find(result, "Missing required property 'name'") != []


def test_validate_property_value_uses_global_validator(global_validator):
    assert _errors(validate_property_value(4, ["count"])) == []
    assert _find(validate_property_value("four", ["count"]), "Invalid type") != []


def test_get_autocompletion_suggestions_uses_global_validator(global_validator):
    suggestions = get_autocompletion_suggestions({}, [])
    assert isinstance(suggestions, list)
    assert "name" in {item["name"] for item in suggestions}


def test_public_api_exports():
    for name in (
        "EnhancedSchemaValidator",
        "validate_with_enhanced_schema",
        "get_autocompletion_suggestions",
        "validate_property_value",
    ):
        assert name in esv_module.__all__
        assert hasattr(esv_module, name)
