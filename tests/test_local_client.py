#!/usr/bin/env python3
"""Unit tests for ``geneforgelang.utils.client``.

Every test drives the *real* client implementation against a tiny in-process
HTTP server; nothing under test is mocked.  Only ``time.sleep`` is patched so
that retry back-off does not slow the suite down.
"""

from __future__ import annotations

import asyncio
import json
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

import pytest

import geneforgelang.utils.client as client_module
from geneforgelang.utils.client import (
    APIResponse,
    AsyncGFLClient,
    GFLAPIError,
    GFLClient,
    GFLClientError,
    GFLConnectionError,
    InferenceResult,
    ModelInfo,
    ParseResult,
    ValidationResult,
    create_async_client,
    create_client,
)

requires_requests = pytest.mark.skipif(
    not getattr(client_module, "HAS_REQUESTS", False),
    reason="requests library is not installed",
)
requires_httpx = pytest.mark.skipif(
    not getattr(client_module, "HAS_HTTPX", False),
    reason="httpx library is not installed",
)


# ---------------------------------------------------------------------------
# Tiny real HTTP server used as the "API server"
# ---------------------------------------------------------------------------

_DEFAULT_DATA = {
    "ast": {"kind": "Experiment", "statements": []},
    "is_valid": True,
    "errors": [],
    "warnings": [],
    "prediction": "knockout",
    "confidence": 0.9,
    "explanation": "heuristic match",
    "model_used": "heuristic",
    "features_used": {"tool": "CRISPR_cas9"},
    "status": "healthy",
}


def _default_handler(method: str, path: str, request_body: bytes):
    """Generic JSON response used for routes that are not explicitly registered."""
    payload = {
        "success": True,
        "message": "ok",
        "execution_time_ms": 5.0,
        "data": dict(_DEFAULT_DATA),
    }
    return 200, "application/json", json.dumps(payload)


class _TestHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "GFLTestServer/1.0"

    def log_message(self, fmt, *args):  # silence request logging
        return

    # -- internals ---------------------------------------------------------
    def _read_body(self) -> bytes:
        raw_length = self.headers.get("Content-Length")
        if not raw_length:
            return b""
        try:
            length = int(raw_length)
        except (TypeError, ValueError):
            return b""
        return self.rfile.read(length) if length > 0 else b""

    @staticmethod
    def _tail(path: str) -> str:
        parts = [p for p in path.split("/") if p]
        return "/" + parts[-1] if parts else "/"

    def _respond(self, status: int, content_type: str, body: bytes) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _dispatch(self, method: str) -> None:
        body = self._read_body()
        path = urlparse(self.path).path
        self.server.requests.append(
            {
                "method": method,
                "path": path,
                "body": body,
                "headers": {k.lower(): v for k, v in self.headers.items()},
            }
        )
        routes = getattr(self.server, "routes", {}) or {}
        handler = routes.get((method, self._tail(path))) or _default_handler
        status, content_type, payload = handler(method, path, body)
        if isinstance(payload, str):
            payload = payload.encode("utf-8")
        self._respond(status, content_type, payload)

    # -- verbs -------------------------------------------------------------
    def do_GET(self):
        self._dispatch("GET")

    def do_POST(self):
        self._dispatch("POST")

    def do_PUT(self):
        self._dispatch("PUT")

    def do_DELETE(self):
        self._dispatch("DELETE")


@pytest.fixture
def api_server():
    server = ThreadingHTTPServer(("127.0.0.1", 0), _TestHandler)
    server.daemon_threads = True
    server.routes = {}
    server.requests = []
    thread = threading.Thread(
        target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True
    )
    thread.start()
    try:
        yield server
    finally:
        server.shutdown()
        thread.join(timeout=5)
        server.server_close()


def _base_url(server) -> str:
    host, port = server.server_address[0], server.server_address[1]
    return f"http://{host}:{port}"


def _route(server, method: str, path: str, *, status=200, payload=None, raw=None,
           content_type="application/json"):
    """Register a route (matched on the last path segment)."""
    if raw is not None:
        body = raw if isinstance(raw, bytes) else raw.encode("utf-8")
    else:
        body = json.dumps(payload if payload is not None else {}).encode("utf-8")
    tail = "/" + [p for p in path.split("/") if p][-1]
    server.routes[(method.upper(), tail)] = lambda m, p, b: (status, content_type, body)


def _client(server, **kwargs) -> GFLClient:
    kwargs.setdefault("timeout", 5.0)
    kwargs.setdefault("retries", 0)
    return GFLClient(base_url=_base_url(server), **kwargs)


def _closed_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


# ---------------------------------------------------------------------------
# Health check
# ---------------------------------------------------------------------------


@requires_requests
def test_health_check_returns_server_payload(api_server):
    client = _client(api_server)
    health = client.health_check()
    assert isinstance(health, dict)
    assert health["status"] == "healthy"
    assert api_server.requests[-1]["method"] == "GET"
    assert "health" in api_server.requests[-1]["path"]


