#!/usr/bin/env python3
"""Unit tests for geneforgelang.utils.schema."""

from __future__ import annotations

from pathlib import Path

import pytest

from geneforgelang.core.errors import EnhancedValidationResult
from geneforgelang.utils.schema import (
    SchemaDefinition,
    SchemaLoader,
    get_global_schema_loader,
    load_schemas_from_files,
)


VALID_SCHEMA_YAML = """
schemas:
  Gene:
    type: object
    description: A gene record
    attributes:
      id:
        type: string
      name:
        type: string
  Sample:
    type: object
    attributes:
      label:
        type: string
"""

GENE_ONLY_YAML = """
schemas:
  Gene:
    type: object
    attributes:
      id:
        type: string
"""

SAMPLE_ONLY_YAML = """
schemas:
  Sample:
    type: object
    attributes:
      label:
        type: string
"""


def _errors(result: EnhancedValidationResult) -> list:
    """Return the raw error list collected on a validation result."""
    return list(getattr(result, "errors", None) or [])


def _messages(result: EnhancedValidationResult) -> list[str]:
    """Extract human readable messages from a validation result."""
    messages: list[str] = []
    for err in _errors(result):
        if isinstance(err, dict):
            messages.append(str(err.get("message", err)))
        else:
            messages.append(str(getattr(err, "message", err)))
    return messages


def _write(path: Path, text: str) -> Path:
    path.write_text(text, encoding="utf-8")
    return path


@pytest.fixture
def result() -> EnhancedValidationResult:
    return EnhancedValidationResult()


@pytest.fixture
def loader() -> SchemaLoader:
    return SchemaLoader()


@pytest.fixture(autouse=True)
def reset_global_loader():
    """Ensure the module level loader never leaks state between tests."""
    global_loader = get_global_schema_loader()
    global_loader.clear()
    yield global_loader
    global_loader.clear()


# --------------------------------------------------------------------------- #
# SchemaDefinition
# --------------------------------------------------------------------------- #


def test_schema_definition_reads_type_attributes_and_description():
    schema = SchemaDefinition(
        "Gene",
        {
            "type": "object",
            "description": "A gene record",
            "attributes": {"id": {"type": "string"}},
        },
    )

    assert schema.name == "Gene"
    assert schema.base_type == "object"
    assert schema.attributes == {"id": {"type": "string"}}
    assert schema.description == "A gene record"


def test_schema_definition_defaults_for_optional_keys():
    schema = SchemaDefinition("Sample", {"type": "object"})

    assert schema.name == "Sample"
    assert schema.base_type == "object"
    assert schema.attributes == {}
    assert schema.description == ""


def test_schema_definition_validate_accepts_well_formed_schema(result):
    schema = SchemaDefinition(
        "Gene",
        {"type": "object", "attributes": {"id": {"type": "string"}}},
    )

    assert schema.validate_definition(result) is True
    assert _errors(result) == []


def test_schema_definition_validate_requires_type_field(result):
    schema = SchemaDefinition("Gene", {"attributes": {"id": {"type": "string"}}})

    assert schema.validate_definition(result) is False
    assert any("Gene" in m and "type" in m for m in _messages(result))


def test_schema_definition_validate_rejects_non_string_type(result):
    schema = SchemaDefinition("Gene", {"type": 42, "attributes": {}})

    assert schema.validate_definition(result) is False
    assert any("string" in m for m in _messages(result))


def test_schema_definition_validate_rejects_non_dict_attribute(result):
    schema = SchemaDefinition(
        "Gene",
        {"type": "object", "attributes": {"id": "string"}},
    )

    assert schema.validate_definition(result) is False
    assert any("id" in m for m in _messages(result))


def test_schema_definition_validate_requires_attribute_type(result):
    schema = SchemaDefinition(
        "Gene",
        {"type": "object", "attributes": {"id": {"description": "no type here"}}},
    )

    assert schema.validate_definition(result) is False
    assert any("id" in m and "type" in m for m in _messages(result))


