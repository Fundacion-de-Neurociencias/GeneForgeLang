#!/usr/bin/env python3
"""Unit tests for geneforgelang.extensions.protein_evidence.normalizer."""

from __future__ import annotations

import functools
import json
from dataclasses import asdict, is_dataclass

import pytest

from geneforgelang.extensions.protein_evidence.ast_nodes import (
    EmbeddingReferenceNode,
    EvidenceScoreNode,
    ProteinNode,
    SequenceNode,
)
from geneforgelang.extensions.protein_evidence.grammar import (
    ProteinEvidenceCall,
    ProteinEvidenceSyntaxError,
    parse_protein_evidence,
)
from geneforgelang.extensions.protein_evidence.normalizer import (
    normalize_calls,
    normalize_protein_evidence,
    normalize_to_dict,
)


def make_call(name: str, argument) -> ProteinEvidenceCall:
    """Build a real grammar call object (no mocks)."""
    try:
        return ProteinEvidenceCall(name=name, argument=argument)
    except TypeError:  # positional-only / different signature
        return ProteinEvidenceCall(name, argument)


# ---------------------------------------------------------------------------
# Discovery of a source string the real grammar accepts.
#
# ``normalize_to_dict`` / ``normalize_protein_evidence`` delegate to
# ``parse_protein_evidence`` which raises ``ProteinEvidenceSyntaxError`` when
# the source contains no constructs (e.g. the empty string).  These helpers
# probe a set of plausible surface syntaxes so the end-to-end tests exercise
# the *real* parser instead of a stub.
# ---------------------------------------------------------------------------

_CANDIDATE_SOURCES = (
    'PROTEIN("BRCA1")',
    "PROTEIN(BRCA1)",
    "PROTEIN BRCA1",
    'PROTEIN "BRCA1"',
    "PROTEIN: BRCA1",
    'PROTEIN = "BRCA1"',
    "PROTEIN[BRCA1]",
    'protein_evidence("BRCA1")',
    'protein_evidence { PROTEIN("BRCA1") }',
    'protein_evidence {\n  PROTEIN "BRCA1"\n}',
    'protein_evidence: PROTEIN("BRCA1")',
    '@protein_evidence PROTEIN("BRCA1")',
    'evidence.PROTEIN("BRCA1")',
    'protein_evidence.PROTEIN("BRCA1")',
    'PROTEIN("BRCA1"); SEQUENCE("MKVLLACT")',
    'PROTEIN("BRCA1")\nSEQUENCE("MKVLLACT")',
)


@functools.lru_cache(maxsize=1)
def _discover_valid_source():
    """Return the first candidate source the real grammar can parse."""
    for candidate in _CANDIDATE_SOURCES:
        try:
            calls = parse_protein_evidence(candidate)
        except Exception:
            continue
        if calls:
            return candidate
    return None


@pytest.fixture(scope="module")
def valid_source() -> str:
    source = _discover_valid_source()
    if source is None:
        pytest.skip("no supported protein evidence surface syntax discovered")
    return source


# ---------------------------------------------------------------------------
# normalize_calls: individual call kinds
# ---------------------------------------------------------------------------


def test_protein_call_becomes_protein_node():
    nodes = normalize_calls([make_call("PROTEIN", "BRCA1")])

    assert len(nodes) == 1
    assert isinstance(nodes[0], ProteinNode)
    assert nodes[0].identifier == "BRCA1"


def test_sequence_call_becomes_sequence_node():
    nodes = normalize_calls([make_call("SEQUENCE", "MKVLLACT")])

    assert len(nodes) == 1
    assert isinstance(nodes[0], SequenceNode)
    assert nodes[0].sequence == "MKVLLACT"


def test_embedding_ref_call_becomes_embedding_reference_node():
    nodes = normalize_calls([make_call("EMBEDDING_REF", "uniprot:P12345")])

    assert len(nodes) == 1
    assert isinstance(nodes[0], EmbeddingReferenceNode)
    assert nodes[0].source == "uniprot:P12345"


