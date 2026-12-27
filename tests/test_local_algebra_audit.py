#!/usr/bin/env python3
"""Unit tests for ``geneforgelang.semantic.algebra_audit``.

The tests exercise the real :class:`SemanticAlgebraAudit` against real
:class:`~geneforgelang.semantic.lattice.EpistemicState` objects whenever the
lattice can be constructed, and additionally use tiny non-lattice stand-ins to
prove that each audit check actually *detects* a violation instead of
unconditionally returning ``True``.
"""

from __future__ import annotations

import dataclasses
import enum
import inspect
import os
import sys
import typing

import pytest

# Make the package importable when running straight from a checkout.
_HERE = os.path.dirname(os.path.abspath(__file__))
for _candidate in (_HERE, os.path.join(_HERE, "src")):
    if os.path.isdir(_candidate) and _candidate not in sys.path:
        sys.path.insert(0, _candidate)

from geneforgelang.semantic.algebra_audit import SemanticAlgebraAudit  # noqa: E402
from geneforgelang.semantic.lattice import EpistemicState  # noqa: E402


# --------------------------------------------------------------------------- #
# Helpers for building real EpistemicState instances
# --------------------------------------------------------------------------- #

_NONE_TYPE = type(None)


def _resolve_annotation(annotation, owner):
    """Best-effort resolution of string (PEP 563) annotations."""
    if not isinstance(annotation, str):
        return annotation
    module = sys.modules.get(getattr(owner, "__module__", ""), None)
    namespace = dict(getattr(module, "__dict__", {}))
    try:
        return eval(annotation, namespace)  # noqa: S307 - test-only annotation eval
    except Exception:  # pragma: no cover - defensive
        return None


def _sample_for(annotation, name, index):
    """Produce a plausible value for an arbitrary type annotation."""
    if annotation is inspect.Parameter.empty or annotation is None:
        return _sample_for(str, name, index)

    origin = typing.get_origin(annotation)
    if origin is typing.Union or str(origin) == "types.UnionType":
        args = [a for a in typing.get_args(annotation) if a is not _NONE_TYPE]
        if not args:
            return None
        return _sample_for(args[0], name, index)

    if origin in (list, set, frozenset, tuple):
        return []
    if origin is dict:
        return {}

    if isinstance(annotation, type):
        if issubclass(annotation, enum.Enum):
            members = list(annotation)
            if members:
                return members[index % len(members)]
            return None
        if issubclass(annotation, bool):
            return True
        if issubclass(annotation, float):
            return 0.5
        if issubclass(annotation, int):
            return index
        if issubclass(annotation, str):
            return f"{name}-{index}"
        if issubclass(annotation, (list, set, frozenset, tuple)):
            return []
        if issubclass(annotation, dict):
            return {}

    return None


def _build_state(cls, index):
    """Construct an instance of ``cls`` using defaults / type-driven values."""
    try:
        return cls()
    except Exception:
        pass

    if dataclasses.is_dataclass(cls):
        try:
            hints = typing.get_type_hints(cls)
        except Exception:
            hints = {}
        kwargs = {}
        for field in dataclasses.fields(cls):
            annotation = hints.get(field.name, field.type)
            annotation = _resolve_annotation(annotation, cls)
            kwargs[field.name] = _sample_for(annotation, field.name, index)
        try:
            return cls(**kwargs)
        except Exception:
            pass

    try:
        signature = inspect.signature(cls)
    except (TypeError, ValueError):
        return None

    args, kwargs = [], {}
    for pname, param in signature.parameters.items():
        if param.kind in (param.VAR_POSITIONAL, param.VAR_KEYWORD):
            continue
        if param.default is not inspect.Parameter.empty:
            continue
        annotation = _resolve_annotation(param.annotation, cls)
        value = _sample_for(annotation, pname, index)
        if param.kind is param.POSITIONAL_ONLY:
            args.append(value)
        else:
            kwargs[pname] = value

    try:
        return cls(*args, **kwargs)
    except Exception:
        return None


def _collect_states(count=3):
    """Prefer the repository's own state space, else build states directly."""
    try:
        from geneforgelang.semantic.state_space import SemanticStateSpaceAudit

        space = SemanticStateSpaceAudit()
        candidates = getattr(space, "valid_states", []) or []
        states = [s for s in candidates if isinstance(s, EpistemicState)]
        if len(states) >= 2:
            return states[:count]
    except Exception:
        pass

    built = []
    for index in range(count):
        state = _build_state(EpistemicState, index)
        if state is not None:
            built.append(state)
    return built


@pytest.fixture(scope="module")
def states():
    built = _collect_states()
    if not built:
        pytest.skip("could not construct any EpistemicState instances")
    return built


