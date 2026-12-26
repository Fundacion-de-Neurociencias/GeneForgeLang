#!/usr/bin/env python3
"""Unit tests for geneforgelang.governance.lattice_audit."""

import pytest

from geneforgelang.governance.lattice_audit import LatticeMinimalityAudit
from geneforgelang.semantic.lattice import (
    ContradictionLoad,
    EcologicalScope,
    ObservationalResolution,
    TemporalStability,
    TruthSupport,
)

EXPECTED_DIMENSIONS = {
    "TruthSupport": TruthSupport,
    "TemporalStability": TemporalStability,
    "ObservationalResolution": ObservationalResolution,
    "EcologicalScope": EcologicalScope,
    "ContradictionLoad": ContradictionLoad,
}


@pytest.fixture
def audit():
    return LatticeMinimalityAudit()


# --------------------------------------------------------------------------- #
# Dimension registry
# --------------------------------------------------------------------------- #
def test_dimensions_registry_contains_all_five_lattice_axes(audit):
    assert set(audit.dimensions) == set(EXPECTED_DIMENSIONS)


@pytest.mark.parametrize("name,enum", sorted(EXPECTED_DIMENSIONS.items()))
def test_dimensions_registry_maps_name_to_enum(audit, name, enum):
    assert audit.dimensions[name] is enum


def test_dimensions_registry_is_not_empty(audit):
    assert len(audit.dimensions) == 5


# --------------------------------------------------------------------------- #
# _to_snake helper
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    "camel,snake",
    [
        ("TruthSupport", "truth_support"),
        ("TemporalStability", "temporal_stability"),
        ("ObservationalResolution", "observational_resolution"),
        ("EcologicalScope", "ecological_scope"),
        ("ContradictionLoad", "contradiction_load"),
        ("MechanisticCertainty", "mechanistic_certainty"),
        ("A", "a"),
        ("AB", "ab"),
        ("already_snake", "already_snake"),
    ],
)
def test_to_snake_converts_camel_case(audit, camel, snake):
    assert audit._to_snake(camel) == snake


def test_to_snake_is_idempotent(audit):
    once = audit._to_snake("ObservationalResolution")
    assert audit._to_snake(once) == once


def test_to_snake_matches_registered_dimension_fields(audit):
    for name in audit.dimensions:
        snake = audit._to_snake(name)
        assert snake == snake.lower()
        assert "_" in snake
        assert " " not in snake


# --------------------------------------------------------------------------- #
# measure_orthogonality
# --------------------------------------------------------------------------- #
def test_measure_orthogonality_returns_one_score_per_dimension(audit):
    scores = audit.measure_orthogonality()
    assert isinstance(scores, dict)
    assert set(scores) == set(EXPECTED_DIMENSIONS)


def test_measure_orthogonality_scores_are_bounded_floats(audit):
    scores = audit.measure_orthogonality()
    for name, score in scores.items():
        assert isinstance(score, float), name
        assert 0.0 <= score <= 1.0, name


def test_measure_orthogonality_matches_independent_recomputation(audit):
    """The reported score must equal min(counts)/max(counts) over the real state space."""
    from geneforgelang.semantic.state_space import SemanticStateSpaceAudit

    valid_states = SemanticStateSpaceAudit().valid_states
    scores = audit.measure_orthogonality()

    for name, enum in audit.dimensions.items():
        field = audit._to_snake(name)
        counts = [
            sum(1 for state in valid_states if getattr(state, field) == value)
            for value in enum
        ]
        expected = (min(counts) / max(counts)) if max(counts) > 0 else 0.0
        assert scores[name] == pytest.approx(expected)


def test_measure_orthogonality_is_deterministic(audit):
    first = audit.measure_orthogonality()
    second = audit.measure_orthogonality()
    assert first == second


def test_measure_orthogonality_does_not_mutate_registry(audit):
    before = dict(audit.dimensions)
    audit.measure_orthogonality()
    assert audit.dimensions == before


# --------------------------------------------------------------------------- #
# evaluate_mechanistic_certainty_need
# --------------------------------------------------------------------------- #
def test_evaluate_mechanistic_certainty_need_returns_non_empty_string(audit):
    result = audit.evaluate_mechanistic_certainty_need()
    assert isinstance(result, str)
    assert result.strip()


def test_evaluate_mechanistic_certainty_need_mentions_new_dimension(audit):
    result = audit.evaluate_mechanistic_certainty_need()
    assert "MechanisticCertainty" in result


def test_evaluate_mechanistic_certainty_need_is_stable(audit):
    assert audit.evaluate_mechanistic_certainty_need() == (
        audit.evaluate_mechanistic_certainty_need()
    )


def test_mechanistic_certainty_is_not_yet_a_registered_dimension(audit):
    assert "MechanisticCertainty" not in audit.dimensions
    assert len(audit.dimensions) == 5


def test_audit_can_be_constructed_repeatedly():
    assert LatticeMinimalityAudit().measure_orthogonality() == (
        LatticeMinimalityAudit().measure_orthogonality()
    )
