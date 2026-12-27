#!/usr/bin/env python3
"""Unit tests for geneforgelang.eig.compiler."""

from __future__ import annotations

import dataclasses
import json

import pytest

from geneforgelang.eig.compiler import (
    CrossScaleCompilation,
    CrossScaleCompiler,
    EvidenceGraphCompiler,
)
from geneforgelang.eig.ir import BiologicalScale, RelationType


# The canonical scale ladder used by CrossScaleCompiler (index == depth).
SCALE_ORDER = (
    BiologicalScale.VARIANT,
    BiologicalScale.GENE,
    BiologicalScale.TRANSCRIPT,
    BiologicalScale.PROTEIN,
    BiologicalScale.DOMAIN,
    BiologicalScale.PATHWAY,
    BiologicalScale.CELL,
    BiologicalScale.TISSUE,
    BiologicalScale.PHENOTYPE,
    BiologicalScale.DISEASE,
)

CONFIDENCE_FLOOR = 0.05
STEP_DECAY = 0.1


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


def _program(**overrides):
    program = {"entity": "BRCA1", "perturbations": ["knockout"]}
    program.update(overrides)
    return program


def _node_ids(graph):
    return {node.id for node in graph.nodes}


def _known_ids(graph):
    """Every identifier an edge may legally reference."""
    ids = _node_ids(graph)
    ids.update(perturbation.id for perturbation in graph.perturbations)
    return ids


def _perturbs_edges(graph):
    return [edge for edge in graph.edges if edge.relation is RelationType.PERTURBS]


def _expected_confidence(distance: int) -> float:
    return max(CONFIDENCE_FLOOR, 1.0 - STEP_DECAY * distance)


# ---------------------------------------------------------------------------
# CrossScaleCompiler
# ---------------------------------------------------------------------------


def test_cross_scale_order_matches_compiler_ladder():
    assert SCALE_ORDER == CrossScaleCompiler._order


def test_cross_scale_forward_route_is_ordered_and_complete():
    result = CrossScaleCompiler().compile(BiologicalScale.GENE, BiologicalScale.PHENOTYPE)

    assert result.source_scale is BiologicalScale.GENE
    assert result.target_scale is BiologicalScale.PHENOTYPE
    assert result.steps[0] is BiologicalScale.GENE
    assert result.steps[-1] is BiologicalScale.PHENOTYPE
    assert len(result.steps) == 8
    assert isinstance(result.steps, tuple)


def test_cross_scale_reverse_route_is_reversed():
    result = CrossScaleCompiler().compile(BiologicalScale.PHENOTYPE, BiologicalScale.VARIANT)

    assert result.steps[0] is BiologicalScale.PHENOTYPE
    assert result.steps[-1] is BiologicalScale.VARIANT
    assert len(result.steps) == 9
    assert tuple(reversed(result.steps)) == tuple(
        CrossScaleCompiler().compile(BiologicalScale.VARIANT, BiologicalScale.PHENOTYPE).steps
    )


def test_cross_scale_same_scale_yields_single_step_and_full_confidence():
    result = CrossScaleCompiler().compile(BiologicalScale.PROTEIN, BiologicalScale.PROTEIN)

    assert result.steps == (BiologicalScale.PROTEIN,)
    assert result.confidence == pytest.approx(1.0)


def test_cross_scale_accepts_string_scale_names():
    from_enum = CrossScaleCompiler().compile(BiologicalScale.GENE, BiologicalScale.PROTEIN)
    from_str = CrossScaleCompiler().compile("gene", "protein")

    assert from_str == from_enum
    assert from_str.source_scale is BiologicalScale.GENE
    assert from_str.target_scale is BiologicalScale.PROTEIN


def test_cross_scale_convenience_helpers_mirror_compile():
    compiler = CrossScaleCompiler()

    forward = compiler.variant_to_phenotype()
    backward = compiler.phenotype_to_variant()

    assert forward.steps == compiler.compile(BiologicalScale.VARIANT, BiologicalScale.PHENOTYPE).steps
    assert backward.steps == compiler.compile(BiologicalScale.PHENOTYPE, BiologicalScale.VARIANT).steps
    assert forward.confidence == pytest.approx(0.2)
    assert backward.confidence == pytest.approx(0.2)


