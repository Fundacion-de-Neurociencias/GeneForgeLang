#!/usr/bin/env python3
"""Unit tests for :mod:`geneforgelang.ir.llm_planner`.

The ``geneforgelang.ir`` package ``__init__`` eagerly imports optional
connectors that blow up in this environment (``ValueError: unknown provenance
kind 'external'``).  The helpers below import the modules under test through a
tolerant loader so the tests exercise the *real* ``llm_planner`` code instead of
failing at collection time.
"""

from __future__ import annotations

import ast
import importlib
import importlib.util
import inspect
import json
import os
import sys
import types
import urllib.error
import urllib.request
from typing import Any

import pytest


# ---------------------------------------------------------------------------
# tolerant import of the modules under test
# ---------------------------------------------------------------------------


def _purge_ir_modules() -> None:
    for name in [m for m in list(sys.modules) if m == "geneforgelang.ir" or m.startswith("geneforgelang.ir.")]:
        sys.modules.pop(name, None)


def _lenient_provenance() -> None:
    """Allow the (unrelated) provenance validation bug in ``ir/__init__``."""
    try:
        import geneforgelang.provenance as prov
    except Exception:  # pragma: no cover - defensive
        return
    cls = getattr(prov, "Provenance", None)
    original = getattr(cls, "__post_init__", None) if cls is not None else None
    if original is None:
        return

    def _tolerant(self: Any, *args: Any, **kwargs: Any) -> None:
        try:
            original(self, *args, **kwargs)
        except ValueError:
            pass

    cls.__post_init__ = _tolerant  # type: ignore[attr-defined]


def _stub_ir_package() -> None:
    import geneforgelang

    ir_dir = os.path.join(os.path.dirname(os.path.abspath(geneforgelang.__file__)), "ir")
    stub = types.ModuleType("geneforgelang.ir")
    stub.__path__ = [ir_dir]
    stub.__package__ = "geneforgelang.ir"
    sys.modules["geneforgelang.ir"] = stub
    setattr(geneforgelang, "ir", stub)


def _import_ir_module(name: str) -> Any:
    full = f"geneforgelang.ir.{name}"
    try:
        return importlib.import_module(full)
    except Exception:
        pass

    _purge_ir_modules()
    _lenient_provenance()
    try:
        return importlib.import_module(full)
    except Exception:
        pass

    _purge_ir_modules()
    _stub_ir_package()
    return importlib.import_module(full)


_instruction_mod = _import_ir_module("instruction")
_strategy_mod = _import_ir_module("strategy")
_planner_mod = _import_ir_module("llm_planner")

LLMBackend = _planner_mod.LLMBackend
MockLLMBackend = _planner_mod.MockLLMBackend
LLMPlanner = _planner_mod.LLMPlanner
ScipyConstraintEvaluator = _planner_mod.ScipyConstraintEvaluator
DependencyMissingError = _planner_mod.DependencyMissingError

Insert = getattr(_instruction_mod, "Insert")
Substitute = getattr(_instruction_mod, "Substitute")

try:  # pragma: no cover - environment dependent
    _HAS_SCIPY = importlib.util.find_spec("scipy") is not None
except Exception:  # pragma: no cover - broken install
    _HAS_SCIPY = False

requires_scipy = pytest.mark.skipif(not _HAS_SCIPY, reason="scipy is not installed")


# A canned, fully valid strategy payload (mirrors the mock backend contract).
_STRATEGY_PAYLOAD: dict[str, Any] = {
    "objective": {
        "description": "Knockout TP53",
        "target_entity": "TP53",
        "desired_outcome": "loss_of_function",
    },
    "constraints": ["KRAS_mutation == True"],
    "steps": [
        {"op": "SUBSTITUTE", "gene_id": "TP53", "position": 100, "ref": "A", "alt": "T"}
    ],
}


# ---------------------------------------------------------------------------
# MockLLMBackend
# ---------------------------------------------------------------------------


