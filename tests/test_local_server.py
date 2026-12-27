#!/usr/bin/env python3
"""Unit tests for the GeneForgeLang FastAPI server (geneforgelang.web.server)."""

from __future__ import annotations

import asyncio
import json
import sys
from datetime import datetime
from pathlib import Path

import pytest
from pydantic import BaseModel, ValidationError

# Make sure the package is importable whether tests live at repo root or in src layout.
_ROOT = Path(__file__).resolve().parents[1]
for _candidate in (_ROOT, _ROOT / "src"):
    if _candidate.is_dir() and str(_candidate) not in sys.path:
        sys.path.insert(0, str(_candidate))

from geneforgelang.web import server as server_module  # noqa: E402
from geneforgelang.web.server import (  # noqa: E402
    APP_IMPORT_STRING,
    APIResponse,
    APIStats,
    GFLInferenceRequest,
    GFLParseRequest,
    GFLValidateRequest,
    InferenceResponse,
    ModelComparisonRequest,
    ModelInfo,
    ParseResponse,
    ValidationResponse,
    WorkflowExecutionRequest,
    create_app,
    run_server,
)

try:  # pragma: no cover - depends on optional test dependency
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
except Exception:  # pragma: no cover
    FastAPI = None  # type: ignore[assignment]
    TestClient = None  # type: ignore[assignment]

requires_client = pytest.mark.skipif(TestClient is None, reason="fastapi TestClient unavailable")


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------
def _dump(model) -> dict:
    """Serialize a pydantic model across v1/v2 APIs."""
    if hasattr(model, "model_dump"):
        return model.model_dump()
    return model.dict()  # pragma: no cover - pydantic v1 fallback


def _routes():
    return list(getattr(server_module.app, "routes", []))


def _methods_for(path: str):
    for route in _routes():
        if getattr(route, "path", "") == path:
            return getattr(route, "methods", None) or set()
    return set()


def _paths_containing(fragment: str, method: str | None = None):
    fragment = fragment.lower()
    found = []
    for route in _routes():
        path = getattr(route, "path", "") or ""
        methods = getattr(route, "methods", None) or set()
        if fragment in path.lower() and "{" not in path:
            if method is None or method.upper() in methods:
                found.append(path)
    return sorted(set(found))


def _payload_and_status(result):
    """Normalize a helper return value (dict or Response) into (payload, status)."""
    if isinstance(result, dict):
        return result, None
    body = getattr(result, "body", None)
    if body is None:
        return {}, None
    if isinstance(body, (bytes, bytearray)):
        body = body.decode("utf-8")
    try:
        return json.loads(body), getattr(result, "status_code", None)
    except (TypeError, ValueError):  # pragma: no cover - defensive
        return {"raw": body}, getattr(result, "status_code", None)


@pytest.fixture()
def client():
    """TestClient that runs the application lifespan when possible."""
    if TestClient is None:  # pragma: no cover
        pytest.skip("fastapi TestClient unavailable")
    try:
        test_client = TestClient(server_module.app)
        test_client.__enter__()
    except Exception as exc:  # pragma: no cover - environment dependent
        pytest.skip(f"application startup unavailable: {exc}")
    try:
        yield test_client
    finally:
        try:
            test_client.__exit__(None, None, None)
        except Exception:  # pragma: no cover - teardown noise
            pass


# ---------------------------------------------------------------------------
# module / application wiring
# ---------------------------------------------------------------------------
def test_app_import_string_targets_module_app():
    module_part, sep, attr = APP_IMPORT_STRING.partition(":")
    assert sep == ":"
    assert module_part == "geneforgelang.web.server"
    assert attr == "app"
    assert getattr(server_module, attr) is server_module.app


def test_module_exposes_fastapi_app():
    if FastAPI is None:  # pragma: no cover
        pytest.skip("fastapi unavailable")
    assert isinstance(server_module.app, FastAPI)


def test_create_app_returns_configured_app():
    assert create_app() is server_module.app


def test_gfl_availability_flag_is_boolean():
    assert isinstance(server_module.HAS_GFL_API, bool)


def test_inference_engine_global_state_exists():
    assert hasattr(server_module, "inference_engine")


def test_api_stats_global_state_shape():
    stats = server_module.api_stats
    assert isinstance(stats, dict)
    for key in ("requests_total", "requests_successful", "requests_failed", "start_time", "endpoints_called"):
        assert key in stats
    assert isinstance(stats["requests_total"], int)
    assert isinstance(stats["endpoints_called"], dict)


def test_custom_error_handlers_are_registered():
    handlers = getattr(server_module.app, "exception_handlers", {})
    assert ValueError in handlers
    assert 404 in handlers
    assert 500 in handlers


# ---------------------------------------------------------------------------
# request / response models
# ---------------------------------------------------------------------------
def test_parse_request_defaults():
    req = GFLParseRequest(content="workflow test { }")
    assert req.content == "workflow test { }"
    assert req.use_grammar is False
    assert req.filename == "<api>"


