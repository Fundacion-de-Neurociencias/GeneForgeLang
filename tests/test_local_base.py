import pytest
from src.geneforgelang.plugins.base import BaseGFLPlugin, BaseGeneratorPlugin, BaseOptimizerPlugin
from typing import Any

class MockGeneratorPlugin(BaseGeneratorPlugin):
    def generate(self, params: dict[str, Any]) -> dict[str, Any]:
        return {"generated": True}

class MockOptimizerPlugin(BaseOptimizerPlugin):
    def optimize(self, params: dict[str, Any]) -> dict[str, Any]:
        return {"optimized": True}

# Implementing BaseGFLPlugin with a concrete method
class ConcreteBaseGFLPlugin(BaseGFLPlugin):
    def process(self, data: dict[str, Any]) -> dict[str, Any]:
        return {"processed": True}

def test_base_gfl_plugin():
    plugin = ConcreteBaseGFLPlugin()
    assert plugin.name == "BasePlugin"
    assert plugin.description == "Base plugin class"
    assert plugin.version == "1.0.0"

def test_base_generator_plugin_process():
    plugin = MockGeneratorPlugin()
    result = plugin.process({"key": "value"})
    assert result == {"generated": True}

def test_base_optimizer_plugin_process():
    plugin = MockOptimizerPlugin()
    result = plugin.process({"key": "value"})
    assert result == {"optimized": True}
