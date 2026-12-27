#!/usr/bin/env python3
"""Unit tests for geneforgelang.ir.strategy."""

from __future__ import annotations

import importlib
import importlib.machinery
import importlib.util
import sys
import types
from pathlib import Path

import pytest

# --------------------------------------------------------------------------- #
# Import bootstrap
#
# ``geneforgelang.ir.__init__`` eagerly imports external connectors that raise
# at import time in this checkout, which breaks a plain
# ``from geneforgelang.ir.strategy import ...``.  We therefore try the normal
# import first and only fall back to loading the *real* strategy.py source file
# through namespace packages that skip the broken ``__init__`` side effects.
# --------------------------------------------------------------------------- #

_REPO_ROOT = Path(__file__).resolve().parents[1]
_SRC_CANDIDATES = (
    _REPO_ROOT / "src",
    _REPO_ROOT,
)


def _src_root() -> Path | None:
    for candidate in _SRC_CANDIDATES:
        if (candidate / "geneforgelang" / "ir" / "strategy.py").is_file():
            return candidate
    return None


def _register_namespace_package(name: str, path: Path) -> types.ModuleType:
    """Register *name* as a package rooted at *path* without running __init__."""
    existing = sys.modules.get(name)
    if existing is not None:
        return existing
    spec = importlib.machinery.ModuleSpec(name, loader=None, is_package=True)
    module = importlib.util.module_from_spec(spec)
    module.__path__ = [str(path)]  # type: ignore[attr-defined]
    sys.modules[name] = module
    return module


def _drop(*names: str) -> None:
    for name in names:
        sys.modules.pop(name, None)


def _load_strategy_module():
    # 1. Happy path: the package imports cleanly.
    try:
        module = importlib.import_module("geneforgelang.ir.strategy")
        if all(hasattr(module, attr) for attr in ("Constraint", "Objective", "Strategy", "PlanNode", "PlanGraph")):
            return module
    except Exception:
        pass

    # 2. Load the real strategy.py without executing the broken package __init__.
    src = _src_root()
    if src is not None:
        _drop("geneforgelang.ir.strategy", "geneforgelang.ir.instruction")
        _register_namespace_package("geneforgelang", src / "geneforgelang")
        _register_namespace_package("geneforgelang.ir", src / "geneforgelang" / "ir")
        try:
            module = importlib.import_module("geneforgelang.ir.strategy")
            if all(
                hasattr(module, attr)
                for attr in ("Constraint", "Objective", "Strategy", "PlanNode", "PlanGraph")
            ):
                return module
        except Exception:
            pass

        # 3. Last resort: strategy.py only uses Instruction as a (stringified)
        #    annotation, so a minimal placeholder is behaviourally irrelevant.
        _drop("geneforgelang.ir.strategy", "geneforgelang.ir.instruction")
        stub = types.ModuleType("geneforgelang.ir.instruction")

        class Instruction:  # pragma: no cover - only a type placeholder
            def __init__(self, *args, **kwargs):
                self.args = args
                self.kwargs = kwargs

            def to_dict(self):
                return dict(self.kwargs)

        stub.Instruction = Instruction
        sys.modules["geneforgelang.ir.instruction"] = stub
        return importlib.import_module("geneforgelang.ir.strategy")

    raise RuntimeError("could not locate geneforgelang/ir/strategy.py")


_strategy = _load_strategy_module()

Constraint = _strategy.Constraint
Objective = _strategy.Objective
Strategy = _strategy.Strategy
PlanNode = _strategy.PlanNode
PlanGraph = _strategy.PlanGraph


class _StubInstruction:
    """Minimal stand-in for an Instruction: only needs ``to_dict``.

    The strategy dataclasses only ever call ``to_dict()`` on steps/actions,
    so this keeps the tests focused on the strategy module itself.
    """

    def __init__(self, payload=None, **kwargs):
        self._payload = dict(payload or {})
        self._payload.update(kwargs)

    def to_dict(self):
        return dict(self._payload)


