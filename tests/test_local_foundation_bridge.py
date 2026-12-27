#!/usr/bin/env python3
"""Unit tests for the protein-evidence foundation bridge (metadata-only interop)."""

from __future__ import annotations

import copy
import json
import types
from collections import OrderedDict

import pytest

from geneforgelang.extensions.protein_evidence.foundation_bridge import (
    FoundationBridgeValidationError,
    export_foundation_adapter_contract,
    import_foundation_embedding,
    validate_foundation_payload,
)


_FORBIDDEN_KEYS = {
    "causal_claim",
    "causal_claims",
    "inferred_causal_claim",
    "inferred_causal_claims",
    "semantic_completion",
    "semantic_completions",
    "rule",
    "rules",
    "rule_synthesis",
    "generated_rules",
    "truth_support",
    "epistemic_status",
}


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


def _nodes(result):
    return result["nodes"]


def _protein_nodes(nodes):
    return [node for node in nodes if "identifier" in node]


def _sequence_nodes(nodes):
    return [node for node in nodes if "sequence" in node]


def _embedding_nodes(nodes):
    return [node for node in nodes if "source" in node]


def _score_nodes(nodes):
    return [node for node in nodes if "score_type" in node]


def _collect_keys(obj):
    if isinstance(obj, dict):
        for key, value in obj.items():
            yield key
            yield from _collect_keys(value)
    elif isinstance(obj, (list, tuple)):
        for item in obj:
            yield from _collect_keys(item)


# ---------------------------------------------------------------------------
# validate_foundation_payload
# ---------------------------------------------------------------------------


def test_validate_accepts_minimal_embedding_payload():
    assert validate_foundation_payload({"embedding": [0.1, 0.2, 0.3]}) is True


def test_validate_accepts_minimal_embedding_ref_payload():
    assert validate_foundation_payload({"embedding_ref": "hf://model/vec"}) is True


def test_validate_accepts_empty_embedding_list():
    assert validate_foundation_payload({"embedding": []}) is True


def test_validate_accepts_mixed_numeric_embedding():
    assert validate_foundation_payload({"embedding": [1, 0.5, -2]}) is True


def test_validate_accepts_full_metadata_payload():
    payload = {
        "protein": "P12345",
        "sequence": "ACDEFG",
        "embedding": [1, 0, -1],
        "embedding_model": "esm2",
        "provider": "local",
        "model_structure_confidence": 0.9,
        "embedding_score": 0.25,
        "metadata": {"lab": "acme"},
        "external_ref": "uniprot:P12345",
    }
    assert validate_foundation_payload(payload) is True


def test_validate_accepts_model_alias_key():
    assert validate_foundation_payload({"model": "esm2", "embedding": [0.1]}) is True


def test_validate_accepts_mapping_proxy_payload():
    payload = types.MappingProxyType({"embedding": [0.1]})
    assert validate_foundation_payload(payload) is True


def test_validate_accepts_ordered_dict_payload():
    payload = OrderedDict([("embedding", [0.1]), ("protein", "P1")])
    assert validate_foundation_payload(payload) is True


@pytest.mark.parametrize("bad", [None, 42, "embedding", ["embedding"], ("embedding",), 3.5])
def test_validate_rejects_non_mapping_payload(bad):
    with pytest.raises(FoundationBridgeValidationError, match="must be a mapping"):
        validate_foundation_payload(bad)


@pytest.mark.parametrize(
    "forbidden_key",
    sorted(_FORBIDDEN_KEYS),
)
def test_validate_rejects_every_forbidden_semantic_key(forbidden_key):
    payload = {"embedding": [0.1], forbidden_key: "something"}
    with pytest.raises(FoundationBridgeValidationError, match="rejects semantic operations"):
        validate_foundation_payload(payload)


def test_validate_reports_all_forbidden_keys_sorted():
    payload = {"embedding": [0.1], "truth_support": True, "rule": "x"}
    with pytest.raises(FoundationBridgeValidationError) as excinfo:
        validate_foundation_payload(payload)
    message = str(excinfo.value)
    assert "rule" in message
    assert "truth_support" in message
    assert message.index("rule") < message.index("truth_support")


