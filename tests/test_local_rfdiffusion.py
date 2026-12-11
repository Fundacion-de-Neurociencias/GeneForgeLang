#!/usr/bin/env python3
"""Test script for RFdiffusion plugin."""

import pytest
from geneforgelang.plugins.rfdiffusion import RFdiffusionPlugin, EntityType

# Ensure torch is imported before using it in tests
try:
    import torch
except ImportError:
    torch = None  # type: ignore[assignment]

def test_rfdiffusion_plugin_name():
    """Test the name property of RFdiffusionPlugin."""
    plugin = RFdiffusionPlugin()
    assert plugin.name == "rfdiffusion"

def test_rfdiffusion_plugin_version():
    """Test the version property of RFdiffusionPlugin."""
    plugin = RFdiffusionPlugin()
    assert plugin.version == "1.0.0"

def test_rfdiffusion_plugin_supported_entities():
    """Test the supported_entities property of RFdiffusionPlugin."""
    plugin = RFdiffusionPlugin()
    assert plugin.supported_entities == [EntityType.PROTEIN_SEQUENCE]

def test_rfdiffusion_plugin_generate_protein_sequence():
    """Test the generate method with a protein sequence entity."""
    plugin = RFdiffusionPlugin()
    candidates = plugin.generate(
        entity=EntityType.PROTEIN_SEQUENCE.value,
        objective={},
        constraints=[],
        count=1,
        mode="unconditional",
        input_pdb=None,
        motifs=None,
        length=50,
        device="cpu"
    )
    assert len(candidates) == 1
    candidate = candidates[0]
    assert candidate.sequence == "X" * 50
    assert candidate.properties["mode"] == "unconditional"
    assert candidate.properties["device"] == "cpu"

def test_rfdiffusion_plugin_generate_invalid_entity():
    """Test the generate method with an invalid entity type."""
    plugin = RFdiffusionPlugin()
    with pytest.raises(ValueError) as excinfo:
        plugin.generate(
            entity="invalid",
            objective={},
            constraints=[],
            count=1,
            mode="unconditional",
            input_pdb=None,
            motifs=None,
            length=50,
            device="cpu"
        )
    assert "RFdiffusionPlugin only supports ProteinSequence" in str(excinfo.value)

def test_rfdiffusion_plugin_generate_invalid_mode():
    """Test the generate method with an invalid mode."""
    plugin = RFdiffusionPlugin()
    with pytest.raises(ValueError) as excinfo:
        plugin.generate(
            entity=EntityType.PROTEIN_SEQUENCE.value,
            objective={},
            constraints=[],
            count=1,
            mode="invalid",
            input_pdb=None,
            motifs=None,
            length=50,
            device="cpu"
        )
    assert "Invalid or missing 'mode' for RFdiffusion" in str(excinfo.value)

def test_rfdiffusion_plugin_generate_with_gpu():
    """Test the generate method with GPU device."""
    if torch is not None and torch.cuda.is_available():
        plugin = RFdiffusionPlugin()
        candidates = plugin.generate(
            entity=EntityType.PROTEIN_SEQUENCE.value,
            objective={},
            constraints=[],
            count=1,
            mode="unconditional",
            input_pdb=None,
            motifs=None,
            length=50,
            device="gpu"
        )
        assert len(candidates) == 1
        candidate = candidates[0]
        assert candidate.sequence == "X" * 50
        assert candidate.properties["mode"] == "unconditional"
        assert candidate.properties["device"] == "cuda"
    else:
        pytest.skip("GPU is not available for testing.")