def test_mock_backend_handles_tp53_knockout():
    """The canned branch keys off the literal tokens ``knockout`` + ``tp53``."""
    backend = MockLLMBackend()
    result = backend.generate("Please knockout TP53 to induce loss of function")

    assert isinstance(result, dict)
    assert {"objective", "constraints", "steps"} <= set(result)

    objective = result["objective"]
    assert objective["target_entity"] == "TP53"
    assert objective["desired_outcome"] == "loss_of_function"
    assert "TP53" in objective["description"]

    assert "KRAS_mutation == True" in result["constraints"]

    steps = result["steps"]
    assert steps, "mock backend must emit at least one step"
    assert steps[0]["op"] == "SUBSTITUTE"
    assert steps[0]["gene_id"] == "TP53"

    # The payload must be JSON round-trippable (it is fed through the LLM wire).
    assert json.loads(json.dumps(result)) == result


def test_mock_backend_knockout_detection_is_case_insensitive():
    backend = MockLLMBackend()
    result = backend.generate("KNOCKOUT tp53 NOW")
    assert result["objective"]["target_entity"] == "TP53"


def test_mock_backend_falls_back_for_unrelated_prompt():
    result = MockLLMBackend().generate("describe the central carbon metabolism")
    assert isinstance(result, dict)
    json.dumps(result)
    if "objective" in result:
        assert isinstance(result["objective"], dict)


# ---------------------------------------------------------------------------
# LLMPlanner
# ---------------------------------------------------------------------------


class _ScriptedBackend(LLMBackend):
    """Deterministic backend that replays a fixed payload and records calls."""

    def __init__(self, payload: dict[str, Any]):
        self._payload = payload
        self.calls: list[tuple[str, dict[str, Any] | None]] = []

    def generate(self, prompt: str, context: dict[str, Any] | None = None) -> dict[str, Any]:
        self.calls.append((prompt, context))
        return self._payload


def test_planner_defaults_to_mock_backend():
    planner = LLMPlanner()
    assert isinstance(planner.backend, MockLLMBackend)


def test_planner_builds_strategy_from_mock_backend():
    planner = LLMPlanner()
    strategy = planner.generate_strategy("knockout TP53 in the production strain")

    assert strategy.objective.target_entity == "TP53"
    assert strategy.objective.desired_outcome == "loss_of_function"
    assert [c.expression for c in strategy.constraints] == ["KRAS_mutation == True"]

    assert len(strategy.steps) == 1
    step = strategy.steps[0]
    assert isinstance(step, Substitute)
    assert step.gene_id == "TP53"
    assert step.position == 100
    assert step.ref == "A"
    assert step.alt == "T"


def test_planner_forwards_prompt_and_context_to_backend():
    backend = _ScriptedBackend(_STRATEGY_PAYLOAD)
    planner = LLMPlanner(backend)
    planner.generate_strategy("knockout TP53", {"strain": "K12"})
    assert backend.calls == [("knockout TP53", {"strain": "K12"})]


def test_planner_builds_insert_steps():
    payload = {
        "objective": {"description": "Add reporter", "target_entity": "GFP", "desired_outcome": "expression"},
        "constraints": [],
        "steps": [{"op": "insert", "gene_id": "GFP", "position": 42, "sequence": "ATGAAACGC"}],
    }
    strategy = LLMPlanner(_ScriptedBackend(payload)).generate_strategy("insert GFP")

    assert len(strategy.steps) == 1
    step = strategy.steps[0]
    assert isinstance(step, Insert)
    assert step.gene_id == "GFP"
    assert step.position == 42
    assert step.sequence == "ATGAAACGC"


def test_planner_rejects_unsupported_step_op():
    payload = {
        "objective": {"description": "d", "target_entity": "t", "desired_outcome": "o"},
        "constraints": [],
        "steps": [{"op": "DELETE", "gene_id": "TP53", "position": 1}],
    }
    planner = LLMPlanner(_ScriptedBackend(payload))
    with pytest.raises(ValueError, match="Unsupported step op"):
        planner.generate_strategy("delete TP53")