def test_validate_rejects_unknown_metadata_fields():
    with pytest.raises(FoundationBridgeValidationError, match="Unsupported foundation metadata fields: causal_note"):
        validate_foundation_payload({"embedding": [0.1], "causal_note": "x"})


def test_validate_checks_forbidden_keys_before_unknown_keys():
    with pytest.raises(FoundationBridgeValidationError, match="rejects semantic operations"):
        validate_foundation_payload({"embedding": [0.1], "rule": "x", "mystery": 1})


def test_validate_requires_embedding_or_embedding_ref():
    with pytest.raises(FoundationBridgeValidationError, match="requires embedding or embedding_ref"):
        validate_foundation_payload({"protein": "P12345"})


@pytest.mark.parametrize("embedding", ["0.1,0.2", 0.5, {"0": 0.1}, (0.1, 0.2)])
def test_validate_rejects_non_list_embedding(embedding):
    with pytest.raises(FoundationBridgeValidationError, match="embedding must be a list of numbers"):
        validate_foundation_payload({"embedding": embedding})


@pytest.mark.parametrize("embedding", [[True], [False, 0.1], ["0.1"], [None], [[0.1]]])
def test_validate_rejects_non_numeric_embedding_entries(embedding):
    with pytest.raises(FoundationBridgeValidationError, match="embedding must be a list of numbers"):
        validate_foundation_payload({"embedding": embedding})


@pytest.mark.parametrize("score_key", ["model_structure_confidence", "embedding_score"])
@pytest.mark.parametrize("score", [1.5, -0.1, "0.5", True, None])
def test_validate_rejects_invalid_scores(score_key, score):
    payload = {"embedding": [0.1], score_key: score}
    with pytest.raises(FoundationBridgeValidationError, match=f"{score_key} must be a number between 0.0 and 1.0"):
        validate_foundation_payload(payload)


@pytest.mark.parametrize("score_key", ["model_structure_confidence", "embedding_score"])
@pytest.mark.parametrize("score", [0.0, 1.0, 0.5])
def test_validate_accepts_boundary_scores(score_key, score):
    assert validate_foundation_payload({"embedding": [0.1], score_key: score}) is True


# ---------------------------------------------------------------------------
# import_foundation_embedding
# ---------------------------------------------------------------------------


def test_import_minimal_embedding_creates_single_embedding_node():
    result = import_foundation_embedding({"embedding": [0.1, 0.2, 0.3]})
    assert result["extension"] == "protein_evidence"
    assert result["semantic_role"] == "metadata_only"
    nodes = _nodes(result)
    assert len(nodes) == 1
    node = nodes[0]
    assert node["source"] == "foundation"
    assert node["reference"] is None
    assert node["metadata"] == {"embedding_dimensions": 3}


def test_import_empty_embedding_records_zero_dimensions():
    result = import_foundation_embedding({"embedding": []})
    node = _embedding_nodes(_nodes(result))[0]
    assert node["metadata"] == {"embedding_dimensions": 0}


def test_import_uses_embedding_model_as_source():
    result = import_foundation_embedding({"embedding_model": "esm2", "embedding": [0.1]})
    node = _embedding_nodes(_nodes(result))[0]
    assert node["source"] == "esm2"


def test_import_falls_back_to_model_alias():
    result = import_foundation_embedding({"model": "protbert", "embedding": [0.1]})
    node = _embedding_nodes(_nodes(result))[0]
    assert node["source"] == "protbert"


def test_import_prefers_embedding_model_over_model():
    result = import_foundation_embedding({"embedding_model": "esm2", "model": "other", "embedding": [0.1]})
    node = _embedding_nodes(_nodes(result))[0]
    assert node["source"] == "esm2"


def test_import_empty_embedding_model_falls_back_to_model():
    result = import_foundation_embedding({"embedding_model": "", "model": "other", "embedding": [0.1]})
    node = _embedding_nodes(_nodes(result))[0]
    assert node["source"] == "other"


def test_import_embedding_ref_becomes_reference_without_dimensions():
    result = import_foundation_embedding({"embedding_ref": "hf://model/vec"})
    nodes = _nodes(result)
    assert len(nodes) == 1
    node = nodes[0]
    assert node["source"] == "foundation"
    assert node["reference"] == "hf://model/vec"
    assert node["metadata"] == {}


