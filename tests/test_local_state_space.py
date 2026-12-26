"""Unit tests for geneforgelang.semantic.state_space.SemanticStateSpaceAudit."""

import itertools

import pytest

from geneforgelang.semantic.lattice import (
    ContradictionLoad,
    EcologicalScope,
    EpistemicState,
    ObservationalResolution,
    TemporalStability,
    TruthSupport,
)
from geneforgelang.semantic.state_space import SemanticStateSpaceAudit


DIMENSIONS = (
    TruthSupport,
    TemporalStability,
    ObservationalResolution,
    EcologicalScope,
    ContradictionLoad,
)


@pytest.fixture(scope="module")
def audit():
    """A single audit instance is expensive to build (quadratic meet closure)."""
    return SemanticStateSpaceAudit()


# ----------------------------------------------------------------------
# State space generation
# ----------------------------------------------------------------------
def test_full_product_size_matches_cartesian_product(audit):
    expected = 1
    for dim in DIMENSIONS:
        expected *= len(list(dim))
    assert len(audit.all_states) == expected


def test_full_product_contains_every_combination(audit):
    for combo in itertools.product(*DIMENSIONS):
        assert EpistemicState(*combo) in audit.all_states


def test_valid_and_illegal_states_partition_the_product(audit):
    assert audit.valid_states | audit.illegal_states == audit.all_states
    assert audit.valid_states & audit.illegal_states == set()
    assert len(audit.valid_states) + len(audit.illegal_states) == len(audit.all_states)


def test_all_states_are_epistemic_state_instances(audit):
    assert all(isinstance(state, EpistemicState) for state in audit.all_states)


# ----------------------------------------------------------------------
# Static invariants (illegal state identification)
# ----------------------------------------------------------------------
def test_contradicted_without_load_is_illegal(audit):
    offenders = {
        s
        for s in audit.all_states
        if s.truth_support == TruthSupport.CONTRADICTED
        and s.contradiction_load == ContradictionLoad.NONE
    }
    assert offenders, "expected at least one contradiction-load mismatch state"
    assert offenders <= audit.illegal_states


def test_invalidated_supported_is_illegal(audit):
    offenders = {
        s
        for s in audit.all_states
        if s.temporal_stability == TemporalStability.INVALIDATED
        and s.truth_support == TruthSupport.SUPPORTED
    }
    assert offenders <= audit.illegal_states


def test_superseded_supported_is_illegal(audit):
    offenders = {
        s
        for s in audit.all_states
        if s.contradiction_load == ContradictionLoad.SUPERSEDED
        and s.truth_support == TruthSupport.SUPPORTED
    }
    assert offenders <= audit.illegal_states


def test_illegal_states_are_exactly_the_union_of_the_three_rules(audit):
    expected = set()
    for state in audit.all_states:
        if state.truth_support == TruthSupport.CONTRADICTED and (
            state.contradiction_load == ContradictionLoad.NONE
        ):
            expected.add(state)
        if (
            state.temporal_stability == TemporalStability.INVALIDATED
            and state.truth_support == TruthSupport.SUPPORTED
        ):
            expected.add(state)
        if (
            state.contradiction_load == ContradictionLoad.SUPERSEDED
            and state.truth_support == TruthSupport.SUPPORTED
        ):
            expected.add(state)
    assert audit.illegal_states == expected


def test_valid_states_satisfy_all_static_invariants(audit):
    for state in audit.valid_states:
        assert not (
            state.truth_support == TruthSupport.CONTRADICTED
            and state.contradiction_load == ContradictionLoad.NONE
        )
        assert not (
            state.temporal_stability == TemporalStability.INVALIDATED
            and state.truth_support == TruthSupport.SUPPORTED
        )
        assert not (
            state.contradiction_load == ContradictionLoad.SUPERSEDED
            and state.truth_support == TruthSupport.SUPPORTED
        )


# ----------------------------------------------------------------------
# Degradation graph
# ----------------------------------------------------------------------
def test_degradation_graph_is_keyed_by_valid_states(audit):
    graph = audit._build_degradation_graph()
    assert set(graph.keys()) == audit.valid_states


def test_degradation_graph_is_cached(audit):
    first = audit._build_degradation_graph()
    second = audit._build_degradation_graph()
    assert first is second


def test_every_graph_edge_targets_a_valid_state(audit):
    graph = audit._build_degradation_graph()
    for source, targets in graph.items():
        assert source in audit.valid_states
        assert targets <= audit.valid_states


