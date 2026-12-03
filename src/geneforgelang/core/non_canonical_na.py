"""Non-Canonical Nucleic Acid Structures Auditor.

Inspired by Miranda, Mergny, and Cruz (Nucleic Acids Research, 2026):
1. Validates structural class beyond canonical B-DNA/A-RNA (G4, i-motif, triplex,
   R-loop, Z-DNA, Z-RNA, junction).
2. Enforces therapeutic duality (drug_target vs. therapeutic_agent), requiring
   a delivery_strategy for therapeutic_agent contracts.
3. Enforces detection evidence hierarchy (in_vivo_direct, cell_based,
   biochemical_indirect, in_silico_predicted) and blocks translational_claim=True
   without cell_based/in_vivo_direct evidence and selectivity/engagement/attribution gates.
4. Validates optional artifact_ref via NumericProvenanceAuditor.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from typing import Any

from geneforgelang.core.gftypes import (
    DetectionEvidenceTier,
    NonCanonicalNAContract,
    NonCanonicalStructureClass,
    TherapeuticRole,
)
from geneforgelang.core.numeric_provenance import NumericProvenanceAuditor

_VALID_STRUCTURES = {s.value for s in NonCanonicalStructureClass}
_VALID_ROLES = {r.value for r in TherapeuticRole}
_VALID_EVIDENCE_TIERS = {e.value for e in DetectionEvidenceTier}
_TRANSLATIONAL_EVIDENCE_TIERS = {
    DetectionEvidenceTier.IN_VIVO_DIRECT.value,
    DetectionEvidenceTier.CELL_BASED.value,
}


@dataclass
class NonCanonicalNAAuditReport:
    """Deterministic audit report for a NonCanonicalNAContract."""

    contract_id: str
    structure_class: str
    therapeutic_role: str
    evidence_tier: str
    passed: bool
    violations: list[str] = field(default_factory=list)
    verification_hash: str = ""
    evidence_status: str = "NON_CANONICAL_NA_VERIFIED"

    def to_dict(self) -> dict[str, Any]:
        """Convert to dictionary representation."""
        return {
            "contract_id": self.contract_id,
            "structure_class": self.structure_class,
            "therapeutic_role": self.therapeutic_role,
            "evidence_tier": self.evidence_tier,
            "passed": self.passed,
            "violations": list(self.violations),
            "verification_hash": self.verification_hash,
            "evidence_status": self.evidence_status,
        }


class NonCanonicalNAAuditor:
    """Deterministic auditor for non-canonical nucleic acid target and therapeutic contracts."""

    @classmethod
    def audit(cls, contract: NonCanonicalNAContract) -> NonCanonicalNAAuditReport:
        """Audit a NonCanonicalNAContract for structural, evidence, and translational invariants."""
        violations: list[str] = []

        sc_str = (
            contract.structure_class.value
            if isinstance(contract.structure_class, NonCanonicalStructureClass)
            else str(contract.structure_class).strip().lower()
        )
        if sc_str not in _VALID_STRUCTURES:
            violations.append(f"Invalid structure_class '{sc_str}'. Must be one of {sorted(_VALID_STRUCTURES)}.")

        tr_str = (
            contract.therapeutic_role.value
            if isinstance(contract.therapeutic_role, TherapeuticRole)
            else str(contract.therapeutic_role).strip().lower()
        )
        if tr_str not in _VALID_ROLES:
            violations.append(f"Invalid therapeutic_role '{tr_str}'. Must be one of {sorted(_VALID_ROLES)}.")

        ev_str = (
            contract.evidence_tier.value
            if isinstance(contract.evidence_tier, DetectionEvidenceTier)
            else str(contract.evidence_tier).strip().lower()
        )
        if ev_str not in _VALID_EVIDENCE_TIERS:
            violations.append(f"Invalid evidence_tier '{ev_str}'. Must be one of {sorted(_VALID_EVIDENCE_TIERS)}.")

        if not contract.detection_method.strip():
            violations.append("detection_method must be a non-empty string.")
        if not contract.locus_or_sequence.strip():
            violations.append("locus_or_sequence must be a non-empty string.")

        if tr_str == TherapeuticRole.THERAPEUTIC_AGENT.value and not contract.delivery_strategy.strip():
            violations.append("therapeutic_role='therapeutic_agent' requires a non-empty delivery_strategy.")

        if contract.translational_claim:
            if ev_str not in _TRANSLATIONAL_EVIDENCE_TIERS:
                violations.append(
                    f"translational_claim=True cannot rely on '{ev_str}' evidence; "
                    f"requires one of {sorted(_TRANSLATIONAL_EVIDENCE_TIERS)}."
                )
            if not contract.structural_selectivity_checked:
                violations.append("translational_claim=True requires structural_selectivity_checked=True.")
            if not contract.target_engagement_verified:
                violations.append("translational_claim=True requires target_engagement_verified=True.")
            if not contract.mechanistic_attribution_verified:
                violations.append("translational_claim=True requires mechanistic_attribution_verified=True.")

        if contract.artifact_ref is not None and not NumericProvenanceAuditor.is_valid_reference(contract.artifact_ref):
            violations.append("Invalid artifact_ref; expected ArtifactRef or '${step.output}' handle.")

        passed = len(violations) == 0
        payload = json.dumps(
            {
                "contract_id": contract.contract_id,
                "structure_class": sc_str,
                "therapeutic_role": tr_str,
                "evidence_tier": ev_str,
                "translational_claim": contract.translational_claim,
                "violations": violations,
                "passed": passed,
            },
            sort_keys=True,
        )
        verification_hash = hashlib.sha256(payload.encode("utf-8")).hexdigest()

        return NonCanonicalNAAuditReport(
            contract_id=contract.contract_id,
            structure_class=sc_str,
            therapeutic_role=tr_str,
            evidence_tier=ev_str,
            passed=passed,
            violations=violations,
            verification_hash=verification_hash,
            evidence_status="NON_CANONICAL_NA_VERIFIED" if passed else "NON_CANONICAL_NA_REJECTED",
        )


__all__ = ["NonCanonicalNAAuditReport", "NonCanonicalNAAuditor"]
