import pytest
from src.geneforgelang.core.structural_semantics import (
    StructuralSignatureNode,
    StructuralSimilarityNode,
    StructuralObservationNode,
    StructuralSignature,
    StructuralFingerprint,
    StructuralObservation,
    StructuralSimilarityResult,
    observe_structural_signature,
    find_structural_neighbors,
    detect_splicing_events,
    compare_structural_signatures
)

# -----------------------------------------------------------------------------
# Test StructuralSignatureNode
# -----------------------------------------------------------------------------


def test_StructuralSignatureNode():
    node = StructuralSignatureNode(identifier="test_id")
    assert node.identifier == "test_id"
    assert node.metadata == {}
    assert node.node_type == "StructuralSignatureNode"

# -----------------------------------------------------------------------------
# Test StructuralSimilarityNode
# -----------------------------------------------------------------------------


def test_StructuralSimilarityNode():
    sig_a = StructuralSignatureNode(identifier="sig_a")
    sig_b = StructuralSignatureNode(identifier="sig_b")
    node = StructuralSimilarityNode(signature_a=sig_a, signature_b=sig_b)
    assert node.signature_a == sig_a
    assert node.signature_b == sig_b
    assert node.metadata == {}
    assert node.node_type == "StructuralSimilarityNode"

# -----------------------------------------------------------------------------
# Test StructuralObservationNode
# -----------------------------------------------------------------------------


def test_StructuralObservationNode():
    node = StructuralObservationNode(event_type="test_event", evidence="test_evidence")
    assert node.event_type == "test_event"
    assert node.evidence == "test_evidence"
    assert node.metadata == {}
    assert node.node_type == "StructuralObservationNode"

# -----------------------------------------------------------------------------
# Test StructuralSignature
# -----------------------------------------------------------------------------


def test_StructuralSignature():
    signature = StructuralSignature(identifier="test_id")
    assert signature.identifier == "test_id"
    assert signature.features == []

# -----------------------------------------------------------------------------
# Test StructuralFingerprint
# -----------------------------------------------------------------------------


def test_StructuralFingerprint():
    fingerprint = StructuralFingerprint(vector=[1.0, 2.0, 3.0])
    assert fingerprint.vector == [1.0, 2.0, 3.0]

# -----------------------------------------------------------------------------
# Test StructuralObservation
# -----------------------------------------------------------------------------


def test_StructuralObservation():
    observation = StructuralObservation(event_type="test_event", description="test_description")
    assert observation.event_type == "test_event"
    assert observation.description == "test_description"

# -----------------------------------------------------------------------------
# Test StructuralSimilarityResult
# -----------------------------------------------------------------------------


def test_StructuralSimilarityResult():
    result = StructuralSimilarityResult(score=0.9, shared_features=["feature1"], conflicting_features=["feature2"])
    assert result.score == 0.9
    assert result.shared_features == ["feature1"]
    assert result.conflicting_features == ["feature2"]

# -----------------------------------------------------------------------------
# Test observe_structural_signature
# -----------------------------------------------------------------------------


def test_observe_structural_signature():
    signature = observe_structural_signature("test_id")
    assert isinstance(signature, StructuralSignature)
    assert signature.identifier == "test_id"

# -----------------------------------------------------------------------------
# Test find_structural_neighbors
# -----------------------------------------------------------------------------


def test_find_structural_neighbors():
    signature = StructuralSignature(identifier="test_id")
    result = find_structural_neighbors(signature)
    assert isinstance(result, StructuralSimilarityResult)
    assert result.score == 1.0

# -----------------------------------------------------------------------------
# Test detect_splicing_events
# -----------------------------------------------------------------------------


def test_detect_splicing_events():
    signature = StructuralSignature(identifier="test_id")
    events = detect_splicing_events(signature)
    assert isinstance(events, list)
    assert len(events) == 1
    assert events[0].event_type == "exon_skipping"
    assert events[0].description == "Simulated skipping"

# -----------------------------------------------------------------------------
# Test compare_structural_signatures
# -----------------------------------------------------------------------------


def test_compare_structural_signatures():
    sig_a = StructuralSignature(identifier="sig_a")
    sig_b = StructuralSignature(identifier="sig_b")
    result = compare_structural_signatures(sig_a, sig_b)
    assert isinstance(result, StructuralSimilarityResult)
    assert result.score == 0.85
    assert result.shared_features == ["helix_loop_helix"]
    assert result.conflicting_features == ["beta_sheet_3"]

# Test with invalid input types
def test_compare_structural_signatures_invalid_input():
    sig_a = "not a signature"
    sig_b = StructuralSignature(identifier="sig_b")
    with pytest.raises(TypeError):
        compare_structural_signatures(sig_a, sig_b)

    sig_a = StructuralSignature(identifier="sig_a")
    sig_b = "not a signature"
    with pytest.raises(TypeError):
        compare_structural_signatures(sig_a, sig_b)
