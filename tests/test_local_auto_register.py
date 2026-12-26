#!/usr/bin/env python3
"""Unit tests for geneforgelang.plugins.auto_register."""

import importlib
import logging
import sys
from pathlib import Path

import pytest

from geneforgelang.plugins import auto_register as auto_register_module
from geneforgelang.plugins.auto_register import (
    _register_genesis_plugins,
    auto_register_example_plugins,
    get_available_plugins_info,
)

LOGGER_NAME = "geneforgelang.plugins.auto_register"

# The module resolves the genesis plugin directory relative to its own file:
# Path(__file__).parent.parent.parent / "examples" / "gfl-genesis" / "plugins"
GENESIS_PLUGINS_PATH = (
    Path(auto_register_module.__file__).resolve().parent.parent.parent
    / "examples"
    / "gfl-genesis"
    / "plugins"
)

EXPECTED_INFO_KEYS = {
    "generators",
    "optimizers",
    "total_generators",
    "total_optimizers",
}


# ---------------------------------------------------------------------------
# Module import / auto-registration behaviour
# ---------------------------------------------------------------------------


def test_module_import_succeeds():
    """Importing the module (which auto-registers plugins) must not raise."""
    assert auto_register_module is not None
    assert callable(auto_register_module.auto_register_example_plugins)
    assert callable(auto_register_module._register_genesis_plugins)
    assert callable(auto_register_module.get_available_plugins_info)


def test_auto_register_example_plugins_does_not_raise():
    """The public entry point must swallow missing example plugins."""
    auto_register_example_plugins()  # must not raise


def test_auto_register_example_plugins_is_repeatable():
    """Calling registration twice must be safe (idempotent, no exceptions)."""
    auto_register_example_plugins()
    auto_register_example_plugins()


def test_auto_register_logs_genesis_lookup(caplog):
    """Registration should log where it looks for genesis plugins."""
    with caplog.at_level(logging.INFO, logger=LOGGER_NAME):
        auto_register_example_plugins()

    messages = [record.getMessage() for record in caplog.records]
    assert any("Looking for genesis plugins at:" in message for message in messages)
    assert any(str(GENESIS_PLUGINS_PATH) in message for message in messages)


# ---------------------------------------------------------------------------
# _register_genesis_plugins
# ---------------------------------------------------------------------------


def test_genesis_plugins_path_layout():
    """The genesis plugin path is derived from the module location."""
    assert GENESIS_PLUGINS_PATH.parts[-3:] == ("examples", "gfl-genesis", "plugins")
    assert GENESIS_PLUGINS_PATH.is_absolute()


def test_register_genesis_plugins_does_not_raise():
    """Registration must never propagate exceptions to the caller."""
    _register_genesis_plugins()


def test_register_genesis_plugins_adds_examples_path_when_present():
    """If the genesis directory exists it is prepended to sys.path."""
    if not GENESIS_PLUGINS_PATH.exists():
        pytest.skip("genesis example plugins are not present in this checkout")

    before = list(sys.path)
    _register_genesis_plugins()

    assert str(GENESIS_PLUGINS_PATH) in sys.path
    # Nothing else should have been removed from sys.path.
    assert all(entry in sys.path for entry in before)


def test_register_genesis_plugins_repeated_calls_are_safe():
    """Repeated registration must not raise even if paths accumulate."""
    _register_genesis_plugins()
    _register_genesis_plugins()


@pytest.mark.parametrize(
    "relative_plugin_path, module_name, class_name",
    [
        (
            "gfl-plugin-ontarget-scorer/gfl_plugin_ontarget_scorer/plugin.py",
            "ontarget_plugin",
            "OnTargetScorerPlugin",
        ),
        (
            "gfl-plugin-offtarget-scorer/gfl_plugin_offtarget_scorer/plugin.py",
            "offtarget_plugin",
            "OffTargetScorerPlugin",
        ),
        (
            "gfl-crispr-evaluator/gfl_crispr_evaluator/plugin.py",
            "crispr_evaluator_plugin",
            "CRISPREvaluatorPlugin",
        ),
    ],
)
def test_genesis_plugin_files_are_loadable(
    relative_plugin_path, module_name, class_name
):
    """The plugin files referenced by the module expose their plugin classes."""
    plugin_path = GENESIS_PLUGINS_PATH / relative_plugin_path
    if not plugin_path.exists():
        pytest.skip(f"{plugin_path} is not present in this checkout")

    spec = importlib.util.spec_from_file_location(module_name, plugin_path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert hasattr(module, class_name)


# ---------------------------------------------------------------------------
# get_available_plugins_info
# ---------------------------------------------------------------------------


def test_get_available_plugins_info_structure():
    """The info dict always has the documented keys and value types."""
    info = get_available_plugins_info()

    assert isinstance(info, dict)
    assert set(info.keys()) == EXPECTED_INFO_KEYS
    assert isinstance(info["generators"], list)
    assert isinstance(info["optimizers"], list)
    assert isinstance(info["total_generators"], int)
    assert isinstance(info["total_optimizers"], int)


def test_get_available_plugins_info_counts_are_consistent():
    """Totals must match the length of the corresponding lists."""
    info = get_available_plugins_info()

    assert info["total_generators"] == len(info["generators"])
    assert info["total_optimizers"] == len(info["optimizers"])
    assert info["total_generators"] >= 0
    assert info["total_optimizers"] >= 0


def test_get_available_plugins_info_entries_are_strings():
    """Plugin names must be plain strings."""
    info = get_available_plugins_info()

    for name in info["generators"] + info["optimizers"]:
        assert isinstance(name, str)
        assert name


def test_get_available_plugins_info_returns_fresh_dicts():
    """Each call returns an independent dict (no shared mutable state)."""
    first = get_available_plugins_info()
    second = get_available_plugins_info()

    assert first == second
    assert first is not second

    first["generators"].append("__sentinel__")
    assert "__sentinel__" not in get_available_plugins_info()["generators"]


def test_get_available_plugins_info_falls_back_on_error(monkeypatch):
    """Failures while querying interfaces yield an empty, well-formed result."""
    interfaces = importlib.import_module("geneforgelang.plugins.interfaces")

    def _boom():
        raise RuntimeError("plugin registry unavailable")

    monkeypatch.setattr(
        interfaces, "get_available_generators", _boom, raising=False
    )
    monkeypatch.setattr(
        interfaces, "get_available_optimizers", _boom, raising=False
    )

    info = get_available_plugins_info()

    assert info == {
        "generators": [],
        "optimizers": [],
        "total_generators": 0,
        "total_optimizers": 0,
    }


def test_get_available_plugins_info_logs_warning_on_error(monkeypatch, caplog):
    """A failure to gather plugin info is reported as a warning."""
    interfaces = importlib.import_module("geneforgelang.plugins.interfaces")

    def _boom():
        raise RuntimeError("plugin registry unavailable")

    monkeypatch.setattr(
        interfaces, "get_available_generators", _boom, raising=False
    )

    with caplog.at_level(logging.WARNING, logger=LOGGER_NAME):
        get_available_plugins_info()

    assert any(
        "Failed to get plugin information" in record.getMessage()
        for record in caplog.records
    )


def test_full_registration_flow_then_info():
    """Registering plugins explicitly still yields a valid info payload."""
    auto_register_example_plugins()
    info = get_available_plugins_info()

    assert set(info.keys()) == EXPECTED_INFO_KEYS
    assert info["total_generators"] == len(info["generators"])
    assert info["total_optimizers"] == len(info["optimizers"])
