#!/usr/bin/env python3
"""Unit tests for geneforgelang.core.reasoning_atlas.ReasoningAtlasCompiler."""

import pytest

from geneforgelang.core.gftypes import (
    CausalLevel,
    CausalTransitionNode,
    CellAtlasReference,
    PerturbationAtlasContract,
    PerturbationType,
    PhenotypicRelationshipType,
    ReasoningAtlasEdge,
    ReasoningAtlasGraph,
    VirtualCellPerturbationContract,
)
from geneforgelang.core.reasoning_atlas import ReasoningAtlasCompiler


# --------------------------------------------------------------------------- #
# Fixtures / helpers
# --------------------------------------------------------------------------- #

def _target(
    gene,
    pathway_focus="",
    target_cell_types=None,
    expected_phenotype="",
    causal_transition_refs=None,
):
    """Build a single perturbation_atlas target payload."""
    return {
        "gene": gene,
        "pathway_focus": pathway_focus,
        "target_cell_types": list(target_cell_types or []),
        "expected_phenotype": expected_phenotype,
        "causal_transition_refs": list(causal_transition_refs or []),
    }


def _divergence_check(evaluate=True, pairs=None, min_divergence=0.42):
    """Build a divergence_check payload (paralog opposition evaluation)."""
    return {
        "evaluate_paralog_opposition": evaluate,
        "pairs": list(pairs if pairs is not None else [["Grin2a", "Grin2b"]]),
        "min_transcriptional_divergence": min_divergence,
    }


def _swarm_policy(**overrides):
    """Build a minimal swarm reasoning policy payload."""
    policy = {"synthesis_aggregator": "bioagents_shi_swarm"}
    policy.update(overrides)
    return policy


def _default_targets():
    # NOTE: deliberately distinct pathway_focus values so that the paralog
    # opposition edge (driven by divergence_check) is the only edge produced.
    return [
        _target(
            "Grin2a",
            pathway_focus="NMDA receptor signaling",
            target_cell_types=["cortical_neuron"],
            expected_phenotype="synaptic_downscaling",
            causal_transition_refs=["CT_SYNAPTIC_PLASTICITY"],
        ),
        _target(
            "Grin2b",
            pathway_focus="GABAergic interneuron signaling",
            target_cell_types=["interneuron"],
            expected_phenotype="synaptic_upscaling",
        ),
    ]


def _atlas_dict(targets=None, divergence_check=None, swarm_policy=None, **overrides):
    """Build a canonical perturbation_atlas contract payload."""
    payload = {
        "name": "grin_paralog_atlas",
        "organism": "mouse",
        "dataset_ref": "GSE_SHI_PERTURBSEQ_2026",
        "cell_atlas_size": 120000,
        "modality": "in_vivo_perturb_seq",
        "mcp_endpoint": "mcp://bioagents_shi",
        "virtual_cell_link": "VC_SIM_GRIN_PARALOG_2026",
        "perturbation_targets": _default_targets() if targets is None else list(targets),
        "divergence_check": _divergence_check() if divergence_check is None else divergence_check,
        "swarm_policy": _swarm_policy() if swarm_policy is None else swarm_policy,
    }
    payload.update(overrides)
    return payload


def _modality_value(contract):
    """Return the raw string value of the parsed modality field."""
    return str(getattr(contract.modality, "value", contract.modality))


# --------------------------------------------------------------------------- #
# Construction / contract parsing
# --------------------------------------------------------------------------- #

def test_compiler_rejects_unsupported_input():
    for bad in (None, 42, "atlas", ["perturbation_atlas"], object()):
        with pytest.raises(TypeError):
            ReasoningAtlasCompiler(bad)


def test_compiler_accepts_contract_instance():
    contract = PerturbationAtlasContract.from_dict(_atlas_dict())
    compiler = ReasoningAtlasCompiler(contract)
    assert compiler.contract is contract
    assert isinstance(compiler.compile(), ReasoningAtlasGraph)


def test_contract_scalar_fields_parsed():
    contract = PerturbationAtlasContract.from_dict(_atlas_dict())
    assert contract.name == "grin_paralog_atlas"
    assert contract.organism == "mouse"
    assert contract.dataset_ref == "GSE_SHI_PERTURBSEQ_2026"
    assert contract.virtual_cell_link == "VC_SIM_GRIN_PARALOG_2026"
    # modality is normalised onto the AtlasModality enum (in-vivo perturb-seq)
    assert _modality_value(contract) == "in_vivo_perturb_seq"


def test_perturbation_targets_parsed():
    contract = PerturbationAtlasContract.from_dict(_atlas_dict())
    targets = contract.perturbation_targets
    assert len(targets) == 2
    assert [t.gene for t in targets] == ["Grin2a", "Grin2b"]
    assert targets[0].target_cell_types == ["cortical_neuron"]
    assert targets[0].expected_phenotype == "synaptic_downscaling"
    assert targets[0].causal_transition_refs == ["CT_SYNAPTIC_PLASTICITY"]
    assert targets[1].target_cell_types == ["interneuron"]


