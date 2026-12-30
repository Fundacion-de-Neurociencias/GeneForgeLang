"""Unit tests for gfl_plugin_foldseek runner validation and dry-run plan."""

from __future__ import annotations

from pathlib import Path

import pytest
from gfl_plugin_foldseek.runner import FoldseekRunnerError, execute


def test_rejects_missing_or_non_3d_input(tmp_path: Path) -> None:
    with pytest.raises(FoldseekRunnerError, match="query_structure"):
        execute({"query_structure": "TP53"})

    missing = tmp_path / "missing.cif"
    with pytest.raises(FoldseekRunnerError, match="not found"):
        execute({"query_structure": str(missing)})


def test_rejects_unsupported_database(tmp_path: Path) -> None:
    cif = tmp_path / "sample.cif"
    cif.write_text("data_test\n", encoding="utf-8")
    with pytest.raises(FoldseekRunnerError, match="Unsupported database"):
        execute({"query_structure": str(cif), "databases": ["not_a_foldseek_db"]})


def test_dry_run_returns_validated_plan(tmp_path: Path) -> None:
    pdb = tmp_path / "binder.pdb"
    pdb.write_text("ATOM      1  N   ALA A   1       0.000   0.000   0.000  1.00 90.00           N\n", encoding="utf-8")
    res = execute(
        {
            "query_structure": str(pdb),
            "search_mode": "multimer_complex",
            "databases": ["afdb50", "bfvd"],
            "dry_run": True,
        }
    )
    assert res["status"] == "dry_run"
    assert res["search_mode"] == "multimer_complex"
    assert res["databases"] == ["afdb50", "bfvd"]
    assert res["hits"] == []
