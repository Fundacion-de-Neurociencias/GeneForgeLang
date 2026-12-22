"""The RNA-seq module plugin is discoverable and never starts a run by default."""

import importlib.metadata

import pytest

pytest.importorskip("gfl_plugin_rnaseq_splam")


def _load():
    points = [p for p in importlib.metadata.entry_points(group="gfl.plugins") if p.name == "rnaseq_splam"]
    if not points:
        pytest.skip("gfl-plugin-rnaseq-splam is importable but not installed")
    return points[0].load()


def test_entry_point_loads_the_plugin() -> None:
    plugin = _load()()
    assert plugin.name == "rnaseq_splam"
    assert plugin.version


def test_generic_data_does_not_start_a_run() -> None:
    from gfl_plugin_rnaseq_splam.runner import RnaseqModuleError

    with pytest.raises(RnaseqModuleError, match="action"):
        _load()().process({})