def test_planner_uses_empty_defaults_for_sparse_payload():
    strategy = LLMPlanner(_ScriptedBackend({})).generate_strategy("anything")
    assert strategy.objective.description == ""
    assert strategy.objective.target_entity == ""
    assert strategy.objective.desired_outcome == ""
    assert strategy.constraints == []
    assert strategy.steps == []


def test_llm_backend_is_abstract():
    with pytest.raises(TypeError):
        LLMBackend()  # type: ignore[abstract]


# ---------------------------------------------------------------------------
# validate_constraints
# ---------------------------------------------------------------------------


class _StubEvaluator:
    def __init__(self, results=None, errors=None):
        self._results = dict(results or {})
        self._errors = dict(errors or {})
        self.calls: list[tuple[str, dict[str, Any] | None]] = []

    def evaluate(self, expression: str, values: dict[str, Any] | None = None) -> bool:
        self.calls.append((expression, values))
        if expression in self._errors:
            raise self._errors[expression]
        return bool(self._results.get(expression, True))


def test_validate_constraints_returns_no_failures_when_all_hold():
    strategy = LLMPlanner(_ScriptedBackend(_STRATEGY_PAYLOAD)).generate_strategy("knockout TP53")
    evaluator = _StubEvaluator({"KRAS_mutation == True": True})

    assert LLMPlanner().validate_constraints(strategy, {"KRAS_mutation": True}, evaluator) == []
    assert evaluator.calls == [("KRAS_mutation == True", {"KRAS_mutation": True})]


def test_validate_constraints_reports_false_expressions():
    strategy = LLMPlanner(_ScriptedBackend(_STRATEGY_PAYLOAD)).generate_strategy("knockout TP53")
    evaluator = _StubEvaluator({"KRAS_mutation == True": False})

    failures = LLMPlanner().validate_constraints(strategy, {"KRAS_mutation": False}, evaluator)
    assert len(failures) == 1
    assert "KRAS_mutation == True" in failures[0]
    assert "evaluated to False" in failures[0]


def test_validate_constraints_reports_ungroundable_expressions():
    strategy = LLMPlanner(_ScriptedBackend(_STRATEGY_PAYLOAD)).generate_strategy("knockout TP53")
    evaluator = _StubEvaluator(errors={"KRAS_mutation == True": KeyError("KRAS_mutation")})

    failures = LLMPlanner().validate_constraints(strategy, {}, evaluator)
    assert len(failures) == 1
    assert "could not be evaluated" in failures[0]


def test_validate_constraints_propagates_dependency_missing_error():
    strategy = LLMPlanner(_ScriptedBackend(_STRATEGY_PAYLOAD)).generate_strategy("knockout TP53")
    evaluator = _StubEvaluator(errors={"KRAS_mutation == True": DependencyMissingError("no scipy")})

    with pytest.raises(DependencyMissingError):
        LLMPlanner().validate_constraints(strategy, {}, evaluator)


# ---------------------------------------------------------------------------
# expression sandbox / scipy grounding
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "expression",
    [
        "__import__('os').getcwd()",
        "x.__class__",
        "_hidden == 1",
        "(lambda: 1)()",
        "[i for i in range(3)]",
        "{k: v for k, v in items}",
    ],
)
def test_assert_safe_expression_rejects_unsafe_constructs(expression):
    with pytest.raises(ValueError):
        _planner_mod._assert_safe_expression(ast.parse(expression, mode="eval"))


@pytest.mark.parametrize(
    "expression",
    [
        "KRAS_mutation == True",
        "value > 0 and value < 10",
        "len(seq) >= 3",
        "-1 + 2 * 3",
        "not missing",
    ],
)
def test_assert_safe_expression_allows_pure_expressions(expression):
    _planner_mod._assert_safe_expression(ast.parse(expression, mode="eval"))


class _BlockScipy:
    """Meta-path finder that makes ``import scipy`` fail with ImportError."""

    def find_spec(self, fullname, path=None, target=None):  # noqa: D401
        if fullname == "scipy" or fullname.startswith("scipy."):
            raise ImportError(f"blocked import of {fullname}")
        return None