def test_import_non_string_embedding_ref_is_stringified():
    result = import_foundation_embedding({"embedding_ref": 42})
    node = _embedding_nodes(_nodes(result))[0]
    assert node["reference"] == "42"


def test_import_embedding_and_ref_together():
    result = import_foundation_embedding({"embedding": [0.1, 0.2], "embedding_ref": "hf://x"})
    node = _embedding_nodes(_nodes(result))[0]
    assert node["reference"] == "hf://x"
    assert node["metadata"] == {"embedding_dimensions": 2}


def test_import_creates_protein_and_sequence_nodes():
    result = import_foundation_embedding({"protein": "P12345", "sequence": "ACDEFG", "embedding": [0.1]})
    nodes = _nodes(result)
    assert len(nodes) == 3
    protein = _protein_nodes(nodes)[0]
    sequence = _sequence_nodes(nodes)[0]
    assert protein["identifier"] == "P12345"
    assert sequence["sequence"] == "ACDEFG"


def test_import_stringifies_non_string_identifiers():
    result = import_foundation_embedding({"protein": 12345, "sequence": 67890, "embedding": [0.1]})
    nodes = _nodes(result)
    assert _protein_nodes(nodes)[0]["identifier"] == "12345"
    assert _sequence_nodes(nodes)[0]["sequence"] == "67890"


def test_import_skips_falsy_protein_and_sequence():
    result = import_foundation_embedding({"protein": "", "sequence": "", "embedding": [0.1]})
    nodes = _nodes(result)
    assert len(nodes) == 1
    assert _protein_nodes(nodes) == []
    assert _sequence_nodes(nodes) == []


def test_import_provider_only_attaches_to_embedding_metadata():
    result = import_foundation_embedding(
        {
            "protein": "P12345",
            "sequence": "ACDEFG",
            "embedding": [0.5, 0.25, 0.125],
            "provider": "local",
        }
    )
    nodes = _nodes(result)
    assert len(nodes) == 3

    for node in _protein_nodes(nodes) + _sequence_nodes(nodes):
        assert "provider" not in node["metadata"]
        assert node["metadata"] == {}

    embedding = _embedding_nodes(nodes)[0]
    assert embedding["metadata"] == {"provider": "local", "embedding_dimensions": 3}


def test_import_does_not_leak_provider_into_payload_metadata():
    result = import_foundation_embedding(
        {
            "protein": "P12345",
            "sequence": "ACDEFG",
            "embedding": [0.5, 0.25],
            "provider": "local",
            "metadata": {"lab": "acme"},
        }
    )
    nodes = _nodes(result)
    assert len(nodes) == 3

    for node in _protein_nodes(nodes) + _sequence_nodes(nodes):
        assert node["metadata"] == {"lab": "acme"}

    embedding = _embedding_nodes(nodes)[0]
    assert embedding["metadata"]["provider"] == "local"
    assert embedding["metadata"]["lab"] == "acme"
    assert embedding["metadata"]["embedding_dimensions"] == 2


def test_import_null_provider_is_not_recorded():
    result = import_foundation_embedding({"provider": None, "embedding": [0.1]})
    node = _embedding_nodes(_nodes(result))[0]
    assert node["metadata"] == {"embedding_dimensions": 1}


def test_import_external_ref_is_attached_to_every_node():
    result = import_foundation_embedding(
        {
            "protein": "P12345",
            "sequence": "ACDEFG",
            "embedding": [0.1],
            "external_ref": "uniprot:P12345",
        }
    )
    nodes = _nodes(result)
    assert len(nodes) == 3
    for node in nodes:
        assert node["metadata"]["external_ref"] == "uniprot:P12345"


def test_import_payload_external_ref_overrides_metadata_external_ref():
    result = import_foundation_embedding(
        {
            "embedding": [0.1],
            "metadata": {"external_ref": "stale"},
            "external_ref": "fresh",
        }
    )
    node = _embedding_nodes(_nodes(result))[0]
    assert node["metadata"]["external_ref"] == "fresh"


def test_import_preserves_payload_metadata():
    result = import_foundation_embedding(
        {"embedding": [0.1], "metadata": {"lab": "acme", "batch": 7}}
    )
    node = _embedding_nodes(_nodes(result))[0]
    assert node["metadata"] == {"lab": "acme", "batch": 7, "embedding_dimensions": 1}


