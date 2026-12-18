"""Non-Canonical Translation & Recoding Auditor.

Supports extended-codon decoding (3-16 nt), dual-anticodon tRNA architectures,
and non-standard amino acid alphabets (>22 AAs), while enforcing:
1. Valid codon_length_nt bounds (3..16), tRNA architecture, and evidence tier.
2. Source organism/virus attribution when non-canonical decoding is active.
3. Blocking confirmed_recoding_claim=True on purely in_silico_trna_prediction evidence.
4. Blocking allow_triplet_watermarking=True when codon_length_nt != 3 or
   non_standard_amino_acids is non-empty (protecting SynonymousCodonWatermarker).
5. Optional artifact_ref validation via NumericProvenanceAuditor.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from typing import Any

from geneforgelang.core.gftypes import (
    NonCanonicalTranslationContract,
    TranslationEvidenceTier,
    TRNAAnticodonArchitecture,
)
from geneforgelang.core.numeric_provenance import NumericProvenanceAuditor

_VALID_ARCH = {a.value for a in TRNAAnticodonArchitecture}
_VALID_EVIDENCE = {e.value for e in TranslationEvidenceTier}
_EXPERIMENTAL_EVIDENCE = {
    TranslationEvidenceTier.RIBO_SEQ_VERIFIED.value,
    TranslationEvidenceTier.MS_PROTEOMICS_VERIFIED.value,
    TranslationEvidenceTier.IN_VITRO_RECONSTITUTED.value,
}


@dataclass
class NonCanonicalTranslationAuditReport:
    """Deterministic audit report for a NonCanonicalTranslationContract."""

    contract_id: str
    codon_length_nt: int
    trna_architecture: str
    evidence_tier: str
    passed: bool
    violations: list[str] = field(default_factory=list)
    verification_hash: str = ""
    evidence_status: str = "NON_CANONICAL_TRANSLATION_VERIFIED"

    def to_dict(self) -> dict[str, Any]:
        """Convert to dictionary representation."""
        return {
            "contract_id": self.contract_id,
            "codon_length_nt": self.codon_length_nt,
            "trna_architecture": self.trna_architecture,
            "evidence_tier": self.evidence_tier,
            "passed": self.passed,
            "violations": list(self.violations),
            "verification_hash": self.verification_hash,
            "evidence_status": self.evidence_status,
        }


class NonCanonicalTranslationAuditor:
    """Deterministic auditor for non-canonical translation and recoding contracts."""

    @classmethod
    def audit(cls, contract: NonCanonicalTranslationContract) -> NonCanonicalTranslationAuditReport:
        """Audit a NonCanonicalTranslationContract against biological and triplet-safety invariants."""
        violations: list[str] = []

        if not (3 <= contract.codon_length_nt <= 16):
            violations.append(f"codon_length_nt ({contract.codon_length_nt}) must be within [3, 16].")

        arch_str = (
            contract.trna_architecture.value
            if isinstance(contract.trna_architecture, TRNAAnticodonArchitecture)
            else str(contract.trna_architecture).strip().lower()
        )
        if arch_str not in _VALID_ARCH:
            violations.append(f"Invalid trna_architecture '{arch_str}'. Must be one of {sorted(_VALID_ARCH)}.")

        ev_str = (
            contract.evidence_tier.value
            if isinstance(contract.evidence_tier, TranslationEvidenceTier)
            else str(contract.evidence_tier).strip().lower()
        )
        if ev_str not in _VALID_EVIDENCE:
            violations.append(f"Invalid evidence_tier '{ev_str}'. Must be one of {sorted(_VALID_EVIDENCE)}.")

        is_non_canonical = (
            contract.codon_length_nt != 3
            or arch_str != TRNAAnticodonArchitecture.SINGLE_ANTICODON.value
            or bool(contract.non_standard_amino_acids)
        )
        if is_non_canonical and not contract.source_organism_or_virus.strip():
            violations.append("Non-canonical translation/recoding requires non-empty source_organism_or_virus.")

        if contract.confirmed_recoding_claim and ev_str not in _EXPERIMENTAL_EVIDENCE:
            violations.append(
                f"confirmed_recoding_claim=True cannot rely on '{ev_str}'; "
                f"requires experimental evidence in {sorted(_EXPERIMENTAL_EVIDENCE)}."
            )

        if contract.allow_triplet_watermarking and (
            contract.codon_length_nt != 3 or bool(contract.non_standard_amino_acids)
        ):
            violations.append(
                "allow_triplet_watermarking=True is incompatible with codon_length_nt != 3 "
                "or non_standard_amino_acids (SynonymousCodonWatermarker assumes standard 3-nt triplets)."
            )

        if contract.artifact_ref is not None and not NumericProvenanceAuditor.is_valid_reference(contract.artifact_ref):
            violations.append("Invalid artifact_ref; expected ArtifactRef or '${step.output}' handle.")

        passed = len(violations) == 0
        payload = json.dumps(
            {
                "contract_id": contract.contract_id,
                "codon_length_nt": contract.codon_length_nt,
                "trna_architecture": arch_str,
                "evidence_tier": ev_str,
                "non_standard_amino_acids": contract.non_standard_amino_acids,
                "confirmed_recoding_claim": contract.confirmed_recoding_claim,
                "violations": violations,
                "passed": passed,
            },
            sort_keys=True,
        )
        verification_hash = hashlib.sha256(payload.encode("utf-8")).hexdigest()

        return NonCanonicalTranslationAuditReport(
            contract_id=contract.contract_id,
            codon_length_nt=contract.codon_length_nt,
            trna_architecture=arch_str,
            evidence_tier=ev_str,
            passed=passed,
            violations=violations,
            verification_hash=verification_hash,
            evidence_status=("NON_CANONICAL_TRANSLATION_VERIFIED" if passed else "NON_CANONICAL_TRANSLATION_REJECTED"),
        )


__all__ = ["NonCanonicalTranslationAuditReport", "NonCanonicalTranslationAuditor"]