# --------------------------------------------------------------------------- #
# SchemaLoader.load_schema_file
# --------------------------------------------------------------------------- #


def test_load_schema_file_registers_all_schemas(tmp_path, loader, result):
    path = _write(tmp_path / "schema.yaml", VALID_SCHEMA_YAML)

    assert loader.load_schema_file(path, result) is True

    schemas = loader.get_all_schemas()
    assert set(schemas) == {"Gene", "Sample"}
    assert schemas["Gene"].base_type == "object"
    assert schemas["Gene"].description == "A gene record"
    assert schemas["Gene"].attributes == {
        "id": {"type": "string"},
        "name": {"type": "string"},
    }
    assert schemas["Sample"].description == ""
    assert loader.loaded_files == [str(path)]
    assert _errors(result) == []


def test_load_schema_file_accepts_string_path(tmp_path, loader, result):
    path = _write(tmp_path / "schema.yaml", GENE_ONLY_YAML)

    assert loader.load_schema_file(str(path), result) is True
    assert loader.get_schema("Gene") is not None
    assert loader.loaded_files == [str(path)]


def test_load_schema_file_reports_missing_file(tmp_path, loader, result):
    missing = tmp_path / "does_not_exist.yaml"

    assert loader.load_schema_file(missing, result) is False
    assert loader.get_all_schemas() == {}
    assert loader.loaded_files == []
    assert any("not found" in m for m in _messages(result))


def test_load_schema_file_is_idempotent_for_same_path(tmp_path, loader, result):
    path = _write(tmp_path / "schema.yaml", GENE_ONLY_YAML)

    assert loader.load_schema_file(path, result) is True
    assert loader.load_schema_file(path, result) is True

    assert loader.loaded_files == [str(path)]
    assert set(loader.get_all_schemas()) == {"Gene"}
    assert _errors(result) == []


def test_load_schema_file_reports_yaml_syntax_error(tmp_path, loader, result):
    path = _write(tmp_path / "broken.yaml", "schemas:\n  Gene:\n    type: [unclosed\n")

    assert loader.load_schema_file(path, result) is False
    assert loader.get_all_schemas() == {}
    assert loader.loaded_files == []
    assert _errors(result)


def test_load_schema_file_rejects_non_mapping_schemas_section(tmp_path, loader, result):
    path = _write(tmp_path / "list.yaml", "schemas:\n  - Gene\n  - Sample\n")

    assert loader.load_schema_file(path, result) is False
    assert loader.get_all_schemas() == {}
    assert _errors(result)


def test_load_schema_file_with_empty_schemas_section(tmp_path, loader, result):
    path = _write(tmp_path / "empty.yaml", "schemas: {}\n")

    assert loader.load_schema_file(path, result) is True
    assert loader.get_all_schemas() == {}
    assert loader.loaded_files == [str(path)]
    assert _errors(result) == []


def test_load_schema_file_skips_invalid_definitions_but_keeps_valid_ones(
    tmp_path, loader, result
):
    yaml_text = """
schemas:
  Gene:
    type: object
    attributes:
      id:
        type: string
  Broken:
    attributes:
      x:
        type: string
  Sample:
    type: object
    attributes:
      label:
        type: string
"""
    path = _write(tmp_path / "mixed.yaml", yaml_text)

    assert loader.load_schema_file(path, result) is True
    assert set(loader.get_all_schemas()) == {"Gene", "Sample"}
    assert loader.get_schema("Broken") is None
    assert any("Broken" in m for m in _messages(result))


def test_load_schema_file_skips_non_dict_schema_entry(tmp_path, loader, result):
    path = _write(
        tmp_path / "mixed.yaml",
        "schemas:\n  Gene: object\n  Sample:\n    type: object\n",
    )

    assert loader.load_schema_file(path, result) is True
    assert set(loader.get_all_schemas()) == {"Sample"}
    assert any("Gene" in m and "dictionary" in m for m in _messages(result))


