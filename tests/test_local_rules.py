#!/usr/bin/env python3
"""Unit tests for geneforgelang.utils.rules (probabilistic inference rules)."""

import json

import pytest

from geneforgelang.utils.rules import default_rules


EXPECTED_CATEGORIES = {"gene_editing", "protein_design", "optimization"}

EXPECTED_FIELDS = {
    "gene_editing": {"efficiency", "off_target_risk", "confidence"},
    "protein_design": {"stability", "expression", "confidence"},
    "optimization": {"convergence", "improvement", "confidence"},
}


def test_default_rules_is_a_dict():
    assert isinstance(default_rules, dict)


def test_default_rules_has_expected_categories():
    assert set(default_rules.keys()) == EXPECTED_CATEGORIES


def test_all_category_keys_are_strings():
    for key in default_rules:
        assert isinstance(key, str)
        assert key.strip() == key


def test_each_category_is_a_dict():
    for category, metrics in default_rules.items():
        assert isinstance(metrics, dict), f"{category} should map to a dict"


def test_each_category_has_expected_fields():
    for category, fields in EXPECTED_FIELDS.items():
        assert category in default_rules
        assert set(default_rules[category].keys()) == fields


def test_every_category_has_a_confidence_field():
    for category, metrics in default_rules.items():
        assert "confidence" in metrics, f"{category} missing 'confidence'"


def test_metric_names_are_strings():
    for category, metrics in default_rules.items():
        for metric_name in metrics:
            assert isinstance(metric_name, str)
            assert metric_name.strip() == metric_name


@pytest.mark.parametrize("category", sorted(EXPECTED_CATEGORIES))
def test_metric_values_are_probabilities(category):
    for metric_name, value in default_rules[category].items():
        # bool is a subclass of int; probabilities must be real numbers.
        assert isinstance(value, (int, float)) and not isinstance(value, bool), (
            f"{category}.{metric_name} should be numeric, got {type(value).__name__}"
        )
        assert 0.0 <= value <= 1.0, (
            f"{category}.{metric_name}={value} is outside the [0, 1] range"
        )


def test_confidence_values_are_probabilities():
    for category, metrics in default_rules.items():
        confidence = metrics["confidence"]
        assert 0.0 <= confidence <= 1.0


def test_gene_editing_known_values():
    assert default_rules["gene_editing"]["efficiency"] == 0.75
    assert default_rules["gene_editing"]["off_target_risk"] == 0.15
    assert default_rules["gene_editing"]["confidence"] == 0.85


def test_protein_design_known_values():
    assert default_rules["protein_design"]["stability"] == 0.80
    assert default_rules["protein_design"]["expression"] == 0.70
    assert default_rules["protein_design"]["confidence"] == 0.75


def test_optimization_known_values():
    assert default_rules["optimization"]["convergence"] == 0.90
    assert default_rules["optimization"]["improvement"] == 0.65
    assert default_rules["optimization"]["confidence"] == 0.80


def test_rules_are_json_serializable():
    # Rules are commonly persisted / shipped as JSON config.
    encoded = json.dumps(default_rules, sort_keys=True)
    decoded = json.loads(encoded)
    assert decoded == default_rules


def test_repeated_access_returns_same_object():
    assert default_rules is default_rules
    assert default_rules["gene_editing"] is default_rules["gene_editing"]


def test_lookup_of_unknown_category_raises_key_error():
    with pytest.raises(KeyError):
        default_rules["nonexistent_category"]


def test_lookup_of_unknown_metric_raises_key_error():
    with pytest.raises(KeyError):
        default_rules["gene_editing"]["nonexistent_metric"]


def test_no_empty_metric_dicts():
    for category, metrics in default_rules.items():
        assert len(metrics) > 0, f"{category} has no metrics"


def test_no_none_values():
    for category, metrics in default_rules.items():
        for metric_name, value in metrics.items():
            assert value is not None, f"{category}.{metric_name} is None"


def test_no_nan_values():
    for category, metrics in default_rules.items():
        for metric_name, value in metrics.items():
            assert value == value, f"{category}.{metric_name} is NaN"


def test_off_target_risk_is_not_greater_than_efficiency():
    """Sanity check on the domain semantics of the gene editing defaults."""
    gene_editing = default_rules["gene_editing"]
    assert gene_editing["off_target_risk"] <= gene_editing["efficiency"]
