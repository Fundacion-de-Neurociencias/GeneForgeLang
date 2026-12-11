#!/usr/bin/env python3
"""Test script for AlphaGenomePlugin functionality."""

import logging
import sys
import os

# Add the current directory to the path so we can import gfl
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from geneforgelang.plugins.alpha_genome_plugin import AlphaGenomePlugin

def test_predict_functional_tracks():
    """Test the predict_functional_tracks method of AlphaGenomePlugin."""
    plugin = AlphaGenomePlugin()
    
    # Test with valid parameters
    sequence = "ATCG"
    tracks = ["track1", "track2"]
    variants = [{"pos": 10, "ref": "A", "alt": "T"}]
    params = {
        "sequence": sequence,
        "tracks": tracks,
        "variants": variants
    }
    
    result = plugin.execute("predict_functional_tracks", params, {})
    
    assert result["sequence"] == sequence
    assert len(result["predicted_tracks"]) == 2
    assert len(result["variant_effects"]) == 1
    
    # Test with missing sequence parameter
    invalid_params = {
        "tracks": tracks,
        "variants": variants
    }
    
    try:
        plugin.execute("predict_functional_tracks", invalid_params, {})
    except ValueError as e:
        assert str(e) == "Parameter 'sequence' is required for predict_functional_tracks."
    
    # Test with empty tracks parameter
    invalid_params = {
        "sequence": sequence,
        "tracks": [],
        "variants": variants
    }
    
    try:
        plugin.execute("predict_functional_tracks", invalid_params, {})
    except ValueError as e:
        assert str(e) == "Parameter 'tracks' must be a non-empty list for predict_functional_tracks."