def test_contract_swarm_policy_parsed():
    payload = _atlas_dict()
    contract = PerturbationAtlasContract.from_dict(payload)
    policy = contract.swarm_policy
    assert policy is not None
    assert type(policy).__name__ == "SwarmReasoningPolicy"

    aggregator = getattr(policy, "synthesis_aggregator", "")
    assert isinstance(aggregator, str)
    assert aggregator.strip()

    # The aggregator must be propagated into the compiled causal evidence.
    nodes = ReasoningAtlasCompiler(payload).to_causal_nodes()
    assert nodes
    for node in nodes:
        assert any(aggregator in source for source in node.evidence_sources)


# --------------------------------------------------------------------------- #
# Graph compilation
# --------------------------------------------------------------------------- #

def test_compile_collects_unique_gene_nodes():
    graph = ReasoningAtlasCompiler(_atlas_dict()).compile()
    assert isinstance(graph, ReasoningAtlasGraph)
    assert graph.atlas_name == "grin_paralog_atlas"
    assert graph.organism == "mouse"
    assert graph.nodes == ["Grin2a", "Grin2b"]


def test_duplicate_gene_targets_collapse_to_single_node():
    targets = [
        _target("Grin2a", pathway_focus="NMDA receptor signaling"),
        _target("Grin2a", pathway_focus="calcium signaling"),
    ]
    payload = _atlas_dict(targets=targets, divergence_check=_divergence_check(evaluate=False))
    graph = ReasoningAtlasCompiler(payload).compile()
    assert graph.nodes == ["Grin2a"]


def test_compile_handles_empty_target_list():
    payload = _atlas_dict(targets=[], divergence_check=_divergence_check(evaluate=False))
    compiler = ReasoningAtlasCompiler(payload)
    graph = compiler.compile()
    assert graph.nodes == []
    assert compiler.to_causal_nodes() == []


def test_paralog_opposition_edge_is_emitted():
    graph = ReasoningAtlasCompiler(_atlas_dict()).compile()
    opposing = [
        e for e in graph.edges if e.relationship_type == PhenotypicRelationshipType.OPPOSING
    ]
    assert len(opposing) == 1
    edge = opposing[0]
    assert isinstance(edge, ReasoningAtlasEdge)
    assert edge.source_gene == "GRIN2A"
    assert edge.target_gene == "GRIN2B"
    assert edge.confidence == pytest.approx(0.95)
    assert edge.transcriptional_cosine_similarity < 0
    assert edge.transcriptional_cosine_similarity == pytest.approx(-0.42)


def test_paralog_edge_carries_literature_grounding():
    graph = ReasoningAtlasCompiler(_atlas_dict()).compile()
    assert graph.edges
    support = graph.edges[0].literature_support
    assert any("Shi et al." in entry for entry in support)
    assert any("Sun et al." in entry for entry in support)


def test_paralog_divergence_record_documents_opposition():
    graph = ReasoningAtlasCompiler(_atlas_dict()).compile()
    assert len(graph.paralog_divergences) == 1
    record = graph.paralog_divergences[0]
    assert record["pair"] == ["GRIN2A", "GRIN2B"]
    assert record["relationship"] == "opposing"
    assert record["status"] == "CONFIRMED_OPPOSITION"
    assert record["divergence_metric"] == pytest.approx(0.42)
    assert record["transcriptional_cosine_similarity"] == pytest.approx(-0.42)
    assert "GRIN2A" in record["biological_implication"]


def test_divergence_metric_is_floored_at_minimum():
    payload = _atlas_dict(divergence_check=_divergence_check(min_divergence=0.05))
    graph = ReasoningAtlasCompiler(payload).compile()
    record = graph.paralog_divergences[0]
    assert record["divergence_metric"] == pytest.approx(0.30)
    assert record["transcriptional_cosine_similarity"] == pytest.approx(-0.30)


def test_no_paralog_edges_when_evaluation_disabled():
    payload = _atlas_dict(divergence_check=_divergence_check(evaluate=False))
    graph = ReasoningAtlasCompiler(payload).compile()
    assert graph.paralog_divergences == []
    assert all(
        e.relationship_type != PhenotypicRelationshipType.OPPOSING for e in graph.edges
    )


def test_shared_pathway_targets_produce_synergistic_edge():
    # Two paralogs funneled through the same pathway focus: the compiler links
    # them as a synergistic (pathway-level) relation, not an opposing one.
    targets = [
        _target(
            "Grin2a",
            pathway_focus="NMDA receptor signaling",
            expected_phenotype="synaptic_downscaling",
        ),
        _target(
            "Grin2b",
            pathway_focus="NMDA receptor signaling",
            expected_phenotype="synaptic_upscaling",
        ),
    ]
    payload = _atlas_dict(targets=targets, divergence_check=_divergence_check(evaluate=False))
    graph = ReasoningAtlasCompiler(payload).compile()

    synergistic = [
        e for e in graph.edges if e.relationship_type == PhenotypicRelationshipType.SYNERGISTIC
    ]
    assert synergistic, f"expected a synergistic edge, got {[e.relationship_type for e in graph.edges]}"
    assert {synergistic[0].source_gene.upper(), synergistic[0].target_gene.upper()} == {
        "GRIN2A",
        "GRIN2B",
    }


