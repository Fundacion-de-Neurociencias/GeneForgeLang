#!/usr/bin/env python3
"""Unit tests for geneforgelang.plugins.base."""

import inspect
import os
import sys

import pytest

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.dirname(_HERE)
for _p in (_HERE, os.path.join(_ROOT, "src")):
    if os.path.isdir(_p) and _p not in sys.path:
        sys.path.insert(0, _p)

from geneforgelang.plugins.base import (  # noqa: E402
    BaseGFLPlugin,
    BaseGeneratorPlugin,
    BaseOptimizerPlugin,
)


# ---------------------------------------------------------------------------
# Concrete test doubles (real subclasses, no mocking)
# ---------------------------------------------------------------------------


class SimplePlugin(BaseGFLPlugin):
    """Minimal concrete plugin implementing only `process`."""

    def process(self, data):
        return {"echo": data}


class RecordingGenerator(BaseGeneratorPlugin):
    """Generator that records the payload it was handed."""

    def __init__(self):
        super().__init__()
        self.calls = []

    def generate(self, params):
        self.calls.append(params)
        return {"generated": params.get("count", 0)}


class RecordingOptimizer(BaseOptimizerPlugin):
    """Optimizer that records the payload it was handed."""

    def __init__(self):
        super().__init__()
        self.calls = []

    def optimize(self, params):
        self.calls.append(params)
        return {"optimized": params.get("target")}


class DualPlugin(BaseGeneratorPlugin, BaseOptimizerPlugin):
    """Plugin implementing both generator and optimizer contracts."""

    def generate(self, params):
        return {"kind": "generate", "params": params}

    def optimize(self, params):
        return {"kind": "optimize", "params": params}


class OnlyGenerate(BaseGeneratorPlugin):
    """Implements only `generate`; `process` comes from the base class."""

    def generate(self, params):
        return {"generated": params.get("count", 0)}


class OnlyOptimize(BaseOptimizerPlugin):
    """Implements only `optimize`; `process` comes from the base class."""

    def optimize(self, params):
        return {"optimized": params.get("target")}


# ---------------------------------------------------------------------------
# BaseGFLPlugin
# ---------------------------------------------------------------------------


def test_base_plugin_is_abstract():
    """BaseGFLPlugin cannot be instantiated directly."""
    with pytest.raises(TypeError):
        BaseGFLPlugin()


def test_base_plugin_requires_process_implementation():
    """A subclass that omits `process` stays abstract."""

    class Incomplete(BaseGFLPlugin):
        pass

    with pytest.raises(TypeError, match="process"):
        Incomplete()


def test_base_plugin_abstract_method_named_process():
    """The abstract method set contains exactly `process`."""
    assert BaseGFLPlugin.__abstractmethods__ == frozenset({"process"})


def test_base_plugin_default_attributes():
    """Fresh instances expose the documented defaults."""
    plugin = SimplePlugin()
    assert plugin.name == "BasePlugin"
    assert plugin.description == "Base plugin class"
    assert plugin.version == "1.0.0"


def test_base_plugin_attributes_are_per_instance():
    """Mutating one instance's metadata does not leak to another."""
    a = SimplePlugin()
    b = SimplePlugin()
    a.name = "Custom"
    a.version = "9.9.9"
    assert b.name == "BasePlugin"
    assert b.version == "1.0.0"


def test_base_plugin_init_overrides_class_level_metadata():
    """Instance attributes set in __init__ shadow class-level defaults."""

    class Declared(BaseGFLPlugin):
        name = "ClassLevel"
        description = "Class level"
        version = "0.0.1"

        def process(self, data):
            return data

    plugin = Declared()
    assert plugin.name == "BasePlugin"
    assert plugin.description == "Base plugin class"
    assert plugin.version == "1.0.0"


def test_base_plugin_process_returns_caller_payload():
    """`process` returns exactly what the concrete implementation produces."""
    plugin = SimplePlugin()
    payload = {"a": 1}
    assert plugin.process(payload) == {"echo": payload}


def test_base_plugin_process_accepts_empty_dict():
    """Empty payloads are passed through untouched."""
    assert SimplePlugin().process({}) == {"echo": {}}


