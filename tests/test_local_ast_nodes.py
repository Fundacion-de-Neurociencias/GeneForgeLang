import pytest
from src.geneforgelang.extensions.protein_evidence.ast_nodes import (
    ProteinNode,
    SequenceNode,
    EmbeddingReferenceNode,
    EvidenceScoreNode,
    IRREDUCIBILITY_JUSTIFICATION,  # Import the missing constant
)

def test_protein_node():
    # Test default initialization
    protein = ProteinNode(identifier="P123")
    assert protein.identifier == "P123"
    assert protein.metadata == {}
    assert protein.node_type == "ProteinNode"
    assert protein.semantic_role == "metadata_only"

    # Test with custom metadata
    protein_with_metadata = ProteinNode(
        identifier="P456", metadata={"source": "UniProt"}
    )
    assert protein_with_metadata.metadata == {"source": "UniProt"}

def test_sequence_node():
    # Test default initialization
    sequence = SequenceNode(sequence="MKT")
    assert sequence.sequence == "MKT"
    assert sequence.metadata == {}
    assert sequence.node_type == "SequenceNode"
    assert sequence.semantic_role == "metadata_only"

    # Test with custom metadata
    sequence_with_metadata = SequenceNode(
        sequence="MKT", metadata={"length": 3}
    )
    assert sequence_with_metadata.metadata == {"length": 3}

def test_embedding_reference_node():
    # Test default initialization
    embedding_ref = EmbeddingReferenceNode(source="source1")
    assert embedding_ref.source == "source1"
    assert embedding_ref.reference is None
    assert embedding_ref.metadata == {}
    assert embedding_ref.node_type == "EmbeddingReferenceNode"
    assert embedding_ref.semantic_role == "metadata_only"

    # Test with custom reference and metadata
    embedding_ref_with_details = EmbeddingReferenceNode(
        source="source2", reference="ref123", metadata={"provider": "BioBERT"}
    )
    assert embedding_ref_with_details.reference == "ref123"
    assert embedding_ref_with_details.metadata == {"provider": "BioBERT"}

def test_evidence_score_node():
    # Test default initialization
    evidence_score = EvidenceScoreNode(score_type="confidence", value=0.9)
    assert evidence_score.score_type == "confidence"
    assert evidence_score.value == 0.9
    assert evidence_score.metadata == {}
    assert evidence_score.node_type == "EvidenceScoreNode"
    assert evidence_score.semantic_role == "metadata_only"

    # Test with custom metadata
    evidence_score_with_metadata = EvidenceScoreNode(
        score_type="confidence", value=0.8, metadata={"method": "Bayesian"}
    )
    assert evidence_score_with_metadata.metadata == {"method": "Bayesian"}

def test_irreducibility_justification():
    # Test that IRREDUCIBILITY_JUSTIFICATION is a dictionary
    assert isinstance(IRREDUCIBILITY_JUSTIFICATION, dict)

    # Test specific keys and values in the dictionary
    protein_justification = IRREDUCIBILITY_JUSTIFICATION.get("ProteinNode")
    assert protein_justification is not None
    assert "why_existing_primitives_fail" in protein_justification
    assert "formal_loss_if_reduced" in protein_justification

    sequence_justification = IRREDUCIBILITY_JUSTIFICATION.get("SequenceNode")
    assert sequence_justification is not None
    assert "why_existing_primitives_fail" in sequence_justification
    assert "formal_loss_if_reduced" in sequence_justification

    embedding_ref_justification = IRREDUCIBILITY_JUSTIFICATION.get(
        "EmbeddingReferenceNode"
    )
    assert embedding_ref_justification is not None
    assert "why_existing_primitives_fail" in embedding_ref_justification
    assert "formal_loss_if_reduced" in embedding_ref_justification

    evidence_score_justification = IRREDUCIBILITY_JUSTIFICATION.get(
        "EvidenceScoreNode"
    )
    assert evidence_score_justification is not None
    assert "why_existing_primitives_fail" in evidence_score_justification
    assert "formal_loss_if_reduced" in evidence_score_justification