def test_metadata_binds_virtual_cell_coupling():
    graph = ReasoningAtlasCompiler(_atlas_dict()).compile()
    assert isinstance(graph.metadata, dict)
    coupling = graph.metadata.get("virtual_cell_coupling")
    assert coupling is not None
    assert coupling["linked_simulation_id"] == "VC_SIM_GRIN_PARALOG_2026"
    assert coupling["status"] == "BOUND"


def test_graph_exposes_causal_transition_container():
    graph = ReasoningAtlasCompiler(_atlas_dict()).compile()
    assert isinstance(graph.causal_transitions, (list, tuple))


# --------------------------------------------------------------------------- #
# Causal transition nodes
# --------------------------------------------------------------------------- #

def test_to_causal_nodes_builds_molecular_transition_nodes():
    nodes = ReasoningAtlasCompiler(_atlas_dict()).to_causal_nodes()
    assert len(nodes) == 2
    assert all(isinstance(n, CausalTransitionNode) for n in nodes)

    first = nodes[0]
    assert first.node_id == "CAUSAL_PERTURB_GRIN2A"
    assert first.level == CausalLevel.MOLECULAR
    assert first.entity_name == "Grin2a"
    assert first.biological_state == "synaptic_downscaling"
    assert first.confidence == pytest.approx(0.92)
    assert first.incoming_edges == ["CRISPR_GUIDE_Grin2a"]
    assert first.outgoing_edges == ["CT_SYNAPTIC_PLASTICITY"]
    assert any("GSE_SHI_PERTURBSEQ_2026" in src for src in first.evidence_sources)

    assert nodes[1].node_id == "CAUSAL_PERTURB_GRIN2B"
    assert nodes[1].biological_state == "synaptic_upscaling"


def test_causal_node_state_falls_back_to_pathway_focus():
    targets = [_target("Grin2a", pathway_focus="NMDA receptor signaling")]
    payload = _atlas_dict(targets=targets, divergence_check=_divergence_check(evaluate=False))
    nodes = ReasoningAtlasCompiler(payload).to_causal_nodes()
    assert nodes[0].biological_state == "NMDA receptor signaling_dysregulation"


def test_causal_node_state_falls_back_to_transcriptomic_default():
    targets = [_target("Grin2a")]
    payload = _atlas_dict(targets=targets, divergence_check=_divergence_check(evaluate=False))
    nodes = ReasoningAtlasCompiler(payload).to_causal_nodes()
    assert nodes[0].biological_state == "transcriptomic_dysregulation"


# --------------------------------------------------------------------------- #
# Virtual cell contract derivation
# --------------------------------------------------------------------------- #

def test_virtual_cell_contract_derived_for_target():
    vc = ReasoningAtlasCompiler(_atlas_dict()).to_virtual_cell_contract("Grin2a")
    assert isinstance(vc, VirtualCellPerturbationContract)
    assert vc.simulation_id == "VC_SIM_GRIN_PARALOG_2026"
    assert vc.cell_type == "cortical_neuron"
    assert vc.target_gene_or_compound == "Grin2a"
    assert vc.perturbation_type == PerturbationType.CRISPR_KNOCKOUT
    assert vc.atlas_ref == CellAtlasReference.SHI_BRAIN_PERTURB_SEQ
    assert vc.dose_or_fold_change == pytest.approx(0.0)
    assert vc.wet_lab_clearance is True
    assert "mouse" in vc.tissue_context
    assert vc.readout.max_transcriptome_cosine_distance == pytest.approx(0.18)
    assert vc.readout.min_survival_probability == pytest.approx(0.80)


def test_virtual_cell_contract_gene_lookup_is_case_insensitive():
    vc = ReasoningAtlasCompiler(_atlas_dict()).to_virtual_cell_contract("GRIN2B")
    assert vc.target_gene_or_compound == "Grin2b"
    assert vc.cell_type == "interneuron"


def test_virtual_cell_contract_defaults_cell_type_when_unspecified():
    targets = [_target("Grin2a")]
    payload = _atlas_dict(targets=targets, divergence_check=_divergence_check(evaluate=False))
    vc = ReasoningAtlasCompiler(payload).to_virtual_cell_contract("Grin2a")
    assert vc.cell_type == "cortical_neuron"


def test_virtual_cell_contract_generates_sim_id_without_link():
    payload = _atlas_dict(virtual_cell_link="")
    vc = ReasoningAtlasCompiler(payload).to_virtual_cell_contract("Grin2a")
    assert vc.simulation_id == "sim_vc_grin2a_cortical_neuron"


def test_virtual_cell_contract_unknown_gene_raises_value_error():
    with pytest.raises(ValueError):
        ReasoningAtlasCompiler(_atlas_dict()).to_virtual_cell_contract("NotAGene")