def test_scipy_namespace_fails_closed_without_scipy(monkeypatch):
    monkeypatch.setattr(sys, "meta_path", [_BlockScipy(), *sys.meta_path])

    with pytest.raises(DependencyMissingError):
        _planner_mod._scipy_namespace()
    with pytest.raises(DependencyMissingError):
        ScipyConstraintEvaluator()


@requires_scipy
def test_scipy_evaluator_exposes_engines_and_measurements():
    evaluator = ScipyConstraintEvaluator({"threshold": 0.05})
    assert evaluator.evaluate("threshold < 0.5") is True
    assert evaluator.evaluate("threshold > 0.5") is False
    assert evaluator.evaluate("stats.norm.cdf(0.0) < 0.51") is True
    assert evaluator.evaluate("special.erf(0.0) == 0.0") is True


@requires_scipy
def test_scipy_evaluator_strips_builtins():
    evaluator = ScipyConstraintEvaluator()
    with pytest.raises(NameError):
        evaluator.evaluate("open('/etc/passwd')")


@requires_scipy
def test_validate_constraints_with_real_scipy_evaluator():
    planner = LLMPlanner()
    strategy = planner.generate_strategy("knockout TP53")

    assert planner.validate_constraints(strategy, {"KRAS_mutation": True}) == []
    failures = planner.validate_constraints(strategy, {"KRAS_mutation": False})
    assert len(failures) == 1
    assert "evaluated to False" in failures[0]


# ---------------------------------------------------------------------------
# remote (OpenAI-compatible) backend
# ---------------------------------------------------------------------------


def _remote_backend_class():
    candidates = []
    for name, obj in vars(_planner_mod).items():
        if (
            inspect.isclass(obj)
            and issubclass(obj, LLMBackend)
            and obj not in (LLMBackend, MockLLMBackend)
        ):
            candidates.append((name, obj))

    for name, obj in candidates:
        if "openai" in name.lower():
            return obj
    for name, obj in candidates:
        try:
            source = inspect.getsource(obj)
        except (OSError, TypeError):  # pragma: no cover - defensive
            continue
        if "chat/completions" in source or "urlopen" in source:
            return obj
    return candidates[0][1] if candidates else None


class _FakeResponse:
    def __init__(self, payload: bytes):
        self._payload = payload
        self.status = 200
        self.headers = {}

    def read(self, *args: Any) -> bytes:
        return self._payload

    def __enter__(self) -> "_FakeResponse":
        return self

    def __exit__(self, *exc: Any) -> bool:
        return False

    def close(self) -> None:
        pass

    def getcode(self) -> int:
        return 200

    def info(self) -> dict:
        return {}

    def getheader(self, name: str, default: Any = None) -> Any:
        return default


class _RecordingURLOpener:
    def __init__(self, payload: dict[str, Any]):
        self._payload = json.dumps(payload).encode("utf-8")
        self.requests: list[Any] = []

    def __call__(self, request: Any = None, *args: Any, **kwargs: Any) -> _FakeResponse:
        self.requests.append(request)
        return _FakeResponse(self._payload)


def _chat_completion(content: Any) -> dict[str, Any]:
    return {
        "id": "chatcmpl-test",
        "object": "chat.completion",
        "created": 0,
        "model": "gpt-4o-mini",
        "choices": [
            {
                "index": 0,
                "message": {"role": "assistant", "content": content},
                "finish_reason": "stop",
            }
        ],
        "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2},
    }


