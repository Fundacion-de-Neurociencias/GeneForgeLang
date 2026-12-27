#!/usr/bin/env python3
"""Unit tests for geneforgelang.core.errors."""

from __future__ import annotations

import dataclasses
import json
import os
import sys
from types import SimpleNamespace

import pytest

_TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
_SRC_DIR = os.path.join(os.path.dirname(_TESTS_DIR), "src")
for _candidate in (_TESTS_DIR, _SRC_DIR):
    if os.path.isdir(_candidate) and _candidate not in sys.path:
        sys.path.insert(0, _candidate)

from geneforgelang.core.errors import (  # noqa: E402
    EnhancedValidationError,
    EnhancedValidationResult,
    ErrorCategory,
    ErrorCodes,
    ErrorFix,
    ErrorSeverity,
    SourceLocation,
    create_semantic_error,
    create_syntax_error,
    create_warning,
)
import geneforgelang.core.errors as errors_module  # noqa: E402


# ---------------------------------------------------------------------------
# Enums
# ---------------------------------------------------------------------------


def test_error_severity_values():
    assert ErrorSeverity.CRITICAL.value == "critical"
    assert ErrorSeverity.ERROR.value == "error"
    assert ErrorSeverity.WARNING.value == "warning"
    assert ErrorSeverity.INFO.value == "info"
    assert ErrorSeverity.HINT.value == "hint"


def test_error_severity_is_str_enum():
    assert ErrorSeverity.ERROR == "error"
    assert ErrorSeverity.WARNING in ("warning", "info")
    assert ErrorSeverity("critical") is ErrorSeverity.CRITICAL


def test_error_category_values():
    assert ErrorCategory.SYNTAX.value == "syntax"
    assert ErrorCategory.SEMANTIC.value == "semantic"
    assert ErrorCategory.TYPE.value == "type"
    assert ErrorCategory.PLUGIN.value == "plugin"
    assert ErrorCategory.SCHEMA.value == "schema"
    assert ErrorCategory.PERFORMANCE.value == "performance"
    assert ErrorCategory.SECURITY.value == "security"


def test_error_category_is_str_enum():
    assert ErrorCategory.SEMANTIC == "semantic"
    assert ErrorCategory("syntax") is ErrorCategory.SYNTAX


# ---------------------------------------------------------------------------
# SourceLocation
# ---------------------------------------------------------------------------


def test_source_location_defaults():
    loc = SourceLocation(line=12, column=7)
    assert loc.line == 12
    assert loc.column == 7
    assert loc.file_path is None
    assert loc.length == 1


def test_source_location_str_without_file():
    loc = SourceLocation(line=12, column=7)
    assert str(loc) == "12:7"


def test_source_location_str_uses_basename_only():
    loc = SourceLocation(line=1, column=2, file_path="/very/deep/path/to/workflow.gfl")
    assert str(loc) == "workflow.gfl:1:2"


def test_source_location_str_empty_file_path_is_ignored():
    loc = SourceLocation(line=4, column=4, file_path="")
    assert str(loc) == "4:4"


def test_source_location_length_does_not_affect_str():
    loc = SourceLocation(line=3, column=1, file_path="a.gfl", length=10)
    assert loc.length == 10
    assert str(loc) == "a.gfl:3:1"


def test_source_location_is_frozen_and_hashable():
    loc = SourceLocation(line=1, column=1)
    same = SourceLocation(line=1, column=1)
    assert loc == same
    assert hash(loc) == hash(same)
    assert len({loc, same}) == 1
    with pytest.raises(dataclasses.FrozenInstanceError):
        loc.line = 5  # type: ignore[misc]


def test_source_location_from_yaml_mark_is_one_based():
    mark = SimpleNamespace(line=2, column=5)
    loc = SourceLocation.from_yaml_mark(mark)
    assert loc.line == 3
    assert loc.column == 6
    assert loc.length == 1
    assert loc.file_path is None


def test_source_location_from_yaml_mark_zero_based_input():
    loc = SourceLocation.from_yaml_mark(SimpleNamespace(line=0, column=0))
    assert (loc.line, loc.column) == (1, 1)


def test_source_location_unknown():
    loc = SourceLocation.unknown()
    assert loc.line == 0
    assert loc.column == 0
    assert loc.file_path is None
    assert str(loc) == "0:0"


