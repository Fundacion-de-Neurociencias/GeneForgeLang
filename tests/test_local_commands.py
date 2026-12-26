"""Unit tests for ``geneforgelang.cli.commands``.

The tests exercise the *real* ``main`` entry point.  The only test doubles used
are module objects installed into ``sys.modules`` so that the two optional
imports performed *inside* ``main`` (``geneforgelang.cli.enhanced`` and
``geneforgelang.cli.cli``) resolve deterministically.  This exercises genuine
import-machinery behaviour (``None`` in ``sys.modules`` really does raise
``ImportError``) rather than stubbing out the code under test.
"""

from __future__ import annotations

import importlib
import inspect
import sys
import types

import pytest

from geneforgelang.cli import commands

MODULE_NAME = commands.__name__
ENHANCED_MODULE = "geneforgelang.cli.enhanced"
LEGACY_MODULE = "geneforgelang.cli.cli"
LEGACY_COMMANDS = ("parse", "validate", "infer", "schema", "info")


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------
def _cli_package() -> types.ModuleType:
    return importlib.import_module("geneforgelang.cli")


def _block_module(monkeypatch: pytest.MonkeyPatch, dotted: str) -> None:
    """Force ``import <dotted>`` to raise ``ImportError`` for real.

    ``None`` in ``sys.modules`` makes CPython raise ``ModuleNotFoundError``
    (an ``ImportError`` subclass).  The parent attribute is removed as well so
    that ``from package import submodule`` cannot short-circuit on a previously
    cached attribute.
    """
    parent_name, _, child = dotted.rpartition(".")
    monkeypatch.setitem(sys.modules, dotted, None)
    if parent_name:
        parent = importlib.import_module(parent_name)
        monkeypatch.delattr(parent, child, raising=False)


def _install_module(
    monkeypatch: pytest.MonkeyPatch, dotted: str, module: types.ModuleType
) -> types.ModuleType:
    """Install ``module`` under ``dotted`` for the duration of the test."""
    parent_name, _, child = dotted.rpartition(".")
    monkeypatch.setitem(sys.modules, dotted, module)
    if parent_name:
        parent = importlib.import_module(parent_name)
        monkeypatch.setattr(parent, child, module, raising=False)
    return module


def _make_enhanced_class(record: list, result: int = 0, error: Exception | None = None):
    """Build a stand-in ``EnhancedCLI`` class that records how it was used."""

    class _EnhancedCLI:
        def __init__(self) -> None:
            record.append("init")

        def run(self, args):  # noqa: ANN001 - mirrors the real signature
            record.append(("run", args))
            if error is not None:
                raise error
            return result

    return _EnhancedCLI


def _install_enhanced(
    monkeypatch: pytest.MonkeyPatch, record: list, result: int = 0, error: Exception | None = None
) -> None:
    module = types.ModuleType(ENHANCED_MODULE)
    module.EnhancedCLI = _make_enhanced_class(record, result=result, error=error)
    _install_module(monkeypatch, ENHANCED_MODULE, module)


def _install_legacy(monkeypatch: pytest.MonkeyPatch, calls: list, error: Exception | None = None):
    """Install a legacy CLI module whose ``cmd_*`` hooks record their argv."""
    module = types.ModuleType(LEGACY_MODULE)

    def _make(name: str):
        def _cmd() -> None:
            calls.append((name, list(sys.argv)))
            if error is not None:
                raise error

        return _cmd

    for name in ("cmd_parse", "cmd_validate", "cmd_infer", "cmd_schema", "cmd_info"):
        setattr(module, name, _make(name[len("cmd_") :]))

    _install_module(monkeypatch, LEGACY_MODULE, module)
    return module


# ---------------------------------------------------------------------------
# public surface / import purity
# ---------------------------------------------------------------------------
def test_module_has_documented_entry_point() -> None:
    assert commands.__name__ == MODULE_NAME
    assert callable(commands.main)
    assert inspect.isfunction(commands.main)
    assert commands.__doc__


def test_main_signature_defaults_args_to_none() -> None:
    params = inspect.signature(commands.main).parameters
    assert list(params) == ["args"]
    assert params["args"].default is None


def test_enhanced_cli_is_imported_lazily_not_at_module_level() -> None:
    # ``main`` performs its imports inside the function body; the module itself
    # must not bind the optional CLI classes at import time.
    assert not hasattr(commands, "EnhancedCLI")
    assert not hasattr(commands, "EnhancedCLI")  # idempotent sanity check
    module_globals = set(vars(commands))
    assert "EnhancedCLI" not in module_globals