# --------------------------------------------------------------------------- #
# Constraint
# --------------------------------------------------------------------------- #
def test_constraint_requires_expression():
    with pytest.raises(TypeError):
        Constraint()  # type: ignore[call-arg]


def test_constraint_metadata_defaults_to_empty_dict():
    c = Constraint(expression="x > 0")
    assert c.expression == "x > 0"
    assert c.metadata == {}


def test_constraint_metadata_instances_are_independent():
    a = Constraint(expression="a")
    b = Constraint(expression="b")
    a.metadata["key"] = 1
    assert b.metadata == {}
    assert a.metadata == {"key": 1}


def test_constraint_equality_and_repr():
    assert Constraint(expression="x") == Constraint(expression="x")
    assert Constraint(expression="x") != Constraint(expression="y")
    assert "x" in repr(Constraint(expression="x"))


# --------------------------------------------------------------------------- #
# Objective
# --------------------------------------------------------------------------- #
def test_objective_defaults():
    o = Objective(description="maximize yield")
    assert o.description == "maximize yield"
    assert o.target_entity is None
    assert o.desired_outcome == ""
    assert o.metadata == {}


def test_objective_full_construction():
    o = Objective(
        description="reduce latency",
        target_entity="pipeline",
        desired_outcome="p99 < 100ms",
        metadata={"priority": "high"},
    )
    assert o.target_entity == "pipeline"
    assert o.desired_outcome == "p99 < 100ms"
    assert o.metadata == {"priority": "high"}


def test_objective_metadata_instances_are_independent():
    a = Objective(description="a")
    b = Objective(description="b")
    a.metadata["x"] = [1]
    assert b.metadata == {}


# --------------------------------------------------------------------------- #
# Strategy
# --------------------------------------------------------------------------- #
def test_strategy_requires_objective():
    with pytest.raises(TypeError):
        Strategy()  # type: ignore[call-arg]


def test_strategy_defaults_are_empty_and_independent():
    a = Strategy(objective=Objective(description="a"))
    b = Strategy(objective=Objective(description="b"))
    assert a.constraints == []
    assert a.steps == []
    a.constraints.append(Constraint(expression="x"))
    a.steps.append(_StubInstruction({"kind": "one"}))
    assert b.constraints == []
    assert b.steps == []


def test_strategy_to_dict_empty():
    payload = Strategy(objective=Objective(description="goal")).to_dict()
    assert payload == {
        "objective": {
            "description": "goal",
            "target_entity": None,
            "desired_outcome": "",
        },
        "constraints": [],
        "steps": [],
    }
    assert set(payload) == {"objective", "constraints", "steps"}
    assert set(payload["objective"]) == {"description", "target_entity", "desired_outcome"}


def test_strategy_to_dict_full():
    strategy = Strategy(
        objective=Objective(
            description="maximize yield",
            target_entity="crop",
            desired_outcome="high",
        ),
        constraints=[
            Constraint(expression="soil > 0"),
            Constraint(expression="water < 10"),
        ],
        steps=[
            _StubInstruction({"kind": "plant"}),
            _StubInstruction({"kind": "water"}),
        ],
    )
    payload = strategy.to_dict()
    assert payload["objective"] == {
        "description": "maximize yield",
        "target_entity": "crop",
        "desired_outcome": "high",
    }
    assert payload["constraints"] == ["soil > 0", "water < 10"]
    assert payload["steps"] == [{"kind": "plant"}, {"kind": "water"}]


def test_strategy_to_dict_preserves_step_order():
    strategy = Strategy(
        objective=Objective(description="o"),
        steps=[_StubInstruction({"i": i}) for i in range(5)],
    )
    assert strategy.to_dict()["steps"] == [{"i": i} for i in range(5)]


