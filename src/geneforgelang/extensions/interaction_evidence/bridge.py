from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import asdict
from typing import Any

from geneforgelang.extensions.interaction_evidence.ast_nodes import (
    InteractionEntityNode,
    InteractionPerturbationNode,
    InteractionScoreNode,
    InteractionTrajectoryRefNode,
)


class InteractionEvidenceValidationError(ValueError):
    """Raised when an interaction-trajectory payload violates metadata-only interop."""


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
    "validated_mechanism",
    "experimental_potency",
    "activity_label",
}

_ALLOWED_KEYS = {
    "target",
    "ligand",
    "participants",
    "trajectory_ref",
    "encoding",
    "source",
    "provider",
    "model",
    "frame_count",
    "time_step_ps",
    "conditions",
    "perturbations",
    "static_similarity",
    "dynamic_similarity",
    "trajectory_score",
    "entropy_score",
    "metadata",
    "external_ref",
}

_SCORE_KEYS = (
    "static_similarity",
    "dynamic_similarity",
    "trajectory_score",
    "entropy_score",
)

_ALLOWED_PARTICIPANT_KEYS = {"entity_id", "role", "metadata"}
_ALLOWED_PERTURBATION_KEYS = {"target_index", "from_token", "to_token", "rationale", "metadata"}


def validate_interaction_payload(payload: Mapping[str, Any]) -> bool:
    """Validate that an interaction-trajectory payload contains metadata only."""

    if not isinstance(payload, Mapping):
        raise InteractionEvidenceValidationError("Interaction payload must be a mapping")

    forbidden = _FORBIDDEN_KEYS.intersection(payload)
    if forbidden:
        joined = ", ".join(sorted(forbidden))
        raise InteractionEvidenceValidationError(f"Interaction evidence bridge rejects semantic operations: {joined}")

    unknown = set(payload).difference(_ALLOWED_KEYS)
    if unknown:
        joined = ", ".join(sorted(unknown))
        raise InteractionEvidenceValidationError(f"Unsupported interaction metadata fields: {joined}")

    if "trajectory_ref" not in payload and "external_ref" not in payload:
        raise InteractionEvidenceValidationError("Interaction payload requires trajectory_ref or external_ref")

    for str_key in ("target", "ligand", "trajectory_ref", "encoding", "source", "provider", "model", "external_ref"):
        if str_key in payload and payload[str_key] is not None:
            _require_non_empty_str(payload[str_key], str_key)

    if "frame_count" in payload and payload["frame_count"] is not None:
        frame_count = payload["frame_count"]
        if not isinstance(frame_count, int) or isinstance(frame_count, bool) or frame_count <= 0:
            raise InteractionEvidenceValidationError("frame_count must be a positive integer")

    if "time_step_ps" in payload and payload["time_step_ps"] is not None:
        time_step_ps = payload["time_step_ps"]
        if not _is_finite_number(time_step_ps) or float(time_step_ps) <= 0.0:
            raise InteractionEvidenceValidationError("time_step_ps must be a positive finite number")

    if "conditions" in payload and payload["conditions"] is not None and not isinstance(payload["conditions"], Mapping):
        raise InteractionEvidenceValidationError("conditions must be a mapping")

    if "metadata" in payload and payload["metadata"] is not None and not isinstance(payload["metadata"], Mapping):
        raise InteractionEvidenceValidationError("metadata must be a mapping")

    if "participants" in payload and payload["participants"] is not None:
        participants = payload["participants"]
        if not isinstance(participants, list):
            raise InteractionEvidenceValidationError("participants must be a list of mappings")
        for item in participants:
            _validate_participant(item)

    if "perturbations" in payload and payload["perturbations"] is not None:
        perturbations = payload["perturbations"]
        if not isinstance(perturbations, list):
            raise InteractionEvidenceValidationError("perturbations must be a list of mappings")
        for item in perturbations:
            _validate_perturbation(item)

    for score_key in _SCORE_KEYS:
        if score_key in payload and payload[score_key] is not None:
            score = payload[score_key]
            if not _is_finite_number(score) or not 0.0 <= float(score) <= 1.0:
                raise InteractionEvidenceValidationError(f"{score_key} must be a finite number between 0.0 and 1.0")

    return True