# ---------------------------------------------------------------------------
# ErrorFix
# ---------------------------------------------------------------------------


def test_error_fix_defaults():
    fix = ErrorFix(description="do something")
    assert fix.description == "do something"
    assert fix.replacement_text is None
    assert fix.location is None


def test_error_fix_str_description_only():
    assert str(ErrorFix(description="rename it")) == "rename it"


def test_error_fix_str_without_location_is_description_only():
    fix = ErrorFix(description="rename it", replacement_text="title")
    assert str(fix) == "rename it"


def test_error_fix_str_without_replacement_is_description_only():
    fix = ErrorFix(description="rename it", location=SourceLocation(line=1, column=2))
    assert str(fix) == "rename it"


def test_error_fix_str_with_replacement_and_location():
    fix = ErrorFix(
        description="rename it",
        replacement_text="title",
        location=SourceLocation(line=4, column=9, file_path="wf.gfl"),
    )
    assert str(fix) == "rename it (replace at wf.gfl:4:9 with 'title')"


# ---------------------------------------------------------------------------
# EnhancedValidationError
# ---------------------------------------------------------------------------


def test_error_defaults():
    err = EnhancedValidationError(message="boom", code="SEMANTIC001")
    assert err.message == "boom"
    assert err.code == "SEMANTIC001"
    assert err.severity == ErrorSeverity.ERROR
    assert err.category == ErrorCategory.SEMANTIC
    assert err.location is None
    assert err.context == {}
    assert err.suggested_fixes == []
    assert err.related_errors == []


def test_error_default_containers_are_not_shared():
    a = EnhancedValidationError(message="a", code="SEMANTIC001")
    b = EnhancedValidationError(message="b", code="SEMANTIC001")
    a.add_fix("x")
    a.add_context("k", 1)
    assert b.suggested_fixes == []
    assert b.context == {}


def test_error_code_is_kept_when_already_prefixed():
    err = EnhancedValidationError(message="m", code="SEMANTIC007")
    assert err.code == "SEMANTIC007"


def test_error_code_is_prefixed_with_category_when_missing():
    err = EnhancedValidationError(message="m", code="001", category=ErrorCategory.TYPE)
    assert err.code == "TYPE001"


def test_error_code_from_other_category_is_prefixed_with_own_category():
    err = EnhancedValidationError(
        message="m", code="TYPE001", category=ErrorCategory.SEMANTIC
    )
    assert err.code == "SEMANTICTYPE001"


def test_error_add_fix_returns_self_and_uses_error_location():
    loc = SourceLocation(line=2, column=3, file_path="a.gfl")
    err = EnhancedValidationError(message="m", code="SEMANTIC001", location=loc)
    returned = err.add_fix("fix it")
    assert returned is err
    assert len(err.suggested_fixes) == 1
    fix = err.suggested_fixes[0]
    assert fix.description == "fix it"
    assert fix.replacement_text is None
    assert fix.location is loc


def test_error_add_fix_with_explicit_location_and_replacement():
    err = EnhancedValidationError(message="m", code="SEMANTIC001")
    target = SourceLocation(line=9, column=9)
    err.add_fix("replace", replacement="value", location=target)
    fix = err.suggested_fixes[0]
    assert fix.replacement_text == "value"
    assert fix.location is target
    assert str(fix) == "replace (replace at 9:9 with 'value')"


def test_error_add_context_returns_self_and_chains():
    err = EnhancedValidationError(message="m", code="SEMANTIC001")
    returned = err.add_context("field", "name").add_context("count", 3)
    assert returned is err
    assert err.context == {"field": "name", "count": 3}


def test_error_str_minimal():
    err = EnhancedValidationError(message="boom", code="SEMANTIC001")
    assert str(err) == "boom (SEMANTIC001)"


def test_error_str_includes_severity_when_not_error():
    err = create_syntax_error("bad yaml")
    assert str(err) == "[CRITICAL] bad yaml (" + err.code + ")"


def test_error_str_includes_location():
    err = EnhancedValidationError(
        message="boom",
        code="SEMANTIC001",
        location=SourceLocation(line=1, column=3, file_path="a.gfl"),
    )
    assert str(err) == "a.gfl:1:3: boom (SEMANTIC001)"


