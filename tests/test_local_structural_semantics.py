#!/usr/bin/env python3
"""Unit tests for geneforgelang.core.structural_semantics."""

import dataclasses as dc
import inspect

import pytest

import geneforgelang.core.structural_semantics as ss
from geneforgelang.core.structural_semantics import (
    StructuralFingerprint,
    StructuralObservation,
    StructuralObservationNode,
    StructuralSignature,
    StructuralSignatureNode,
    StructuralSimilarityNode,
    StructuralSimilarityResult,
    compare_structural_signatures,
    detect_splicing_events,
    find_structural_neighbors,
    observe_structural_signature,
)


# ---------------------------------------------------------------------------
# AST nodes
# ---------------------------------------------------------------------------


class TestStructuralSignatureNode:
    def test_identifier_is_required_and_positional(self):
        node = StructuralSignatureNode("gene-1")
        assert node.identifier == "gene-1"

    def test_defaults(self):
        node = StructuralSignatureNode("gene-1")
        assert node.metadata == {}
        assert node.node_type == "StructuralSignatureNode"

    def test_metadata_default_factory_is_not_shared(self):
        a = StructuralSignatureNode("a")
        b = StructuralSignatureNode("b")
        a.metadata["key"] = "value"
        assert b.metadata == {}

    def test_keyword_construction(self):
        node = StructuralSignatureNode(identifier="x", metadata={"chr": 7})
        assert node.identifier == "x"
        assert node.metadata == {"chr": 7}

    def test_node_type_is_overridable(self):
        node = StructuralSignatureNode("x", node_type="Custom")
        assert node.node_type == "Custom"

    def test_equality_and_repr(self):
        assert StructuralSignatureNode("x") == StructuralSignatureNode("x")
        assert StructuralSignatureNode("x") != StructuralSignatureNode("y")
        assert "x" in repr(StructuralSignatureNode("x"))

    def test_missing_identifier_raises(self):
        with pytest.raises(TypeError):
            StructuralSignatureNode()


class TestStructuralSimilarityNode:
    def test_holds_both_signatures(self):
        a = StructuralSignatureNode("a")
        b = StructuralSignatureNode("b")
        node = StructuralSimilarityNode(a, b)
        assert node.signature_a is a
        assert node.signature_b is b

    def test_defaults(self):
        node = StructuralSimilarityNode(
            StructuralSignatureNode("a"), StructuralSignatureNode("b")
        )
        assert node.metadata == {}
        assert node.node_type == "StructuralSimilarityNode"

    def test_metadata_default_factory_is_not_shared(self):
        n1 = StructuralSimilarityNode(
            StructuralSignatureNode("a"), StructuralSignatureNode("b")
        )
        n2 = StructuralSimilarityNode(
            StructuralSignatureNode("a"), StructuralSignatureNode("b")
        )
        n1.metadata["x"] = 1
        assert n2.metadata == {}

    def test_equality_and_repr(self):
        a = StructuralSignatureNode("a")
        b = StructuralSignatureNode("b")
        assert StructuralSimilarityNode(a, b) == StructuralSimilarityNode(a, b)
        assert StructuralSimilarityNode(a, b) != StructuralSimilarityNode(b, a)
        assert "StructuralSimilarityNode" in repr(StructuralSimilarityNode(a, b))

    def test_missing_arguments_raise(self):
        with pytest.raises(TypeError):
            StructuralSimilarityNode()


class TestStructuralObservationNode:
    def test_event_type_is_required(self):
        node = StructuralObservationNode("duplication")
        assert node.event_type == "duplication"

    def test_defaults(self):
        node = StructuralObservationNode("duplication")
        assert node.evidence is None
        assert node.metadata == {}
        assert node.node_type == "StructuralObservationNode"

    def test_evidence_accepts_arbitrary_payload(self):
        payload = {"reads": [1, 2, 3]}
        node = StructuralObservationNode("deletion", evidence=payload)
        assert node.evidence is payload

    def test_metadata_default_factory_is_not_shared(self):
        a = StructuralObservationNode("a")
        b = StructuralObservationNode("b")
        a.metadata["k"] = "v"
        assert b.metadata == {}

    def test_equality_and_repr(self):
        assert StructuralObservationNode("a") == StructuralObservationNode("a")
        assert StructuralObservationNode("a") != StructuralObservationNode("b")
        assert "a" in repr(StructuralObservationNode("a"))