def test_import_missing_metadata_defaults_to_empty_mapping():
    result = import_foundation_embedding({"embedding": [0.1], "metadata": None})
    node = _embedding_nodes(_nodes(result))[0]
    assert node["metadata"] == {"embedding_dimensions": 1}


def test_import_emits_evidence_score_nodes_in_payload_order():
    result = import_foundation_embedding(
        {
            "embedding": [0.1],
            "model_structure_confidence": 0.9,
            "embedding_score": 0.25,
        }
    )
    scores = _score_nodes(_nodes(result))
    assert [score["score_type"] for score in scores] == ["model_structure_confidence", "embedding_score"]
    assert [score["value"] for score in scores] == [0.9, 0.25]


def test_import_coerces_integer_scores_to_float():
    result = import_foundation_embedding({"embedding": [0.1], "embedding_score": 1})
    score = _score_nodes(_nodes(result))[0]
    assert score["value"] == 1.0
    assert isinstance(score["value"], float)


def test_import_full_payload_structure():
    result = import_foundation_embedding(
        {
            "protein": "P12345",
            "sequence": "ACDEFG",
            "embedding": [1, 0, -1],
            "embedding_model": "esm2",
            "provider": "local",
            "model_structure_confidence": 0.9,
            "embedding_score": 0.25,
            "metadata": {"lab": "acme"},
            "external_ref": "uniprot:P12345",
        }
    )
    assert result["extension"] == "protein_evidence"
    assert result["semantic_role"] == "metadata_only"

    nodes = _nodes(result)
    assert len(nodes) == 5

    protein = _protein_nodes(nodes)[0]
    assert protein["identifier"] == "P12345"
    assert protein["metadata"] == {"lab": "acme", "external_ref": "uniprot:P12345"}

    sequence = _sequence_nodes(nodes)[0]
    assert sequence["sequence"] == "ACDEFG"
    assert sequence["metadata"] == {"lab": "acme", "external_ref": "uniprot:P12345"}

    embedding = _embedding_nodes(nodes)[0]
    assert embedding["source"] == "esm2"
    assert embedding["reference"] is None
    assert embedding["metadata"] == {
        "lab": "acme",
        "external_ref": "uniprot:P12345",
        "provider": "local",
        "embedding_dimensions": 3,
    }

    assert len(_score_nodes(nodes)) == 2


def test_import_result_is_json_serializable():
    result = import_foundation_embedding(
        {
            "protein": "P12345",
            "sequence": "ACDEFG",
            "embedding": [0.1, 0.2],
            "embedding_ref": "hf://model/vec",
            "provider": "local",
            "embedding_score": 0.5,
            "metadata": {"lab": "acme"},
        }
    )
    assert json.loads(json.dumps(result)) == result


def test_import_never_emits_forbidden_semantic_keys():
    result = import_foundation_embedding(
        {
            "protein": "P12345",
            "sequence": "ACDEFG",
            "embedding": [0.1, 0.2],
            "provider": "local",
            "metadata": {"lab": "acme"},
        }
    )
    emitted = set(_collect_keys(result))
    assert not emitted.intersection(_FORBIDDEN_KEYS)


def test_import_does_not_mutate_input_payload():
    payload = {
        "protein": "P12345",
        "sequence": "ACDEFG",
        "embedding": [0.1, 0.2],
        "provider": "local",
        "metadata": {"lab": "acme"},
        "external_ref": "uniprot:P12345",
    }
    snapshot = copy.deepcopy(payload)
    import_foundation_embedding(payload)
    assert payload == snapshot


def test_import_does_not_share_metadata_between_nodes():
    result = import_foundation_embedding(
        {"protein": "P1", "sequence": "AC", "embedding": [0.1], "metadata": {"lab": "acme"}}
    )
    nodes = _nodes(result)
    protein = _protein_nodes(nodes)[0]
    embedding = _embedding_nodes(nodes)[0]
    protein["metadata"]["injected"] = True
    assert "injected" not in embedding["metadata"]


def test_import_is_deterministic():
    payload = {"protein": "P1", "embedding": [0.1], "provider": "local", "embedding_score": 0.5}
    assert import_foundation_embedding(payload) == import_foundation_embedding(payload)


