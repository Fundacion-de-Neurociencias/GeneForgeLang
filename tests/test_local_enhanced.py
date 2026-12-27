#!/usr/bin/env python3
"""Unit tests for geneforgelang.cli.enhanced."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from geneforgelang.cli import enhanced
from geneforgelang.cli.enhanced import (
    HAS_ENHANCED_SCHEMA,
    HAS_PLUGINS,
    HAS_RICH,
    CLIError,
    EnhancedCLI,
    OutputFormatter,
    __api_version__,
    __version__,
    main,
)


# ---------------------------------------------------------------------------
# helpers / fixtures
# ---------------------------------------------------------------------------

def _run(args):
    """Run main() and normalise SystemExit into an integer return code."""
    try:
        result = main(args)
    except SystemExit as exc:  # argparse errors / --help / --version
        return exc.code if exc.code is not None else 0
    return result


def _run_perf(action, extra=()):
    """Invoke the ``perf`` subcommand tolerating positional/flag spellings.

    The CLI registers ``perf`` (not ``performance``); the action may be a
    positional or a flag depending on the parser definition.  An argparse
    failure yields exit code 2, so we try the known spellings.
    """
    builders = (
        lambda: ["perf", action, *extra],
        lambda: ["perf", "--action", action, *extra],
        lambda: ["perf", "--perf-action", action, *extra],
    )
    code = None
    for build in builders:
        code = _run(build())
        if code != 2:
            return code
    return code


@pytest.fixture
def plain_output(monkeypatch):
    """Force the non-rich output path so assertions on text are stable."""
    monkeypatch.setattr(enhanced, "HAS_RICH", False)


# ---------------------------------------------------------------------------
# module level constants / exceptions
# ---------------------------------------------------------------------------

def test_version_constants_are_strings():
    assert isinstance(__version__, str) and __version__
    assert isinstance(__api_version__, str) and __api_version__


def test_feature_flags_are_booleans():
    assert isinstance(HAS_RICH, bool)
    assert isinstance(HAS_PLUGINS, bool)
    assert isinstance(HAS_ENHANCED_SCHEMA, bool)


def test_cli_error_is_exception_and_preserves_message():
    assert issubclass(CLIError, Exception)
    err = CLIError("boom")
    assert str(err) == "boom"
    with pytest.raises(CLIError, match="boom"):
        raise err


# ---------------------------------------------------------------------------
# OutputFormatter
# ---------------------------------------------------------------------------

def test_formatter_rich_flag_follows_availability(monkeypatch):
    monkeypatch.setattr(enhanced, "HAS_RICH", False)
    assert OutputFormatter(use_rich=True).use_rich is False
    assert OutputFormatter(use_rich=False).use_rich is False

    monkeypatch.setattr(enhanced, "HAS_RICH", True)
    assert OutputFormatter(use_rich=True).use_rich is True


def test_formatter_console_is_none_without_rich(monkeypatch):
    monkeypatch.setattr(enhanced, "HAS_RICH", False)
    assert OutputFormatter(use_rich=True).console is None


def test_formatter_plain_print_goes_to_stdout(capsys, plain_output):
    fmt = OutputFormatter(use_rich=False)
    fmt.print("hello", "world")
    out = capsys.readouterr().out
    assert "hello world" in out


def test_formatter_print_json_is_valid_json(capsys, plain_output):
    fmt = OutputFormatter(use_rich=False)
    payload = {"a": 1, "b": [1, 2], "c": {"d": True}}
    fmt.print_json(payload)
    captured = capsys.readouterr().out
    assert json.loads(captured) == payload


def test_formatter_print_json_with_title(capsys, plain_output):
    fmt = OutputFormatter(use_rich=False)
    payload = {"key": "value"}
    fmt.print_json(payload, title="My Title")
    out = capsys.readouterr().out
    assert "=== My Title ===" in out
    assert json.loads(out[out.index("{"):]) == payload


def test_formatter_print_table_plain(capsys, plain_output):
    fmt = OutputFormatter(use_rich=False)
    rows = [{"name": "a", "value": 1}, {"name": "bb", "value": 22}]
    fmt.print_table(rows, ["name", "value"], title="T")
    out = capsys.readouterr().out
    assert "=== T ===" in out
    assert "name" in out
    assert "value" in out
    assert "bb" in out
    assert "22" in out


def test_formatter_print_table_empty_reports_no_data(capsys, plain_output):
    fmt = OutputFormatter(use_rich=False)
    fmt.print_table([], ["a"], title="Empty")
    out = capsys.readouterr().out
    assert "=== Empty ===" in out
    assert "No data" in out


def test_formatter_print_error_goes_to_stderr(capsys, plain_output):
    fmt = OutputFormatter(use_rich=False)
    fmt.print_error("bad thing")
    captured = capsys.readouterr()
    assert "Error: bad thing" in captured.err


def test_formatter_print_success_shows_message(capsys, plain_output):
    fmt = OutputFormatter(use_rich=False)
    fmt.print_success("all done")
    out = capsys.readouterr().out
    assert "all done" in out


# ---------------------------------------------------------------------------
# EnhancedCLI
# ---------------------------------------------------------------------------

def test_enhanced_cli_has_formatter():
    cli = EnhancedCLI()
    assert isinstance(cli.formatter, OutputFormatter)


def test_cmd_performance_stats_direct(capsys, plain_output):
    cli = EnhancedCLI()
    args = SimpleNamespace(perf_action="stats", files=[], iterations=1)
    assert cli.cmd_performance(args) == 0
    out = capsys.readouterr().out
    assert "cache_statistics" in out
    assert "performance_statistics" in out


def test_cmd_performance_clear_direct(capsys, plain_output):
    cli = EnhancedCLI()
    args = SimpleNamespace(perf_action="clear", files=[], iterations=1)
    assert cli.cmd_performance(args) == 0
    out = capsys.readouterr().out
    assert "cleared" in out.lower()


def test_cmd_performance_benchmark_requires_files(capsys, plain_output):
    cli = EnhancedCLI()
    args = SimpleNamespace(perf_action="benchmark", files=[], iterations=1)
    assert cli.cmd_performance(args) == 1
    captured = capsys.readouterr()
    assert "No files specified" in captured.err + captured.out


def test_cmd_performance_unknown_action_is_noop(capsys, plain_output):
    cli = EnhancedCLI()
    args = SimpleNamespace(perf_action="not-a-real-action", files=[], iterations=1)
    assert cli.cmd_performance(args) == 0


# ---------------------------------------------------------------------------
# main() / CLI surface
# ---------------------------------------------------------------------------

def test_main_help_returns_zero(capsys):
    code = _run(["--help"])
    assert code == 0
    out = capsys.readouterr().out
    assert "usage" in out.lower()


def test_main_version_returns_zero(capsys):
    code = _run(["--version"])
    assert code == 0
    out = capsys.readouterr().out
    assert out.strip() != ""


def test_main_info_returns_zero(capsys, plain_output):
    code = _run(["info"])
    assert code == 0
    out = capsys.readouterr().out
    assert "GeneForgeLang" in out
    assert __version__ in out


def test_main_unknown_command_fails(capsys):
    code = _run(["definitely-not-a-command"])
    assert code != 0


def test_main_performance_is_not_a_command(capsys):
    # The registered subcommand is ``perf``; ``performance`` must be rejected.
    code = _run(["performance", "stats"])
    assert code != 0


def test_main_no_args_returns_int(capsys):
    code = _run([])
    assert isinstance(code, int)


def test_main_perf_stats_returns_zero(capsys, plain_output):
    code = _run_perf("stats")
    assert code == 0
    out = capsys.readouterr().out
    assert "cache_statistics" in out


def test_main_perf_clear_returns_zero(capsys, plain_output):
    code = _run_perf("clear")
    assert code == 0
    captured = capsys.readouterr()
    assert "cleared" in (captured.out + captured.err).lower()


def test_main_perf_benchmark_without_files_fails(capsys, plain_output):
    code = _run_perf("benchmark")
    assert code == 1
    captured = capsys.readouterr()
    assert "file" in (captured.out + captured.err).lower()


def test_main_global_flags_are_accepted(capsys, plain_output):
    assert _run(["--quiet", "info"]) == 0
    capsys.readouterr()
    assert _run(["--no-color", "info"]) == 0
    capsys.readouterr()
    assert _run(["--verbose", "info"]) == 0


def test_main_missing_file_commands_fail(tmp_path, capsys):
    missing = tmp_path / "does_not_exist.gfl"
    assert _run(["parse", str(missing)]) != 0
    capsys.readouterr()
    assert _run(["validate", str(missing)]) != 0


def test_main_is_reentrant(capsys, plain_output):
    assert _run(["info"]) == 0
    capsys.readouterr()

    assert _run(["--help"]) == 0
    capsys.readouterr()

    assert _run(["info"]) == 0
    assert "GeneForgeLang" in capsys.readouterr().out

    assert _run(["info"]) == 0
    assert "GeneForgeLang" in capsys.readouterr().out


def test_main_returns_int_for_known_commands(capsys, plain_output):
    for argv in (["info"], ["--help"], ["--version"]):
        capsys.readouterr()
        assert isinstance(_run(argv), int)
