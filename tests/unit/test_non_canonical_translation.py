"""Unit tests for Non-Canonical Translation & Recoding Contract."""

from __future__ import annotations

from pathlib import Path

from geneforgelang.core.gftypes import (
    GFLAST,
    NonCanonicalTranslationContract,
    TranslationEvidenceTier,
    TRNAAnticodonArchitecture,
)
from geneforgelang.core.non_canonical_translation import NonCanonicalTranslationAuditor
from geneforgelang.core.parser import parse_gfl
from geneforgelang.core.validator import EnhancedSemanticValidator


def _build_valid_contract() -> NonCanonicalTranslationContract:
    return NonCanonicalTranslationContract(
        contract_id="recoding_test_01",
        codon_length_nt=8,
        trna_architecture=TRNAAnticodonArchitecture.DUAL_ANTICODON_LOOP,
        evidence_tier=TranslationEvidenceTier.RIBO_SEQ_VERIFIED,
        non_standard_amino_acids=["Sec", "pAzF"],
        source_organism_or_virus="Bacteriophage_dual_loop_clade_A",
        allow_triplet_watermarking=False,
        confirmed_recoding_claim=True,
        artifact_ref="${ribo_seq.footprint_8nt}",
    )


class TestNonCanonicalTranslationTypes:
    """AST serialization and alias parsing tests."""

    def test_contract_round_trip(self) -> None:
        contract = _build_valid_contract()
        rebuilt = NonCanonicalTranslationContract.from_dict(contract.to_dict())
        assert rebuilt.contract_id == "recoding_test_01"
        assert rebuilt.codon_length_nt == 8
        assert rebuilt.trna_architecture == TRNAAnticodonArchitecture.DUAL_ANTICODON_LOOP
        assert rebuilt.evidence_tier == TranslationEvidenceTier.RIBO_SEQ_VERIFIED

    def test_gfl_ast_alias_parsing(self) -> None:
        contract_dict = _build_valid_contract().to_dict()
        ast_primary = GFLAST.from_dict({"non_canonical_translation": contract_dict})
        ast_alias = GFLAST.from_dict({"recoding_profile": contract_dict})
        assert isinstance(ast_primary.non_canonical_translation, NonCanonicalTranslationContract)
        assert isinstance(ast_alias.non_canonical_translation, NonCanonicalTranslationContract)
        assert "non_canonical_translation" in ast_primary.to_dict()


class TestNonCanonicalTranslationAuditor:
    """Deterministic audit gate tests."""

    def test_valid_contract_passes(self) -> None:
        report = NonCanonicalTranslationAuditor.audit(_build_valid_contract())
        assert report.passed is True
        assert report.evidence_status == "NON_CANONICAL_TRANSLATION_VERIFIED"
        assert len(report.verification_hash) == 64

    def test_rejects_out_of_bounds_codon_length(self) -> None:
        contract = _build_valid_contract()
        contract.codon_length_nt = 24
        report = NonCanonicalTranslationAuditor.audit(contract)
        assert report.passed is False
        assert any("codon_length_nt" in v for v in report.violations)

    def test_rejects_confirmed_claim_on_in_silico_prediction(self) -> None:
        contract = _build_valid_contract()
        contract.evidence_tier = TranslationEvidenceTier.IN_SILICO_TRNA_PREDICTION
        contract.confirmed_recoding_claim = True
        report = NonCanonicalTranslationAuditor.audit(contract)
        assert report.passed is False
        assert any("confirmed_recoding_claim=True" in v for v in report.violations)

    def test_rejects_triplet_watermarking_with_extended_codons(self) -> None:
        contract = _build_valid_contract()
        contract.allow_triplet_watermarking = True
        report = NonCanonicalTranslationAuditor.audit(contract)
        assert report.passed is False
        assert any("allow_triplet_watermarking=True" in v for v in report.violations)

    def test_rejects_invalid_artifact_ref(self) -> None:
        contract = _build_valid_contract()
        contract.artifact_ref = "8nt_literal"
        report = NonCanonicalTranslationAuditor.audit(contract)
        assert report.passed is False
        assert any("artifact_ref" in v for v in report.violations)


class TestNonCanonicalTranslationValidator:
    """End-to-end parser + semantic validator integration tests."""

    def test_validate_official_exemplar(self) -> None:
        exemplar = (
            Path(__file__).resolve().parents[2] / "examples" / "features" / "non_canonical_translation_viral_trna.gfl"
        )
        ast = parse_gfl(exemplar.read_text(encoding="utf-8"))
        result = EnhancedSemanticValidator().validate_ast(ast)
        assert result.is_valid, f"Validation errors: {[e.message for e in result.errors]}"

    def test_validator_rejects_unverified_recoding_with_triplet_watermarking(self) -> None:
        gfl_text = """
recoding_profile:
  contract_id: "bad_recoding_01"
  codon_length_nt: 12
  trna_architecture: "dual_anticodon_loop"
  evidence_tier: "in_silico_trna_prediction"
  allow_triplet_watermarking: true
  confirmed_recoding_claim: true
"""
        ast = parse_gfl(gfl_text)
        result = EnhancedSemanticValidator().validate_ast(ast)
        assert not result.is_valid
        assert len(result.errors) >= 3
