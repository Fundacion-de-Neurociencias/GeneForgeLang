#!/usr/bin/env python3
"""Unit tests for ``geneforgelang.core.execution``.

The tests exercise the public engine API (``GFLExecutionEngine``) against a
minimal, behaviour-faithful plugin registry so that the real provenance and
error-handling code paths in ``execution.py`` are executed.
"""

import pytest

from geneforgelang.core.execution import ExecutionError, GFLExecutionEngine
from geneforgelang.provenance import SimulatedInputError


# ---------------------------------------------------------------------------
# Test doubles for the plugin registry contract
# ---------------------------------------------------------------------------
class FakeGenerator:
    """Minimal generator plugin recording how it was invoked."""

    def __init__(self, name="fake_generator", payload=None, error=None):
        self.name = name
        self.model = name
        self.version = "0.0.0"
        self.description = "fake generator used by unit tests"
        self.provenance = {}
        self.calls = []
        self._payload = {"sequence": "ACGT"} if payload is None else payload
        self._error = error

    def generate(self, entity, objective, constraints, count):
        self.calls.append(
            {
                "entity": entity,
                "objective": objective,
                "constraints": constraints,
                "count": count,
            }
        )
        if self._error is not None:
            raise self._error
        return dict(self._payload)


class FakeOptimizer:
    """Minimal optimizer plugin recording the params it received."""

    def __init__(self, name="fake_optimizer", payload=None, error=None):
        self.name = name
        self.version = "0.0.0"
        self.description = "fake optimizer used by unit tests"
        self.provenance = {}
        self.calls = []
        self._payload = {"best": 42} if payload is None else payload
        self._error = error

    def optimize(self, params):
        self.calls.append(params)
        if self._error is not None:
            raise self._error
        return dict(self._payload)


class FakeRegistry:
    """Registry exposing only the lookups used by the execution engine."""

    def __init__(self, generators=None, optimizers=None):
        self._generators = dict(generators or {})
        self._optimizers = dict(optimizers or {})

    def get_generator(self, name):
        if name not in self._generators:
            raise ValueError(f"Unknown generator: {name}")
        return self._generators[name]

    def get_optimizer(self, name):
        if name not in self._optimizers:
            raise ValueError(f"Unknown optimizer: {name}")
        return self._optimizers[name]

    def list_generators(self):
        return sorted(self._generators)

    def list_optimizers(self):
        return sorted(self._optimizers)


@pytest.fixture
def engine():
    return GFLExecutionEngine()


# ---------------------------------------------------------------------------
# Engine basics
# ---------------------------------------------------------------------------
def test_engine_starts_with_empty_workflow_state(engine):
    assert engine.workflow_state == {}


def test_execution_error_is_an_exception():
    assert issubclass(ExecutionError, Exception)


# ---------------------------------------------------------------------------
# execute_design_block
# ---------------------------------------------------------------------------
def test_design_block_missing_model_raises(engine):
    registry = FakeRegistry(generators={"g": FakeGenerator()})
    with pytest.raises(ExecutionError) as excinfo:
        engine.execute_design_block({"entity": "ProteinSequence"}, registry)
    assert "model" in str(excinfo.value)


def test_design_block_empty_model_raises(engine):
    registry = FakeRegistry(generators={"g": FakeGenerator()})
    with pytest.raises(ExecutionError):
        engine.execute_design_block({"model": ""}, registry)


def test_design_block_none_model_raises(engine):
    registry = FakeRegistry(generators={"g": FakeGenerator()})
    with pytest.raises(ExecutionError):
        engine.execute_design_block({"model": None}, registry)


def test_design_block_unknown_model_raises_execution_error(engine):
    registry = FakeRegistry(generators={"known_gen": FakeGenerator("known_gen")})
    with pytest.raises(ExecutionError) as excinfo:
        engine.execute_design_block({"model": "missing_gen"}, registry)
    message = str(excinfo.value)
    assert "missing_gen" in message
    assert "known_gen" in message


def test_design_block_uses_default_arguments(engine):
    generator = FakeGenerator("g")
    registry = FakeRegistry(generators={"g": generator})

    engine.execute_design_block({"model": "g"}, registry)

    assert generator.calls == [
        {
            "entity": "ProteinSequence",
            "objective": {},
            "constraints": [],
            "count": 10,
        }
    ]


def test_design_block_forwards_explicit_arguments(engine):
    generator = FakeGenerator("g")
    registry = FakeRegistry(generators={"g": generator})
    block = {
        "model": "g",
        "entity": "Enzyme",
        "objective": {"metric": "activity"},
        "constraints": ["ph > 7"],
        "count": 3,
    }

    engine.execute_design_block(block, registry)

    assert generator.calls == [
        {
            "entity": "Enzyme",
            "objective": {"metric": "activity"},
            "constraints": ["ph > 7"],
            "count": 3,
        }
    ]


def test_design_block_returns_generator_payload(engine):
    registry = FakeRegistry(
        generators={"g": FakeGenerator("g", payload={"sequence": "TTTT"})}
    )
    result = engine.execute_design_block({"model": "g"}, registry)
    assert result["sequence"] == "TTTT"