def test_null_state_is_a_target_of_every_valid_state(audit):
    graph = audit._build_degradation_graph()
    null_state = EpistemicState.get_null_state()
    if null_state in audit.valid_states:
        for targets in graph.values():
            assert null_state in targets
    else:
        for targets in graph.values():
            assert null_state not in targets


def test_graph_edges_are_meet_images(audit):
    graph = audit._build_degradation_graph()
    for source, targets in graph.items():
        for target in targets:
            if target == EpistemicState.get_null_state():
                continue
            assert any(
                source.meet(other) == target for other in audit.valid_states
            ), f"edge {source!r} -> {target!r} is not a meet image"


# ----------------------------------------------------------------------
# Boundary (seed) states
# ----------------------------------------------------------------------
def test_boundary_states_are_valid_and_have_no_predecessors(audit):
    graph = audit._build_degradation_graph()
    targets = set()
    for edge_targets in graph.values():
        targets |= edge_targets

    boundaries = audit._boundary_states()
    assert boundaries <= audit.valid_states
    assert boundaries & targets == set()


def test_every_non_boundary_valid_state_has_a_predecessor(audit):
    graph = audit._build_degradation_graph()
    targets = set()
    for edge_targets in graph.values():
        targets |= edge_targets
    assert audit.valid_states - audit._boundary_states() == targets & audit.valid_states


# ----------------------------------------------------------------------
# Reachability / dead regions
# ----------------------------------------------------------------------
def test_reachable_states_are_a_subset_of_valid_states(audit):
    reachable = audit.enumerate_reachable_states()
    assert reachable <= audit.valid_states


def test_reachable_states_include_all_boundary_states(audit):
    reachable = audit.enumerate_reachable_states()
    assert audit._boundary_states() <= reachable


def test_reachable_set_is_closed_under_graph_edges(audit):
    graph = audit._build_degradation_graph()
    reachable = audit.enumerate_reachable_states()
    for node in reachable:
        for successor in graph.get(node, ()):
            assert successor in reachable


def test_reachability_is_deterministic(audit):
    assert audit.enumerate_reachable_states() == audit.enumerate_reachable_states()


def test_dead_regions_partition_the_valid_subspace(audit):
    dead = audit.detect_dead_regions()
    reachable = audit.enumerate_reachable_states()
    assert dead <= audit.valid_states
    assert dead & reachable == set()
    assert dead | reachable == audit.valid_states


def test_dead_regions_are_never_seeds(audit):
    dead = audit.detect_dead_regions()
    assert dead & audit._boundary_states() == set()


# ----------------------------------------------------------------------
# Cycles / SCC decomposition
# ----------------------------------------------------------------------
def test_scc_components_partition_the_valid_subspace(audit):
    graph = audit._build_degradation_graph()
    components = audit._strongly_connected_components(graph)
    flattened = [state for component in components for state in component]
    assert len(flattened) == len(set(flattened))
    assert set(flattened) == audit.valid_states


def test_illegal_cycles_contain_only_multi_state_components(audit):
    cycles = audit.detect_illegal_cycles()
    for cycle in cycles:
        assert len(cycle) > 1
        assert set(cycle) <= audit.valid_states


def test_illegal_cycles_are_disjoint_and_sorted(audit):
    cycles = audit.detect_illegal_cycles()
    flattened = [state for cycle in cycles for state in cycle]
    assert len(flattened) == len(set(flattened))
    assert cycles == sorted(cycles, key=lambda cycle: (len(cycle), repr(cycle[0])))


def test_illegal_cycles_are_deterministic(audit):
    assert audit.detect_illegal_cycles() == audit.detect_illegal_cycles()


# ----------------------------------------------------------------------
# Verification helpers
# ----------------------------------------------------------------------
def test_verify_monotonicity_holds(audit):
    assert audit.verify_monotonicity() is True


def test_verify_lattice_completeness_holds(audit):
    assert audit.verify_lattice_completeness() is True


def test_generate_invariant_report_is_a_non_empty_string(audit):
    report = audit.generate_invariant_report()
    assert isinstance(report, str)
    assert report.strip() != ""


def test_two_audits_agree(audit):
    other = SemanticStateSpaceAudit()
    assert other.all_states == audit.all_states
    assert other.valid_states == audit.valid_states
    assert other.illegal_states == audit.illegal_states
    assert other.detect_dead_regions() == audit.detect_dead_regions()
    assert other.detect_illegal_cycles() == audit.detect_illegal_cycles()