# ---------------------------------------------------------------------------
# Semantic abstractions
# ---------------------------------------------------------------------------


class TestStructuralSignature:
    def test_identifier_required(self):
        sig = StructuralSignature("BRCA1")
        assert sig.identifier == "BRCA1"
        assert sig.features == []

    def test_features_default_factory_is_not_shared(self):
        a = StructuralSignature("a")
        b = StructuralSignature("b")
        a.features.append("helix_loop_helix")
        assert b.features == []

    def test_equality_and_repr(self):
        assert StructuralSignature("a") == StructuralSignature("a")
        assert StructuralSignature("a") != StructuralSignature("b")
        assert "a" in repr(StructuralSignature("a"))


class TestStructuralFingerprint:
    def test_default_vector_is_empty(self):
        fp = StructuralFingerprint()
        assert fp.vector == []

    def test_vector_positional(self):
        fp = StructuralFingerprint([0.1, 0.2])
        assert fp.vector == [0.1, 0.2]

    def test_vector_default_factory_is_not_shared(self):
        a = StructuralFingerprint()
        b = StructuralFingerprint()
        a.vector.append(1.0)
        assert b.vector == []

    def test_equality(self):
        assert StructuralFingerprint([1.0]) == StructuralFingerprint([1.0])
        assert StructuralFingerprint([1.0]) != StructuralFingerprint([2.0])


class TestStructuralObservation:
    def test_both_fields_required(self):
        obs = StructuralObservation("intron_retention", "desc")
        assert obs.event_type == "intron_retention"
        assert obs.description == "desc"

    def test_missing_field_raises(self):
        with pytest.raises(TypeError):
            StructuralObservation("only_one")

    def test_equality_and_repr(self):
        assert StructuralObservation("a", "b") == StructuralObservation("a", "b")
        assert StructuralObservation("a", "b") != StructuralObservation("a", "c")
        assert "a" in repr(StructuralObservation("a", "b"))


class TestStructuralSimilarityResult:
    def test_score_required(self):
        res = StructuralSimilarityResult(0.5)
        assert res.score == 0.5
        assert res.shared_features == []
        assert res.conflicting_features == []

    def test_default_factories_are_not_shared(self):
        a = StructuralSimilarityResult(0.0)
        b = StructuralSimilarityResult(0.0)
        a.shared_features.append("x")
        a.conflicting_features.append("y")
        assert b.shared_features == []
        assert b.conflicting_features == []

    def test_full_construction(self):
        res = StructuralSimilarityResult(
            0.9, shared_features=["a"], conflicting_features=["b"]
        )
        assert res.score == 0.9
        assert res.shared_features == ["a"]
        assert res.conflicting_features == ["b"]

    def test_equality(self):
        assert StructuralSimilarityResult(0.5) == StructuralSimilarityResult(0.5)
        assert StructuralSimilarityResult(0.5) != StructuralSimilarityResult(0.6)


# ---------------------------------------------------------------------------
# Builtins
# ---------------------------------------------------------------------------


class TestObserveStructuralSignature:
    def test_returns_signature_with_identifier(self):
        sig = observe_structural_signature("gene-42")
        assert isinstance(sig, StructuralSignature)
        assert sig.identifier == "gene-42"

    def test_features_start_empty(self):
        assert observe_structural_signature("gene-42").features == []

    def test_empty_identifier_is_accepted(self):
        assert observe_structural_signature("").identifier == ""

    def test_repeated_calls_are_independent(self):
        a = observe_structural_signature("a")
        b = observe_structural_signature("a")
        a.features.append("x")
        assert b.features == []


class TestFindStructuralNeighbors:
    def test_returns_similarity_result(self):
        result = find_structural_neighbors(StructuralSignature("g"))
        assert isinstance(result, StructuralSimilarityResult)
        assert result.score == 1.0

    def test_feature_lists_are_empty(self):
        result = find_structural_neighbors(StructuralSignature("g"))
        assert result.shared_features == []
        assert result.conflicting_features == []

    def test_accepts_signature_with_features(self):
        sig = StructuralSignature("g", features=["helix_loop_helix"])
        assert find_structural_neighbors(sig).score == 1.0