def test_base_plugin_is_abc_and_subclass_of_abc():
    """The base class is built on `abc`."""
    from abc import ABC

    assert issubclass(BaseGFLPlugin, ABC)
    assert inspect.isabstract(BaseGFLPlugin)


def test_base_plugin_metaclass_is_abcmeta():
    """All plugin bases share the ABCMeta metaclass."""
    from abc import ABCMeta

    assert isinstance(BaseGFLPlugin, ABCMeta)
    assert isinstance(BaseGeneratorPlugin, ABCMeta)
    assert isinstance(BaseOptimizerPlugin, ABCMeta)


# ---------------------------------------------------------------------------
# BaseGeneratorPlugin
# ---------------------------------------------------------------------------


def test_generator_plugin_is_abstract():
    """BaseGeneratorPlugin cannot be instantiated directly."""
    with pytest.raises(TypeError):
        BaseGeneratorPlugin()


def test_generator_plugin_abstract_methods():
    """Only `generate` remains abstract; `process` is inherited concretely."""
    assert BaseGeneratorPlugin.__abstractmethods__ == frozenset({"generate"})
    assert "process" not in BaseGeneratorPlugin.__abstractmethods__


def test_generator_plugin_is_subclass_of_base_plugin():
    """Generators are GFL plugins."""
    assert issubclass(BaseGeneratorPlugin, BaseGFLPlugin)


def test_generator_plugin_requires_generate():
    """A subclass without `generate` stays abstract."""

    class NoGenerate(BaseGeneratorPlugin):
        pass

    with pytest.raises(TypeError, match="generate"):
        NoGenerate()


def test_generator_plugin_process_only_is_not_enough():
    """Implementing `process` does not satisfy the `generate` contract."""

    class ProcessOnly(BaseGeneratorPlugin):
        def process(self, data):
            return data

    assert inspect.isabstract(ProcessOnly)
    with pytest.raises(TypeError, match="generate"):
        ProcessOnly()


def test_generator_plugin_concrete_instance():
    """A concrete generator can be instantiated and used."""
    plugin = GeneratorPlugin()
    assert isinstance(plugin, BaseGeneratorPlugin)
    assert isinstance(plugin, BaseGFLPlugin)
    assert plugin.__abstractmethods__ == frozenset()


class GeneratorPlugin(BaseGeneratorPlugin):
    """Concrete generator plugin."""

    def generate(self, params):
        return {"generated": params.get("count", 0)}


def test_generator_plugin_process_delegates_to_generate():
    """`process` forwards its argument to `generate`."""
    plugin = RecordingGenerator()
    payload = {"count": 3}
    assert plugin.process(payload) == {"generated": 3}
    assert plugin.calls == [payload]


def test_generator_plugin_generate_default_count():
    """Missing `count` falls back to zero in the test double."""
    plugin = RecordingGenerator()
    assert plugin.generate({}) == {"generated": 0}


def test_generator_plugin_abstract_marker_can_be_satisfied_by_inherited_method():
    """Implementing `generate` makes the class concrete via inherited `process`."""
    plugin = OnlyGenerate()
    assert plugin.__abstractmethods__ == frozenset()
    assert plugin.process({"count": 7}) == {"generated": 7}


# ---------------------------------------------------------------------------
# BaseOptimizerPlugin
# ---------------------------------------------------------------------------


def test_optimizer_plugin_is_abstract():
    """BaseOptimizerPlugin cannot be instantiated directly."""
    with pytest.raises(TypeError):
        BaseOptimizerPlugin()


def test_optimizer_plugin_abstract_methods():
    """Only `optimize` remains abstract."""
    assert BaseOptimizerPlugin.__abstractmethods__ == frozenset({"optimize"})
    assert "process" not in BaseOptimizerPlugin.__abstractmethods__


def test_optimizer_plugin_is_subclass_of_base_plugin():
    """Optimizers are GFL plugins."""
    assert issubclass(BaseOptimizerPlugin, BaseGFLPlugin)


def test_optimizer_plugin_requires_optimize():
    """A subclass without `optimize` stays abstract."""

    class NoOptimize(BaseOptimizerPlugin):
        pass

    with pytest.raises(TypeError, match="optimize"):
        NoOptimize()