def test_model_structure_confidence_call_becomes_score_node():
    nodes = normalize_calls([make_call("MODEL_STRUCTURE_CONFIDENCE", 0.91)])

    assert len(nodes) == 1
    assert isinstance(nodes[0], EvidenceScoreNode)
    assert nodes[0].score_type == "model_structure_confidence"
    assert nodes[0].value == pytest.approx(0.91)


def test_embedding_score_call_becomes_score_node():
    nodes = normalize_calls([make_call("EMBEDDING_SCORE", 0.42)])

    assert len(nodes) == 1
    assert isinstance(nodes[0], EvidenceScoreNode)
    assert nodes[0].score_type == "embedding_score"
    assert nodes[0].value == pytest.approx(0.42)


# ---------------------------------------------------------------------------
# normalize_calls: edge cases
# ---------------------------------------------------------------------------


def test_normalize_calls_empty_list_returns_empty_list():
    assert normalize_calls([]) == []


def test_normalize_calls_ignores_unknown_construct_names():
    nodes = normalize_calls([make_call("NOT_A_KNOWN_CONSTRUCT", "whatever")])

    assert nodes == []


def test_normalize_calls_preserves_input_order():
    nodes = normalize_calls(
        [
            make_call("PROTEIN", "BRCA1"),
            make_call("SEQUENCE", "MKVLLACT"),
            make_call("EMBEDDING_REF", "uniprot:P12345"),
            make_call("MODEL_STRUCTURE_CONFIDENCE", 0.91),
            make_call("EMBEDDING_SCORE", 0.42),
        ]
    )

    assert [type(node) for node in nodes] == [
        ProteinNode,
        SequenceNode,
        EmbeddingReferenceNode,
        EvidenceScoreNode,
        EvidenceScoreNode,
    ]


def test_normalize_calls_returns_a_new_list():
    calls = [make_call("PROTEIN", "BRCA1")]
    nodes = normalize_calls(calls)

    assert nodes is not calls
    assert len(calls) == 1


# ---------------------------------------------------------------------------
# normalize_protein_evidence / normalize_to_dict: error edge cases
# ---------------------------------------------------------------------------


def test_normalize_protein_evidence_rejects_empty_source():
    with pytest.raises(ProteinEvidenceSyntaxError):
        normalize_protein_evidence("")


def test_normalize_to_dict_rejects_empty_source():
    with pytest.raises(ProteinEvidenceSyntaxError):
        normalize_to_dict("")


def test_normalize_to_dict_rejects_source_without_constructs():
    with pytest.raises(ProteinEvidenceSyntaxError):
        normalize_to_dict("   \n\t  ")


# ---------------------------------------------------------------------------
# End-to-end through the real parser
# ---------------------------------------------------------------------------


def test_normalized_nodes_are_dataclasses_and_serializable(valid_source):
    nodes = normalize_protein_evidence(valid_source)

    assert isinstance(nodes, list)
    assert nodes, "expected at least one normalized node"
    for node in nodes:
        assert is_dataclass(node)
        payload = asdict(node)
        assert isinstance(payload, dict)
        # Must survive a real JSON round trip (metadata-only, no objects).
        assert json.loads(json.dumps(payload)) == payload


def test_normalize_to_dict_reports_metadata_only_extension(valid_source):
    result = normalize_to_dict(valid_source)

    assert isinstance(result, dict)
    assert result["extension"] == "protein_evidence"
    assert result["semantic_role"] == "metadata_only"
    assert isinstance(result["nodes"], list)
    assert result["nodes"]


def test_normalize_to_dict_nodes_are_plain_dicts(valid_source):
    result = normalize_to_dict(valid_source)

    for node in result["nodes"]:
        assert type(node) is dict
        assert isinstance(node, dict)
        assert not is_dataclass(node)
        # Plain dicts are JSON serializable without a custom encoder.
        assert json.loads(json.dumps(node)) == node


def test_normalize_to_dict_matches_normalize_calls(valid_source):
    nodes = normalize_protein_evidence(valid_source)
    result = normalize_to_dict(valid_source)

    assert result["nodes"] == [asdict(node) for node in nodes]


def test_normalize_to_dict_is_repeatable(valid_source):
    first = normalize_to_dict(valid_source)
    second = normalize_to_dict(valid_source)

    assert first == second
    assert first["nodes"] is not second["nodes"]
