#!/usr/bin/env python3
"""Test script for LatticeMinimalityAudit in lattice_audit.py."""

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

def test_measure_orthogonality():
    """Test the measure_orthogonality method."""
    audit = LatticeMinimalityAudit()
    scores = audit.measure_orthogonality()
    assert isinstance(scores, dict)
    assert all(isinstance(score, float) for score in scores.values())
    assert all(0 <= score <= 1 for score in scores.values())

def test_evaluate_mechanistic_certainty_need():
    """Test the evaluate_mechanistic_certainty_need method."""
    audit = LatticeMinimalityAudit()
    result = audit.evaluate_mechanistic_certainty_need()
    assert isinstance(result, str)
    assert "MechanisticCertainty represents causal 'why'" in result
    assert "orthogonal to observational 'what'" in result
    assert "Recommended for inclusion" in result