@pytest.mark.parametrize("forbidden_key", sorted(_FORBIDDEN_KEYS))
def test_import_rejects_forbidden_semantic_keys(forbidden_key):
    with pytest.raises(FoundationBridgeValidationError, match="rejects semantic operations"):
        import_foundation_embedding({"embedding": [0.1], forbidden_key: "x"})


def test_import_rejects_unknown_fields():
    with pytest.raises(FoundationBridgeValidationError, match="Unsupported foundation metadata fields"):
        import_foundation_embedding({"embedding": [0.1], "mystery": 1})


def test_import_rejects_payload_without_embedding_source():
    with pytest.raises(FoundationBridgeValidationError, match="requires embedding or embedding_ref"):
        import_foundation_embedding({"protein": "P12345"})


@pytest.mark.parametrize("score", [1.5, -0.1, "0.9", True])
def test_import_rejects_out_of_range_scores(score):
    with pytest.raises(FoundationBridgeValidationError, match="must be a number between 0.0 and 1.0"):
        import_foundation_embedding({"embedding": [0.1], "model_structure_confidence": score})


# ---------------------------------------------------------------------------
# export_foundation_adapter_contract
# ---------------------------------------------------------------------------


def test_export_default_contract():
    contract = export_foundation_adapter_contract()
    assert contract["adapter"] == "protein_foundation"
    assert contract["extension"] == "protein_evidence"
    assert contract["mode"] == "syntax_interop"
    assert contract["semantic_role"] == "metadata_only"


def test_export_contract_lists_allowed_operations():
    contract = export_foundation_adapter_contract()
    assert contract["allowed_operations"] == [
        "evidence_annotation",
        "structural_metadata_attachment",
        "external_reference_linking",
    ]


def test_export_contract_lists_rejected_operations():
    contract = export_foundation_adapter_contract()
    assert contract["rejected_operations"] == [
        "inferred_causal_claims",
        "semantic_completion",
        "rule_synthesis_from_embeddings",
        "score_promotion_to_truth_support",
    ]


def test_export_contract_lists_canonical_nodes():
    contract = export_foundation_adapter_contract()
    assert contract["canonical_nodes"] == [
        "ProteinNode",
        "SequenceNode",
        "EmbeddingReferenceNode",
        "EvidenceScoreNode",
    ]


def test_export_contract_provider_override():
    assert export_foundation_adapter_contract("local")["adapter"] == "local"


def test_export_contract_empty_provider_falls_back_to_default():
    assert export_foundation_adapter_contract("")["adapter"] == "protein_foundation"


def test_export_contract_has_no_overlap_between_allowed_and_rejected():
    contract = export_foundation_adapter_contract()
    assert not set(contract["allowed_operations"]).intersection(contract["rejected_operations"])


def test_export_contract_is_json_serializable():
    contract = export_foundation_adapter_contract("local")
    assert json.loads(json.dumps(contract)) == contract


def test_export_contract_returns_independent_copies():
    first = export_foundation_adapter_contract("local")
    first["allowed_operations"].append("mutated")
    first["canonical_nodes"].append("MutatedNode")
    second = export_foundation_adapter_contract("local")
    assert "mutated" not in second["allowed_operations"]
    assert "MutatedNode" not in second["canonical_nodes"]


def test_export_contract_is_deterministic():
    assert export_foundation_adapter_contract("local") == export_foundation_adapter_contract("local")


# ---------------------------------------------------------------------------
# cross-cutting bridge invariants
# ---------------------------------------------------------------------------


def test_bridge_error_is_a_value_error():
    assert issubclass(FoundationBridgeValidationError, ValueError)
    with pytest.raises(ValueError):
        validate_foundation_payload(None)


def test_validated_payloads_import_without_error():
    payloads = [
        {"embedding": [0.1]},
        {"embedding_ref": "hf://model/vec"},
        {"protein": "P1", "sequence": "AC", "embedding": [0.1, 0.2], "provider": "local"},
    ]
    for payload in payloads:
        assert validate_foundation_payload(payload) is True
        result = import_foundation_embedding(payload)
        assert result["semantic_role"] == "metadata_only"
        assert result["nodes"]