class TestDetectSplicingEvents:
    def test_returns_list_of_observations(self):
        events = detect_splicing_events(StructuralSignature("g"))
        assert isinstance(events, list)
        assert all(isinstance(e, StructuralObservation) for e in events)

    def test_contains_exon_skipping(self):
        events = detect_splicing_events(StructuralSignature("g"))
        assert any(e.event_type == "exon_skipping" for e in events)

    def test_observations_have_descriptions(self):
        events = detect_splicing_events(StructuralSignature("g"))
        assert all(isinstance(e.description, str) and e.description for e in events)

    def test_repeated_calls_are_independent(self):
        first = detect_splicing_events(StructuralSignature("g"))
        second = detect_splicing_events(StructuralSignature("g"))
        first.append(StructuralObservation("x", "y"))
        assert len(second) == len(first) - 1


class TestCompareStructuralSignatures:
    def test_returns_expected_result(self):
        result = compare_structural_signatures(
            StructuralSignature("a"), StructuralSignature("b")
        )
        assert isinstance(result, StructuralSimilarityResult)
        assert result.score == 0.85
        assert result.shared_features == ["helix_loop_helix"]
        assert result.conflicting_features == ["beta_sheet_3"]

    def test_same_signature_is_still_comparable(self):
        sig = StructuralSignature("a")
        assert compare_structural_signatures(sig, sig).score == 0.85

    def test_rejects_non_signature_first_argument(self):
        with pytest.raises(TypeError):
            compare_structural_signatures("not-a-signature", StructuralSignature("b"))

    def test_rejects_non_signature_second_argument(self):
        with pytest.raises(TypeError):
            compare_structural_signatures(StructuralSignature("a"), None)

    def test_rejects_node_instead_of_signature(self):
        with pytest.raises(TypeError):
            compare_structural_signatures(
                StructuralSignatureNode("a"), StructuralSignatureNode("b")
            )

    def test_error_message_mentions_expected_type(self):
        with pytest.raises(TypeError, match="StructuralSignature"):
            compare_structural_signatures(1, 2)


# ---------------------------------------------------------------------------
# Module-level structural guarantees
# ---------------------------------------------------------------------------


EXPECTED_DATACLASSES = [
    StructuralSignatureNode,
    StructuralSimilarityNode,
    StructuralObservationNode,
    StructuralSignature,
    StructuralFingerprint,
    StructuralObservation,
    StructuralSimilarityResult,
]


class TestModuleStructure:
    def test_all_dataclasses_are_dataclass_instances(self):
        for cls in EXPECTED_DATACLASSES:
            assert dc.is_dataclass(cls), cls.__name__

    def test_every_public_dataclass_in_module_is_a_dataclass(self):
        for name, obj in inspect.getmembers(ss, inspect.isclass):
            if obj.__module__ == ss.__name__:
                assert dc.is_dataclass(obj), name

    def test_public_api_is_exported(self):
        expected = {
            "StructuralFingerprint",
            "StructuralObservation",
            "StructuralObservationNode",
            "StructuralSignature",
            "StructuralSignatureNode",
            "StructuralSimilarityNode",
            "StructuralSimilarityResult",
            "compare_structural_signatures",
            "detect_splicing_events",
            "find_structural_neighbors",
            "observe_structural_signature",
        }
        assert expected.issubset(set(dir(ss)))

    def test_dataclasses_are_mutable(self):
        sig = StructuralSignature("a")
        sig.identifier = "b"
        assert sig.identifier == "b"

    def test_dataclass_field_order_for_signature_node(self):
        assert [f.name for f in dc.fields(StructuralSignatureNode)] == [
            "identifier",
            "metadata",
            "node_type",
        ]

    def test_dataclass_field_order_for_similarity_result(self):
        assert [f.name for f in dc.fields(StructuralSimilarityResult)] == [
            "score",
            "shared_features",
            "conflicting_features",
        ]