# ---------------------------------------------------------------------------
# enhanced CLI path
# ---------------------------------------------------------------------------
def test_main_delegates_to_enhanced_cli_and_returns_its_code(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    record: list = []
    _install_enhanced(monkeypatch, record, result=0)

    assert commands.main(["parse", "foo.gfl"]) == 0
    assert record == ["init", ("run", ["parse", "foo.gfl"])]
    assert capsys.readouterr().err == ""


def test_main_forwards_none_args_and_propagates_exit_code(
    monkeypatch: pytest.MonkeyPatch
) -> None:
    record: list = []
    _install_enhanced(monkeypatch, record, result=7)

    assert commands.main() == 7
    assert record == ["init", ("run", None)]


def test_main_returns_int_for_nonzero_enhanced_exit_code(
    monkeypatch: pytest.MonkeyPatch
) -> None:
    record: list = []
    _install_enhanced(monkeypatch, record, result=2)
    assert commands.main(["info"]) == 2


def test_main_reports_unexpected_error_and_returns_1(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    record: list = []
    _install_enhanced(monkeypatch, record, error=RuntimeError("boom"))

    assert commands.main(["parse", "x.gfl"]) == 1
    captured = capsys.readouterr()
    assert "Unexpected error: boom" in captured.err
    assert "Traceback" in captured.err
    assert "RuntimeError" in captured.err


# ---------------------------------------------------------------------------
# fallback path: enhanced CLI unavailable
# ---------------------------------------------------------------------------
def test_fallback_without_arguments_prints_usage(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    calls: list = []
    _install_legacy(monkeypatch, calls)
    _block_module(monkeypatch, ENHANCED_MODULE)
    monkeypatch.setattr(sys, "argv", ["gfl"])

    assert commands.main([]) == 0

    captured = capsys.readouterr()
    assert "Enhanced CLI not available" in captured.err
    assert "Falling back to basic CLI..." in captured.err
    assert "Usage: gfl <command> [options]" in captured.out
    assert "Available commands: parse, validate, infer, schema, info" in captured.out
    assert calls == []


def test_fallback_uses_sys_argv_when_args_is_none(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    calls: list = []
    _install_legacy(monkeypatch, calls)
    _block_module(monkeypatch, ENHANCED_MODULE)
    monkeypatch.setattr(sys, "argv", ["gfl", "info"])

    assert commands.main(None) == 0
    assert [name for name, _ in calls] == ["info"]
    assert capsys.readouterr().err.count("Enhanced CLI not available") == 1


@pytest.mark.parametrize("command", LEGACY_COMMANDS)
def test_fallback_dispatches_known_commands(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], command: str
) -> None:
    calls: list = []
    _install_legacy(monkeypatch, calls)
    _block_module(monkeypatch, ENHANCED_MODULE)
    original_argv = ["pytest-runner"]
    monkeypatch.setattr(sys, "argv", original_argv)

    assert commands.main([command, "--flag"]) == 0
    assert [name for name, _ in calls] == [command]
    # sys.argv is temporarily rewritten for the legacy CLI and always restored
    assert sys.argv == original_argv
    assert calls[0][1] == ["gfl", command, "--flag"]
    assert "Unknown command" not in capsys.readouterr().err


def test_fallback_unknown_command_returns_1(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    calls: list = []
    _install_legacy(monkeypatch, calls)
    _block_module(monkeypatch, ENHANCED_MODULE)
    original_argv = ["pytest-runner"]
    monkeypatch.setattr(sys, "argv", original_argv)

    assert commands.main(["definitely-not-a-gfl-command"]) == 1
    captured = capsys.readouterr()
    assert "Unknown command: definitely-not-a-gfl-command" in captured.err
    assert calls == []
    assert sys.argv == original_argv


def test_fallback_restores_argv_and_reports_failure_when_command_raises(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    calls: list = []
    _install_legacy(monkeypatch, calls, error=ValueError("legacy blew up"))
    _block_module(monkeypatch, ENHANCED_MODULE)
    original_argv = ["pytest-runner"]
    monkeypatch.setattr(sys, "argv", original_argv)

    assert commands.main(["parse", "broken.gfl"]) == 1
    captured = capsys.readouterr()
    assert "CLI execution failed: legacy blew up" in captured.err
    assert sys.argv == original_argv


def test_fallback_reports_failure_when_legacy_cli_cannot_be_imported(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _block_module(monkeypatch, ENHANCED_MODULE)
    _block_module(monkeypatch, LEGACY_MODULE)
    monkeypatch.setattr(sys, "argv", ["gfl"])

    assert commands.main(["parse"]) == 1
    captured = capsys.readouterr()
    assert "Enhanced CLI not available" in captured.err
    assert "CLI execution failed" in captured.err


def test_fallback_path_returns_int(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    calls: list = []
    _install_legacy(monkeypatch, calls)
    _block_module(monkeypatch, ENHANCED_MODULE)
    monkeypatch.setattr(sys, "argv", ["gfl"])

    result = commands.main([])
    assert isinstance(result, int)
    assert result == 0


def test_both_cli_modules_unavailable_still_returns_int(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _block_module(monkeypatch, ENHANCED_MODULE)
    _block_module(monkeypatch, LEGACY_MODULE)
    monkeypatch.setattr(sys, "argv", ["gfl"])

    result = commands.main(["info"])
    assert isinstance(result, int)
    assert result == 1
