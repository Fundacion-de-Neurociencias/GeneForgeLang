"""Unit tests for CellGemma-inspired treatment response extensions in VirtualCellPerturbationContract."""

from __future__ import annotations

from pathlib import Path

from geneforgelang.core.gftypes import VirtualCellPerturbationContract
from geneforgelang.core.parser import parse_gfl
from geneforgelang.core.validator import EnhancedSemanticValidator


class TestVirtualCellCellGemmaTypes:
    """AST serialization and backwards compatibility tests."""

    def test_round_trip_with_cellgemma_fields(self) -> None:
        contract = VirtualCellPerturbationContract(
            simulation_id="sim_cg_01",
            cell_type="human_lung_adenocarcinoma",
            target_gene_or_compound="novel_egfr_inhibitor",
            delta_tracking_only=True,
            baseline_control_ref="${untreated.profile}",
            resistance_escape_pathways=["MET_amplification"],
            gene_vocabulary_mode="whole_gene_hgnc",
            gene_vocabulary_size=20000,
            is_novel_compound=True,
            compound_smiles="CCO",
            local_ppi_network=["EGFR", "GRB2"],
        )
        rebuilt = VirtualCellPerturbationContract.from_dict(contract.to_dict())
        assert rebuilt.delta_tracking_only is True
        assert rebuilt.baseline_control_ref == "${untreated.profile}"
        assert rebuilt.gene_vocabulary_size == 20000
        assert rebuilt.is_novel_compound is True
        assert rebuilt.compound_smiles == "CCO"
        assert rebuilt.local_ppi_network == ["EGFR", "GRB2"]

    def test_backwards_compatible_defaults(self) -> None:
        rebuilt = VirtualCellPerturbationContract.from_dict(
            {
                "simulation_id": "legacy_sim",
                "cell_type": "K562",
                "target_gene_or_compound": "TP53",
            }
        )
        assert rebuilt.delta_tracking_only is False
        assert rebuilt.is_novel_compound is False
        assert rebuilt.gene_vocabulary_mode == "whole_gene_hgnc"
        assert rebuilt.gene_vocabulary_size == 20000


class TestVirtualCellCellGemmaValidator:
    """Semantic validator tests for treatment-delta and zero-shot compound rules."""

    def test_validate_official_exemplar(self) -> None:
        exemplar = Path(__file__).resolve().parents[2] / "examples" / "features" / "cellgemma_treatment_response.gfl"
        ast = parse_gfl(exemplar.read_text(encoding="utf-8"))
        result = EnhancedSemanticValidator().validate_ast(ast)
        assert result.is_valid, f"Validation errors: {[e.message for e in result.errors]}"

    def test_rejects_delta_tracking_without_baseline_control_ref(self) -> None:
        gfl_text = """
virtual_cell:
  simulation_id: "bad_delta_01"
  cell_type: "K562"
  target_gene_or_compound: "BCR_ABL"
  delta_tracking_only: true
"""
        ast = parse_gfl(gfl_text)
        result = EnhancedSemanticValidator().validate_ast(ast)
        assert not result.is_valid
        assert any("baseline_control_ref" in e.message for e in result.errors)

    def test_rejects_novel_compound_without_smiles_or_ppi(self) -> None:
        gfl_text = """
virtual_cell:
  simulation_id: "bad_novel_01"
  cell_type: "MCF7"
  target_gene_or_compound: "compound_z"
  is_novel_compound: true
"""
        ast = parse_gfl(gfl_text)
        result = EnhancedSemanticValidator().validate_ast(ast)
        assert not result.is_valid
        messages = " | ".join(e.message for e in result.errors)
        assert "compound_smiles" in messages
        assert "local_ppi_network" in messages
