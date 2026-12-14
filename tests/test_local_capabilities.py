from geneforgelang.adapters.chai.capabilities import ChaiCapabilityProvider, InteractionSpec, InteractionEvidence

def test_score_interaction_with_receptor_ligand_hint():
    provider = ChaiCapabilityProvider()
    interaction = InteractionSpec(source="EGFR", target="LIGAND")
    evidence = provider.score_interaction(interaction)
    assert evidence.interaction_score == 0.88
    assert evidence.affinity == 0.82
    assert evidence.specificity == 0.79
    assert evidence.complex_formation == 0.84
    assert evidence.metadata["source_entity"] == "EGFR"
    assert evidence.metadata["target_entity"] == "LIGAND"
    assert evidence.metadata["semantics_defined_by"] == "geneforgelang.eig"

def test_score_interaction_without_receptor_ligand_hint():
    provider = ChaiCapabilityProvider()
    interaction = InteractionSpec(source="KINASE", target="SUBSTRATE")
    evidence = provider.score_interaction(interaction)
    assert evidence.interaction_score == 0.55
    assert evidence.affinity == 0.5
    assert evidence.specificity == 0.45
    assert evidence.complex_formation == 0.5
    assert evidence.metadata["source_entity"] == "KINASE"
    assert evidence.metadata["target_entity"] == "SUBSTRATE"
    assert evidence.metadata["semantics_defined_by"] == "geneforgelang.eig"
