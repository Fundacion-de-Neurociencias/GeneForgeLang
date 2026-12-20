from __future__ import annotations

import pytest
from geneforgelang.eig.ir import (
    BiologicalScale,
    RelationType,
    BiologicalEvidence,
    BiologicalEntity,
    BiologicalRelation,
    EvidenceGraph,
)

def test_biological_scale_enum():
    assert BiologicalScale.VARIANT == "variant"
    assert BiologicalScale.GENE == "gene"
    assert BiologicalScale.TRANSCRIPT == "transcript"
    assert BiologicalScale.PROTEIN == "protein"
    assert BiologicalScale.DOMAIN == "domain"
    assert BiologicalScale.PATHWAY == "pathway"
    assert BiologicalScale.CELL == "cell"
    assert BiologicalScale.TISSUE == "tissue"
    assert BiologicalScale.PHENOTYPE == "phenotype"
    assert BiologicalScale.DISEASE == "disease"

def test_relation_type_enum():
    assert RelationType.BINDS == "binds"
    assert RelationType.INTERACTS_WITH == "interacts_with"
    assert RelationType.FORMS_COMPLEX == "forms_complex"
    assert RelationType.ACTIVATES == "activates"
    assert RelationType.INHIBITS == "inhibits"
    assert RelationType.ENCODES == "encodes"
    assert RelationType.TRANSCRIBES_TO == "transcribes_to"
    assert RelationType.TRANSLATES_TO == "translates_to"
    assert RelationType.PARTICIPATES_IN == "participates_in"
    assert RelationType.MODULATES == "modulates"
    assert RelationType.ASSOCIATED_WITH == "associated_with"
    assert RelationType.PERTURBS == "perturbs"
    assert RelationType.CONSTRAINS == "constrains"
    assert RelationType.SUPPORTS == "supports"
    assert RelationType.CONTRADICTS == "contradicts"
    assert RelationType.INFERS == "infers"
    assert RelationType.COMPILES_TO == "compiles_to"

def test_biological_evidence():
    evidence = BiologicalEvidence(
        id="e1",
        claim="Claim 1",
        source="Source 1",
        confidence=0.9,
        method="Method 1",
        counter_evidence=("Counter 1",),
        provenance={"key": "value"}
    )
    assert evidence.id == "e1"
    assert evidence.claim == "Claim 1"
    assert evidence.source == "Source 1"
    assert evidence.confidence == 0.9
    assert evidence.method == "Method 1"
    assert evidence.counter_evidence == ("Counter 1",)
    assert evidence.provenance == {"key": "value"}

def test_biological_entity():
    entity = BiologicalEntity(
        id="e2",
        label="Entity 2",
        scale=BiologicalScale.GENE,
        namespace="gfl",
        identifiers={"UniProt": "P12345"},
        attributes={"type": "Protein"}
    )
    assert entity.id == "e2"
    assert entity.label == "Entity 2"
    assert entity.scale == BiologicalScale.GENE
    assert entity.namespace == "gfl"
    assert entity.identifiers == {"UniProt": "P12345"}
    assert entity.attributes == {"type": "Protein"}

def test_biological_relation():
    relation = BiologicalRelation(
        id="r1",
        source="e2",
        target="e3",
        relation=RelationType.ACTIVATES,
        confidence=0.8,
        evidence=("e1",),
        uncertainty=0.1,
        attributes={"mode": "Positive"}
    )
    assert relation.id == "r1"
    assert relation.source == "e2"
    assert relation.target == "e3"
    assert relation.relation == RelationType.ACTIVATES
    assert relation.confidence == 0.8
    assert relation.evidence == ("e1",)
    assert relation.uncertainty == 0.1
    assert relation.attributes == {"mode": "Positive"}

def test_evidence_graph():
    graph = EvidenceGraph(
        nodes=[BiologicalEntity(id="e2", label="Entity 2", scale=BiologicalScale.GENE)],
        edges=[BiologicalRelation(id="r1", source="e2", target="e3", relation=RelationType.ACTIVATES)],
        evidence=[BiologicalEvidence(id="e1", claim="Claim 1", source="Source 1", confidence=0.9)],
        constraints=[],
        hypotheses=[],
        perturbations=[],
        uncertainty={},
        metadata={}
    )
    assert len(graph.nodes) == 1
    assert len(graph.edges) == 1
    assert len(graph.evidence) == 1
    assert len(graph.constraints) == 0
    assert len(graph.hypotheses) == 0
    assert len(graph.perturbations) == 0
    assert len(graph.uncertainty) == 0
    assert len(graph.metadata) == 0
