import pytest
from geneforgelang.plugins.alpha_genome_plugin import AlphaGenomePlugin

def test_predict_functional_tracks_success():
    plugin = AlphaGenomePlugin()
    params = {
        "sequence": "ATCG",
        "tracks": ["track1", "track2"],
        "variants": [{"pos": 1, "ref": "A", "alt": "T"}]
    }
    result = plugin.execute("predict_functional_tracks", params, {})
    assert result["sequence"] == "ATCG"
    assert "track1" in result["predicted_tracks"]
    assert "track2" in result["predicted_tracks"]
    assert "1_A>T" in result["variant_effects"]

def test_predict_functional_tracks_missing_sequence():
    plugin = AlphaGenomePlugin()
    params = {
        "tracks": ["track1", "track2"],
        "variants": [{"pos": 1, "ref": "A", "alt": "T"}]
    }
    with pytest.raises(ValueError) as exc_info:
        plugin.execute("predict_functional_tracks", params, {})
    assert str(exc_info.value) == "Parameter 'sequence' is required for predict_functional_tracks."

def test_predict_functional_tracks_empty_tracks():
    plugin = AlphaGenomePlugin()
    params = {
        "sequence": "ATCG",
        "tracks": [],
        "variants": [{"pos": 1, "ref": "A", "alt": "T"}]
    }
    with pytest.raises(ValueError) as exc_info:
        plugin.execute("predict_functional_tracks", params, {})
    assert str(exc_info.value) == "Parameter 'tracks' must be a non-empty list for predict_functional_tracks."

def test_predict_functional_tracks_unimplemented_method():
    plugin = AlphaGenomePlugin()
    with pytest.raises(NotImplementedError) as exc_info:
        plugin.execute("unknown_method", {}, {})
    assert str(exc_info.value) == "AlphaGenome method 'unknown_method' not implemented in simulation."
