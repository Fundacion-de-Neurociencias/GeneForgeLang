#!/usr/bin/env python3
"""Unit tests for the CHAI capability adapter (interaction evidence scoring)."""

from __future__ import annotations

import dataclasses

import pytest

from geneforgelang.adapters.chai.capabilities import (
    ChaiCapabilityProvider,
    InteractionEvidence,
    InteractionSpec,
)


# ---------------------------------------------------------------------------
# InteractionSpec
# ---------------------------------------------------------------------------
def test_interaction_spec_stores_source_target_and_default_context():
    spec = InteractionSpec(source="EGFR", target="EGF")

    assert spec.source == "EGFR"
    assert spec.target == "EGF"
    assert spec.context == {}


def test_interaction_spec_is_frozen():
    spec = InteractionSpec(source="EGFR", target="EGF")

    with pytest.raises(dataclasses.FrozenInstanceError):
        spec.source = "other"  # type: ignore[misc]


def test_interaction_spec_context_default_is_not_shared_between_instances():
    first = InteractionSpec(source="a", target="b")
    second = InteractionSpec(source="c", target="d")

    first.context["k"] = "v"

    assert second.context == {}


# ---------------------------------------------------------------------------
# InteractionEvidence
# ---------------------------------------------------------------------------
def test_interaction_evidence_defaults():
    evidence = InteractionEvidence(
        interaction_score=0.5,
        affinity=0.5,
        specificity=0.5,
        complex_formation=0.5,
    )

    assert evidence.source == "chai.interaction"
    assert evidence.method == "capability_adapter"
    assert evidence.metadata == {}


def test_interaction_evidence_metadata_default_is_not_shared():
    first = InteractionEvidence(0.1, 0.1, 0.1, 0.1)
    second = InteractionEvidence(0.2, 0.2, 0.2, 0.2)

    first.metadata["x"] = 1

    assert second.metadata == {}


def test_interaction_evidence_is_frozen():
    evidence = InteractionEvidence(0.1, 0.2, 0.3, 0.4)

    with pytest.raises(dataclasses.FrozenInstanceError):
        evidence.interaction_score = 0.9  # type: ignore[misc]


# ---------------------------------------------------------------------------
# ChaiCapabilityProvider defaults
# ---------------------------------------------------------------------------
def test_provider_default_identity():
    provider = ChaiCapabilityProvider()

    assert provider.name == "chai"
    assert provider.version == "interaction-evidence-adapter-0"


def test_provider_custom_identity_is_preserved():
    provider = ChaiCapabilityProvider(name="chai-v2", version="test-1")

    assert provider.name == "chai-v2"
    assert provider.version == "test-1"


# ---------------------------------------------------------------------------
# score_interaction: receptor / ligand pathway
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "source,target",
    [
        ("EGFR", "EGF"),
        ("ERBB2", "NRG1"),
        ("kinase", "LIGAND_X"),
        ("egfr", "egf"),  # case-insensitive matching
        ("ErbB3", "ligand"),
    ],
)
def test_receptor_ligand_hint_produces_high_scores(source, target):
    provider = ChaiCapabilityProvider()

    evidence = provider.score_interaction(InteractionSpec(source=source, target=target))

    assert evidence.interaction_score == pytest.approx(0.88)
    assert evidence.affinity == pytest.approx(0.82)
    assert evidence.specificity == pytest.approx(0.79)
    assert evidence.complex_formation == pytest.approx(0.84)


@pytest.mark.parametrize(
    "source,target",
    [
        ("TP53", "MDM2"),
        ("insulin", "glucose"),
        ("protein_a", "protein_b"),
    ],
)
def test_non_hint_pair_produces_baseline_scores(source, target):
    provider = ChaiCapabilityProvider()

    evidence = provider.score_interaction(InteractionSpec(source=source, target=target))

    assert evidence.interaction_score == pytest.approx(0.55)
    assert evidence.affinity == pytest.approx(0.5)
    assert evidence.specificity == pytest.approx(0.45)
    assert evidence.complex_formation == pytest.approx(0.5)


def test_hint_detection_is_case_insensitive_and_substring_based():
    provider = ChaiCapabilityProvider()

    evidence = provider.score_interaction(
        InteractionSpec(source="membrane", target="epidermal-growth-factor-receptor-EGFR-like")
    )

    assert evidence.interaction_score == pytest.approx(0.88)


