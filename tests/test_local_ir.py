#!/usr/bin/env python3
"""Unit tests for geneforgelang.eig.ir (Evidence Graph IR)."""

from __future__ import annotations

from dataclasses import FrozenInstanceError

import pytest

from geneforgelang.eig.ir import (
    BiologicalConstraint,
    BiologicalEntity,
    BiologicalEvidence,
    BiologicalHypothesis,
    BiologicalPerturbation,
    BiologicalRelation,
    BiologicalScale,
    EvidenceGraph,
    RelationType,
    _serialize,
    _stable_id,
    _validate_probability,
)


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


def make_entity(entity_id: str = "gene:TP53", label: str = "TP53") -> BiologicalEntity:
    return BiologicalEntity(
        id=entity_id,
        label=label,
        scale=BiologicalScale.GENE,
        identifiers={"entrez": "7157"},
        attributes={"chromosome": "17"},
    )


def make_relation(relation_id: str = "rel:1") -> BiologicalRelation:
    return BiologicalRelation(
        id=relation_id,
        source="gene:TP53",
        target="protein:p53",
        relation=RelationType.ENCodes if False else RelationType.ENCODES,
        confidence=0.9,
        evidence=("ev:1",),
        uncertainty=0.05,
        attributes={"tissue": "liver"},
    )


# ---------------------------------------------------------------------------
# enums
# ---------------------------------------------------------------------------


def test_biological_scale_values_and_str_mixin():
    assert BiologicalScale.VARIANT.value == "variant"
    assert BiologicalScale.GENE == "gene"
    assert BiologicalScale.PHENOTYPE.value == "phenotype"
    assert isinstance(BiologicalScale.CELL, str)
    assert len(BiologicalScale) == 10


def test_relation_type_values():
    assert RelationType.BINDS.value == "binds"
    assert RelationType.INTERACTS_WITH.value == "interacts_with"
    assert RelationType.COMPILES_TO.value == "compiles_to"
    assert len(RelationType) == 17


# ---------------------------------------------------------------------------
# probability validation
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("value", [0.0, 0.5, 1.0])
def test_validate_probability_accepts_bounds(value):
    assert _validate_probability(value, "test label") is None


@pytest.mark.parametrize("value", [-0.0001, 1.0001, -1.0, 2.0])
def test_validate_probability_rejects_out_of_range(value):
    with pytest.raises(ValueError) as excinfo:
        _validate_probability(value, "test label")
    assert str(excinfo.value) == "test label must be in [0, 1]"


# ---------------------------------------------------------------------------
# BiologicalEvidence
# ---------------------------------------------------------------------------


def test_evidence_defaults_and_fields():
    evidence = BiologicalEvidence(
        id="ev:1", claim="TP53 binds p21", source="PMID:1", confidence=0.8
    )
    assert evidence.method == "unspecified"
    assert evidence.counter_evidence == ()
    assert evidence.provenance == {}
    assert evidence.confidence == 0.8


def test_evidence_rejects_invalid_confidence():
    with pytest.raises(ValueError, match="evidence confidence must be in \\[0, 1\\]"):
        BiologicalEvidence(id="ev:1", claim="c", source="s", confidence=1.5)


def test_evidence_is_frozen():
    evidence = BiologicalEvidence(id="ev:1", claim="c", source="s", confidence=0.5)
    with pytest.raises(FrozenInstanceError):
        evidence.claim = "other"  # type: ignore[misc]


def test_evidence_mutable_defaults_are_not_shared():
    a = BiologicalEvidence(id="ev:a", claim="c", source="s", confidence=0.5)
    b = BiologicalEvidence(id="ev:b", claim="c", source="s", confidence=0.5)
    a.provenance["key"] = "value"
    assert b.provenance == {}


# ---------------------------------------------------------------------------
# BiologicalEntity
# ---------------------------------------------------------------------------


def test_entity_defaults():
    entity = BiologicalEntity(id="gene:TP53", label="TP53", scale=BiologicalScale.GENE)
    assert entity.namespace == "gfl"
    assert entity.identifiers == {}
    assert entity.attributes == {}


