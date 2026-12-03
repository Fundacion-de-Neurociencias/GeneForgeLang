"""Unit tests for Non-Canonical Nucleic Acid Structures Contract (non_canonical_na / nc_structure)."""

from __future__ import annotations

from pathlib import Path

from geneforgelang.core.gftypes import (
    GFLAST,
    DetectionEvidenceTier,
    NonCanonicalNAContract,
    NonCanonicalStructureClass,
    TherapeuticRole,
)
from geneforgelang.core.non_canonical_na import NonCanonicalNAAuditor
from geneforgelang.core.parser import parse_gfl
from geneforgelang.core.validator import EnhancedSemanticValidator


def _build_valid_contract() -> NonCanonicalNAContract:
    return NonCanonicalNAContract(
        contract_id="nc_na_test_01",
        structure_class=NonCanonicalStructureClass.G_QUADRUPLEX,
        therapeutic_role=TherapeuticRole.DRUG_TARGET,
        evidence_tier=DetectionEvidenceTier.CELL_BASED,
        detection_method="BG4_CUT_and_Tag",
        locus_or_sequence="C9orf72:GGGGCC_intron1",
        structural_selectivity_checked=True,
        target_engagement_verified=True,
        mechanistic_attribution_verified=True,
        delivery_strategy="CNS_small_molecule",
        translational_claim=True,
        artifact_ref="${g4_screen.bg4_signal}",
    )


class TestNonCanonicalNATypes:
    """AST serialization and alias parsing tests."""

    def test_contract_round_trip(self) -> None:
        contract = _build_valid_contract()
        rebuilt = NonCanonicalNAContract.from_dict(contract.to_dict())
        assert rebuilt.contract_id == "nc_na_test_01"
        assert rebuilt.structure_class == NonCanonicalStructureClass.G_QUADRUPLEX
        assert rebuilt.therapeutic_role == TherapeuticRole.DRUG_TARGET
        assert rebuilt.evidence_tier == DetectionEvidenceTier.CELL_BASED

    def test_gfl_ast_alias_parsing(self) -> None:
        contract_dict = _build_valid_contract().to_dict()
        ast_primary = GFLAST.from_dict({"non_canonical_na": contract_dict})
        ast_alias = GFLAST.from_dict({"nc_structure": contract_dict})
        assert isinstance(ast_primary.non_canonical_na, NonCanonicalNAContract)
        assert isinstance(ast_alias.non_canonical_na, NonCanonicalNAContract)
        assert "non_canonical_na" in ast_primary.to_dict()


class TestNonCanonicalNAAuditor:
    """Deterministic audit gate tests."""

    def test_valid_contract_passes(self) -> None:
        report = NonCanonicalNAAuditor.audit(_build_valid_contract())
        assert report.passed is True
        assert report.evidence_status == "NON_CANONICAL_NA_VERIFIED"
        assert len(report.verification_hash) == 64

    def test_rejects_therapeutic_agent_without_delivery_strategy(self) -> None:
        contract = _build_valid_contract()
        contract.therapeutic_role = TherapeuticRole.THERAPEUTIC_AGENT
        contract.delivery_strategy = ""
        report = NonCanonicalNAAuditor.audit(contract)
        assert report.passed is False
        assert any("delivery_strategy" in v for v in report.violations)

    def test_rejects_translational_claim_with_biochemical_indirect_evidence(self) -> None:
        contract = _build_valid_contract()
        contract.evidence_tier = DetectionEvidenceTier.BIOCHEMICAL_INDIRECT
        contract.translational_claim = True
        report = NonCanonicalNAAuditor.audit(contract)
        assert report.passed is False
        assert any("translational_claim=True" in v for v in report.violations)

    def test_rejects_translational_claim_without_selectivity_and_engagement(self) -> None:
        contract = _build_valid_contract()
        contract.structural_selectivity_checked = False
        contract.target_engagement_verified = False
        report = NonCanonicalNAAuditor.audit(contract)
        assert report.passed is False
        assert any("structural_selectivity_checked" in v for v in report.violations)
        assert any("target_engagement_verified" in v for v in report.violations)

    def test_rejects_invalid_artifact_ref(self) -> None:
        contract = _build_valid_contract()
        contract.artifact_ref = "0.95_raw_kd"
        report = NonCanonicalNAAuditor.audit(contract)
        assert report.passed is False
        assert any("artifact_ref" in v for v in report.violations)


class TestNonCanonicalNAValidator:
    """End-to-end parser + semantic validator integration tests."""

    def test_validate_official_exemplar(self) -> None:
        exemplar = Path(__file__).resolve().parents[2] / "examples" / "features" / "non_canonical_na_therapeutic.gfl"
        ast = parse_gfl(exemplar.read_text(encoding="utf-8"))
        result = EnhancedSemanticValidator().validate_ast(ast)
        assert result.is_valid, f"Validation errors: {[e.message for e in result.errors]}"

    def test_validator_rejects_unverified_translational_r_loop(self) -> None:
        gfl_text = """
nc_structure:
  contract_id: "bad_nc_01"
  structure_class: "r_loop"
  therapeutic_role: "therapeutic_agent"
  evidence_tier: "in_silico_predicted"
  detection_method: "sequence_motif_scan"
  locus_or_sequence: "MYC_promoter"
  translational_claim: true
"""
        ast = parse_gfl(gfl_text)
        result = EnhancedSemanticValidator().validate_ast(ast)
        assert not result.is_valid
        assert len(result.errors) >= 4
