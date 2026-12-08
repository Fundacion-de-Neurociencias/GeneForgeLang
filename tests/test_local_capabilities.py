import pytest
from src.geneforgelang.adapters.chai.capabilities import (
    InteractionSpec,
    InteractionEvidence,
    ChaiCapabilityProvider,
)


def test_score_interaction_positive_receptor_ligand_hint():
    provider = ChaiCapabilityProvider()
    interaction = InteractionSpec(source="EGFR", target="LIGAND")
    evidence = provider.score_interaction(interaction)
    assert evidence.interaction_score == 0.88
    assert evidence.affinity == 0.82
    assert evidence.specificity == 0.79
    assert evidence.complex_formation == 0.84


def test_score_interaction_negative_receptor_ligand_hint():
    provider = ChaiCapabilityProvider()
    interaction = InteractionSpec(source="TP53", target="MDM2")
    evidence = provider.score_interaction(interaction)
    assert evidence.interaction_score == 0.55
    assert evidence.affinity == 0.5
    assert evidence.specificity == 0.45
    assert evidence.complex_formation == 0.5


def test_score_interaction_with_context():
    provider = ChaiCapabilityProvider()
    interaction = InteractionSpec(source="EGFR", target="LIGAND", context={"custom_key": "custom_value"})
    evidence = provider.score_interaction(interaction)
    assert evidence.metadata["source_entity"] == "EGFR"
    assert evidence.metadata["target_entity"] == "LIGAND"
    assert evidence.metadata["semantics_defined_by"] == "geneforgelang.eig"
    assert evidence.metadata["custom_key"] == "custom_value"


def test_score_interaction_default_metadata():
    provider = ChaiCapabilityProvider()
    interaction = InteractionSpec(source="EGFR", target="LIGAND")
    evidence = provider.score_interaction(interaction)
    assert evidence.metadata["source_entity"] == "EGFR"
    assert evidence.metadata["target_entity"] == "LIGAND"
    assert evidence.metadata["semantics_defined_by"] == "geneforgelang.eig"
