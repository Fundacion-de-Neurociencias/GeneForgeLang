import pytest
from geneforgelang.semantic.lattice import (
    ContradictionLoad,
    EcologicalScope,
    EpistemicState,
    ObservationalResolution,
    TemporalStability,
    TruthSupport,
)
from geneforgelang.governance.lattice_audit import LatticeMinimalityAudit

@pytest.fixture
def lattice_audit():
    return LatticeMinimalityAudit()

def test_measure_orthogonality(lattice_audit):
    scores = lattice_audit.measure_orthogonality()
    assert isinstance(scores, dict)
    for dim in lattice_audit.dimensions:
        assert dim in scores
        assert 0 <= scores[dim] <= 1

def test_to_snake():
    audit = LatticeMinimalityAudit()
    snake_case = audit._to_snake("ExampleName")
    assert snake_case == "example_name"

def test_evaluate_mechanistic_certainty_need(lattice_audit):
    result = lattice_audit.evaluate_mechanistic_certainty_need()
    assert isinstance(result, str)
    assert "MechanisticCertainty" in result
    assert "causal 'why'" in result
    assert "orthogonal to observational 'what'" in result