def test_load_schema_file_skips_schema_with_attribute_missing_type(tmp_path, loader, result):
    path = _write(
        tmp_path / "bad.yaml",
        "schemas:\n  Gene:\n    type: object\n    attributes:\n      id:\n        description: no type\n",
    )

    assert loader.load_schema_file(path, result) is True
    assert loader.get_all_schemas() == {}
    assert any("id" in m for m in _messages(result))


def test_load_schema_file_reports_non_dict_attribute(tmp_path, loader, result):
    path = _write(
        tmp_path / "bad.yaml",
        "schemas:\n  Gene:\n    type: object\n    attributes:\n      id: string\n",
    )

    assert loader.load_schema_file(path, result) is True
    assert loader.get_schema("Gene") is None
    assert any("id" in m for m in _messages(result))


def test_load_schema_file_reports_non_mapping_attributes(tmp_path, loader, result):
    path = _write(
        tmp_path / "bad.yaml",
        "schemas:\n  Gene:\n    type: object\n    attributes:\n      - id\n      - name\n",
    )

    assert loader.load_schema_file(path, result) is False
    assert loader.get_schema("Gene") is None
    assert _errors(result)


# --------------------------------------------------------------------------- #
# SchemaLoader accessors
# --------------------------------------------------------------------------- #


def test_get_schema_returns_none_for_unknown_name(loader):
    assert loader.get_schema("Missing") is None


def test_get_all_schemas_returns_a_copy(tmp_path, loader, result):
    path = _write(tmp_path / "schema.yaml", GENE_ONLY_YAML)
    loader.load_schema_file(path, result)

    snapshot = loader.get_all_schemas()
    snapshot["Extra"] = object()

    assert set(loader.get_all_schemas()) == {"Gene"}


def test_clear_removes_schemas_and_loaded_files(tmp_path, loader, result):
    path = _write(tmp_path / "schema.yaml", GENE_ONLY_YAML)
    loader.load_schema_file(path, result)

    loader.clear()

    assert loader.get_all_schemas() == {}
    assert loader.loaded_files == []

    # After clearing, the same file can be loaded again.
    assert loader.load_schema_file(path, result) is True
    assert set(loader.get_all_schemas()) == {"Gene"}


# --------------------------------------------------------------------------- #
# Module level helpers
# --------------------------------------------------------------------------- #


def test_get_global_schema_loader_is_singleton():
    assert get_global_schema_loader() is get_global_schema_loader()


def test_load_schemas_from_files_loads_every_file(tmp_path, result):
    gene = _write(tmp_path / "gene.yaml", GENE_ONLY_YAML)
    sample = _write(tmp_path / "sample.yaml", SAMPLE_ONLY_YAML)

    assert load_schemas_from_files([gene, sample], result) is True

    loader = get_global_schema_loader()
    assert set(loader.get_all_schemas()) == {"Gene", "Sample"}
    assert loader.loaded_files == [str(gene), str(sample)]
    assert _errors(result) == []


def test_load_schemas_from_files_reports_failures_but_keeps_valid_schemas(tmp_path, result):
    gene = _write(tmp_path / "gene.yaml", GENE_ONLY_YAML)
    missing = tmp_path / "missing.yaml"

    assert load_schemas_from_files([gene, missing], result) is False

    loader = get_global_schema_loader()
    assert set(loader.get_all_schemas()) == {"Gene"}
    assert any("not found" in m for m in _messages(result))


def test_load_schemas_from_files_skips_duplicate_paths(tmp_path, result):
    gene = _write(tmp_path / "gene.yaml", GENE_ONLY_YAML)

    assert load_schemas_from_files([gene, gene], result) is True

    loader = get_global_schema_loader()
    assert loader.loaded_files == [str(gene)]
    assert set(loader.get_all_schemas()) == {"Gene"}


def test_load_schemas_from_files_with_empty_list(result):
    assert load_schemas_from_files([], result) is True
    assert get_global_schema_loader().get_all_schemas() == {}
    assert _errors(result) == []
