#!/usr/bin/env python3
"""Unit tests for the AlphaGenome simulation plugin."""

import os
import sys

import pytest

# Make the package importable whether tests are run from the repo root
# (``src.geneforgelang...``) or with ``src`` on the path (``geneforgelang...``).
_REPO_ROOT = os.path.dirname(os.path.abspath(__file__))
_SRC_DIR = os.path.join(_REPO_ROOT, "src")
for _p in (_REPO_ROOT, _SRC_DIR):
    if _p not in sys.path:
        sys.path.insert(0, _p)

try:  # pragma: no cover - import shim
    from src.geneforgelang.plugins.alpha_genome_plugin import AlphaGenomePlugin
except ImportError:  # pragma: no cover - import shim
    from geneforgelang.plugins.alpha_genome_plugin import AlphaGenomePlugin


@pytest.fixture
def plugin():
    return AlphaGenomePlugin()


def test_predict_returns_expected_structure(plugin):
    result = plugin.execute(
        "predict_functional_tracks",
        {"sequence": "ACGTACGT", "tracks": ["rna", "chromatin"]},
        {},
    )

    assert isinstance(result, dict)
    assert set(result.keys()) == {"sequence", "predicted_tracks", "variant_effects"}
    assert result["sequence"] == "ACGTACGT"
    assert set(result["predicted_tracks"].keys()) == {"rna", "chromatin"}
    assert result["variant_effects"] == {}


def test_predicted_track_values_reference_track_and_sequence(plugin):
    result = plugin.execute(
        "predict_functional_tracks",
        {"sequence": "TTTT", "tracks": ["enhancer"]},
        {},
    )

    value = result["predicted_tracks"]["enhancer"]
    assert isinstance(value, str)
    assert "enhancer" in value
    assert "TTTT" in value


def test_missing_sequence_raises_value_error(plugin):
    with pytest.raises(ValueError) as excinfo:
        plugin.execute("predict_functional_tracks", {"tracks": ["rna"]}, {})

    assert "sequence" in str(excinfo.value)


def test_empty_sequence_raises_value_error(plugin):
    with pytest.raises(ValueError):
        plugin.execute(
            "predict_functional_tracks",
            {"sequence": "", "tracks": ["rna"]},
            {},
        )


def test_none_sequence_raises_value_error(plugin):
    with pytest.raises(ValueError):
        plugin.execute(
            "predict_functional_tracks",
            {"sequence": None, "tracks": ["rna"]},
            {},
        )


def test_tracks_must_be_a_list(plugin):
    with pytest.raises(ValueError) as excinfo:
        plugin.execute(
            "predict_functional_tracks",
            {"sequence": "ACGT", "tracks": "rna"},
            {},
        )

    assert "tracks" in str(excinfo.value)


def test_empty_tracks_list_raises_value_error(plugin):
    with pytest.raises(ValueError) as excinfo:
        plugin.execute(
            "predict_functional_tracks",
            {"sequence": "ACGT", "tracks": []},
            {},
        )

    assert "tracks" in str(excinfo.value)


def test_missing_tracks_raises_value_error(plugin):
    with pytest.raises(ValueError):
        plugin.execute("predict_functional_tracks", {"sequence": "ACGT"}, {})


def test_variants_default_to_empty_effects(plugin):
    result = plugin.execute(
        "predict_functional_tracks",
        {"sequence": "ACGT", "tracks": ["rna"]},
        {},
    )

    assert result["variant_effects"] == {}


def test_variant_effects_are_keyed_and_populated(plugin):
    variants = [
        {"pos": 12, "ref": "A", "alt": "T"},
        {"pos": 40, "ref": "CG", "alt": "C"},
    ]

    result = plugin.execute(
        "predict_functional_tracks",
        {"sequence": "ACGT" * 12, "tracks": ["rna"], "variants": variants},
        {},
    )

    effects = result["variant_effects"]
    assert set(effects.keys()) == {"12_A>T", "40_CG>C"}
    for entry in effects.values():
        assert entry["gene_expression_lfc"] == 0.5
        assert entry["chromatin_accessibility_score"] == 0.8
        assert entry["splicing_impact"] == "high"


def test_variant_with_missing_fields_still_produces_entry(plugin):
    result = plugin.execute(
        "predict_functional_tracks",
        {"sequence": "ACGT", "tracks": ["rna"], "variants": [{"pos": 3}]},
        {},
    )

    effects = result["variant_effects"]
    assert len(effects) == 1
    assert "3_" in next(iter(effects.keys()))


def test_unknown_method_raises_not_implemented(plugin):
    with pytest.raises(NotImplementedError) as excinfo:
        plugin.execute("train_model", {"sequence": "ACGT"}, {})

    assert "train_model" in str(excinfo.value)


def test_symbol_table_is_accepted_and_ignored(plugin):
    symbol_table = {"genes": {"BRCA1": {"start": 1}}}
    result = plugin.execute(
        "predict_functional_tracks",
        {"sequence": "ACGT", "tracks": ["rna"]},
        symbol_table,
    )

    assert result["sequence"] == "ACGT"


def test_plugin_is_reusable_across_calls(plugin):
    first = plugin.execute(
        "predict_functional_tracks",
        {"sequence": "AAA", "tracks": ["rna"]},
        {},
    )
    second = plugin.execute(
        "predict_functional_tracks",
        {"sequence": "CCC", "tracks": ["chromatin"]},
        {},
    )

    assert first["sequence"] == "AAA"
    assert second["sequence"] == "CCC"
    assert first["predicted_tracks"] != second["predicted_tracks"]