@requires_requests
def test_health_check_raises_api_error_when_success_false(api_server):
    _route(
        api_server,
        "GET",
        "/health",
        payload={"success": False, "message": "server is down", "data": {"status": "unhealthy"}},
    )
    client = _client(api_server)
    with pytest.raises(GFLAPIError) as excinfo:
        client.health_check()
    assert "server is down" in str(excinfo.value)


# ---------------------------------------------------------------------------
# Parse / validate / infer
# ---------------------------------------------------------------------------


@requires_requests
def test_parse_sends_expected_payload_and_returns_result(api_server):
    content = "experiment:\n  tool: CRISPR_cas9\n  type: gene_editing\n"
    client = _client(api_server)
    result = client.parse(content)

    assert isinstance(result, ParseResult)
    assert result.success is True
    assert result.ast == {"kind": "Experiment", "statements": []}
    assert result.message == "ok"
    assert result.execution_time_ms == 5.0

    request = api_server.requests[-1]
    assert request["method"] == "POST"
    assert "parse" in request["path"]
    sent = json.loads(request["body"].decode("utf-8"))
    assert any(isinstance(value, str) and content in value for value in sent.values())


@requires_requests
def test_parse_raises_on_unsuccessful_response(api_server):
    _route(
        api_server,
        "POST",
        "/parse",
        payload={"success": False, "message": "syntax error on line 2", "data": {}},
    )
    client = _client(api_server)
    with pytest.raises(GFLAPIError) as excinfo:
        client.parse("not: [valid")
    assert "syntax error on line 2" in str(excinfo.value)


@requires_requests
def test_validate_returns_validation_result(api_server):
    _route(
        api_server,
        "POST",
        "/validate",
        payload={
            "success": True,
            "message": "validated",
            "execution_time_ms": 3.5,
            "data": {"is_valid": False, "errors": ["unknown tool"], "warnings": ["deprecated"]},
        },
    )
    client = _client(api_server)
    result = client.validate("experiment:\n  tool: nope\n")

    assert isinstance(result, ValidationResult)
    assert result.is_valid is False
    assert result.errors == ["unknown tool"]
    assert result.warnings == ["deprecated"]
    assert result.success is True
    assert result.message == "validated"
    assert result.execution_time_ms == 3.5


@requires_requests
def test_infer_returns_inference_result(api_server):
    client = _client(api_server)
    result = client.infer("experiment:\n  tool: CRISPR_cas9\n")

    assert isinstance(result, InferenceResult)
    assert result.prediction == "knockout"
    assert result.confidence == 0.9
    assert result.explanation == "heuristic match"
    assert result.model_used == "heuristic"
    assert result.features_used == {"tool": "CRISPR_cas9"}
    assert result.success is True
    assert "infer" in api_server.requests[-1]["path"]


@requires_requests
def test_infer_uses_defaults_for_missing_fields(api_server):
    _route(
        api_server,
        "POST",
        "/infer",
        payload={"success": True, "message": "ok", "execution_time_ms": 1.0, "data": {}},
    )
    client = _client(api_server)
    result = client.infer("experiment:\n  tool: CRISPR_cas9\n")

    assert result.prediction is None
    assert result.confidence == 0.0
    assert result.explanation == ""
    assert result.features_used is None
    assert isinstance(result.model_used, str) and result.model_used
    assert result.execution_time_ms == 1.0


@requires_requests
def test_infer_raises_on_unsuccessful_response(api_server):
    _route(
        api_server,
        "POST",
        "/infer",
        payload={"success": False, "message": "model not loaded", "data": {}},
    )
    client = _client(api_server)
    with pytest.raises(GFLAPIError) as excinfo:
        client.infer("experiment:\n  tool: CRISPR_cas9\n")
    assert "model not loaded" in str(excinfo.value)


# ---------------------------------------------------------------------------
# Headers / configuration
# ---------------------------------------------------------------------------


@requires_requests
def test_default_headers_and_api_key_are_sent(api_server):
    client = _client(api_server, api_key="secret-token")
    client.health_check()

    headers = api_server.requests[-1]["headers"]
    assert headers["authorization"] == "Bearer secret-token"
    assert headers["user-agent"] == "GeneForgeLang-Client/1.0"
    assert headers["content-type"] == "application/json"


@requires_requests
def test_no_authorization_header_without_api_key(api_server):
    client = _client(api_server)
    client.health_check()

    headers = api_server.requests[-1]["headers"]
    assert "authorization" not in headers


@requires_requests
def test_base_url_trailing_slashes_are_normalized(api_server):
    client = GFLClient(base_url=_base_url(api_server) + "///", timeout=5.0, retries=0)
    client.health_check()
    assert api_server.requests[-1]["path"].endswith("health")


