"""Unit tests for the evidence invalidation cascade bridge.

These tests exercise the real ``EvidenceGraph`` / ``EvidenceInvalidationBridge``
collaboration together with the real ``EvidenceContract`` value objects and the
real ``ContractStateTransitionMatrix``.  Nothing under test is mocked; the only
introspection performed is to discover the concrete value-object shapes so the
fixtures satisfy the real validators (e.g. ``uncertainty`` must be a float in
``[0.0, 1.0]`` and a ``SUPPORTED`` contract must have a non-expired temporal
validity window).
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import enum
import inspect
import typing
from collections import abc as _abc
from types import SimpleNamespace

import pytest

from geneforgelang.semantic.evidence.contract import (
    ContractStateTransitionMatrix,
    ContradictionState,
    EvidenceContract,
)
from geneforgelang.semantic.evidence.invalidation import (
    EvidenceGraph,
    EvidenceInvalidationBridge,
    InvalidationCascadeResult,
    SourceMutationEvent,
)

PROPAGATION_TRIGGER = "invalidation_propagation"
TERMINAL_STATES = {ContradictionState.INVALIDATED, ContradictionState.RETRACTED}


# --------------------------------------------------------------------------- #
# Generic value-object construction helpers (real classes, real validators)
# --------------------------------------------------------------------------- #
def _hints(cls):
    try:
        return typing.get_type_hints(cls)
    except Exception:  # pragma: no cover - defensive
        return {}


def _unwrap_optional(annotation):
    if typing.get_origin(annotation) is typing.Union:
        args = [a for a in typing.get_args(annotation) if a is not type(None)]
        if len(args) == 1:
            return args[0]
    return annotation


def _is_empty_annotation(annotation):
    return annotation is None or annotation is inspect.Parameter.empty


def _pick_enum_member(cls, field_name):
    members = list(cls)
    if not members:
        return None
    if "stability" in field_name.lower():
        for member in members:
            if "STABLE" in member.name.upper():
                return member
    return members[0]


def _as_sequence(annotation, values):
    if _is_empty_annotation(annotation):
        return tuple(values)
    origin = typing.get_origin(annotation) or annotation
    if origin is list:
        return list(values)
    if origin in (set, frozenset):
        return origin(values)
    return tuple(values)


def _synthetic(name, annotation, ctx):
    """Build a plausible value for ``annotation`` that satisfies real validators."""
    annotation = _unwrap_optional(annotation)
    if _is_empty_annotation(annotation):
        return None

    origin = typing.get_origin(annotation)
    if origin is not None:
        if origin in (tuple, list, set, frozenset):
            return ()
        if origin is dict:
            return {}
        if origin in (
            _abc.Sequence,
            _abc.MutableSequence,
            _abc.Iterable,
            _abc.Collection,
        ):
            return ()
        if origin in (_abc.Mapping, _abc.MutableMapping):
            return {}
        return None

    if not inspect.isclass(annotation):
        return None
    if isinstance(annotation, type) and issubclass(annotation, enum.Enum):
        return _pick_enum_member(annotation, name)
    if issubclass(annotation, bool):
        return True
    if issubclass(annotation, float):
        return 0.5
    if issubclass(annotation, int):
        return 1
    if issubclass(annotation, str):
        return f"{name}-value"
    if issubclass(annotation, dt.datetime):
        return ctx.now
    if issubclass(annotation, dt.date):
        return ctx.now.date()
    if issubclass(annotation, dt.time):
        return dt.time(12, 0)
    if issubclass(annotation, dt.timedelta):
        return dt.timedelta(days=1)
    if dataclasses.is_dataclass(annotation):
        return _build_dataclass(annotation, ctx)
    return None


def _build_dataclass(cls, ctx):
    hints = _hints(cls)
    kwargs = {}
    for field in dataclasses.fields(cls):
        if not field.init:
            continue
        raw = hints.get(field.name, field.type)
        annotation = _unwrap_optional(raw)
        if field.name == "upstream_contract_ids":
            kwargs[field.name] = _as_sequence(annotation, ctx.upstream)
        elif field.name == "valid_from":
            # A window that is already open right now.
            kwargs[field.name] = ctx.now - dt.timedelta(days=1)
        elif field.name == "valid_until":
            # ... and that has not expired (required for SUPPORTED contracts).
            kwargs[field.name] = ctx.now + dt.timedelta(days=365)
        else:
            kwargs[field.name] = _synthetic(field.name, raw, ctx)
    return cls(**kwargs)


def _ctx(upstream, aware):
    now = dt.datetime.now(dt.timezone.utc) if aware else dt.datetime.now()
    return SimpleNamespace(now=now, upstream=tuple(upstream))


def _contract(contract_id, *, state=None, upstream=(), **overrides):
    """Build a real ``EvidenceContract`` whose fields satisfy the real validators."""
    fields = dataclasses.fields(EvidenceContract)
    hints = _hints(EvidenceContract)
    last_error = None

    for aware in (False, True):
        ctx = _ctx(upstream, aware)
        kwargs = {
            "contract_id": contract_id,
            "claim": f"claim asserted by {contract_id}",
            "contradiction_state": (
                ContradictionState.SUPPORTED if state is None else state
            ),
            "uncertainty": 0.25,
        }
        for field in fields:
            if not field.init or field.name in kwargs:
                continue
            kwargs[field.name] = _synthetic(
                field.name, hints.get(field.name, field.type), ctx
            )
        kwargs.update(overrides)
        try:
            return EvidenceContract(**kwargs)
        except TypeError as exc:  # timezone-naive/aware mismatch -> retry
            last_error = exc
            continue
    raise last_error  # pragma: no cover - defensive


# --------------------------------------------------------------------------- #
# Transition-matrix discovery (never hard-codes matrix semantics)
# --------------------------------------------------------------------------- #
def _is_allowed(old_state, new_state, trigger=PROPAGATION_TRIGGER):
    try:
        return bool(
            ContractStateTransitionMatrix.is_valid_transition(
                old_state, new_state, trigger
            )
        )
    except Exception:  # pragma: no cover - defensive
        return False


def _legal_transition(from_state, preferred=()):
    for target in preferred:
        if _is_allowed(from_state, target):
            return target
    for target in ContradictionState:
        if target is from_state:
            continue
        if _is_allowed(from_state, target):
            return target
    return None


def _illegal_transition_candidates():
    states = list(ContradictionState)
    ordered = sorted(states, key=lambda s: (s not in TERMINAL_STATES, s.name))
    pairs = []
    for old_state in ordered:
        for new_state in states:
            if new_state is old_state:
                continue
            if not _is_allowed(old_state, new_state):
                pairs.append((old_state, new_state))
    return pairs


# --------------------------------------------------------------------------- #
# Graph registration / retrieval
# --------------------------------------------------------------------------- #
def test_graph_starts_empty():
    graph = EvidenceGraph()
    assert graph.get_contract("A") is None
    assert graph.get_downstream("A") == []


def test_graph_registers_and_retrieves_contracts():
    graph = EvidenceGraph()
    assert graph.get_contract("A") is None

    a = _contract("A")
    graph.add_contract(a)

    assert graph.get_contract("A") is a
    assert graph.get_contract("B") is None


def test_graph_downstream_edges_follow_dependency_order():
    graph = EvidenceGraph()
    a = _contract("A")
    b = _contract("B", upstream=("A",))
    c = _contract("C", upstream=("A",))
    d = _contract("D", upstream=("B",))

    for contract in (a, b, c, d):
        graph.add_contract(contract)

    assert [x.contract_id for x in graph.get_downstream("A")] == ["B", "C"]
    assert [x.contract_id for x in graph.get_downstream("B")] == ["D"]
    assert graph.get_downstream("C") == []
    assert graph.get_downstream("D") == []
    assert graph.get_downstream("UNKNOWN") == []


def test_graph_downstream_ignores_edges_to_unregistered_nodes():
    graph = EvidenceGraph()
    graph.add_contract(_contract("A"))
    graph.add_contract(_contract("B", upstream=("A",)))

    # Simulate a stale edge pointing at a node that is not present in the graph.
    graph._downstream_edges.setdefault("A", []).append("never-registered")

    downstream = graph.get_downstream("A")
    assert [x.contract_id for x in downstream] == ["B"]
    assert all(isinstance(x, EvidenceContract) for x in downstream)


# --------------------------------------------------------------------------- #
# State updates
# --------------------------------------------------------------------------- #
def test_update_contract_state_replaces_node_and_preserves_wiring():
    graph = EvidenceGraph()
    a = _contract("A")
    b = _contract("B", upstream=("A",))
    graph.add_contract(a)
    graph.add_contract(b)

    graph.update_contract_state("A", ContradictionState.INVALIDATED)

    updated = graph.get_contract("A")
    assert updated is not a
    assert updated.contract_id == "A"
    assert updated.contradiction_state is ContradictionState.INVALIDATED
    assert updated.claim == a.claim
    assert updated.uncertainty == a.uncertainty
    assert updated.temporal_validity.valid_from == a.temporal_validity.valid_from
    assert updated.temporal_validity.valid_until <= a.temporal_validity.valid_until

    # Wiring is untouched by the replacement.
    assert [x.contract_id for x in graph.get_downstream("A")] == ["B"]
    assert graph.get_downstream("B") == []

    # Unknown ids are a no-op.
    graph.update_contract_state("MISSING", ContradictionState.RETRACTED)
    assert graph.get_contract("MISSING") is None


def test_update_contract_state_keeps_window_open_for_non_terminal_states():
    graph = EvidenceGraph()
    a = _contract("A")
    graph.add_contract(a)

    target = _legal_transition(ContradictionState.SUPPORTED)
    assert target is not None, "expected at least one legal transition out of SUPPORTED"
    if target in TERMINAL_STATES:
        pytest.skip("matrix offers no non-terminal transition out of SUPPORTED")

    graph.update_contract_state("A", target)
    updated = graph.get_contract("A")
    assert updated.contradiction_state is target
    assert updated.temporal_validity.valid_until > updated.temporal_validity.valid_from


# --------------------------------------------------------------------------- #
# Cascade propagation
# --------------------------------------------------------------------------- #
def test_source_mutation_event_carries_payload():
    event = SourceMutationEvent("A", ContradictionState.INVALIDATED, PROPAGATION_TRIGGER)
    assert event.contract_id == "A"
    assert event.new_state is ContradictionState.INVALIDATED
    assert event.trigger == PROPAGATION_TRIGGER


def test_invalidation_cascade_result_starts_empty():
    result = InvalidationCascadeResult()
    assert result.invalidated_contracts == set()
    assert result.recalibrated_contracts == set()
    assert result.failed_transitions == []


def test_propagate_mutation_reports_missing_source():
    graph = EvidenceGraph()
    bridge = EvidenceInvalidationBridge(graph)

    result = bridge.propagate_mutation(
        SourceMutationEvent("MISSING", ContradictionState.INVALIDATED, PROPAGATION_TRIGGER)
    )

    assert isinstance(result, InvalidationCascadeResult)
    assert result.invalidated_contracts == set()
    assert result.recalibrated_contracts == set()
    assert len(result.failed_transitions) == 1
    assert "MISSING" in result.failed_transitions[0]


def test_propagate_mutation_rejects_illegal_source_transition():
    chosen = None
    for old_state, new_state in _illegal_transition_candidates():
        try:
            source = _contract("A", state=old_state)
        except ValueError:
            continue
        chosen = (old_state, new_state, source)
        break

    if chosen is None:
        pytest.skip("transition matrix permits every state change under test trigger")

    old_state, new_state, source = chosen
    graph = EvidenceGraph()
    graph.add_contract(source)
    bridge = EvidenceInvalidationBridge(graph)

    result = bridge.propagate_mutation(
        SourceMutationEvent("A", new_state, PROPAGATION_TRIGGER)
    )

    assert result.invalidated_contracts == set()
    assert result.recalibrated_contracts == set()
    assert len(result.failed_transitions) == 1
    assert "A" in result.failed_transitions[0]
    assert graph.get_contract("A").contradiction_state is old_state


def test_propagate_mutation_invalidates_direct_dependents():
    graph = EvidenceGraph()
    graph.add_contract(_contract("A"))
    graph.add_contract(_contract("B", upstream=("A",)))
    bridge = EvidenceInvalidationBridge(graph)

    target = _legal_transition(
        ContradictionState.SUPPORTED,
        (ContradictionState.INVALIDATED, ContradictionState.RETRACTED),
    )
    assert target is not None, "expected at least one legal transition out of SUPPORTED"

    result = bridge.propagate_mutation(
        SourceMutationEvent("A", target, PROPAGATION_TRIGGER)
    )

    assert result.failed_transitions == []
    assert result.recalibrated_contracts == {"A", "B"}
    assert result.invalidated_contracts == {"B"}
    assert graph.get_contract("A").contradiction_state is target
    assert graph.get_contract("B").contradiction_state is ContradictionState.INVALIDATED


def test_propagate_mutation_cascades_through_multiple_generations():
    graph = EvidenceGraph()
    graph.add_contract(_contract("A"))
    graph.add_contract(_contract("B", upstream=("A",)))
    graph.add_contract(_contract("C", upstream=("A",)))
    graph.add_contract(_contract("D", upstream=("B",)))
    bridge = EvidenceInvalidationBridge(graph)

    target = _legal_transition(
        ContradictionState.SUPPORTED, (ContradictionState.INVALIDATED,)
    )
    assert target is not None

    result = bridge.propagate_mutation(
        SourceMutationEvent("A", target, PROPAGATION_TRIGGER)
    )

    assert result.failed_transitions == []
    assert result.invalidated_contracts == {"B", "C", "D"}
    assert result.recalibrated_contracts == {"A", "B", "C", "D"}
    for cid in ("B", "C", "D"):
        assert graph.get_contract(cid).contradiction_state is ContradictionState.INVALIDATED


def test_propagate_mutation_leaves_already_terminal_dependents_untouched():
    graph = EvidenceGraph()
    graph.add_contract(_contract("A"))
    graph.add_contract(_contract("B", upstream=("A",)))

    try:
        graph.update_contract_state("B", ContradictionState.INVALIDATED)
    except ValueError as exc:  # pragma: no cover - depends on matrix validation
        pytest.skip(f"cannot construct an already-invalidated dependent: {exc}")

    bridge = EvidenceInvalidationBridge(graph)
    target = _legal_transition(
        ContradictionState.SUPPORTED, (ContradictionState.INVALIDATED,)
    )
    assert target is not None

    result = bridge.propagate_mutation(
        SourceMutationEvent("A", target, PROPAGATION_TRIGGER)
    )

    assert result.invalidated_contracts == set()
    assert result.recalibrated_contracts == {"A"}
    assert result.failed_transitions == []
    assert graph.get_contract("B").contradiction_state is ContradictionState.INVALIDATED


def test_propagate_mutation_without_dependents_only_recalibrates_source():
    graph = EvidenceGraph()
    graph.add_contract(_contract("A"))
    bridge = EvidenceInvalidationBridge(graph)

    target = _legal_transition(
        ContradictionState.SUPPORTED, (ContradictionState.INVALIDATED,)
    )
    assert target is not None

    result = bridge.propagate_mutation(
        SourceMutationEvent("A", target, PROPAGATION_TRIGGER)
    )

    assert result.invalidated_contracts == set()
    assert result.recalibrated_contracts == {"A"}
    assert result.failed_transitions == []
    assert graph.get_contract("A").contradiction_state is target
