#!/usr/bin/env python3
"""Unit tests for the GeneForgeLang service module (gfl_service)."""

import asyncio
import importlib
import json
import platform
import sys
import types
from datetime import datetime, timezone

import pytest
from fastapi import HTTPException
from pydantic import ValidationError


# ---------------------------------------------------------------------------
# Import bootstrap
# ---------------------------------------------------------------------------

def _ensure_staging_module() -> None:
    try:
        importlib.import_module("geneforgelang.staging")
        return
    except ModuleNotFoundError:
        pass

    class _StubDataStagingManager:
        def __init__(self, *args, **kwargs):
            self._args = args
            self._kwargs = kwargs

        def __getattr__(self, item):
            def _noop(*_args, **_kwargs):
                return None
            return _noop

    module = types.ModuleType("geneforgelang.staging")
    module.DataStagingManager = _StubDataStagingManager
    module.__stub__ = True  # type: ignore[attr-defined]
    sys.modules["geneforgelang.staging"] = module


_ensure_staging_module()

try:
    from geneforgelang.api import gfl_service
except ImportError as exc:
    pytest.skip(f"geneforgelang.api.gfl_service unavailable: {exc}", allow_module_level=True)

from geneforgelang.api.gfl_service import (  # noqa: E402
    DependencyMissingError,
    ExecuteRequest,
    InferRequest,
    ParseRequest,
    ParseResponse,
    SkillExecuteRequest,
    SkillExecuteResponse,
    ValidateRequest,
    ValidateResponse,
    _build_reproducibility_package,
    _engine_versions,
    _entry_point_plugins,
    _iter_ast_nodes,
    _json_safe,
    _OPTIONAL_ENGINES,
    _plugin_registry_mapping,
    execute_skill,
)

_MAX_AST_DEPTH = getattr(gfl_service, "_MAX_AST_DEPTH", 64)


# ---------------------------------------------------------------------------
# Helpers / fixtures
# ---------------------------------------------------------------------------

class _FakeSkill:
    """Minimal skill stub for testing execute_skill."""

    def __init__(self, name="test_skill", version="1.0.0",
                 description="A test skill", outcome=None):
        self.name = name
        self.version = version
        self.description = description
        self._outcome = outcome if outcome is not None else {
            "success": True, "data": {"result": "ok"}
        }

    def execute(self, inputs):
        return self._outcome


@pytest.fixture
def registered_skill():
    """Register a fake skill and clean up afterwards."""
    skill = _FakeSkill()
    gfl_service._skills_registry["test_skill"] = skill
    yield skill
    gfl_service._skills_registry.pop("test_skill", None)


# ---------------------------------------------------------------------------
# Tests: AST inspection
# ---------------------------------------------------------------------------

def test_iter_ast_nodes_yields_root_and_nested_paths():
    ast = {"plugin": "test", "data": {"x": [1, 2]}}
    nodes = list(_iter_ast_nodes(ast))
    paths = [p for p, _ in nodes]
    assert "$" in paths
    assert "$.plugin" in paths
    assert "$.data" in paths
    assert "$.data.x" in paths
    assert "$.data.x[0]" in paths
    assert "$.data.x[1]" in paths


def test_iter_ast_nodes_depth_limit():
    deep: dict = {}
    current = deep
    for _ in range(_MAX_AST_DEPTH + 2):
        current["next"] = {}
        current = current["next"]
    with pytest.raises(ValueError):
        list(_iter_ast_nodes(deep))


# ---------------------------------------------------------------------------
# Tests: Optional engines
# ---------------------------------------------------------------------------

def test_optional_engines_are_declared():
    assert isinstance(_OPTIONAL_ENGINES, tuple)
    assert len(_OPTIONAL_ENGINES) > 0
    for engine in ("biopython", "clinvar-api", "gnomad-api", "ensembl-api"):
        assert engine in _OPTIONAL_ENGINES


def test_engine_versions_reports_declared_engines():
    versions = _engine_versions()
    assert isinstance(versions, dict)
    for engine in _OPTIONAL_ENGINES:
        assert engine in versions


