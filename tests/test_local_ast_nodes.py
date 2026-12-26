#!/usr/bin/env python3
"""Unit tests for geneforgelang.extensions.protein_evidence.ast_nodes."""

from __future__ import annotations

import dataclasses
from collections.abc import Mapping

import pytest

from geneforgelang.extensions.protein_evidence.ast_nodes import (
    IRREDUCIBILITY_JUSTIFICATION,
    EmbeddingReferenceNode,
    EvidenceScoreNode,
    ProteinNode,
    SequenceNode,
)

ALL_NODE_TYPES = (
    ProteinNode,
    SequenceNode,
    EmbeddingReferenceNode,
    EvidenceScoreNode,
)


class _HashableMapping(Mapping):
    """Minimal hashable Mapping used to exercise frozen-dataclass hashing."""

    def __init__(self, items):
        self._items = dict(items)

    def __getitem__(self, key):
        return self._items[key]

    def __iter__(self):
        return iter(self._items)

    def __len__(self):
        return len(self._items)

    def __hash__(self):
        return hash(frozenset(self._items.items()))


# ---------------------------------------------------------------------------
# Structural / dataclass contract
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("node_cls", ALL_NODE_TYPES)
def test_node_types_are_frozen_dataclasses(node_cls):
    assert dataclasses.is_dataclass(node_cls)
    assert node_cls.__dataclass_params__.frozen is True


@pytest.mark.parametrize("node_cls", ALL_NODE_TYPES)
def test_node_types_declare_node_type_and_semantic_role_fields(node_cls):
    field_names = [f.name for f in dataclasses.fields(node_cls)]
    assert "node_type" in field_names
    assert "semantic_role" in field_names
    assert "metadata" in field_names


@pytest.mark.parametrize("node_cls", ALL_NODE_TYPES)
def test_node_type_default_matches_class_name(node_cls):
    field = next(f for f in dataclasses.fields(node_cls) if f.name == "node_type")
    assert field.default == node_cls.__name__


@pytest.mark.parametrize("node_cls", ALL_NODE_TYPES)
def test_semantic_role_default_is_metadata_only(node_cls):
    field = next(f for f in dataclasses.fields(node_cls) if f.name == "semantic_role")
    assert field.default == "metadata_only"


@pytest.mark.parametrize("node_cls", ALL_NODE_TYPES)
def test_metadata_default_is_not_shared_between_instances(node_cls):
    if node_cls is ProteinNode:
        first, second = node_cls("P1"), node_cls("P2")
    elif node_cls is SequenceNode:
        first, second = node_cls("ACGT"), node_cls("AAAA")
    elif node_cls is EmbeddingReferenceNode:
        first, second = node_cls("provider"), node_cls("provider")
    else:
        first, second = node_cls("similarity", 0.5), node_cls("similarity", 0.7)

    assert first.metadata == {}
    assert second.metadata == {}
    assert first.metadata is not second.metadata

    first.metadata["mutated"] = True
    assert "mutated" not in second.metadata


# ---------------------------------------------------------------------------
# ProteinNode
# ---------------------------------------------------------------------------


def test_protein_node_stores_identifier_and_defaults():
    node = ProteinNode("sp|P12345|HUMAN")

    assert node.identifier == "sp|P12345|HUMAN"
    assert node.metadata == {}
    assert node.node_type == "ProteinNode"
    assert node.semantic_role == "metadata_only"


def test_protein_node_preserves_supplied_metadata():
    payload = {"organism": "Homo sapiens", "length": 1024}
    node = ProteinNode("P12345", payload)

    assert node.metadata == payload
    assert node.metadata["organism"] == "Homo sapiens"


def test_protein_node_is_immutable():
    node = ProteinNode("P12345")

    with pytest.raises(dataclasses.FrozenInstanceError):
        node.identifier = "P99999"


def test_protein_node_equality_and_hashing():
    meta = _HashableMapping({"organism": "human"})
    a = ProteinNode("P12345", meta)
    b = ProteinNode("P12345", meta)
    c = ProteinNode("P54321", meta)

    assert a == b
    assert hash(a) == hash(b)
    assert a != c
    assert len({a, b, c}) == 2


def test_protein_node_with_unhashable_metadata_is_not_hashable():
    node = ProteinNode("P12345", {"organism": "human"})

    with pytest.raises(TypeError):
        hash(node)


# ---------------------------------------------------------------------------
# SequenceNode
# ---------------------------------------------------------------------------


def test_sequence_node_stores_sequence_and_defaults():
    node = SequenceNode("MSTNPKPQR")

    assert node.sequence == "MSTNPKPQR"
    assert node.metadata == {}
    assert node.node_type == "SequenceNode"
    assert node.semantic_role == "metadata_only"


def test_sequence_node_accepts_empty_sequence():
    node = SequenceNode("")

    assert node.sequence == ""


def test_sequence_node_is_immutable():
    node = SequenceNode("ACGT")

    with pytest.raises(dataclasses.FrozenInstanceError):
        node.sequence = "TTTT"


def test_sequence_nodes_with_equal_payload_compare_equal():
    assert SequenceNode("ACGT", {"note": "x"}) == SequenceNode("ACGT", {"note": "x"})
    assert SequenceNode("ACGT") != SequenceNode("TGCA")