def test_design_block_stores_result_under_output_variable(engine):
    registry = FakeRegistry(generators={"g": FakeGenerator("g")})
    result = engine.execute_design_block({"model": "g", "output": "designs"}, registry)

    assert "designs" in engine.workflow_state
    assert engine.workflow_state["designs"] is result


def test_design_block_without_output_does_not_touch_state(engine):
    registry = FakeRegistry(generators={"g": FakeGenerator("g")})
    engine.execute_design_block({"model": "g"}, registry)
    assert engine.workflow_state == {}


def test_design_block_output_overwrites_previous_value(engine):
    registry = FakeRegistry(generators={"g": FakeGenerator("g")})
    engine.workflow_state["designs"] = "stale"
    result = engine.execute_design_block({"model": "g", "output": "designs"}, registry)

    assert engine.workflow_state["designs"] is result


def test_design_block_simulated_error_is_not_wrapped(engine):
    generator = FakeGenerator("g", error=SimulatedInputError("generator is simulated"))
    registry = FakeRegistry(generators={"g": generator})

    with pytest.raises(SimulatedInputError):
        engine.execute_design_block({"model": "g"}, registry)


# ---------------------------------------------------------------------------
# execute_optimize_block
# ---------------------------------------------------------------------------
def test_optimize_block_missing_strategy_raises(engine):
    registry = FakeRegistry(optimizers={"o": FakeOptimizer()})
    with pytest.raises(ExecutionError) as excinfo:
        engine.execute_optimize_block({"objective": {}}, registry)
    assert "strategy" in str(excinfo.value)


def test_optimize_block_empty_strategy_dict_raises(engine):
    registry = FakeRegistry(optimizers={"o": FakeOptimizer()})
    with pytest.raises(ExecutionError):
        engine.execute_optimize_block({"strategy": {}}, registry)


def test_optimize_block_strategy_without_name_raises(engine):
    registry = FakeRegistry(optimizers={"o": FakeOptimizer()})
    with pytest.raises(ExecutionError):
        engine.execute_optimize_block({"strategy": {"kind": "bayesian"}}, registry)


def test_optimize_block_unknown_strategy_raises_execution_error(engine):
    registry = FakeRegistry(optimizers={"known_opt": FakeOptimizer("known_opt")})
    with pytest.raises(ExecutionError) as excinfo:
        engine.execute_optimize_block({"strategy": {"name": "missing_opt"}}, registry)
    assert "missing_opt" in str(excinfo.value)


def test_optimize_block_accepts_string_strategy(engine):
    optimizer = FakeOptimizer("grid")
    registry = FakeRegistry(optimizers={"grid": optimizer})

    engine.execute_optimize_block({"strategy": "grid"}, registry)

    assert len(optimizer.calls) == 1


def test_optimize_block_uses_default_params(engine):
    optimizer = FakeOptimizer("o")
    registry = FakeRegistry(optimizers={"o": optimizer})

    engine.execute_optimize_block({"strategy": {"name": "o"}}, registry)

    assert optimizer.calls == [
        {
            "search_space": {},
            "objective": {},
            "budget": {},
            "max_iterations": 10,
        }
    ]


def test_optimize_block_forwards_search_space_objective_and_budget(engine):
    optimizer = FakeOptimizer("o")
    registry = FakeRegistry(optimizers={"o": optimizer})
    block = {
        "strategy": {"name": "o"},
        "search_space": {"temp": [300, 310]},
        "objective": {"metric": "yield"},
        "budget": {"max_experiments": 5},
    }

    engine.execute_optimize_block(block, registry)

    assert optimizer.calls == [
        {
            "search_space": {"temp": [300, 310]},
            "objective": {"metric": "yield"},
            "budget": {"max_experiments": 5},
            "max_iterations": 5,
        }
    ]


def test_optimize_block_budget_without_max_experiments_defaults_to_ten(engine):
    optimizer = FakeOptimizer("o")
    registry = FakeRegistry(optimizers={"o": optimizer})

    engine.execute_optimize_block(
        {"strategy": {"name": "o"}, "budget": {"wall_clock": 60}}, registry
    )

    assert optimizer.calls[0]["max_iterations"] == 10


def test_optimize_block_returns_optimizer_payload(engine):
    registry = FakeRegistry(
        optimizers={"o": FakeOptimizer("o", payload={"best": 7, "params": {"a": 1}})}
    )
    result = engine.execute_optimize_block({"strategy": {"name": "o"}}, registry)

    assert result["best"] == 7
    assert result["params"] == {"a": 1}


def test_optimize_block_simulated_error_is_not_wrapped(engine):
    optimizer = FakeOptimizer("o", error=SimulatedInputError("optimizer is simulated"))
    registry = FakeRegistry(optimizers={"o": optimizer})

    with pytest.raises(SimulatedInputError):
        engine.execute_optimize_block({"strategy": {"name": "o"}}, registry)


def test_optimize_block_does_not_modify_workflow_state(engine):
    registry = FakeRegistry(optimizers={"o": FakeOptimizer("o")})
    engine.execute_optimize_block({"strategy": {"name": "o"}}, registry)
    assert engine.workflow_state == {}