def import_interaction_evidence(payload: Mapping[str, Any]) -> dict[str, Any]:
    """Import a spatio-temporal interaction payload as metadata-only extension nodes."""

    validate_interaction_payload(payload)

    nodes: list[Any] = []
    base_metadata = dict(payload.get("metadata") or {})
    if "external_ref" in payload and payload["external_ref"] is not None:
        base_metadata["external_ref"] = payload["external_ref"]

    if target := payload.get("target"):
        nodes.append(InteractionEntityNode(entity_id=str(target), role="target", metadata=dict(base_metadata)))
    if ligand := payload.get("ligand"):
        nodes.append(InteractionEntityNode(entity_id=str(ligand), role="ligand", metadata=dict(base_metadata)))
    for item in payload.get("participants") or []:
        nodes.append(
            InteractionEntityNode(
                entity_id=str(item["entity_id"]),
                role=str(item["role"]),
                metadata=dict(item.get("metadata") or {}),
            )
        )

    source = str(payload.get("source") or payload.get("model") or payload.get("provider") or "interaction_trajectory")
    trajectory_metadata = dict(base_metadata)
    if (provider := payload.get("provider")) is not None:
        trajectory_metadata["provider"] = provider
    if (model := payload.get("model")) is not None:
        trajectory_metadata["model"] = model

    nodes.append(
        InteractionTrajectoryRefNode(
            source=source,
            reference=str(payload["trajectory_ref"]) if payload.get("trajectory_ref") is not None else None,
            encoding=str(payload["encoding"]) if payload.get("encoding") is not None else None,
            frame_count=payload.get("frame_count"),
            time_step_ps=float(payload["time_step_ps"]) if payload.get("time_step_ps") is not None else None,
            conditions=dict(payload.get("conditions") or {}),
            metadata=trajectory_metadata,
        )
    )

    for item in payload.get("perturbations") or []:
        nodes.append(
            InteractionPerturbationNode(
                target_index=int(item["target_index"]),
                from_token=str(item["from_token"]),
                to_token=str(item["to_token"]),
                rationale=str(item["rationale"]) if item.get("rationale") is not None else None,
                metadata=dict(item.get("metadata") or {}),
            )
        )

    for score_key in _SCORE_KEYS:
        if score_key in payload and payload[score_key] is not None:
            nodes.append(InteractionScoreNode(score_type=score_key, value=float(payload[score_key])))

    return {
        "extension": "interaction_evidence",
        "semantic_role": "metadata_only",
        "nodes": [asdict(node) for node in nodes],
    }


def export_interaction_adapter_contract(provider: str | None = None) -> dict[str, Any]:
    """Describe the metadata-only interop contract for interaction-trajectory adapters."""

    return {
        "adapter": provider or "interaction_trajectory",
        "extension": "interaction_evidence",
        "mode": "syntax_interop",
        "semantic_role": "metadata_only",
        "allowed_operations": [
            "trajectory_metadata_attachment",
            "perturbation_annotation",
            "external_reference_linking",
        ],
        "rejected_operations": [
            "inferred_causal_claims",
            "semantic_completion",
            "rule_synthesis_from_trajectories",
            "score_promotion_to_truth_support",
            "generative_proposal_as_validation",
        ],
        "canonical_nodes": [
            "InteractionEntityNode",
            "InteractionTrajectoryRefNode",
            "InteractionPerturbationNode",
            "InteractionScoreNode",
        ],
    }


def _validate_participant(item: Any) -> None:
    if not isinstance(item, Mapping):
        raise InteractionEvidenceValidationError("Each participant must be a mapping")
    forbidden = _FORBIDDEN_KEYS.intersection(item)
    if forbidden:
        joined = ", ".join(sorted(forbidden))
        raise InteractionEvidenceValidationError(f"Participant rejects semantic operations: {joined}")
    unknown = set(item).difference(_ALLOWED_PARTICIPANT_KEYS)
    if unknown:
        joined = ", ".join(sorted(unknown))
        raise InteractionEvidenceValidationError(f"Unsupported participant fields: {joined}")
    _require_non_empty_str(item.get("entity_id"), "participants[].entity_id")
    _require_non_empty_str(item.get("role"), "participants[].role")
    if "metadata" in item and item["metadata"] is not None and not isinstance(item["metadata"], Mapping):
        raise InteractionEvidenceValidationError("participants[].metadata must be a mapping")


def _validate_perturbation(item: Any) -> None:
    if not isinstance(item, Mapping):
        raise InteractionEvidenceValidationError("Each perturbation must be a mapping")
    forbidden = _FORBIDDEN_KEYS.intersection(item)
    if forbidden:
        joined = ", ".join(sorted(forbidden))
        raise InteractionEvidenceValidationError(f"Perturbation rejects semantic operations: {joined}")
    unknown = set(item).difference(_ALLOWED_PERTURBATION_KEYS)
    if unknown:
        joined = ", ".join(sorted(unknown))
        raise InteractionEvidenceValidationError(f"Unsupported perturbation fields: {joined}")
    idx = item.get("target_index")
    if not isinstance(idx, int) or isinstance(idx, bool) or idx < 0:
        raise InteractionEvidenceValidationError("perturbations[].target_index must be a non-negative integer")
    from_token = _require_non_empty_str(item.get("from_token"), "perturbations[].from_token")
    to_token = _require_non_empty_str(item.get("to_token"), "perturbations[].to_token")
    if from_token == to_token:
        raise InteractionEvidenceValidationError("perturbations[] requires from_token != to_token")
    if "rationale" in item and item["rationale"] is not None:
        _require_non_empty_str(item["rationale"], "perturbations[].rationale")
    if "metadata" in item and item["metadata"] is not None and not isinstance(item["metadata"], Mapping):
        raise InteractionEvidenceValidationError("perturbations[].metadata must be a mapping")


def _require_non_empty_str(value: Any, field_name: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise InteractionEvidenceValidationError(f"{field_name} must be a non-empty string")
    return value


def _is_finite_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(float(value))