# ---------------------------------------------------------------------------
# EmbeddingReferenceNode
# ---------------------------------------------------------------------------


def test_embedding_reference_node_defaults_reference_to_none():
    node = EmbeddingReferenceNode(source="uniprot-embed-v2")

    assert node.source == "uniprot-embed-v2"
    assert node.reference is None
    assert node.metadata == {}
    assert node.node_type == "EmbeddingReferenceNode"
    assert node.semantic_role == "metadata_only"


def test_embedding_reference_node_stores_reference_and_metadata():
    node = EmbeddingReferenceNode(
        source="provider-a",
        reference="vec://abc/123",
        metadata={"dimension": 768},
    )

    assert node.reference == "vec://abc/123"
    assert node.metadata == {"dimension": 768}


def test_embedding_reference_node_is_immutable():
    node = EmbeddingReferenceNode(source="provider-a")

    with pytest.raises(dataclasses.FrozenInstanceError):
        node.source = "provider-b"


def test_embedding_reference_node_equality_distinguishes_reference():
    a = EmbeddingReferenceNode("provider-a", "ref-1")
    b = EmbeddingReferenceNode("provider-a", "ref-1")
    c = EmbeddingReferenceNode("provider-a", "ref-2")

    assert a == b
    assert a != c


# ---------------------------------------------------------------------------
# EvidenceScoreNode
# ---------------------------------------------------------------------------


def test_evidence_score_node_stores_score_type_and_value():
    node = EvidenceScoreNode(score_type="cosine_similarity", value=0.87)

    assert node.score_type == "cosine_similarity"
    assert node.value == 0.87
    assert node.metadata == {}
    assert node.node_type == "EvidenceScoreNode"
    assert node.semantic_role == "metadata_only"


@pytest.mark.parametrize("value", [-1.5, 0.0, 1.0, 42.0, float("inf")])
def test_evidence_score_node_does_not_bound_value(value):
    """The node is a metadata carrier; it performs no range validation."""
    node = EvidenceScoreNode(score_type="raw", value=value)

    assert node.value == value


def test_evidence_score_node_is_immutable():
    node = EvidenceScoreNode("similarity", 0.5)

    with pytest.raises(dataclasses.FrozenInstanceError):
        node.value = 0.9


def test_evidence_score_node_equality_includes_score_type():
    a = EvidenceScoreNode("similarity", 0.5)
    b = EvidenceScoreNode("similarity", 0.5)
    c = EvidenceScoreNode("identity", 0.5)

    assert a == b
    assert a != c


# ---------------------------------------------------------------------------
# Cross-type behaviour
# ---------------------------------------------------------------------------


def test_distinct_node_types_are_never_equal():
    protein = ProteinNode("same")
    sequence = SequenceNode("same")
    embedding = EmbeddingReferenceNode("same")
    score = EvidenceScoreNode("same", 0.0)

    nodes = [protein, sequence, embedding, score]
    for i, first in enumerate(nodes):
        for second in nodes[i + 1 :]:
            assert first != second


def test_all_nodes_report_metadata_only_semantic_role():
    nodes = [
        ProteinNode("P1"),
        SequenceNode("ACGT"),
        EmbeddingReferenceNode("provider"),
        EvidenceScoreNode("similarity", 0.1),
    ]

    assert {node.semantic_role for node in nodes} == {"metadata_only"}


def test_node_type_can_be_overridden_positionally():
    node = ProteinNode("P1", {}, "CustomNode")

    assert node.node_type == "CustomNode"


# ---------------------------------------------------------------------------
# IRREDUCIBILITY_JUSTIFICATION registry
# ---------------------------------------------------------------------------


def test_justification_registry_covers_every_node_type():
    assert set(IRREDUCIBILITY_JUSTIFICATION) == {cls.__name__ for cls in ALL_NODE_TYPES}


@pytest.mark.parametrize("node_name", sorted(IRREDUCIBILITY_JUSTIFICATION))
def test_justification_entries_have_required_non_empty_fields(node_name):
    entry = IRREDUCIBILITY_JUSTIFICATION[node_name]

    assert set(entry) == {"why_existing_primitives_fail", "formal_loss_if_reduced"}
    for value in entry.values():
        assert isinstance(value, str)
        assert value.strip()


def test_justification_registry_is_a_plain_dict_of_dicts():
    assert isinstance(IRREDUCIBILITY_JUSTIFICATION, dict)
    assert all(isinstance(entry, dict) for entry in IRREDUCIBILITY_JUSTIFICATION.values())


def test_justification_registry_is_mutable_and_independent_of_nodes():
    snapshot = dict(IRREDUCIBILITY_JUSTIFICATION)

    IRREDUCIBILITY_JUSTIFICATION["__probe__"] = {"why_existing_primitives_fail": "x"}
    assert "__probe__" in IRREDUCIBILITY_JUSTIFICATION
    del IRREDUCIBILITY_JUSTIFICATION["__probe__"]

    assert IRREDUCIBILITY_JUSTIFICATION == snapshot
    assert set(IRREDUCIBILITY_JUSTIFICATION) == {cls.__name__ for cls in ALL_NODE_TYPES}