def test_entity_keeps_supplied_mappings():
    entity = make_entity()
    assert entity.identifiers == {"entrez": "7157"}
    assert entity.attributes == {"chromosome": "17"}
    assert entity.scale is BiologicalScale.GENE


# ---------------------------------------------------------------------------
# BiologicalRelation
# ---------------------------------------------------------------------------


def test_relation_defaults():
    relation = BiologicalRelation(
        id="rel:1",
        source="a",
        target="b",
        relation=RelationType.BINDS,
        confidence=0.7,
    )
    assert relation.evidence == ()
    assert relation.uncertainty == 0.0
    assert relation.attributes == {}


@pytest.mark.parametrize(
    "kwargs",
    [
        {"confidence": -0.1},
        {"confidence": 1.2},
        {"uncertainty": -0.1},
        {"uncertainty": 1.2},
    ],
)
def test_relation_rejects_invalid_probabilities(kwargs):
    payload = {
        "id": "rel:1",
        "source": "a",
        "target": "b",
        "relation": RelationType.BINDS,
        "confidence": 0.5,
    }
    payload.update(kwargs)
    label = "relation confidence" if "confidence" in kwargs else "relation uncertainty"
    with pytest.raises(ValueError, match=f"{label} must be in \\[0, 1\\]"):
        BiologicalRelation(**payload)  # type: ignore[arg-type]


# ---------------------------------------------------------------------------
# BiologicalConstraint / Hypothesis / Perturbation
# ---------------------------------------------------------------------------


def test_constraint_defaults():
    constraint = BiologicalConstraint(id="c:1", claim="no overlap", scope=("gene:TP53",))
    assert constraint.scale is None
    assert constraint.confidence == 1.0
    assert constraint.evidence == ()
    assert constraint.hard is False


def test_constraint_validates_confidence():
    with pytest.raises(ValueError, match="constraint confidence"):
        BiologicalConstraint(id="c:1", claim="x", scope=(), confidence=2.0)


def test_hypothesis_validates_confidence_and_defaults():
    hypothesis = BiologicalHypothesis(id="h:1", claim="x", confidence=0.4)
    assert hypothesis.evidence == ()
    assert hypothesis.counter_evidence == ()
    assert hypothesis.inferred_entities == ()
    with pytest.raises(ValueError, match="hypothesis confidence"):
        BiologicalHypothesis(id="h:2", claim="x", confidence=-0.5)


def test_perturbation_defaults():
    perturbation = BiologicalPerturbation(
        id="p:1", target="gene:TP53", perturbation_type="knockout", description="ko"
    )
    assert perturbation.parameters == {}
    assert perturbation.evidence == ()


# ---------------------------------------------------------------------------
# _stable_id
# ---------------------------------------------------------------------------


def test_stable_id_normalizes_non_alphanumeric():
    assert _stable_id("hypothesis", "TP53 binds p21!") == "hypothesis:tp53_binds_p21"


def test_stable_id_strips_leading_and_trailing_separators():
    assert _stable_id("hypothesis", "  !!!hello!!!  ") == "hypothesis:hello"


def test_stable_id_falls_back_to_unknown_for_empty_value():
    assert _stable_id("hypothesis", "") == "hypothesis:unknown"
    assert _stable_id("hypothesis", "___") == "hypothesis:unknown"


def test_stable_id_truncates_to_80_characters():
    value = "a" * 200
    result = _stable_id("hypothesis", value)
    assert result == "hypothesis:" + "a" * 80
    assert len(result) == len("hypothesis:") + 80


def test_stable_id_is_deterministic():
    assert _stable_id("h", "Same Claim") == _stable_id("h", "Same Claim")


# ---------------------------------------------------------------------------
# _serialize
# ---------------------------------------------------------------------------


def test_serialize_converts_enums_and_adds_semantic_type():
    entity = make_entity()
    payload = _serialize(entity)
    assert payload["semantic_type"] == "BiologicalEntity"
    assert payload["scale"] == "gene"
    assert payload["id"] == "gene:TP53"
    assert payload["identifiers"] == {"entrez": "7157"}


