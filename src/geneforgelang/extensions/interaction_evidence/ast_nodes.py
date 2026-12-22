from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

IRREDUCIBILITY_JUSTIFICATION = {
    "InteractionEntityNode": {
        "why_existing_primitives_fail": (
            "Participant identifiers in a molecular engagement record (e.g., receptor, ligand, cofactor) "
            "need explicit role metadata separate from trajectory references and score annotations."
        ),
        "formal_loss_if_reduced": (
            "Collapsing participants into generic metadata loses the ability to validate participant "
            "roles without promoting them into core semantic entities."
        ),
    },
    "InteractionTrajectoryRefNode": {
        "why_existing_primitives_fail": (
            "Spatio-temporal interaction trajectories carry encoding metadata, step resolution, and "
            "simulation/assay context handles that must stay provider-neutral and decoupled from raw "
            "coordinates or token vocabularies."
        ),
        "formal_loss_if_reduced": (
            "Reducing to a generic string or static INTERACTS edge erases temporal ordering, encoding "
            "provenance, and physical condition metadata (RFC 003 I-INT-1)."
        ),
    },
    "InteractionPerturbationNode": {
        "why_existing_primitives_fail": (
            "Single-token counterfactual edits on an engagement sequence require index and token "
            "validation as declarative metadata independent from ligand generation logic."
        ),
        "formal_loss_if_reduced": (
            "Reducing to untyped notes loses the structural validation ensuring edits remain explicit, "
            "non-empty, and distinct (from_token != to_token)."
        ),
    },
    "InteractionScoreNode": {
        "why_existing_primitives_fail": (
            "Bounded non-causal annotations (e.g., static similarity, trajectory similarity, entropy "
            "metrics, generative scores) must be typed separately from epistemic truth support."
        ),
        "formal_loss_if_reduced": (
            "Reducing to untyped metadata would lose the no-score-promotion validation surface "
            "required by ADR-0002 section 5 and RFC 003 I-INT-2."
        ),
    },
}


@dataclass(frozen=True)
class InteractionEntityNode:
    """Metadata carrier for a participant in a molecular interaction trajectory."""

    entity_id: str
    role: str
    metadata: Mapping[str, Any] = field(default_factory=dict)
    node_type: str = "InteractionEntityNode"
    semantic_role: str = "metadata_only"


@dataclass(frozen=True)
class InteractionTrajectoryRefNode:
    """Provider-neutral metadata reference to a spatio-temporal interaction trajectory."""

    source: str
    reference: str | None = None
    encoding: str | None = None
    frame_count: int | None = None
    time_step_ps: float | None = None
    conditions: Mapping[str, Any] = field(default_factory=dict)
    metadata: Mapping[str, Any] = field(default_factory=dict)
    node_type: str = "InteractionTrajectoryRefNode"
    semantic_role: str = "metadata_only"


@dataclass(frozen=True)
class InteractionPerturbationNode:
    """Metadata carrier for a declarative single-token perturbation on a trajectory."""

    target_index: int
    from_token: str
    to_token: str
    rationale: str | None = None
    metadata: Mapping[str, Any] = field(default_factory=dict)
    node_type: str = "InteractionPerturbationNode"
    semantic_role: str = "metadata_only"


@dataclass(frozen=True)
class InteractionScoreNode:
    """Metadata carrier for bounded non-causal interaction metrics."""

    score_type: str
    value: float
    metadata: Mapping[str, Any] = field(default_factory=dict)
    node_type: str = "InteractionScoreNode"
    semantic_role: str = "metadata_only"