@requires_requests
def test_create_client_returns_configured_client():
    client = create_client(
        base_url="http://example.invalid:9999/", api_key="k", timeout=1.5, retries=1
    )
    assert isinstance(client, GFLClient)
    assert client.base_url == "http://example.invalid:9999"
    assert client.timeout == 1.5
    assert client.retries == 1
    assert client.session.headers["Authorization"] == "Bearer k"


@pytest.mark.skipif(
    getattr(client_module, "HAS_REQUESTS", False), reason="requests is installed"
)
def test_gfl_client_requires_requests():
    with pytest.raises(ImportError):
        GFLClient()


# ---------------------------------------------------------------------------
# Response / error handling
# ---------------------------------------------------------------------------


@requires_requests
def test_execution_time_and_timestamp_are_captured(api_server):
    _route(
        api_server,
        "GET",
        "/health",
        payload={
            "success": True,
            "message": "ok",
            "execution_time_ms": 12.5,
            "timestamp": "2024-01-01T00:00:00Z",
            "data": {"status": "healthy"},
        },
    )
    client = _client(api_server)
    response = client._make_request("GET", "/health")

    assert isinstance(response, APIResponse)
    assert response.success is True
    assert response.message == "ok"
    assert response.data == {"status": "healthy"}
    assert response.status_code == 200
    assert response.execution_time_ms == 12.5
    assert response.timestamp == "2024-01-01T00:00:00Z"


@requires_requests
def test_http_error_with_json_body_raises_api_error_with_status(api_server):
    _route(
        api_server,
        "GET",
        "/health",
        status=500,
        payload={"message": "internal explosion", "detail": "traceback"},
    )
    client = _client(api_server)
    with pytest.raises(GFLAPIError) as excinfo:
        client.health_check()

    assert excinfo.value.status_code == 500
    assert "internal explosion" in str(excinfo.value)


@requires_requests
def test_http_error_without_json_body_falls_back_to_text(api_server):
    _route(
        api_server,
        "GET",
        "/health",
        status=503,
        raw="Service Unavailable",
        content_type="text/plain; charset=utf-8",
    )
    client = _client(api_server)
    with pytest.raises(GFLAPIError) as excinfo:
        client.health_check()

    assert excinfo.value.status_code == 503
    message = str(excinfo.value)
    assert "HTTP 503" in message
    assert "Service Unavailable" in message


@requires_requests
def test_non_json_response_is_returned_as_text(api_server):
    text = "this endpoint returned plain text"
    _route(
        api_server,
        "GET",
        "/text",
        status=200,
        raw=text,
        content_type="text/plain; charset=utf-8",
    )
    client = _client(api_server)
    response = client._make_request("GET", "/text")

    assert isinstance(response, APIResponse)
    assert response.status_code == 200
    assert response.data == text


@requires_requests
def test_connection_error_after_exhausted_retries(monkeypatch):
    sleeps = []
    monkeypatch.setattr(time, "sleep", lambda *args, **kwargs: sleeps.append(args))
    port = _closed_port()
    client = GFLClient(base_url=f"http://127.0.0.1:{port}", timeout=1.0, retries=2)

    with pytest.raises(GFLConnectionError):
        client.health_check()

    assert len(sleeps) >= 1


@requires_requests
def test_connection_error_with_retries_disabled(monkeypatch):
    monkeypatch.setattr(time, "sleep", lambda *args, **kwargs: None)
    port = _closed_port()
    client = GFLClient(base_url=f"http://127.0.0.1:{port}", timeout=1.0, retries=0)

    with pytest.raises(GFLClientError):
        client.health_check()


# ---------------------------------------------------------------------------
# Models / exceptions
# ---------------------------------------------------------------------------


def test_api_response_defaults():
    response = APIResponse(success=True, data={"a": 1}, message="ok", status_code=200)
    assert response.execution_time_ms is None
    assert response.timestamp is None


def test_model_info_defaults():
    info = ModelInfo(name="m", type="heuristic", loaded=True)
    assert info.description is None


def test_exception_hierarchy():
    assert issubclass(GFLConnectionError, GFLClientError)
    assert issubclass(GFLAPIError, GFLClientError)
    error = GFLAPIError("boom", 500)
    assert str(error) == "boom"
    assert error.status_code == 500


# ---------------------------------------------------------------------------
# Async client
# ---------------------------------------------------------------------------


@requires_httpx
def test_async_client_health_check_and_parse(api_server):
    async def scenario():
        async with create_async_client(base_url=_base_url(api_server)) as client:
            assert isinstance(client, AsyncGFLClient)
            health = await client.health_check()
            parsed = await client.parse("experiment:\n  tool: CRISPR_cas9\n")
            return health, parsed

    health, parsed = asyncio.run(scenario())

    assert isinstance(health, dict)
    assert health["status"] == "healthy"
    assert isinstance(parsed, ParseResult)
    assert parsed.success is True
    assert parsed.ast == {"kind": "Experiment", "statements": []}