def test_parse_request_rejects_empty_content():
    with pytest.raises(ValidationError):
        GFLParseRequest(content="")


def test_validate_request_defaults_and_validation():
    req = GFLValidateRequest(content="x")
    assert req.enhanced is True
    with pytest.raises(ValidationError):
        GFLValidateRequest(content="")


def test_inference_request_defaults_and_validation():
    req = GFLInferenceRequest(content="x")
    assert req.model_name == "heuristic"
    assert req.explain is True
    with pytest.raises(ValidationError):
        GFLInferenceRequest(content="")


def test_model_comparison_request_defaults():
    req = ModelComparisonRequest(content="x")
    assert req.model_names is None
    req2 = ModelComparisonRequest(content="x", model_names=["a", "b"])
    assert req2.model_names == ["a", "b"]
    with pytest.raises(ValidationError):
        ModelComparisonRequest()


def test_workflow_request_defaults():
    req = WorkflowExecutionRequest(content="x")
    assert req.parameters == {}
    assert req.dry_run is True
    req2 = WorkflowExecutionRequest(content="x", parameters={"a": 1}, dry_run=False)
    assert req2.parameters == {"a": 1}
    assert req2.dry_run is False


def test_api_response_defaults():
    resp = APIResponse(success=True, message="ok")
    assert resp.success is True
    assert resp.message == "ok"
    assert resp.data is None
    assert isinstance(resp.timestamp, datetime)
    assert resp.execution_time_ms is None


def test_parse_response_extends_api_response():
    assert issubclass(ParseResponse, APIResponse)
    resp = ParseResponse(success=True, message="ok", ast={"type": "Program"})
    assert resp.ast == {"type": "Program"}
    assert ParseResponse(success=True, message="ok").ast is None


def test_validation_response_defaults():
    assert issubclass(ValidationResponse, APIResponse)
    resp = ValidationResponse(success=True, message="ok", is_valid=True)
    assert resp.is_valid is True
    assert resp.errors == []
    assert resp.warnings == []
    with pytest.raises(ValidationError):
        ValidationResponse(success=True, message="ok")


def test_inference_response_fields():
    assert issubclass(InferenceResponse, APIResponse)
    resp = InferenceResponse(
        success=True,
        message="ok",
        prediction="label",
        confidence=0.75,
        explanation="because",
        model_used="heuristic",
    )
    assert resp.prediction == "label"
    assert resp.confidence == 0.75
    assert resp.explanation == "because"
    assert resp.model_used == "heuristic"
    assert resp.features_used is None


def test_optional_response_models_are_pydantic_models():
    assert issubclass(ModelInfo, BaseModel)
    assert issubclass(APIStats, BaseModel)


def test_request_models_round_trip_through_serialization():
    req = GFLParseRequest(content="abc", use_grammar=True, filename="f.gfl")
    data = _dump(req)
    assert data["content"] == "abc"
    assert data["use_grammar"] is True
    assert data["filename"] == "f.gfl"


# ---------------------------------------------------------------------------
# route registration
# ---------------------------------------------------------------------------
def test_root_route_is_registered():
    assert "GET" in _methods_for("/")


def test_core_operation_routes_are_registered():
    assert _paths_containing("parse", "POST"), "no parse endpoint registered"
    assert _paths_containing("validate", "POST"), "no validate endpoint registered"
    assert _paths_containing("workflow", "POST"), "no workflow endpoint registered"


def test_inference_route_is_registered():
    assert _paths_containing("infer") or _paths_containing("predict"), "no inference endpoint registered"


# ---------------------------------------------------------------------------
# HTTP behaviour
# ---------------------------------------------------------------------------
@requires_client
def test_openapi_schema_is_served(client):
    response = client.get("/openapi.json")
    assert response.status_code == 200
    schema = response.json()
    assert schema.get("openapi")
    assert isinstance(schema.get("paths"), dict)
    assert schema["paths"]


@requires_client
def test_root_endpoint_is_available(client):
    response = client.get("/")
    # The root endpoint may report a degraded service (503) when optional GFL
    # dependencies are unavailable in the test environment; either way it must
    # answer with a JSON document rather than a server error.
    assert response.status_code in (200, 503)
    assert response.headers.get("content-type", "").startswith("application/json")
    payload = response.json()
    assert isinstance(payload, dict)
    if response.status_code == 200:
        assert "message" in payload or "name" in payload or "detail" in payload


@requires_client
@pytest.mark.parametrize("fragment", ["parse", "validate", "workflow"])
def test_post_endpoints_reject_empty_content(client, fragment):
    paths = _paths_containing(fragment, "POST")
    if not paths:
        pytest.skip(f"no {fragment} endpoint registered")
    for path in paths:
        response = client.post(path, json={"content": ""})
        assert response.status_code in (400, 422), f"{path} -> {response.status_code}"