def test_cross_scale_confidence_decreases_with_distance_and_is_floored():
    compiler = CrossScaleCompiler()

    results = {}
    for source_index, source in enumerate(SCALE_ORDER):
        for target_index, target in enumerate(SCALE_ORDER):
            result = compiler.compile(source, target)
            distance = abs(target_index - source_index)
            results[(source, target)] = result
            assert result.confidence == pytest.approx(_expected_confidence(distance))
            assert result.confidence >= CONFIDENCE_FLOOR
            assert 0.0 <= result.confidence <= 1.0

    # Confidence strictly decreases as the route gets longer.
    chain = [compiler.compile(BiologicalScale.VARIANT, scale).confidence for scale in SCALE_ORDER]
    assert chain == sorted(chain, reverse=True)
    assert len(set(chain)) == len(chain)

    # The farthest reachable pair (VARIANT -> DISEASE, 9 hops) is the minimum.
    far = compiler.compile(BiologicalScale.VARIANT, BiologicalScale.DISEASE)
    near = compiler.compile(BiologicalScale.VARIANT, BiologicalScale.GENE)
    assert far.confidence < near.confidence
    assert far.confidence == pytest.approx(0.1)
    assert min(item.confidence for item in results.values()) == pytest.approx(0.1)

    # The floor is a hard clamp: nothing ever drops below it.
    assert all(item.confidence >= CONFIDENCE_FLOOR for item in results.values())
    assert _expected_confidence(20) == CONFIDENCE_FLOOR


def test_cross_scale_route_length_equals_step_count():
    compiler = CrossScaleCompiler()

    for source in SCALE_ORDER:
        for target in SCALE_ORDER:
            result = compiler.compile(source, target)
            distance = abs(SCALE_ORDER.index(source) - SCALE_ORDER.index(target))
            assert len(result.steps) == distance + 1
            assert result.steps[0] is source
            assert result.steps[-1] is target


def test_cross_scale_compilation_is_immutable():
    result = CrossScaleCompiler().compile(BiologicalScale.GENE, BiologicalScale.PROTEIN)

    assert dataclasses.is_dataclass(result)
    with pytest.raises(dataclasses.FrozenInstanceError):
        result.confidence = 0.0


# ---------------------------------------------------------------------------
# EvidenceGraphCompiler
# ---------------------------------------------------------------------------


def test_evidence_graph_root_node_is_derived_from_entity():
    graph = EvidenceGraphCompiler().compile(_program())

    assert len(graph.nodes) == 1
    root = graph.nodes[0]
    assert root.id == "gene:BRCA1"
    assert root.label == "BRCA1"
    assert root.scale is BiologicalScale.GENE
    assert root.namespace == "HGNC"


def test_evidence_graph_metadata_records_compiler_and_exports():
    graph = EvidenceGraphCompiler().compile(_program())

    assert graph.metadata["compiler"] == "EvidenceGraphCompiler"
    assert graph.metadata["exportable_to"] == ("PharmaOracle", "Neurodiagnoses")


def test_evidence_graph_perturbation_produces_perturbs_edge_to_root():
    graph = EvidenceGraphCompiler().compile(_program())

    assert len(graph.perturbations) == 1
    perturbation = graph.perturbations[0]

    edges = _perturbs_edges(graph)
    assert len(edges) == 1
    edge = edges[0]
    assert edge.source == perturbation.id
    assert edge.target == "gene:BRCA1"
    assert edge.relation is RelationType.PERTURBS
    assert edge.id == f"edge:{perturbation.id}:perturbs:gene:BRCA1"


def test_evidence_graph_edge_confidence_and_uncertainty_are_complementary():
    graph = EvidenceGraphCompiler().compile(_program(perturbations=["knockout", "missense"]))

    edges = _perturbs_edges(graph)
    assert len(edges) == 2
    assert len({edge.id for edge in edges}) == 2

    for edge in edges:
        assert 0.0 <= edge.confidence <= 1.0
        assert edge.uncertainty == pytest.approx(round(1.0 - edge.confidence, 6))
        assert edge.confidence + edge.uncertainty == pytest.approx(1.0, abs=1e-6)