def test_error_str_includes_context_and_fixes():
    err = EnhancedValidationError(message="boom", code="SEMANTIC001")
    err.add_context("field", "name")
    err.add_fix("rename it")
    text = str(err)
    assert text.startswith("boom (SEMANTIC001)")
    assert "Context: field=name" in text
    assert "Suggested fixes:" in text
    assert "- rename it" in text


# ---------------------------------------------------------------------------
# Factory helpers
# ---------------------------------------------------------------------------


def test_create_syntax_error_defaults():
    err = create_syntax_error("bad yaml")
    assert err.message == "bad yaml"
    assert err.severity == ErrorSeverity.CRITICAL
    assert err.category == ErrorCategory.SYNTAX
    assert err.code == ErrorCodes.SYNTAX_INVALID_YAML
    assert err.code.startswith("SYNTAX")
    assert err.location is None


def test_create_syntax_error_with_location_and_code():
    loc = SourceLocation(line=5, column=6)
    err = create_syntax_error("bad", location=loc, code="SYNTAX099")
    assert err.location is loc
    assert err.code == "SYNTAX099"


def test_create_semantic_error_defaults():
    err = create_semantic_error("nope")
    assert err.severity == ErrorSeverity.ERROR
    assert err.category == ErrorCategory.SEMANTIC
    assert err.code == ErrorCodes.SEMANTIC_INVALID_FIELD_TYPE
    assert err.location is None


def test_create_semantic_error_custom_code_kept():
    err = create_semantic_error("nope", code="SEMANTIC007")
    assert err.code == "SEMANTIC007"
    assert err.severity == ErrorSeverity.ERROR
    assert err.category == ErrorCategory.SEMANTIC


def test_create_semantic_error_with_location():
    loc = SourceLocation(line=3, column=4)
    err = create_semantic_error("nope", loc)
    assert err.location is loc


def test_create_warning_defaults():
    err = create_warning("careful")
    assert err.severity == ErrorSeverity.WARNING
    assert err.category == ErrorCategory.SEMANTIC
    assert err.location is None


def test_create_warning_default_code_is_prefixed_with_category():
    # "WARNING001" does not start with "SEMANTIC", so __post_init__ prefixes it.
    err = create_warning("careful")
    assert err.code == "SEMANTICWARNING001"


def test_create_warning_with_matching_category_code_is_kept():
    err = create_warning(
        "slow",
        category=ErrorCategory.PERFORMANCE,
        code=ErrorCodes.PERFORMANCE_LARGE_DATASET,
    )
    assert err.code == "PERFORMANCE001"
    assert err.category == ErrorCategory.PERFORMANCE
    assert err.severity == ErrorSeverity.WARNING


# ---------------------------------------------------------------------------
# ErrorCodes
# ---------------------------------------------------------------------------


def test_error_codes_semantic_block():
    assert ErrorCodes.SEMANTIC_UNKNOWN_STRATEGY == "SEMANTIC004"
    assert ErrorCodes.SEMANTIC_INVALID_PARAMETER == "SEMANTIC005"
    assert ErrorCodes.SEMANTIC_MISSING_EXPERIMENT_BLOCK == "SEMANTIC006"
    assert ErrorCodes.SEMANTIC_VARIABLE_REDEFINITION == "SEMANTIC007"
    assert ErrorCodes.SEMANTIC_UNDEFINED_VARIABLE == "SEMANTIC008"
    assert ErrorCodes.SEMANTIC_UNDEFINED_HYPOTHESIS == "SEMANTIC009"
    assert ErrorCodes.SEMANTIC_UNDEFINED_ENTITY_REFERENCE == "SEMANTIC010"


def test_error_codes_contract_and_schema_blocks():
    assert ErrorCodes.SEMANTIC_INVALID_CONTRACT == "SEMANTIC100"
    assert ErrorCodes.SEMANTIC_CONTRACT_MISMATCH == "SEMANTIC101"
    assert ErrorCodes.SEMANTIC_MISSING_CONTRACT == "SEMANTIC102"
    assert ErrorCodes.SEMANTIC_INVALID_SCHEMA_FILE == "SEMANTIC200"
    assert ErrorCodes.SEMANTIC_SCHEMA_NOT_FOUND == "SEMANTIC201"
    assert ErrorCodes.SEMANTIC_INVALID_SCHEMA_DEFINITION == "SEMANTIC202"