@requires_client
@pytest.mark.parametrize("fragment", ["parse", "validate", "workflow"])
def test_post_endpoints_reject_missing_payload(client, fragment):
    paths = _paths_containing(fragment, "POST")
    if not paths:
        pytest.skip(f"no {fragment} endpoint registered")
    for path in paths:
        response = client.post(path, json={})
        assert response.status_code in (400, 422), f"{path} -> {response.status_code}"


@requires_client
def test_parse_endpoint_answers_with_json(client):
    paths = _paths_containing("parse", "POST")
    if not paths:
        pytest.skip("no parse endpoint registered")
    response = client.post(paths[0], json={"content": "workflow test { }"})
    assert response.status_code < 500 or response.status_code == 503
    assert response.headers.get("content-type", "").startswith("application/json")
    if response.status_code == 200:
        payload = response.json()
        assert isinstance(payload, dict)
        assert payload.get("success", True) is True


# ---------------------------------------------------------------------------
# response helpers and error handlers
# ---------------------------------------------------------------------------
def test_create_success_response_serializes_payload():
    fn = getattr(server_module, "create_success_response", None)
    if fn is None:  # pragma: no cover
        pytest.skip("create_success_response is not exposed")
    result = fn(data={"answer": 42}, message="done", execution_time=1.25)
    payload, status = _payload_and_status(result)
    assert payload["success"] is True
    assert payload["message"] == "done"
    assert payload["data"] == {"answer": 42}
    assert "timestamp" in payload
    if status is not None:
        assert status == 200


def test_create_error_response_serializes_payload():
    fn = getattr(server_module, "create_error_response", None)
    if fn is None:  # pragma: no cover
        pytest.skip("create_error_response is not exposed")
    result = fn("boom", 400)
    payload, status = _payload_and_status(result)
    assert payload.get("success") is False
    assert "boom" in json.dumps(payload)
    if status is not None:
        assert status == 400


def test_value_error_handler_builds_client_error():
    handler = getattr(server_module, "value_error_handler", None)
    if handler is None:  # pragma: no cover
        pytest.skip("value_error_handler is not exposed")
    try:
        from starlette.requests import Request
    except Exception:  # pragma: no cover
        pytest.skip("starlette Request unavailable")
    scope = {
        "type": "http",
        "method": "GET",
        "path": "/",
        "raw_path": b"/",
        "root_path": "",
        "scheme": "http",
        "query_string": b"",
        "headers": [],
        "client": ("testclient", 123),
        "server": ("testserver", 80),
    }
    result = asyncio.run(handler(Request(scope), ValueError("bad input")))
    payload, status = _payload_and_status(result)
    assert "Invalid input" in json.dumps(payload)
    if status is not None:
        assert status == 400


# ---------------------------------------------------------------------------
# run_server wiring (uvicorn is replaced by a recording stand-in)
# ---------------------------------------------------------------------------
class _RecordingServer:
    def __init__(self, config):
        self.config = config
        self.run_calls = 0

    def run(self):
        self.run_calls += 1


class _RecordingUvicorn:
    """Minimal stand-in for the ``uvicorn`` module used by ``run_server``."""

    def __init__(self):
        self.configs = []
        self.servers = []

    def Config(self, target, **kwargs):  # noqa: N802 - mirrors uvicorn's API
        record = {"target": target, "kwargs": kwargs}
        self.configs.append(record)
        return record

    def Server(self, config):  # noqa: N802 - mirrors uvicorn's API
        server = _RecordingServer(config)
        self.servers.append(server)
        return server


def test_run_server_serves_app_instance_without_reload(monkeypatch):
    fake = _RecordingUvicorn()
    monkeypatch.setattr(server_module, "uvicorn", fake)

    run_server("0.0.0.0", 9000, False)

    assert len(fake.configs) == 1
    assert len(fake.servers) == 1
    config = fake.configs[0]
    assert config["target"] is server_module.app
    assert config["kwargs"]["host"] == "0.0.0.0"
    assert config["kwargs"]["port"] == 9000
    assert config["kwargs"]["reload"] is False
    assert fake.servers[0].config is config
    assert fake.servers[0].run_calls == 1


def test_run_server_uses_import_string_with_reload(monkeypatch):
    fake = _RecordingUvicorn()
    monkeypatch.setattr(server_module, "uvicorn", fake)

    run_server(reload=True)

    assert len(fake.configs) == 1
    config = fake.configs[0]
    assert config["target"] == APP_IMPORT_STRING
    assert config["kwargs"]["reload"] is True
    assert fake.servers[0].run_calls == 1


def test_run_server_defaults(monkeypatch):
    fake = _RecordingUvicorn()
    monkeypatch.setattr(server_module, "uvicorn", fake)

    run_server()

    config = fake.configs[0]
    assert config["target"] is server_module.app
    assert config["kwargs"]["host"] == "127.0.0.1"
    assert config["kwargs"]["port"] == 8000
    assert config["kwargs"]["reload"] is False
    assert config["kwargs"]["log_level"] == "info"
    assert config["kwargs"]["access_log"] is True
    assert fake.servers[0].run_calls == 1