def test_serialize_relation_enum_fields():
    payload = _serialize(make_relation())
    assert payload["semantic_type"] == "BiologicalRelation"
    assert payload["relation"] == "encodes"
    assert payload["evidence"] == ("ev:1",)


def test_serialize_rejects_non_dataclass():
    with pytest.raises(TypeError, match="expected dataclass instance"):
        _serialize({"id": "x"})  # type: ignore[arg-type]
    with pytest.raises(TypeError, match="expected dataclass instance"):
        _serialize("text")  # type: ignore[arg-type]


def test_serialize_rejects_dataclass_type_not_instance():
    with pytest.raises(TypeError, match="expected dataclass instance"):
        _serialize(BiologicalEntity)  # type: ignore[arg-type]


def test_serialize_does_not_alias_mutable_fields():
    entity = make_entity()
    payload = _serialize(entity)
    payload["attributes"]["chromosome"] = "mutated"
    assert entity.attributes == {"chromosome": "17"}


# ---------------------------------------------------------------------------
# EvidenceGraph
# ---------------------------------------------------------------------------


def test_evidence_graph_defaults_are_independent():
    graph_a = EvidenceGraph()
    graph_b = EvidenceGraph()
    graph_a.nodes.append(make_entity())
    graph_a.uncertainty["x"] = 0.5
    assert graph_b.nodes == []
    assert graph_b.uncertainty == {}
    assert graph_b.metadata == {}


def test_add_evidence_first_claim_generates_stable_id_and_uncertainty():
    graph = EvidenceGraph()
    hypothesis = graph.add_evidence_first_claim(
        claim="TP53 regulates p21",
        confidence=0.75,
        evidence=("ev:1", "ev:2"),
    )
    assert hypothesis.id == "hypothesis:tp53_regulates_p21"
    assert hypothesis.claim == "TP53 regulates p21"
    assert hypothesis.confidence == 0.75
    assert hypothesis.evidence == ("ev:1", "ev:2")
    assert hypothesis.counter_evidence == ()
    assert hypothesis.inferred_entities == ()
    assert graph.hypotheses == [hypothesis]
    assert graph.uncertainty == {"hypothesis:tp53_regulates_p21": 0.25}


def test_add_evidence_first_claim_rounds_uncertainty():
    graph = EvidenceGraph()
    hypothesis = graph.add_evidence_first_claim(
        claim="c", confidence=0.3333333, evidence=()
    )
    assert graph.uncertainty[hypothesis.id] == 0.666667


def test_add_evidence_first_claim_extreme_confidences():
    graph = EvidenceGraph()
    high = graph.add_evidence_first_claim(claim="c1", confidence=1.0, evidence=())
    low = graph.add_evidence_first_claim(claim="c2", confidence=0.0, evidence=())
    assert graph.uncertainty[high.id] == 0.0
    assert graph.uncertainty[low.id] == 1.0


def test_add_evidence_first_claim_honours_explicit_id():
    graph = EvidenceGraph()
    hypothesis = graph.add_evidence_first_claim(
        claim="c",
        confidence=0.6,
        evidence=("ev:1",),
        counter_evidence=("ev:2",),
        inferred_entities=("gene:MDM2",),
        hypothesis_id="h:custom",
    )
    assert hypothesis.id == "h:custom"
    assert hypothesis.counter_evidence == ("ev:2",)
    assert hypothesis.inferred_entities == ("gene:MDM2",)
    assert graph.uncertainty == {"h:custom": 0.4}


def test_add_evidence_first_claim_rejects_invalid_confidence():
    graph = EvidenceGraph()
    with pytest.raises(ValueError, match="hypothesis confidence"):
        graph.add_evidence_first_claim(claim="c", confidence=1.5, evidence=())
    assert graph.hypotheses == []
    assert graph.uncertainty == {}


def test_add_evidence_first_claim_appends_multiple_hypotheses():
    graph = EvidenceGraph()
    first = graph.add_evidence_first_claim(claim="Same Claim", confidence=0.5, evidence=())
    second = graph.add_evidence_first_claim(claim="Same Claim", confidence=0.9, evidence=())
    assert first.id == second.id
    assert len(graph.hypotheses) == 2
    assert graph.uncertainty == {first.id: 0.1}