def test_evidence_graph_edges_only_reference_known_identifiers():
    graph = EvidenceGraphCompiler().compile(
        _program(perturbations=["knockout", "splice"], infer="downstream effects")
    )

    known = _known_ids(graph)
    assert known
    for edge in graph.edges:
        assert edge.source in known
        assert edge.target in known
        assert edge.evidence
        assert set(edge.evidence).issubset({item.id for item in graph.evidence})


def test_evidence_graph_node_ids_are_unique():
    graph = EvidenceGraphCompiler().compile(
        _program(perturbations=["knockout", "missense", "cnv"], infer="downstream")
    )

    ids = [node.id for node in graph.nodes]
    assert len(ids) == len(set(ids))


def test_evidence_graph_without_perturbations_has_no_perturbs_edges():
    graph = EvidenceGraphCompiler().compile({"entity": "TP53"})

    assert graph.perturbations == () or len(graph.perturbations) == 0
    assert _perturbs_edges(graph) == []
    assert graph.nodes[0].id == "gene:TP53"


def test_evidence_graph_defaults_entity_to_unknown():
    graph = EvidenceGraphCompiler().compile({})

    assert graph.nodes[0].id == "gene:unknown"
    assert graph.nodes[0].label == "unknown"


def test_evidence_graph_accepts_gene_key_as_entity_alias():
    graph = EvidenceGraphCompiler().compile({"gene": "EGFR"})

    assert graph.nodes[0].id == "gene:EGFR"
    assert graph.nodes[0].label == "EGFR"


def test_evidence_graph_downstream_inference_adds_pathway_and_phenotype_nodes():
    compiler = EvidenceGraphCompiler()
    without = compiler.compile(_program())
    with_downstream = compiler.compile(_program(infer="downstream effects"))

    assert len(with_downstream.nodes) == len(without.nodes) + 2
    assert len(with_downstream.evidence) > len(without.evidence)

    by_id = {node.id: node for node in with_downstream.nodes}
    assert "pathway:BRCA1:downstream" in by_id
    assert "phenotype:BRCA1:downstream_effects" in by_id
    assert by_id["pathway:BRCA1:downstream"].scale is BiologicalScale.PATHWAY
    assert by_id["phenotype:BRCA1:downstream_effects"].scale is BiologicalScale.PHENOTYPE


def test_evidence_graph_without_downstream_keyword_omits_downstream_nodes():
    graph = EvidenceGraphCompiler().compile(_program(infer="expression changes"))

    assert not any(":downstream" in node.id for node in graph.nodes)


def test_evidence_graph_interactions_create_referenced_entity():
    graph = EvidenceGraphCompiler().compile(_program(interacts_with="binder TP53"))

    assert len(graph.nodes) > 1
    assert any("TP53" in str(node.id) or "TP53" in str(node.label) for node in graph.nodes)


def test_evidence_graph_export_returns_serializable_dict():
    exported = EvidenceGraphCompiler().export_evidence_graph(_program())

    assert isinstance(exported, dict)
    assert exported
    assert "BRCA1" in json.dumps(exported)


def test_evidence_graph_compiler_is_reusable_across_programs():
    compiler = EvidenceGraphCompiler()

    first = compiler.compile(_program(entity="BRCA1"))
    second = compiler.compile(_program(entity="EGFR"))

    assert first.nodes[0].id == "gene:BRCA1"
    assert second.nodes[0].id == "gene:EGFR"
    assert compiler.capability_provider is None
    assert isinstance(compiler.scale_compiler, CrossScaleCompiler)


def test_evidence_graph_compilation_result_is_an_evidence_graph():
    graph = EvidenceGraphCompiler().compile(_program())

    assert isinstance(graph.evidence, (list, tuple))
    assert isinstance(graph.edges, (list, tuple))
    assert isinstance(graph.perturbations, (list, tuple))
    assert isinstance(graph.metadata, dict)
    assert not isinstance(graph, CrossScaleCompilation)
