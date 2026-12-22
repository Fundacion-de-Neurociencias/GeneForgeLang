import math

import pytest

from geneforgelang.extensions.interaction_evidence.bridge import (
    InteractionEvidenceValidationError,
    export_interaction_adapter_contract,
    import_interaction_evidence,
    validate_interaction_payload,
)
from geneforgelang.semantic.lattice import EpistemicState
from geneforgelang.semantic.ontology import SemanticOntology
from geneforgelang.semantic.runtime import SemanticRuntime


def test_import_interaction_evidence_normalizes_to_metadata_nodes():
    ast = import_interaction_evidence(
        {
            "target": "PIM1",
            "ligand": "LIG_001",
            "participants": [{"entity_id": "ATP_SITE", "role": "pocket", "metadata": {"chain": "A"}}],
            "trajectory_ref": "sha256:traj-001",
            "encoding": "stripes_v1",
            "source": "md_encoder",
            "provider": "stripes",
            "frame_count": 5000,
            "time_step_ps": 10.0,
            "conditions": {"temperature_k": 300.0, "ph": 7.4},
            "perturbations": [
                {
                    "target_index": 42,
                    "from_token": "HB_LYS67",
                    "to_token": "HYD_LEU44",
                    "rationale": "probe hinge contact swap",
                }
            ],
            "static_similarity": 0.91,
            "dynamic_similarity": 0.28,
            "trajectory_score": 0.74,
            "entropy_score": 0.63,
            "external_ref": "s3://bucket/pim1/traj-001.json",
        }
    )

    assert ast["extension"] == "interaction_evidence"
    assert ast["semantic_role"] == "metadata_only"
    assert [node["node_type"] for node in ast["nodes"]] == [
        "InteractionEntityNode",
        "InteractionEntityNode",
        "InteractionEntityNode",
        "InteractionTrajectoryRefNode",
        "InteractionPerturbationNode",
        "InteractionScoreNode",
        "InteractionScoreNode",
        "InteractionScoreNode",
        "InteractionScoreNode",
    ]
    assert all(node["semantic_role"] == "metadata_only" for node in ast["nodes"])
    traj_node = ast["nodes"][3]
    assert traj_node["source"] == "md_encoder"
    assert traj_node["encoding"] == "stripes_v1"
    assert traj_node["metadata"]["provider"] == "stripes"
    assert traj_node["metadata"]["external_ref"] == "s3://bucket/pim1/traj-001.json"


def test_validate_interaction_payload_allows_external_ref_only():
    assert validate_interaction_payload({"external_ref": "sha256:abc", "encoding": "custom_v1"}) is True


def test_provider_encoding_remains_opaque_metadata():
    ast = import_interaction_evidence(
        {
            "trajectory_ref": "sha256:abc",
            "provider": "stripes",
            "encoding": "stripes_v2",
        }
    )

    node_types = {node["node_type"] for node in ast["nodes"]}
    assert node_types == {"InteractionTrajectoryRefNode"}
    assert "stripes" not in {t.lower() for t in node_types}


