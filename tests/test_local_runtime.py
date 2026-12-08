import pytest
from src.geneforgelang.semantic.runtime import BeliefState, Epistemic, SemanticRuntime

def test_belief_state_initialization():
    belief_state = BeliefState()
    assert isinstance(belief_state.statuses, dict)
    assert belief_state.statuses == {}

def test_epistemic_initialization():
    epistemic = Epistemic()
    assert isinstance(epistemic.belief_state, BeliefState)

def test_semantic_runtime_initialization():
    semantic_runtime = SemanticRuntime()
    assert isinstance(semantic_runtime.epistemic, Epistemic)