# --------------------------------------------------------------------------- #
# Non-lattice stand-ins used to prove the checks can fail
# --------------------------------------------------------------------------- #


class _NonLatticeState:
    """Operations return values outside the EpistemicState lattice."""

    def meet(self, other):  # noqa: ARG002
        return "not-an-epistemic-state"

    def join(self, other):  # noqa: ARG002
        return "not-an-epistemic-state"


class _NonIdempotentState:
    """Every composition yields a brand new, unequal object."""

    def meet(self, other):  # noqa: ARG002
        return object()

    def join(self, other):  # noqa: ARG002
        return object()


class _AsymmetricState:
    """``meet``/``join`` depend on operand order."""

    def __init__(self, tag):
        self.tag = tag

    def meet(self, other):
        return (self.tag, other.tag)

    def join(self, other):
        return (self.tag, other.tag)


# --------------------------------------------------------------------------- #
# Tests
# --------------------------------------------------------------------------- #


def test_states_fixture_holds_epistemic_states(states):
    assert states, "expected at least one state"
    assert all(isinstance(s, EpistemicState) for s in states)


def test_constructor_stores_states_verbatim(states):
    audit = SemanticAlgebraAudit(states)
    assert audit.states is states


def test_verify_closure_holds_for_real_states(states):
    assert SemanticAlgebraAudit(states).verify_closure() is True


def test_verify_idempotence_holds_for_real_states(states):
    assert SemanticAlgebraAudit(states).verify_idempotence() is True


def test_verify_commutative_properties_holds_for_real_states(states):
    assert SemanticAlgebraAudit(states).verify_commutative_properties() is True


def test_single_state_audit_is_self_consistent(states):
    audit = SemanticAlgebraAudit([states[0]])
    assert audit.verify_closure() is True
    assert audit.verify_idempotence() is True
    assert audit.verify_commutative_properties() is True


def test_empty_state_list_trivially_passes_every_check():
    audit = SemanticAlgebraAudit([])
    assert audit.verify_closure() is True
    assert audit.verify_idempotence() is True
    assert audit.verify_commutative_properties() is True


def test_closure_check_detects_non_lattice_results():
    audit = SemanticAlgebraAudit([_NonLatticeState()])
    assert audit.verify_closure() is False


def test_idempotence_check_detects_non_idempotent_operations():
    audit = SemanticAlgebraAudit([_NonIdempotentState()])
    assert audit.verify_idempotence() is False


def test_commutativity_check_detects_order_dependent_operations():
    audit = SemanticAlgebraAudit([_AsymmetricState("a"), _AsymmetricState("b")])
    assert audit.verify_commutative_properties() is False


def test_run_full_audit_returns_formatted_report(states):
    report = SemanticAlgebraAudit(states).run_full_audit()

    assert isinstance(report, str)
    assert report.endswith("\n")

    lines = report.splitlines()
    assert lines[0] == "SEMANTIC ALGEBRA AUDIT"
    assert lines[1] == "========================"
    assert len(lines) == 5

    assert lines[2].startswith("Closure Validated:")
    assert lines[3].startswith("Idempotence Validated:")
    assert lines[4].startswith("Commutativity Validated:")

    for line in lines[2:]:
        assert line.endswith("PASS")


def test_run_full_audit_reports_failures(states):
    report = SemanticAlgebraAudit([_NonLatticeState()]).run_full_audit()
    lines = report.splitlines()

    assert lines[2].startswith("Closure Validated:")
    assert lines[2].endswith("FAIL")
    assert lines[3].startswith("Idempotence Validated:")
    assert lines[3].endswith("FAIL")
    assert lines[4].startswith("Commutativity Validated:")
    assert lines[4].endswith("PASS")


def test_run_full_audit_on_empty_list_reports_all_pass():
    report = SemanticAlgebraAudit([]).run_full_audit()
    lines = report.splitlines()

    assert lines[0] == "SEMANTIC ALGEBRA AUDIT"
    assert all(line.endswith("PASS") for line in lines[2:5])


def test_audit_checks_are_repeatable(states):
    audit = SemanticAlgebraAudit(states)
    assert audit.verify_closure() == audit.verify_closure()
    assert audit.verify_idempotence() == audit.verify_idempotence()
    assert (
        audit.verify_commutative_properties()
        == audit.verify_commutative_properties()
    )
    assert audit.run_full_audit() == audit.run_full_audit()


def test_audit_does_not_mutate_the_state_list(states):
    audit = SemanticAlgebraAudit(list(states))
    before = list(audit.states)
    audit.run_full_audit()
    assert audit.states == before
    assert len(audit.states) == len(states)