def test_strategy_equality():
    obj = Objective(description="o")
    assert Strategy(objective=obj) == Strategy(objective=obj)
    assert Strategy(objective=obj) != Strategy(objective=Objective(description="other"))


# --------------------------------------------------------------------------- #
# PlanNode
# --------------------------------------------------------------------------- #
def test_plan_node_defaults():
    node = PlanNode()
    assert node.condition is None
    assert node.action is None
    assert node.next_nodes == []
    assert node.metadata == {}
    assert node.is_decision() is False


def test_plan_node_is_decision():
    assert PlanNode(condition="x > 0").is_decision() is True
    assert PlanNode(condition=None, action=_StubInstruction({"a": 1})).is_decision() is False


def test_plan_node_default_lists_are_independent():
    a = PlanNode()
    b = PlanNode()
    a.next_nodes.append(PlanNode())
    a.metadata["k"] = "v"
    assert b.next_nodes == []
    assert b.metadata == {}


def test_plan_node_to_dict_without_action():
    payload = PlanNode(condition="ready").to_dict()
    assert payload == {
        "condition": "ready",
        "action": None,
        "next_nodes": [],
        "metadata": {},
    }
    assert set(payload) == {"condition", "action", "next_nodes", "metadata"}


def test_plan_node_to_dict_with_action():
    node = PlanNode(condition="ready", action=_StubInstruction({"kind": "run"}))
    payload = node.to_dict()
    assert payload["action"] == {"kind": "run"}
    assert payload["condition"] == "ready"


def test_plan_node_to_dict_recurses_into_next_nodes():
    leaf = PlanNode(action=_StubInstruction({"kind": "leaf"}))
    branch = PlanNode(condition="c", action=_StubInstruction({"kind": "branch"}), next_nodes=[leaf])
    root = PlanNode(next_nodes=[branch])

    payload = root.to_dict()
    assert payload["next_nodes"] == [
        {
            "condition": "c",
            "action": {"kind": "branch"},
            "next_nodes": [
                {
                    "condition": None,
                    "action": {"kind": "leaf"},
                    "next_nodes": [],
                    "metadata": {},
                }
            ],
            "metadata": {},
        }
    ]


def test_plan_node_to_dict_includes_metadata():
    node = PlanNode(condition="c", metadata={"weight": 2})
    assert node.to_dict()["metadata"] == {"weight": 2}


# --------------------------------------------------------------------------- #
# PlanGraph
# --------------------------------------------------------------------------- #
def test_plan_graph_requires_arguments():
    with pytest.raises(TypeError):
        PlanGraph()  # type: ignore[call-arg]


def test_plan_graph_stores_objective_and_root():
    objective = Objective(description="goal")
    root = PlanNode(condition="c")
    graph = PlanGraph(objective, root)
    assert graph.objective is objective
    assert graph.root is root


def test_plan_graph_to_dict():
    graph = PlanGraph(
        Objective(description="goal", target_entity="entity", desired_outcome="win"),
        PlanNode(
            condition="c",
            action=_StubInstruction({"kind": "act"}),
            next_nodes=[PlanNode(action=_StubInstruction({"kind": "next"}))],
        ),
    )
    payload = graph.to_dict()
    assert set(payload) == {"objective", "root"}
    assert payload["objective"] == {
        "description": "goal",
        "target_entity": "entity",
        "desired_outcome": "win",
    }
    assert payload["root"] == {
        "condition": "c",
        "action": {"kind": "act"},
        "next_nodes": [
            {"condition": None, "action": {"kind": "next"}, "next_nodes": [], "metadata": {}}
        ],
        "metadata": {},
    }


def test_plan_graph_to_dict_empty_root():
    payload = PlanGraph(Objective(description="g"), PlanNode()).to_dict()
    assert payload == {
        "objective": {"description": "g", "target_entity": None, "desired_outcome": ""},
        "root": {"condition": None, "action": None, "next_nodes": [], "metadata": {}},
    }