def test_error_codes_other_categories():
    assert ErrorCodes.TYPE_INVALID_TYPE == "TYPE001"
    assert ErrorCodes.TYPE_MISSING_TYPE_INFO == "TYPE002"
    assert ErrorCodes.TYPE_INCOMPATIBLE_TYPES == "TYPE003"
    assert ErrorCodes.PLUGIN_NOT_FOUND == "PLUGIN001"
    assert ErrorCodes.PLUGIN_LOAD_FAILED == "PLUGIN002"
    assert ErrorCodes.PLUGIN_INVALID_METHOD == "PLUGIN003"
    assert ErrorCodes.PLUGIN_EXECUTION_FAILED == "PLUGIN004"
    assert ErrorCodes.SCHEMA_VALIDATION_FAILED == "SCHEMA001"
    assert ErrorCodes.SCHEMA_MISSING_PROPERTY == "SCHEMA002"
    assert ErrorCodes.SCHEMA_INVALID_FORMAT == "SCHEMA003"
    assert ErrorCodes.PERFORMANCE_LARGE_DATASET == "PERFORMANCE001"
    assert ErrorCodes.PERFORMANCE_INEFFICIENT_OPERATION == "PERFORMANCE002"
    assert ErrorCodes.SECURITY_UNSAFE_OPERATION == "SECURITY001"
    assert ErrorCodes.SECURITY_UNTRUSTED_INPUT == "SECURITY002"


# ---------------------------------------------------------------------------
# to_dict
# ---------------------------------------------------------------------------


def test_to_dict_returns_plain_dict():
    err = EnhancedValidationError(message="boom", code="SEMANTIC001")
    data = err.to_dict()
    assert isinstance(data, dict)
    assert data["message"] == "boom"
    assert data["code"] == "SEMANTIC001"
    assert data["category"] == ErrorCategory.SEMANTIC
    assert data["severity"] == ErrorSeverity.ERROR
    assert data["location"] is None
    # Fully JSON serializable round trip.
    assert json.loads(json.dumps(data)) == data


def test_to_dict_without_location_or_extras():
    err = EnhancedValidationError(message="boom", code="SEMANTIC001")
    data = err.to_dict()
    assert data["message"] == "boom"
    assert data["code"] == "SEMANTIC001"
    assert data["category"] == ErrorCategory.SEMANTIC
    assert data["severity"] == ErrorSeverity.ERROR
    assert data["location"] is None
    assert json.loads(json.dumps(data))["message"] == "boom"


def test_to_dict_with_location():
    err = EnhancedValidationError(
        message="bad field",
        code="SEMANTIC001",
        location=SourceLocation(line=1, column=3, file_path="a.gfl"),
    )
    data = err.to_dict()
    loc = data["location"]
    assert loc is not None
    assert loc["line"] == 1
    assert loc["column"] == 3
    assert loc["file"] == "a.gfl"


def test_to_dict_with_context_and_fixes():
    err = EnhancedValidationError(
        message="bad field",
        code="SEMANTIC001",
        location=SourceLocation(line=1, column=3, file_path="a.gfl"),
    )
    err.add_context("field", "name")
    err.add_fix("rename the field", replacement="title")
    data = err.to_dict()
    assert data["context"] == {"field": "name"}
    blob = json.dumps(data, default=str)
    assert "rename the field" in blob
    assert "title" in blob


def test_to_dict_reflects_code_prefixing():
    err = create_warning("careful")
    data = err.to_dict()
    assert data["code"] == "SEMANTICWARNING001"
    assert data["severity"] == ErrorSeverity.WARNING


# ---------------------------------------------------------------------------
# Module surface
# ---------------------------------------------------------------------------


def test_module_exports_all_names():
    for name in errors_module.__all__:
        assert hasattr(errors_module, name), name
    for name in (
        "ErrorSeverity",
        "ErrorCategory",
        "SourceLocation",
        "ErrorFix",
        "EnhancedValidationError",
        "EnhancedValidationResult",
        "ErrorCodes",
        "create_syntax_error",
        "create_semantic_error",
        "create_warning",
    ):
        assert name in errors_module.__all__


def test_enhanced_validation_result_is_importable():
    assert EnhancedValidationResult is not None
    assert EnhancedValidationResult is getattr(errors_module, "EnhancedValidationResult")
