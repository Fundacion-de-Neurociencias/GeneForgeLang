"""The Foldseek plugin is discoverable and enforces physical 3D inputs."""

from __future__ import annotations

import importlib.metadata
from pathlib import Path

import pytest

pytest.importorskip("gfl_plugin_foldseek")


def _load():
    points = [p for p in importlib.metadata.entry_points(group="gfl.plugins") if p.name == "foldseek"]
    if not points:
        pytest.skip("gfl-plugin-foldseek is importable but not installed")
    return points[0].load()


def test_entry_point_loads_the_plugin() -> None:
    plugin = _load()()
    assert plugin.name == "foldseek"
    assert plugin.version


def test_dry_run_carries_no_computed_claim(tmp_path: Path) -> None:
    from geneforgelang.provenance import provenance_of

    cif = tmp_path / "design.cif"
    cif.write_text("data_design\n", encoding="utf-8")
    res = _load()().process({"query_structure": str(cif), "databases": ["afdb50"], "dry_run": True})
    assert res["status"] == "dry_run"
    assert provenance_of(res) is None
