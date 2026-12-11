#!/usr/bin/env python3
"""Test script for the IR (Intermediate Representation) module of GeneForgeLang."""

import os
import sys
from pathlib import Path

# Add the current directory to the path so we can import gfl
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from geneforgelang.eig.ir import EvidenceGraph, BiologicalEntity, BiologicalRelation, BiologicalScale, RelationType, BiologicalHypothesis


def test_evidence_graph_creation():
    """Test the creation of an EvidenceGraph instance."""
    graph = EvidenceGraph()
    assert isinstance(graph, EvidenceGraph)
    assert graph.nodes == []
    assert graph.edges == []
    assert graph.evidence == []
    assert graph.constraints == []
    assert graph.hypotheses == []
    assert graph.perturbations == []
    assert graph.uncertainty == {}
    assert graph.metadata == {}


def test_add_evidence_first_claim():
    """Test adding a first claim to the EvidenceGraph."""
    graph = EvidenceGraph()
    hypothesis = graph.add_evidence_first_claim(
        claim="Claim 1",
        confidence=0.9,
        evidence=("evid1", "evid2"),
        counter_evidence=("counter1",),
        inferred_entities=("entity1",),
    )
    assert isinstance(hypothesis, BiologicalHypothesis)
    assert hypothesis.id.startswith("hypothesis")
    assert hypothesis.claim == "Claim 1"
    assert hypothesis.confidence == 0.9
    assert hypothesis.evidence == ("evid1", "evid2")
    assert hypothesis.counter_evidence == ("counter1",)
    assert hypothesis.inferred_entities == ("entity1",)


def test_add_biological_entity():
    """Test adding a BiologicalEntity to the EvidenceGraph."""
    graph = EvidenceGraph()
    entity = BiologicalEntity(
        id="ent1",
        label="Entity 1",
        scale=BiologicalScale.GENE,
        identifiers={"hgnc": "12345"},
        attributes={"type": "protein_coding"},
    )
    graph.nodes.append(entity)
    assert len(graph.nodes) == 1
    assert graph.nodes[0] == entity


def test_add_biological_relation():
    """Test adding a BiologicalRelation to the EvidenceGraph."""
    graph = EvidenceGraph()
    source_entity = BiologicalEntity(
        id="ent1",
        label="Source Entity",
        scale=BiologicalScale.GENE,
    )
    target_entity = BiologicalEntity(
        id="ent2",
        label="Target Entity",
        scale=BiologicalScale.PROTEIN,
    )
    relation = BiologicalRelation(
        id="rel1",
        source=source_entity.id,
        target=target_entity.id,
        relation=RelationType.ACTIVATES,
        confidence=0.5,
    )
    graph.edges.append(relation)
    assert len(graph.edges) == 1
    assert graph.edges[0] == relation
