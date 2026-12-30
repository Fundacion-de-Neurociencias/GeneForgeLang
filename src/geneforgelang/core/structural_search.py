"""3Di Structural Homology Search Auditor (Foldseek / Foldseek-Multimer).

Enforces structural search invariants at the language/AST layer:
1. Physical 3D coordinate requirement (.pdb, .cif, .mmcif) or valid
   `${step.output}` handle (never bare gene names or amino-acid strings).
2. Valid search_mode (monomer_3di / multimer_complex) and allowlisted databases.
3. Quality threshold bounds (min_prob, max_evalue, min_tm_score, min_lddt).
4. Hit-level threshold compliance and optional artifact_ref validation.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from typing import Any

from geneforgelang.core.gftypes import (
    FoldseekDatabase,
    StructuralSearchContract,
    StructuralSearchMode,
)
from geneforgelang.core.numeric_provenance import NumericProvenanceAuditor

_VALID_MODES = {m.value for m in StructuralSearchMode}
_VALID_DATABASES = {d.value for d in FoldseekDatabase}
_VALID_STRUCTURE_EXTENSIONS = (".pdb", ".cif", ".mmcif")


@dataclass
class StructuralSearchAuditReport:
    """Deterministic audit report for a StructuralSearchContract."""

    contract_id: str
    search_mode: str
    database_count: int
    hit_count: int
    passed: bool
    violations: list[str] = field(default_factory=list)
    verification_hash: str = ""
    evidence_status: str = "STRUCTURAL_SEARCH_VERIFIED"

    def to_dict(self) -> dict[str, Any]:
        """Convert to dictionary representation."""
        return {
            "contract_id": self.contract_id,
            "search_mode": self.search_mode,
            "database_count": self.database_count,
            "hit_count": self.hit_count,
            "passed": self.passed,
            "violations": list(self.violations),
            "verification_hash": self.verification_hash,
            "evidence_status": self.evidence_status,
        }


class StructuralSearchAuditor:
    """Deterministic auditor for 3Di structural homology search contracts."""

    @staticmethod
    def is_valid_structure_input(query_structure: str) -> bool:
        """Return True if query_structure is a .pdb/.cif/.mmcif path or `${step.output}` handle."""
        cleaned = query_structure.strip()
        if not cleaned:
            return False
        if cleaned.lower().endswith(_VALID_STRUCTURE_EXTENSIONS):
            return True
        return NumericProvenanceAuditor.is_valid_reference(cleaned)

    @classmethod
    def audit(cls, contract: StructuralSearchContract) -> StructuralSearchAuditReport:
        """Audit a StructuralSearchContract against 3Di search invariants."""
        violations: list[str] = []

        if not cls.is_valid_structure_input(contract.query_structure):
            violations.append(
                f"Invalid query_structure '{contract.query_structure}'. "
                "Foldseek requires a physical 3D structure file (.pdb, .cif, .mmcif) or '${step.output}' handle."
            )

        mode_str = (
            contract.search_mode.value
            if isinstance(contract.search_mode, StructuralSearchMode)
            else str(contract.search_mode).strip().lower()
        )
        if mode_str not in _VALID_MODES:
            violations.append(f"Invalid search_mode '{mode_str}'. Must be one of {sorted(_VALID_MODES)}.")

        if not contract.databases:
            violations.append("databases must contain at least one supported Foldseek database.")

        db_strs: set[str] = set()
        for raw_db in contract.databases:
            db_str = raw_db.value if isinstance(raw_db, FoldseekDatabase) else str(raw_db).strip().lower()
            if db_str not in _VALID_DATABASES:
                violations.append(f"Unsupported Foldseek database '{db_str}'. Allowed: {sorted(_VALID_DATABASES)}.")
            else:
                db_strs.add(db_str)

        if not (0.0 <= contract.min_prob <= 1.0):
            violations.append("min_prob must be in [0.0, 1.0].")
        if contract.max_evalue <= 0.0:
            violations.append("max_evalue must be > 0.0.")
        if not (0.0 <= contract.min_tm_score <= 1.0):
            violations.append("min_tm_score must be in [0.0, 1.0].")
        if not (0.0 <= contract.min_lddt <= 1.0):
            violations.append("min_lddt must be in [0.0, 1.0].")

        for idx, hit in enumerate(contract.hits):
            label = hit.target_id or f"hit_{idx}"
            if not hit.target_id.strip():
                violations.append(f"Hit at index {idx} must declare a non-empty target_id.")
            hit_db = (
                hit.database.value if isinstance(hit.database, FoldseekDatabase) else str(hit.database).strip().lower()
            )
            if hit_db not in db_strs:
                violations.append(
                    f"Hit '{label}' references database '{hit_db}' not in contract.databases {sorted(db_strs)}."
                )
            if hit.prob < contract.min_prob:
                violations.append(f"Hit '{label}' prob ({hit.prob}) is below min_prob ({contract.min_prob}).")
            if hit.evalue > contract.max_evalue:
                violations.append(f"Hit '{label}' evalue ({hit.evalue}) exceeds max_evalue ({contract.max_evalue}).")
            if hit.tm_score < contract.min_tm_score:
                violations.append(
                    f"Hit '{label}' tm_score ({hit.tm_score}) is below min_tm_score ({contract.min_tm_score})."
                )
            if hit.lddt < contract.min_lddt:
                violations.append(f"Hit '{label}' lddt ({hit.lddt}) is below min_lddt ({contract.min_lddt}).")
            if hit.artifact_ref is not None and not NumericProvenanceAuditor.is_valid_reference(hit.artifact_ref):
                violations.append(
                    f"Hit '{label}' has invalid artifact_ref; expected ArtifactRef or '${{step.output}}' handle."
                )

        passed = len(violations) == 0
        payload = json.dumps(
            {
                "contract_id": contract.contract_id,
                "query_structure": contract.query_structure,
                "search_mode": mode_str,
                "databases": sorted(db_strs),
                "hit_count": len(contract.hits),
                "violations": violations,
                "passed": passed,
            },
            sort_keys=True,
        )
        verification_hash = hashlib.sha256(payload.encode("utf-8")).hexdigest()

        return StructuralSearchAuditReport(
            contract_id=contract.contract_id,
            search_mode=mode_str,
            database_count=len(contract.databases),
            hit_count=len(contract.hits),
            passed=passed,
            violations=violations,
            verification_hash=verification_hash,
            evidence_status="STRUCTURAL_SEARCH_VERIFIED" if passed else "STRUCTURAL_SEARCH_REJECTED",
        )


__all__ = ["StructuralSearchAuditReport", "StructuralSearchAuditor"]
