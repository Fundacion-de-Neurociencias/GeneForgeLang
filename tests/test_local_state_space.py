import pytest
from geneforgelang.semantic.state_space import SemanticStateSpaceAudit, EpistemicState, TruthSupport, TemporalStability, ObservationalResolution, EcologicalScope, ContradictionLoad

def test_generate_full_product():
    audit = SemanticStateSpaceAudit()
    all_states = audit._generate_full_product()
    expected_count = len(TruthSupport) * len(TemporalStability) * len(ObservationalResolution) * len(EcologicalScope) * len(ContradictionLoad)
    assert len(all_states) == expected_count

def test_identify_illegal_states():
    audit = SemanticStateSpaceAudit()
    illegal_states = audit._identify_illegal_states()

    # Check for contradiction load mismatch
    state1 = EpistemicState(TruthSupport.CONTRADICTED, TemporalStability.STABLE, ObservationalResolution.RESOLVED, EcologicalScope.SELF_CONTAINED, ContradictionLoad.NONE)
    assert state1 in illegal_states

    # Check for complete invalidation stripping truth support
    state2 = EpistemicState(TruthSupport.SUPPORTED, TemporalStability.INVALIDATED, ObservationalResolution.RESOLVED, EcologicalScope.SELF_CONTAINED, ContradictionLoad.NONE)
    assert state2 in illegal_states

    # Check for supersession implying a contradiction load
    state3 = EpistemicState(TruthSupport.SUPPORTED, TemporalStability.STABLE, ObservationalResolution.RESOLVED, EcologicalScope.SELF_CONTAINED, ContradictionLoad.SUPERSEDED)
    assert state3 in illegal_states

def test_enumerate_reachable_states():
    audit = SemanticStateSpaceAudit()
    reachable_states = audit.enumerate_reachable_states()
    # This is a placeholder, so we just check that it returns the valid states
    assert reachable_states == audit.valid_states

def test_detect_dead_regions():
    audit = SemanticStateSpaceAudit()
    dead_regions = audit.detect_dead_regions()
    # Since all valid states are assumed to be reachable in this static analyzer,
    # there should be no dead regions.
    assert not dead_regions

def test_detect_illegal_cycles():
    audit = SemanticStateSpaceAudit()
    illegal_cycles = audit.detect_illegal_cycles()
    # Since state degradation operations (meets) are monotonically decreasing,
    # there should be no cycles.
    assert not illegal_cycles

def test_verify_monotonicity():
    audit = SemanticStateSpaceAudit()
    for state in audit.valid_states:
        degraded = state.meet(EpistemicState.get_null_state())
        assert degraded.truth_support.value <= state.truth_support.value
        assert degraded.temporal_stability.value >= state.temporal_stability.value
        assert degraded.observational_resolution.value <= state.observational_resolution.value
        assert degraded.ecological_scope.value == state.ecological_scope.value
        assert degraded.contradiction_load.value <= state.contradiction_load.value