@pytest.mark.parametrize(
    "payload",
    [
        {"trajectory_ref": "sha256:a", "causal_claim": "LIG inhibits PIM1"},
        {"trajectory_ref": "sha256:a", "causal_claims": ["LIG causes inhibition"]},
        {"trajectory_ref": "sha256:a", "inferred_causal_claim": "binding"},
        {"trajectory_ref": "sha256:a", "semantic_completion": "complete"},
        {"trajectory_ref": "sha256:a", "rule_synthesis": ["if token then active"]},
        {"trajectory_ref": "sha256:a", "truth_support": "SUPPORTED"},
        {"trajectory_ref": "sha256:a", "epistemic_status": "VALIDATED"},
        {"trajectory_ref": "sha256:a", "validated_mechanism": True},
        {"trajectory_ref": "sha256:a", "experimental_potency": 0.1},
        {"trajectory_ref": "sha256:a", "activity_label": "active"},
        {"trajectory_ref": "sha256:a", "unknown_field": 123},
        {"target": "PIM1"},
        {"trajectory_ref": "sha256:a", "static_similarity": 1.1},
        {"trajectory_ref": "sha256:a", "dynamic_similarity": -0.1},
        {"trajectory_ref": "sha256:a", "trajectory_score": math.nan},
        {"trajectory_ref": "sha256:a", "entropy_score": math.inf},
        {"trajectory_ref": "sha256:a", "static_similarity": True},
        {"trajectory_ref": "sha256:a", "frame_count": 0},
        {"trajectory_ref": "sha256:a", "frame_count": True},
        {"trajectory_ref": "sha256:a", "time_step_ps": 0.0},
        {"trajectory_ref": "sha256:a", "time_step_ps": math.nan},
        {"trajectory_ref": "   "},
        {"trajectory_ref": "sha256:a", "conditions": ["not-a-mapping"]},
        {"trajectory_ref": "sha256:a", "participants": [{"entity_id": "X"}]},
        {"trajectory_ref": "sha256:a", "participants": [{"entity_id": "X", "role": "ligand", "truth_support": "S"}]},
        {"trajectory_ref": "sha256:a", "perturbations": [{"target_index": -1, "from_token": "A", "to_token": "B"}]},
        {"trajectory_ref": "sha256:a", "perturbations": [{"target_index": 0, "from_token": "A", "to_token": "A"}]},
        {"trajectory_ref": "sha256:a", "perturbations": [{"target_index": True, "from_token": "A", "to_token": "B"}]},
        {
            "trajectory_ref": "sha256:a",
            "perturbations": [{"target_index": 0, "from_token": "A", "to_token": "B", "causal_claim": "x"}],
        },
    ],
)
def test_validate_interaction_payload_rejects_semantic_and_invalid_inputs(payload):
    with pytest.raises(InteractionEvidenceValidationError):
        validate_interaction_payload(payload)


def test_export_interaction_adapter_contract_documents_syntax_only_interop():
    contract = export_interaction_adapter_contract("stripes")

    assert contract["adapter"] == "stripes"
    assert contract["extension"] == "interaction_evidence"
    assert contract["mode"] == "syntax_interop"
    assert contract["semantic_role"] == "metadata_only"
    assert "score_promotion_to_truth_support" in contract["rejected_operations"]
    assert "generative_proposal_as_validation" in contract["rejected_operations"]
    assert "external_reference_linking" in contract["allowed_operations"]
    assert "perturbation_annotation" in contract["allowed_operations"]


def test_interaction_evidence_does_not_alter_lattice_semantics():
    ideal_before = EpistemicState.get_ideal_state()
    null_before = EpistemicState.get_null_state()
    meet_before = ideal_before.meet(null_before)
    join_before = ideal_before.join(null_before)

    import_interaction_evidence(
        {
            "target": "PIM1",
            "ligand": "LIG_001",
            "trajectory_ref": "sha256:abc",
            "encoding": "stripes_v1",
            "static_similarity": 0.95,
            "dynamic_similarity": 0.12,
        }
    )

    assert EpistemicState.get_ideal_state() == ideal_before
    assert EpistemicState.get_null_state() == null_before
    assert ideal_before.meet(null_before) == meet_before
    assert ideal_before.join(null_before) == join_before


def test_interaction_evidence_nodes_do_not_register_ontology_terms():
    ontology = SemanticOntology()

    import_interaction_evidence({"target": "PIM1", "trajectory_ref": "sha256:abc", "encoding": "stripes_v1"})

    assert ontology.terms == {}
    assert not ontology.has("InteractionTrajectoryRefNode")
    assert not ontology.has("InteractionPerturbationNode")


def test_interaction_scores_are_not_promoted_to_epistemic_truth_support():
    runtime = SemanticRuntime()
    statuses_before = dict(runtime.epistemic.belief_state.statuses)

    import_interaction_evidence(
        {
            "target": "PIM1",
            "ligand": "LIG_001",
            "trajectory_ref": "sha256:abc",
            "trajectory_score": 0.99,
            "static_similarity": 0.98,
            "dynamic_similarity": 0.97,
        }
    )

    assert runtime.epistemic.belief_state.statuses == statuses_before