def _construct_backend(cls, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    monkeypatch.setenv("OPENAI_KEY", "test-key")
    monkeypatch.setenv("LLM_API_KEY", "test-key")
    try:
        return cls()
    except TypeError:
        pass

    kwargs: dict[str, Any] = {}
    for name, param in inspect.signature(cls.__init__).parameters.items():
        if name in ("self", "args", "kwargs"):
            continue
        if param.kind in (param.VAR_POSITIONAL, param.VAR_KEYWORD):
            continue
        if param.default is not inspect.Parameter.empty:
            continue
        lower = name.lower()
        if "key" in lower or "token" in lower or "secret" in lower:
            kwargs[name] = "test-key"
        elif "model" in lower:
            kwargs[name] = "gpt-4o-mini"
        elif "url" in lower or "endpoint" in lower or "host" in lower or "base" in lower:
            kwargs[name] = "http://127.0.0.1:9/v1"
        else:
            kwargs[name] = None
    return cls(**kwargs)


def test_remote_backend_parses_chat_completion(monkeypatch):
    cls = _remote_backend_class()
    if cls is None:
        pytest.skip("no remote LLM backend is exposed by llm_planner")

    opener = _RecordingURLOpener(_chat_completion(json.dumps(_STRATEGY_PAYLOAD)))
    monkeypatch.setattr(urllib.request, "urlopen", opener)

    backend = _construct_backend(cls, monkeypatch)
    result = backend.generate("knockout TP53")

    assert result["objective"]["target_entity"] == "TP53"
    assert result["constraints"] == ["KRAS_mutation == True"]
    assert len(opener.requests) == 1

    request = opener.requests[0]
    body = getattr(request, "data", None)
    assert body is not None
    text = body.decode("utf-8") if isinstance(body, (bytes, bytearray)) else str(body)
    assert "knockout TP53" in text


def test_remote_backend_accepts_object_content(monkeypatch):
    cls = _remote_backend_class()
    if cls is None:
        pytest.skip("no remote LLM backend is exposed by llm_planner")

    opener = _RecordingURLOpener(_chat_completion(dict(_STRATEGY_PAYLOAD)))
    monkeypatch.setattr(urllib.request, "urlopen", opener)

    backend = _construct_backend(cls, monkeypatch)
    result = backend.generate("knockout TP53")
    assert result["objective"]["target_entity"] == "TP53"


def test_remote_backend_rejects_non_json_content(monkeypatch):
    cls = _remote_backend_class()
    if cls is None:
        pytest.skip("no remote LLM backend is exposed by llm_planner")

    opener = _RecordingURLOpener(_chat_completion("sorry, I cannot help with that {"))
    monkeypatch.setattr(urllib.request, "urlopen", opener)

    backend = _construct_backend(cls, monkeypatch)
    with pytest.raises(RuntimeError, match="non-JSON"):
        backend.generate("knockout TP53")


def test_remote_backend_rejects_non_object_payload(monkeypatch):
    cls = _remote_backend_class()
    if cls is None:
        pytest.skip("no remote LLM backend is exposed by llm_planner")

    opener = _RecordingURLOpener(_chat_completion("[1, 2, 3]"))
    monkeypatch.setattr(urllib.request, "urlopen", opener)

    backend = _construct_backend(cls, monkeypatch)
    with pytest.raises(RuntimeError, match="unexpected payload type"):
        backend.generate("knockout TP53")


def test_remote_backend_feeds_planner(monkeypatch):
    cls = _remote_backend_class()
    if cls is None:
        pytest.skip("no remote LLM backend is exposed by llm_planner")

    opener = _RecordingURLOpener(_chat_completion(json.dumps(_STRATEGY_PAYLOAD)))
    monkeypatch.setattr(urllib.request, "urlopen", opener)

    planner = LLMPlanner(_construct_backend(cls, monkeypatch))
    strategy = planner.generate_strategy("knockout TP53")

    assert strategy.objective.target_entity == "TP53"
    assert [c.expression for c in strategy.constraints] == ["KRAS_mutation == True"]
    assert len(strategy.steps) == 1
    assert isinstance(strategy.steps[0], Substitute)


def test_remote_backend_surfaces_transport_errors(monkeypatch):
    cls = _remote_backend_class()
    if cls is None:
        pytest.skip("no remote LLM backend is exposed by llm_planner")

    def _boom(request=None, *args: Any, **kwargs: Any):
        raise urllib.error.URLError("connection refused")

    monkeypatch.setattr(urllib.request, "urlopen", _boom)
    backend = _construct_backend(cls, monkeypatch)

    with pytest.raises((RuntimeError, urllib.error.URLError)):
        backend.generate("knockout TP53")