def test_hint_requires_token_not_partial_word_overlap():
    provider = ChaiCapabilityProvider()

    # "EGFR" is not a substring of these tokens, so no hint should fire.
    evidence = provider.score_interaction(InteractionSpec(source="EG", target="FRB"))

    assert evidence.interaction_score == pytest.approx(0.55)


def test_scores_are_valid_probabilities():
    provider = ChaiCapabilityProvider()

    for spec in (
        InteractionSpec(source="EGFR", target="EGF"),
        InteractionSpec(source="TP53", target="MDM2"),
    ):
        evidence = provider.score_interaction(spec)
        for value in (
            evidence.interaction_score,
            evidence.affinity,
            evidence.specificity,
            evidence.complex_formation,
        ):
            assert 0.0 <= value <= 1.0


def test_evidence_provenance_fields_are_set_by_adapter():
    provider = ChaiCapabilityProvider()

    evidence = provider.score_interaction(InteractionSpec(source="EGFR", target="EGF"))

    assert evidence.source == "chai.interaction"
    assert evidence.method == "capability_adapter"


# ---------------------------------------------------------------------------
# score_interaction: metadata handling
# ---------------------------------------------------------------------------
def test_metadata_contains_entities_and_semantics_owner():
    provider = ChaiCapabilityProvider()

    evidence = provider.score_interaction(
        InteractionSpec(source="EGFR", target="EGF", context={"assay": "SPR"})
    )

    assert evidence.metadata["source_entity"] == "EGFR"
    assert evidence.metadata["target_entity"] == "EGF"
    assert evidence.metadata["semantics_defined_by"] == "geneforgelang.eig"
    assert evidence.metadata["assay"] == "SPR"


def test_metadata_is_empty_when_no_context_given():
    provider = ChaiCapabilityProvider()

    evidence = provider.score_interaction(InteractionSpec(source="TP53", target="MDM2"))

    assert evidence.metadata == {
        "source_entity": "TP53",
        "target_entity": "MDM2",
        "semantics_defined_by": "geneforgelang.eig",
    }


def test_context_entries_are_merged_into_metadata():
    provider = ChaiCapabilityProvider()
    context = {"kd_nm": 1.2, "replicates": 3, "nested": {"a": [1, 2]}}

    evidence = provider.score_interaction(
        InteractionSpec(source="EGFR", target="EGF", context=context)
    )

    assert evidence.metadata["kd_nm"] == 1.2
    assert evidence.metadata["replicates"] == 3
    assert evidence.metadata["nested"] == {"a": [1, 2]}


def test_context_can_override_reserved_metadata_keys():
    provider = ChaiCapabilityProvider()

    evidence = provider.score_interaction(
        InteractionSpec(
            source="EGFR",
            target="EGF",
            context={"source_entity": "overridden", "semantics_defined_by": "custom"},
        )
    )

    assert evidence.metadata["source_entity"] == "overridden"
    assert evidence.metadata["semantics_defined_by"] == "custom"


def test_score_interaction_does_not_mutate_supplied_context():
    provider = ChaiCapabilityProvider()
    context = {"assay": "SPR"}

    provider.score_interaction(
        InteractionSpec(source="EGFR", target="EGF", context=context)
    )

    assert context == {"assay": "SPR"}


def test_score_interaction_is_deterministic_and_repeatable():
    provider = ChaiCapabilityProvider()
    spec = InteractionSpec(source="EGFR", target="EGF", context={"assay": "SPR"})

    first = provider.score_interaction(spec)
    second = provider.score_interaction(spec)

    assert first == second


def test_provider_can_be_reused_across_different_interactions():
    provider = ChaiCapabilityProvider()

    high = provider.score_interaction(InteractionSpec(source="EGFR", target="ERBB2"))
    low = provider.score_interaction(InteractionSpec(source="MYC", target="MAX"))

    assert high.interaction_score > low.interaction_score
    assert high.metadata["source_entity"] == "EGFR"
    assert low.metadata["source_entity"] == "MYC"


def test_empty_source_and_target_do_not_crash():
    provider = ChaiCapabilityProvider()

    evidence = provider.score_interaction(InteractionSpec(source="", target=""))

    assert evidence.interaction_score == pytest.approx(0.55)
    assert evidence.metadata["source_entity"] == ""
    assert evidence.metadata["target_entity"] == ""