def test_optimizer_plugin_concrete_instance():
    """A concrete optimizer can be instantiated and used."""
    plugin = OptimizerPlugin()
    assert isinstance(plugin, BaseOptimizerPlugin)
    assert plugin.process({"target": "x"}) == {"optimized": "x"}


class OptimizerPlugin(BaseOptimizerPlugin):
    """Concrete optimizer plugin."""

    def optimize(self, params):
        return {"optimized": params.get("target")}


def test_optimizer_plugin_process_delegates_to_optimize():
    """`process` forwards its argument to `optimize`."""
    plugin = RecordingOptimizer()
    payload = {"target": 42}
    assert plugin.process(payload) == {"optimized": 42}
    assert plugin.calls == [payload]


def test_optimizer_plugin_abstract_marker_can_be_satisfied_by_inherited_method():
    """Implementing `optimize` makes the class concrete via inherited `process`."""
    plugin = OnlyOptimize()
    assert plugin.__abstractmethods__ == frozenset()
    assert plugin.process({"target": "goal"}) == {"optimized": "goal"}


# ---------------------------------------------------------------------------
# Multiple inheritance / mixed contracts
# ---------------------------------------------------------------------------


def test_dual_plugin_is_concrete():
    """Implementing both contracts yields an instantiable plugin."""
    plugin = DualPlugin()
    assert plugin.__abstractmethods__ == frozenset()
    assert isinstance(plugin, BaseGeneratorPlugin)
    assert isinstance(plugin, BaseOptimizerPlugin)
    assert isinstance(plugin, BaseGFLPlugin)


def test_dual_plugin_process_uses_generator_mro():
    """`process` resolves through the MRO to the generator implementation."""
    plugin = DualPlugin()
    assert plugin.process({"a": 1}) == {"kind": "generate", "params": {"a": 1}}


def test_dual_plugin_exposes_both_operations():
    """Both abstract operations are individually callable."""
    plugin = DualPlugin()
    assert plugin.generate({"x": 1}) == {"kind": "generate", "params": {"x": 1}}
    assert plugin.optimize({"x": 1}) == {"kind": "optimize", "params": {"x": 1}}


def test_partial_dual_plugin_stays_abstract():
    """Implementing only one of the two contracts is not enough."""

    class HalfDual(BaseGeneratorPlugin, BaseOptimizerPlugin):
        def generate(self, params):
            return params

    assert inspect.isabstract(HalfDual)
    with pytest.raises(TypeError, match="optimize"):
        HalfDual()


def test_generator_and_optimizer_are_unrelated_bases():
    """The two specialised bases do not inherit from one another."""
    assert not issubclass(BaseGeneratorPlugin, BaseOptimizerPlugin)
    assert not issubclass(BaseOptimizerPlugin, BaseGeneratorPlugin)


# ---------------------------------------------------------------------------
# Polymorphism
# ---------------------------------------------------------------------------


def test_plugins_are_polymorphic():
    """All concrete plugins can be driven through the common base type."""
    plugins = [SimplePlugin(), GeneratorPlugin(), OptimizerPlugin(), DualPlugin()]
    assert all(isinstance(p, BaseGFLPlugin) for p in plugins)
    assert all(callable(p.process) for p in plugins)


def test_subclass_can_override_process():
    """A concrete plugin may replace the inherited `process` behaviour."""

    class Overriding(BaseGeneratorPlugin):
        def generate(self, params):
            return {"generated": True}

        def process(self, data):
            return {"overridden": data}

    plugin = Overriding()
    assert plugin.process({"count": 1}) == {"overridden": {"count": 1}}
    assert plugin.generate({"count": 1}) == {"generated": True}


def test_abstract_methods_attribute_is_frozenset():
    """`__abstractmethods__` is always a frozenset."""
    for cls in (BaseGFLPlugin, BaseGeneratorPlugin, BaseOptimizerPlugin):
        assert isinstance(cls.__abstractmethods__, frozenset)


def test_concrete_subclasses_have_no_abstract_methods():
    """Fully implemented plugins report an empty abstract set."""
    for cls in (SimplePlugin, GeneratorPlugin, OptimizerPlugin, DualPlugin):
        assert cls.__abstractmethods__ == frozenset()
        assert not inspect.isabstract(cls)
