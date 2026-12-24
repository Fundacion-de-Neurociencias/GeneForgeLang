#!/usr/bin/env python3
"""Unit tests for ``geneforgelang.plugins.alphafold``.

The module under test is a *compatibility alias*: it must re-export the single
``AlphaGenomePlugin`` implementation from ``geneforgelang.plugins.alpha_genome``
and must fail closed (raise ``RuntimeError``) instead of fabricating a plugin if
that import breaks.

The alias module is executed from its own spec with the implementation module
replaced by a stand-in, so the assertions exercise the alias contract itself
rather than whatever happens to be broken inside the (unrelated) implementation
stack.  A final integration test exercises the real stack when it is importable.
"""

import contextlib
import importlib
import importlib.util
import sys
import types

import pytest

ALIAS_MODULE = "geneforgelang.plugins.alphafold"
IMPL_MODULE = "geneforgelang.plugins.alpha_genome"
_MISSING = object()


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #
def _alias_spec():
    """Locate the alias module spec (imports only the parent package)."""
    spec = importlib.util.find_spec(ALIAS_MODULE)
    assert spec is not None, "alias module spec could not be located"
    assert spec.loader is not None, "alias module has no loader"
    return spec


def _make_stub_plugin():
    """Build a stand-in class that looks like the real implementation."""
    namespace = {"__name__": IMPL_MODULE, "__doc__": "stub implementation"}
    exec(
        "class AlphaGenomePlugin:\n"
        "    '''Stand-in for the single real implementation.'''\n"
        "    name = 'alpha_genome'\n",
        namespace,
    )
    plugin = namespace["AlphaGenomePlugin"]
    assert plugin.__module__ == IMPL_MODULE
    assert plugin.__name__ == "AlphaGenomePlugin"
    return plugin


def _make_stub_impl_module(plugin=None):
    """Build a stand-in ``alpha_genome`` module (optionally without the class)."""
    module = types.ModuleType(IMPL_MODULE)
    module.__file__ = "<stub>"
    if plugin is not None:
        module.AlphaGenomePlugin = plugin
        module.__all__ = ["AlphaGenomePlugin"]
    return module


@contextlib.contextmanager
def _stubbed_impl(module):
    previous = sys.modules.get(IMPL_MODULE, _MISSING)
    sys.modules[IMPL_MODULE] = module
    try:
        yield
    finally:
        if previous is _MISSING:
            sys.modules.pop(IMPL_MODULE, None)
        else:
            sys.modules[IMPL_MODULE] = previous


def _load_alias(stub_impl):
    """Execute the alias module source against a stubbed implementation."""
    spec = _alias_spec()
    with _stubbed_impl(stub_impl):
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    return module


def _load_alias_expect_failure(stub_impl):
    """Execute the alias module against a broken implementation, returning
    ``(module, excinfo)`` so the partially built module can be inspected."""
    spec = _alias_spec()
    module = importlib.util.module_from_spec(spec)
    with _stubbed_impl(stub_impl):
        with pytest.raises(RuntimeError) as excinfo:
            spec.loader.exec_module(module)
    return module, excinfo


# --------------------------------------------------------------------------- #
# the happy path: a faithful re-export
# --------------------------------------------------------------------------- #
def test_alias_module_declares_exactly_one_export():
    module = _load_alias(_make_stub_impl_module(_make_stub_plugin()))
    assert module.__all__ == ["AlphaGenomePlugin"]
    assert all(isinstance(name, str) for name in module.__all__)
    for name in module.__all__:
        assert hasattr(module, name), "declared export is missing"


def test_alias_reexports_the_identical_class_object():
    plugin = _make_stub_plugin()
    module = _load_alias(_make_stub_impl_module(plugin))
    assert module.AlphaGenomePlugin is plugin


def test_alias_module_is_loaded_under_its_own_name():
    module = _load_alias(_make_stub_impl_module(_make_stub_plugin()))
    assert module.__name__ == ALIAS_MODULE
    assert module.__package__ == "geneforgelang.plugins"