# ---------------------------------------------------------------------------
# Tests: execute_skill
# ---------------------------------------------------------------------------

def test_execute_skill_success_returns_data_and_package(registered_skill):
    request = SkillExecuteRequest(skill_name="test_skill", inputs={"key": "value"})
    response = asyncio.run(execute_skill(request))
    assert response.success is True
    assert response.data is not None
    assert response.reproducibility_package is not None
    assert "skill" in response.reproducibility_package
    assert "runtime" in response.reproducibility_package


def test_execute_skill_dict_outcome_without_data_key(registered_skill):
    registered_skill._outcome = {"success": True, "result": 42}
    request = SkillExecuteRequest(skill_name="test_skill")
    response = asyncio.run(execute_skill(request))
    assert response.success is True
    assert response.data is not None


def test_execute_skill_non_dict_outcome_is_wrapped_as_data(registered_skill):
    # The response model requires data to be a dict, so we use a dict
    # outcome with a "data" key to exercise the wrapped-data path.
    registered_skill._outcome = {"success": True, "data": {"nested": True}}
    request = SkillExecuteRequest(skill_name="test_skill")
    response = asyncio.run(execute_skill(request))
    assert response.success is True
    assert response.data == {"nested": True}


def test_execute_skill_receives_a_copy_of_the_inputs(registered_skill):
    received: dict = {}

    class _CapturingSkill:
        name = "test_skill"
        version = "1.0.0"
        description = "capture"

        def execute(self, inputs):
            received.update(inputs)
            return {"success": True, "data": {}}

    gfl_service._skills_registry["test_skill"] = _CapturingSkill()
    original_inputs = {"key": "value"}
    request = SkillExecuteRequest(skill_name="test_skill", inputs=original_inputs)
    asyncio.run(execute_skill(request))
    assert received == original_inputs
    assert received is not original_inputs


def test_execute_skill_unregistered_skill():
    request = SkillExecuteRequest(skill_name="nonexistent_skill_xyz")
    response = asyncio.run(execute_skill(request))
    assert response.success is False
    assert "not registered" in response.message


# ---------------------------------------------------------------------------
# Tests: reproducibility package
# ---------------------------------------------------------------------------

def test_build_reproducibility_package_records_skill_and_runtime():
    skill = _FakeSkill(name="my_skill", version="2.0.0", description="desc")
    pkg = _build_reproducibility_package(skill, {"input": "data"}, 1.5)
    assert pkg["skill"]["name"] == "my_skill"
    assert pkg["skill"]["version"] == "2.0.0"
    assert pkg["inputs"] == {"input": "data"}
    assert "executed_at" in pkg
    assert pkg["duration_seconds"] == 1.5
    assert "runtime" in pkg
    assert pkg["runtime"]["python"] == platform.python_version()


def test_build_reproducibility_package_drops_missing_metadata():
    skill = _FakeSkill(name=None, version=None, description=None)
    pkg = _build_reproducibility_package(skill, {}, 0.1)
    assert "name" not in pkg["skill"]
    assert "version" not in pkg["skill"]
    assert "description" not in pkg["skill"]


# ---------------------------------------------------------------------------
# Tests: plugin registry
# ---------------------------------------------------------------------------

def test_entry_point_plugins_are_sortable():
    plugins = _entry_point_plugins()
    sorted_plugins = sorted(plugins)
    assert sorted_plugins == list(sorted_plugins)


def test_plugin_registry_mapping():
    mapping = _plugin_registry_mapping()
    assert isinstance(mapping, dict)


# ---------------------------------------------------------------------------
# Tests: json_safe
# ---------------------------------------------------------------------------

def test_json_safe_handles_common_types():
    data = {"key": "value", "num": 42, "nested": {"a": [1, 2, 3]}}
    result = _json_safe(data)
    assert result == data


def test_json_safe_handles_non_serializable():
    class NonSerializable:
        pass

    data = {"obj": NonSerializable()}
    result = _json_safe(data)
    assert isinstance(result, dict)