def test_to_dict_shape_and_version():
    graph = EvidenceGraph()
    payload = graph.to_dict()
    assert payload["version"] == "gfl.eig.v1"
    assert payload["kind"] == "EvidenceGraph"
    assert payload["nodes"] == []
    assert payload["edges"] == []
    assert payload["evidence"] == []
    assert payload["constraints"] == []
    assert payload["hypotheses"] == []
    assert payload["perturbations"] == []
    assert payload["uncertainty"] == {}
    assert payload["metadata"] == {}


def test_to_dict_serializes_all_sections():
    graph = EvidenceGraph(
        nodes=[make_entity()],
        edges=[make_relation()],
        evidence=[
            BiologicalEvidence(
                id="ev:1", claim="c", source="PMID:1", confidence=0.9, method="co-ip"
            )
        ],
        constraints=[
            BiologicalConstraint(
                id="c:1",
                claim="scope",
                scope=("gene:TP53",),
                scale=BiologicalScale.PATHWAY,
                hard=True,
            )
        ],
        perturbations=[
            BiologicalPerturbation(
                id="p:1",
                target="gene:TP53",
                perturbation_type="knockout",
                description="ko",
                parameters={"dose": 10},
            )
        ],
        uncertainty={"h:1": 0.2},
        metadata={"source": "unit-test"},
    )
    graph.add_evidence_first_claim(claim="derived", confidence=0.8, evidence=("ev:1",))

    payload = graph.to_dict()

    assert payload["nodes"][0]["semantic_type"] == "BiologicalEntity"
    assert payload["nodes"][0]["scale"] == "gene"
    assert payload["edges"][0]["semantic_type"] == "BiologicalRelation"
    assert payload["edges"][0]["relation"] == "encodes"
    assert payload["evidence"][0]["semantic_type"] == "BiologicalEvidence"
    assert payload["evidence"][0]["method"] == "co-ip"
    assert payload["constraints"][0]["semantic_type"] == "BiologicalConstraint"
    assert payload["constraints"][0]["scale"] == "pathway"
    assert payload["constraints"][0]["hard"] is True
    assert payload["perturbations"][0]["semantic_type"] == "BiologicalPerturbation"
    assert payload["perturbations"][0]["parameters"] == {"dose": 10}
    assert payload["hypotheses"][0]["semantic_type"] == "BiologicalHypothesis"
    assert payload["hypotheses"][0]["id"] == "hypothesis:derived"
    assert payload["uncertainty"] == {"h:1": 0.2, "hypothesis:derived": 0.2}
    assert payload["metadata"] == {"source": "unit-test"}


def test_to_dict_is_json_friendly():
    import json

    graph = EvidenceGraph(nodes=[make_entity()], edges=[make_relation()])
    graph.add_evidence_first_claim(claim="json safe", confidence=0.5, evidence=())
    encoded = json.dumps(graph.to_dict(), sort_keys=True)
    assert '"kind": "EvidenceGraph"' in encoded
    assert '"scale": "gene"' in encoded


def test_graph_is_mutable_after_construction():
    graph = EvidenceGraph()
    graph.nodes.append(make_entity())
    graph.edges.append(make_relation())
    graph.evidence.append(
        BiologicalEvidence(id="ev:1", claim="c", source="s", confidence=0.5)
    )
    graph.constraints.append(
        BiologicalConstraint(id="c:1", claim="c", scope=("gene:TP53",))
    )
    graph.perturbations.append(
        BiologicalPerturbation(id="p:1", target="t", perturbation_type="x", description="d")
    )
    graph.metadata["note"] = "ok"
    assert len(graph.to_dict()["nodes"]) == 1
    assert len(graph.to_dict()["edges"]) == 1
    assert len(graph.to_dict()["evidence"]) == 1
    assert len(graph.to_dict()["constraints"]) == 1
    assert len(graph.to_dict()["perturbations"]) == 1
    assert graph.to_dict()["metadata"] == {"note": "ok"}