def test_alias_module_defines_no_diverging_implementation():
    """No class or function may be *defined* inside the alias module itself."""
    plugin = _make_stub_plugin()
    module = _load_alias(_make_stub_impl_module(plugin))
    for name, value in vars(module).items():
        if name.startswith("__"):
            continue
        if isinstance(value, type):
            assert value is plugin, "{} defines its own class {!r}".format(
                ALIAS_MODULE, name
            )
        elif isinstance(value, types.FunctionType):
            pytest.fail(
                "{} defines its own function {!r}".format(ALIAS_MODULE, name)
            )


def test_alias_module_holds_exactly_one_plugin_class():
    plugin = _make_stub_plugin()
    module = _load_alias(_make_stub_impl_module(plugin))
    classes = [value for value in vars(module).values() if isinstance(value, type)]
    assert classes == [plugin]


def test_no_second_alpha_fold_named_plugin_is_introduced():
    plugin = _make_stub_plugin()
    module = _load_alias(_make_stub_impl_module(plugin))
    for name in dir(module):
        if name.startswith("_"):
            continue
        if "alphafold" in name.lower() and name != "AlphaGenomePlugin":
            pytest.fail(
                "{} introduces a diverging name {!r}".format(ALIAS_MODULE, name)
            )
        assert getattr(module, name) in (plugin, module.__all__) or name == "__all__"


def test_repeated_loading_is_stable_and_idempotent():
    plugin = _make_stub_plugin()
    first = _load_alias(_make_stub_impl_module(plugin))
    second = _load_alias(_make_stub_impl_module(plugin))
    assert first.AlphaGenomePlugin is second.AlphaGenomePlugin is plugin
    assert first.__all__ == second.__all__ == ["AlphaGenomePlugin"]


def test_alias_source_is_a_thin_reexport_not_a_second_implementation():
    spec = _alias_spec()
    origin = spec.origin
    if not origin or not origin.endswith(".py"):
        pytest.skip("alias module source is not a plain .py file")
    with open(origin, "r", encoding="utf-8") as handle:
        source = handle.read()
    assert "class AlphaGenomePlugin" not in source
    assert "def AlphaGenomePlugin" not in source
    assert IMPL_MODULE in source, "alias does not reference the real module"


# --------------------------------------------------------------------------- #
# the fail-closed path: never fabricate a plugin
# --------------------------------------------------------------------------- #
def test_alias_fails_closed_when_implementation_lacks_the_plugin():
    module, excinfo = _load_alias_expect_failure(_make_stub_impl_module())
    assert isinstance(excinfo.value.__cause__, ImportError)
    message = str(excinfo.value)
    assert "alphafold" in message
    assert "alpha_genome" in message
    assert "AlphaGenomePlugin" not in vars(module), "a plugin was fabricated"


def test_alias_wraps_import_errors_raised_by_the_implementation():
    broken = _make_stub_impl_module()

    def _boom(name):
        raise ImportError("simulated missing native backend")

    broken.__getattr__ = _boom
    module, excinfo = _load_alias_expect_failure(broken)
    assert isinstance(excinfo.value.__cause__, ImportError)
    assert "simulated missing native backend" in str(excinfo.value)
    assert "AlphaGenomePlugin" not in vars(module), "a plugin was fabricated"


def test_alias_failure_does_not_leak_a_module_into_sys_modules():
    spec = _alias_spec()
    with _stubbed_impl(_make_stub_impl_module()):
        module = importlib.util.module_from_spec(spec)
        with pytest.raises(RuntimeError):
            spec.loader.exec_module(module)
    assert IMPL_MODULE not in sys.modules or sys.modules[IMPL_MODULE] is not module


# --------------------------------------------------------------------------- #
# integration with the real stack (skipped only if it is genuinely unavailable)
# --------------------------------------------------------------------------- #
def test_real_alias_module_reexports_the_real_implementation():
    try:
        real_impl = importlib.import_module(IMPL_MODULE)
        real_alias = importlib.import_module(ALIAS_MODULE)
    except Exception as exc:  # pragma: no cover - environment dependent
        pytest.skip("real plugin stack unavailable here: {!r}".format(exc))
    assert real_alias.__all__ == ["AlphaGenomePlugin"]
    assert real_alias.AlphaGenomePlugin is real_impl.AlphaGenomePlugin
    assert real_alias.AlphaGenomePlugin.__module__ == IMPL_MODULE
    assert real_alias.AlphaGenomePlugin.__name__ == "AlphaGenomePlugin"
    assert real_alias.AlphaGenomePlugin is not None
