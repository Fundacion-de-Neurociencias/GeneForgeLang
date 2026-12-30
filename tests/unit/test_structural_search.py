"""Unit tests for 3Di Structural Homology Search Contract (structural_search / foldseek_query)."""

from __future__ import annotations

from pathlib import Path

from geneforgelang.core.gftypes import (
    GFLAST,
    FoldseekDatabase,
    StructuralSearchContract,
    StructuralSearchHit,
    StructuralSearchMode,
)
from geneforgelang.core.parser import parse_gfl
from geneforgelang.core.structural_search import StructuralSearchAuditor
from geneforgelang.core.validator import EnhancedSemanticValidator


def _build_valid_contract() -> StructuralSearchContract:
    return StructuralSearchContract(
        contract_id="foldseek_test_01",
        query_structure="structures/designed_binder.cif",
        search_mode=StructuralSearchMode.MONOMER_3DI,
        databases=[FoldseekDatabase.AFDB50, FoldseekDatabase.BFVD],
        min_prob=0.80,
        max_evalue=1e-3,
        min_tm_score=0.50,
        min_lddt=0.50,
        hits=[
            StructuralSearchHit(
                target_id="AF-P04637-F1-model_v4",
                database=FoldseekDatabase.AFDB50,
                prob=0.98,
                evalue=1e-6,
                tm_score=0.86,
                lddt=0.81,
                artifact_ref="${foldseek_run.hit_01}",
            )
        ],
    )


class TestStructuralSearchTypes:
    """AST serialization and alias parsing tests."""

    def test_contract_round_trip(self) -> None:
        contract = _build_valid_contract()
        rebuilt = StructuralSearchContract.from_dict(contract.to_dict())
        assert rebuilt.contract_id == "foldseek_test_01"
        assert rebuilt.search_mode == StructuralSearchMode.MONOMER_3DI
        assert len(rebuilt.databases) == 2
        assert len(rebuilt.hits) == 1

    def test_gfl_ast_alias_parsing(self) -> None:
        contract_dict = _build_valid_contract().to_dict()
        ast_primary = GFLAST.from_dict({"structural_search": contract_dict})
        ast_alias = GFLAST.from_dict({"foldseek_query": contract_dict})
        assert isinstance(ast_primary.structural_search, StructuralSearchContract)
        assert isinstance(ast_alias.structural_search, StructuralSearchContract)
        assert "structural_search" in ast_primary.to_dict()


class TestStructuralSearchAuditor:
    """Deterministic 3Di search audit gate tests."""

    def test_valid_contract_passes(self) -> None:
        report = StructuralSearchAuditor.audit(_build_valid_contract())
        assert report.passed is True
        assert report.hit_count == 1
        assert report.evidence_status == "STRUCTURAL_SEARCH_VERIFIED"
        assert len(report.verification_hash) == 64

    def test_rejects_non_3d_sequence_or_gene_name_input(self) -> None:
        contract = _build_valid_contract()
        contract.query_structure = "TP53"
        report = StructuralSearchAuditor.audit(contract)
        assert report.passed is False
        assert any("query_structure" in v for v in report.violations)

    def test_rejects_unsupported_database(self) -> None:
        contract = _build_valid_contract()
        contract.databases = ["custom_unverified_db"]
        report = StructuralSearchAuditor.audit(contract)
        assert report.passed is False
        assert any("Unsupported Foldseek database" in v for v in report.violations)

    def test_rejects_hit_failing_thresholds_and_artifact_ref(self) -> None:
        contract = _build_valid_contract()
        contract.hits[0].prob = 0.45
        contract.hits[0].evalue = 0.1
        contract.hits[0].artifact_ref = "0.45_raw_prob"
        report = StructuralSearchAuditor.audit(contract)
        assert report.passed is False
        assert any("min_prob" in v for v in report.violations)
        assert any("max_evalue" in v for v in report.violations)
        assert any("artifact_ref" in v for v in report.violations)


class TestStructuralSearchValidator:
    """End-to-end parser + semantic validator integration tests."""

    def test_validate_official_exemplar(self) -> None:
        exemplar = Path(__file__).resolve().parents[2] / "examples" / "features" / "foldseek_structural_search.gfl"
        ast = parse_gfl(exemplar.read_text(encoding="utf-8"))
        result = EnhancedSemanticValidator().validate_ast(ast)
        assert result.is_valid, f"Validation errors: {[e.message for e in result.errors]}"

    def test_validator_rejects_invalid_foldseek_query(self) -> None:
        gfl_text = """
foldseek_query:
  contract_id: "bad_foldseek_01"
  query_structure: "MVLSPADKTNVKAAWGKVGAHAGEYGAEALERMFLSFPTTKTYFPHF"
  search_mode: "multimer_complex"
  databases:
    - "unknown_db"
"""
        ast = parse_gfl(gfl_text)
        result = EnhancedSemanticValidator().validate_ast(ast)
        assert not result.is_valid
        assert len(result.errors) >= 2
