#!/usr/bin/env python3
"""Unit tests for the Epistemic Product Lattice (geneforgelang.semantic.lattice)."""

import itertools
import random
from dataclasses import FrozenInstanceError

import pytest

from geneforgelang.semantic.lattice import (
    ContradictionLoad,
    EcologicalScope,
    EpistemicState,
    ObservationalResolution,
    TemporalStability,
    TruthSupport,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

DIMENSION_NAMES = (
    "truth_support",
    "temporal_stability",
    "observational_resolution",
    "ecological_scope",
    "contradiction_load",
)

DIMENSION_ENUMS = (
    TruthSupport,
    TemporalStability,
    ObservationalResolution,
    EcologicalScope,
    ContradictionLoad,
)


def make_state(truth=2, temporal=2, resolution=2, scope=2, contradiction=2):
    """Build an EpistemicState from raw ordinal values (0..2)."""
    return EpistemicState(
        TruthSupport(truth),
        TemporalStability(temporal),
        ObservationalResolution(resolution),
        EcologicalScope(scope),
        ContradictionLoad(contradiction),
    )


ALL_STATES = [
    make_state(t, s, r, e, c)
    for t, s, r, e, c in itertools.product(range(3), repeat=5)
]

ALL_STATE_SET = set(ALL_STATES)

IDEAL = EpistemicState.get_ideal_state()
NULL = EpistemicState.get_null_state()

RNG = random.Random(20240607)
SAMPLE_PAIRS = [(RNG.choice(ALL_STATES), RNG.choice(ALL_STATES)) for _ in range(60)]


def dims(state):
    """Ordinal signature of a state, in dimension order."""
    return tuple(getattr(state, name).value for name in DIMENSION_NAMES)


def componentwise(a, b, op):
    """Apply an elementwise operator to the ordinal signatures of two states."""
    return tuple(op(x, y) for x, y in zip(dims(a), dims(b)))


# ---------------------------------------------------------------------------
# Enum shape
# ---------------------------------------------------------------------------

def test_enum_members_are_ordered_best_to_worst():
    assert TruthSupport.SUPPORTED.value > TruthSupport.UNSUPPORTED.value > TruthSupport.CONTRADICTED.value
    assert TemporalStability.STABLE.value > TemporalStability.UNSTABLE.value > TemporalStability.INVALIDATED.value
    assert (
        ObservationalResolution.HIGH_RESOLUTION.value
        > ObservationalResolution.LOW_RESOLUTION.value
        > ObservationalResolution.UNRESOLVED.value
    )
    assert EcologicalScope.UNIVERSAL.value > EcologicalScope.RESTRICTED.value > EcologicalScope.ISOLATED.value
    assert ContradictionLoad.NONE.value > ContradictionLoad.CONTESTED.value > ContradictionLoad.SUPERSEDED.value


def test_each_dimension_has_exactly_three_levels():
    for enum_cls in DIMENSION_ENUMS:
        assert len(enum_cls) == 3
        assert sorted(m.value for m in enum_cls) == [0, 1, 2]


def test_invalid_dimension_value_is_rejected():
    with pytest.raises(ValueError):
        TruthSupport(7)
    with pytest.raises(ValueError):
        TemporalStability(-1)
    with pytest.raises(ValueError):
        ObservationalResolution(3)
    with pytest.raises(ValueError):
        EcologicalScope(9)
    with pytest.raises(ValueError):
        ContradictionLoad(-3)


# ---------------------------------------------------------------------------
# Construction / dataclass semantics
# ---------------------------------------------------------------------------

def test_state_stores_each_dimension_independently():
    state = make_state(truth=0, temporal=2, resolution=1, scope=2, contradiction=0)
    assert state.truth_support is TruthSupport.CONTRADICTED
    assert state.temporal_stability is TemporalStability.STABLE
    assert state.observational_resolution is ObservationalResolution.LOW_RESOLUTION
    assert state.ecological_scope is EcologicalScope.UNIVERSAL
    assert state.contradiction_load is ContradictionLoad.SUPERSEDED


def test_state_requires_all_five_dimensions():
    with pytest.raises(TypeError):
        EpistemicState(TruthSupport.SUPPORTED, TemporalStability.STABLE)


def test_state_is_frozen_and_hashable():
    state = make_state()
    with pytest.raises(FrozenInstanceError):
        state.truth_support = TruthSupport.CONTRADICTED
    assert hash(state) == hash(make_state())
    assert len({make_state(1, 1, 1, 1, 1), make_state(1, 1, 1, 1, 1), make_state(2, 2, 2, 2, 2)}) == 2


def test_lattice_contains_all_243_combinations():
    assert len(ALL_STATE_SET) == 243
    assert len(ALL_STATES) == 243


# ---------------------------------------------------------------------------
# Ideal / null states
# ---------------------------------------------------------------------------

def test_ideal_state_is_the_lattice_top():
    assert dims(IDEAL) == (2, 2, 2, 2, 2)
    assert IDEAL.truth_support is TruthSupport.SUPPORTED
    assert IDEAL.temporal_stability is TemporalStability.STABLE
    assert IDEAL.observational_resolution is ObservationalResolution.HIGH_RESOLUTION
    assert IDEAL.ecological_scope is EcologicalScope.UNIVERSAL
    assert IDEAL.contradiction_load is ContradictionLoad.NONE
    for state in ALL_STATES:
        assert IDEAL.dominates(state)


def test_null_state_is_the_lattice_bottom():
    assert dims(NULL) == (0, 0, 0, 0, 0)
    assert NULL.truth_support is TruthSupport.CONTRADICTED
    assert NULL.temporal_stability is TemporalStability.INVALIDATED
    assert NULL.observational_resolution is ObservationalResolution.UNRESOLVED
    assert NULL.ecological_scope is EcologicalScope.ISOLATED
    assert NULL.contradiction_load is ContradictionLoad.SUPERSEDED
    for state in ALL_STATES:
        assert state.dominates(NULL)


def test_ideal_and_null_are_distinct():
    assert IDEAL != NULL
    assert IDEAL.dominates(NULL)
    assert not NULL.dominates(IDEAL)


# ---------------------------------------------------------------------------
# dominates
# ---------------------------------------------------------------------------

def test_dominates_is_reflexive():
    for state in ALL_STATES:
        assert state.dominates(state)


def test_dominates_matches_componentwise_comparison():
    for a, b in itertools.product(ALL_STATES, repeat=2):
        expected = all(x >= y for x, y in zip(dims(a), dims(b)))
        assert a.dominates(b) is expected


def test_dominates_is_antisymmetric():
    for a, b in itertools.product(ALL_STATES, repeat=2):
        if a.dominates(b) and b.dominates(a):
            assert a == b


def test_dominates_is_transitive():
    for _ in range(400):
        a, b, c = RNG.choice(ALL_STATES), RNG.choice(ALL_STATES), RNG.choice(ALL_STATES)
        if a.dominates(b) and b.dominates(c):
            assert a.dominates(c)


def test_dominates_single_dimension_degradation():
    high = make_state(truth=2, temporal=2, resolution=2, scope=2, contradiction=2)
    degraded = make_state(truth=2, temporal=1, resolution=2, scope=2, contradiction=2)
    assert high.dominates(degraded)
    assert not degraded.dominates(high)


def test_incomparable_states_are_detected():
    a = make_state(truth=2, temporal=2, resolution=2, scope=0, contradiction=2)
    b = make_state(truth=0, temporal=0, resolution=0, scope=2, contradiction=0)
    assert a.is_incomparable(b)
    assert b.is_incomparable(a)
    assert not a.dominates(b)
    assert not b.dominates(a)


def test_incomparable_is_irreflexive_and_symmetric():
    for a, b in itertools.product(ALL_STATES, repeat=2):
        assert not a.is_incomparable(a)
        assert a.is_incomparable(b) == b.is_incomparable(a)
        assert a.is_incomparable(b) == (not a.dominates(b) and not b.dominates(a))


def test_comparable_states_are_not_incomparable():
    for a, b in itertools.product(ALL_STATES, repeat=2):
        if a.dominates(b) or b.dominates(a):
            assert not a.is_incomparable(b)


# ---------------------------------------------------------------------------
# meet / join algebra
# ---------------------------------------------------------------------------

def test_meet_and_join_are_componentwise_min_and_max():
    for a, b in itertools.product(ALL_STATES, repeat=2):
        assert dims(a.meet(b)) == componentwise(a, b, min)
        assert dims(a.join(b)) == componentwise(a, b, max)


def test_meet_and_join_stay_inside_the_lattice():
    for a, b in SAMPLE_PAIRS:
        assert a.meet(b) in ALL_STATE_SET
        assert a.join(b) in ALL_STATE_SET


def test_meet_and_join_are_idempotent():
    for state in ALL_STATES:
        assert state.meet(state) == state
        assert state.join(state) == state


def test_meet_and_join_are_commutative():
    for a, b in SAMPLE_PAIRS:
        assert a.meet(b) == b.meet(a)
        assert a.join(b) == b.join(a)


def test_meet_and_join_are_associative():
    for _ in range(200):
        a, b, c = RNG.choice(ALL_STATES), RNG.choice(ALL_STATES), RNG.choice(ALL_STATES)
        assert a.meet(b.meet(c)) == a.meet(b).meet(c)
        assert a.join(b.join(c)) == a.join(b).join(c)


def test_meet_and_join_are_absorptive():
    for _ in range(200):
        a, b = RNG.choice(ALL_STATES), RNG.choice(ALL_STATES)
        assert a.meet(a.join(b)) == a
        assert a.join(a.meet(b)) == a


def test_meet_and_join_are_greatest_lower_least_upper_bounds():
    for a, b in itertools.product(ALL_STATES, repeat=2):
        m = a.meet(b)
        j = a.join(b)
        # meet is a lower bound of both operands
        assert a.dominates(m)
        assert b.dominates(m)
        # join is an upper bound of both operands
        assert j.dominates(a)
        assert j.dominates(b)


def test_meet_is_the_greatest_lower_bound():
    for a, b in SAMPLE_PAIRS:
        m = a.meet(b)
        for c in ALL_STATES:
            if c.dominates(a) and c.dominates(b):
                assert c.dominates(m)


def test_join_is_the_least_upper_bound():
    for a, b in SAMPLE_PAIRS:
        j = a.join(b)
        for c in ALL_STATES:
            if a.dominates(c) and b.dominates(c):
                assert j.dominates(c)


def test_meet_with_extremes():
    for state in ALL_STATES:
        assert state.meet(NULL) == NULL
        assert state.join(IDEAL) == IDEAL
        assert state.meet(IDEAL) == state
        assert state.join(NULL) == state


def test_meet_and_join_are_monotone():
    for _ in range(200):
        a, b, c = RNG.choice(ALL_STATES), RNG.choice(ALL_STATES), RNG.choice(ALL_STATES)
        if a.dominates(b):
            assert a.join(c).dominates(b.join(c))
            assert a.meet(c).dominates(b.meet(c))


def test_meet_and_join_of_comparable_states_collapses():
    for a, b in itertools.product(ALL_STATES, repeat=2):
        if a.dominates(b):
            assert a.meet(b) == b
            assert a.join(b) == a


def test_dimension_specific_degradation_preserves_other_dimensions():
    stable = make_state(truth=2, temporal=2, resolution=2, scope=2, contradiction=2)
    temporally_unstable = make_state(truth=2, temporal=0, resolution=2, scope=2, contradiction=2)
    merged = stable.meet(temporally_unstable)
    assert merged.temporal_stability is TemporalStability.INVALIDATED
    assert merged.truth_support is TruthSupport.SUPPORTED
    assert merged.observational_resolution is ObservationalResolution.HIGH_RESOLUTION
    assert merged.ecological_scope is EcologicalScope.UNIVERSAL
    assert merged.contradiction_load is ContradictionLoad.NONE


def test_consilience_join_of_two_supported_findings_keeps_support():
    a = make_state(truth=2, temporal=2, resolution=2, scope=0, contradiction=2)
    b = make_state(truth=2, temporal=2, resolution=0, scope=2, contradiction=2)
    j = a.join(b)
    assert j.truth_support is TruthSupport.SUPPORTED
    assert j.observational_resolution is ObservationalResolution.HIGH_RESOLUTION
    assert j.ecological_scope is EcologicalScope.UNIVERSAL
    # the join is strictly stronger than either operand
    assert j.dominates(a) and j.dominates(b)
    assert a.is_incomparable(b)
