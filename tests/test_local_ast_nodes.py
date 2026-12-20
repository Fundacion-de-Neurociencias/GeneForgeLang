from __future__ import annotations

import pytest
from geneforgelang.extensions.protein_evidence.ast_nodes import (
    ProteinNode,
    SequenceNode,
    EmbeddingReferenceNode,
    EvidenceScoreNode,
)

def test_protein_node_creation():
    """Test the creation of a ProteinNode."""
    protein_node = ProteinNode(identifier="P12345", metadata={"organism": "Homo sapiens"})
    assert protein_node.identifier == "P12345"
    assert protein_node.metadata == {"organism": "Homo sapiens"}
    assert protein_node.node_type == "ProteinNode"
    assert protein_node.semantic_role == "metadata_only"

def test_sequence_node_creation():
    """Test the creation of a SequenceNode."""
    sequence_node = SequenceNode(sequence="MKT", metadata={"length": 3})
    assert sequence_node.sequence == "MKT"
    assert sequence_node.metadata == {"length": 3}
    assert sequence_node.node_type == "SequenceNode"
    assert sequence_node.semantic_role == "metadata_only"

def test_embedding_reference_node_creation():
    """Test the creation of an EmbeddingReferenceNode."""
    embedding_node = EmbeddingReferenceNode(source="provider1", reference="ref123")
    assert embedding_node.source == "provider1"
    assert embedding_node.reference == "ref123"
    assert embedding_node.metadata == {}
    assert embedding_node.node_type == "EmbeddingReferenceNode"
    assert embedding_node.semantic_role == "metadata_only"

def test_evidence_score_node_creation():
    """Test the creation of an EvidenceScoreNode."""
    score_node = EvidenceScoreNode(score_type="confidence", value=0.95)
    assert score_node.score_type == "confidence"
    assert score_node.value == 0.95
    assert score_node.metadata == {}
    assert score_node.node_type == "EvidenceScoreNode"
    assert score_node.semantic_role == "metadata_only"

def test_protein_node_invalid_identifier():
    """Test the creation of a ProteinNode with an invalid identifier."""
    with pytest.raises(ValueError):
        ProteinNode(identifier="P12345-", metadata={"organism": "Homo sapiens"})

def test_sequence_node_invalid_sequence():
    """Test the creation of a SequenceNode with an invalid sequence."""
    with pytest.raises(ValueError):
        SequenceNode(sequence="MKT!", metadata={"length": 3})

def test_embedding_reference_node_invalid_source():
    """Test the creation of an EmbeddingReferenceNode with an invalid source."""
    with pytest.raises(ValueError):
        EmbeddingReferenceNode(source="provider1!", reference="ref123")

def test_evidence_score_node_invalid_value():
    """Test the creation of an EvidenceScoreNode with an invalid value."""
    with pytest.raises(ValueError):
        EvidenceScoreNode(score_type="confidence", value=1.5)
