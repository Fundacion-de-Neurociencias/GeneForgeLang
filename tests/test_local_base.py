#!/usr/bin/env python3
"""Test script for base plugin classes in GFL."""

import os
import sys
from pathlib import Path

# Add the current directory to the path so we can import gfl
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from geneforgelang.plugins.base import BaseGFLPlugin, BaseGeneratorPlugin, BaseOptimizerPlugin


def test_base_gfl_plugin():
    """Test the BaseGFLPlugin class."""
    plugin = BaseGFLPlugin()
    assert plugin.name == "BasePlugin"
    assert plugin.description == "Base plugin class"
    assert plugin.version == "1.0.0"

    with pytest.raises(NotImplementedError):
        plugin.process({})


def test_base_generator_plugin():
    """Test the BaseGeneratorPlugin class."""
    plugin = BaseGeneratorPlugin()
    assert plugin.name == "BasePlugin"
    assert plugin.description == "Base plugin class"
    assert plugin.version == "1.0.0"

    with pytest.raises(NotImplementedError):
        plugin.generate({})

    with pytest.raises(NotImplementedError):
        plugin.process({})


def test_base_optimizer_plugin():
    """Test the BaseOptimizerPlugin class."""
    plugin = BaseOptimizerPlugin()
    assert plugin.name == "BasePlugin"
    assert plugin.description == "Base plugin class"
    assert plugin.version == "1.0.0"

    with pytest.raises(NotImplementedError):
        plugin.optimize({})

    with pytest.raises(NotImplementedError):
        plugin.process({})
