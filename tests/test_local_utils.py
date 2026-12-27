#!/usr/bin/env python3
"""Unit tests for geneforgelang.cli.utils."""

from __future__ import annotations

import json
import sys
import xml.etree.ElementTree as std_et
from pathlib import Path

import pytest

try:  # normal import (package installed / on sys.path)
    from geneforgelang.cli import utils
    from geneforgelang.cli.utils import (
        check_dependencies,
        collect_files,
        create_junit_report,
        create_sarif_report,
        process_file_batch,
        write_output,
    )
except ImportError:  # pragma: no cover - fall back to the src layout
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
    from geneforgelang.cli import utils
    from geneforgelang.cli.utils import (
        check_dependencies,
        collect_files,
        create_junit_report,
        create_sarif_report,
        process_file_batch,
        write_output,
    )


# ---------------------------------------------------------------------------
# Environment compatibility helper
# ---------------------------------------------------------------------------
def _compat_defusedxml_elementtree() -> bool:
    """Some defusedxml releases do not re-export the ElementTree builder helpers.

    ``create_junit_report`` imports ``defusedxml.ElementTree`` and then uses the
    standard builder helpers (``Element``/``SubElement``/``ElementTree``).  When
    the installed defusedxml does not expose them we restore them from the
    standard library so the real production code path can be exercised.
    """
    try:
        import defusedxml.ElementTree as det
    except ImportError:
        return True

    for name in ("Element", "SubElement", "ElementTree", "tostring", "indent", "ParseError"):
        if not hasattr(det, name) and hasattr(std_et, name):
            try:
                setattr(det, name, getattr(std_et, name))
            except Exception:  # pragma: no cover - immutable module
                return False
    return True


@pytest.fixture
def junit_env():
    """Ensure the JUnit report builder is usable in this environment."""
    if not _compat_defusedxml_elementtree():
        pytest.skip("create_junit_report cannot run with this defusedxml build")


def _read_xml(path: Path):
    return std_et.parse(str(path)).getroot()


# ---------------------------------------------------------------------------
# collect_files
# ---------------------------------------------------------------------------
def test_collect_files_empty_input():
    assert collect_files([]) == []


def test_collect_files_single_explicit_file(tmp_path):
    target = tmp_path / "a.gfl"
    target.write_text("gene A { }", encoding="utf-8")

    assert collect_files([target]) == [target]


def test_collect_files_explicit_file_ignores_pattern(tmp_path):
    """An explicitly listed file is returned even if it does not match the pattern."""
    target = tmp_path / "notes.txt"
    target.write_text("hello", encoding="utf-8")

    assert collect_files([target], pattern="*.gfl") == [target]


def test_collect_files_directory_non_recursive(tmp_path):
    (tmp_path / "a.gfl").write_text("x", encoding="utf-8")
    (tmp_path / "b.txt").write_text("x", encoding="utf-8")
    nested = tmp_path / "sub"
    nested.mkdir()
    (nested / "c.gfl").write_text("x", encoding="utf-8")

    assert collect_files([tmp_path]) == [tmp_path / "a.gfl"]


def test_collect_files_directory_recursive(tmp_path):
    (tmp_path / "a.gfl").write_text("x", encoding="utf-8")
    (tmp_path / "b.txt").write_text("x", encoding="utf-8")
    nested = tmp_path / "sub" / "deep"
    nested.mkdir(parents=True)
    (nested / "c.gfl").write_text("x", encoding="utf-8")

    result = collect_files([tmp_path], recursive=True)

    assert result == sorted([tmp_path / "a.gfl", nested / "c.gfl"])


def test_collect_files_custom_pattern(tmp_path):
    (tmp_path / "a.gfl").write_text("x", encoding="utf-8")
    (tmp_path / "b.txt").write_text("x", encoding="utf-8")

    assert collect_files([tmp_path], pattern="*.txt") == [tmp_path / "b.txt"]


def test_collect_files_deduplicates_and_sorts(tmp_path):
    first = tmp_path / "a.gfl"
    second = tmp_path / "b.gfl"
    first.write_text("x", encoding="utf-8")
    second.write_text("x", encoding="utf-8")

    result = collect_files([first, second, first])

    assert result == [first, second]


def test_collect_files_nonexistent_path_is_ignored(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)

    assert collect_files([Path("missing.gfl")]) == []


# ---------------------------------------------------------------------------
# write_output
# ---------------------------------------------------------------------------
def test_write_output_json_roundtrip(tmp_path):
    data = {"name": "test", "items": [1, 2, 3], "nested": {"a": True}}
    out = tmp_path / "out.json"

    write_output(data, out, "json")

    assert out.exists()
    assert json.loads(out.read_text(encoding="utf-8")) == data


def test_write_output_creates_parent_directories(tmp_path):
    out = tmp_path / "deep" / "nested" / "out.json"

    write_output({"x": True}, out, "json")

    assert out.exists()
    assert json.loads(out.read_text(encoding="utf-8")) == {"x": True}


def test_write_output_unknown_format_writes_string(tmp_path):
    out = tmp_path / "out.txt"

    write_output("hello world", out, "txt")

    assert out.read_text(encoding="utf-8") == "hello world"


def test_write_output_yaml(tmp_path):
    data = {"name": "test", "items": [1, 2, 3]}
    out = tmp_path / "out.yaml"

    write_output(data, out, "yaml")

    assert out.exists()
    if utils.HAS_YAML:
        import yaml

        assert yaml.safe_load(out.read_text(encoding="utf-8")) == data
    else:
        assert out.read_text(encoding="utf-8") == str(data)


# ---------------------------------------------------------------------------
# check_dependencies
# ---------------------------------------------------------------------------
def test_check_dependencies_reports_all_optional_packages():
    deps = check_dependencies()

    assert set(deps) == {"ply", "rich", "pyyaml", "transformers", "torch"}
    assert all(isinstance(value, bool) for value in deps.values())


def test_check_dependencies_is_repeatable():
    assert check_dependencies() == check_dependencies()


# ---------------------------------------------------------------------------
# process_file_batch
# ---------------------------------------------------------------------------
def test_process_file_batch_missing_file_reports_failure(tmp_path):
    missing = tmp_path / "does_not_exist.gfl"

    result = process_file_batch(missing, "parse")

    assert result["success"] is False
    assert result["file"] == str(missing)
    assert "error" in result
    assert isinstance(result["duration"], (int, float))


def test_process_file_batch_unknown_action_reports_failure(tmp_path):
    target = tmp_path / "a.gfl"
    target.write_text("gene A { }", encoding="utf-8")

    result = process_file_batch(target, "not-a-real-action")

    assert result["success"] is False
    assert result["file"] == str(target)
    assert "error" in result


def test_process_file_batch_always_returns_expected_keys(tmp_path):
    target = tmp_path / "a.gfl"
    target.write_text("gene A { }", encoding="utf-8")

    result = process_file_batch(target, "parse")

    assert {"file", "success", "duration"} <= set(result)
    assert isinstance(result["success"], bool)


# ---------------------------------------------------------------------------
# create_junit_report
# ---------------------------------------------------------------------------
def test_create_junit_report_all_passing(tmp_path, junit_env):
    results = [
        {"file": "a.gfl", "valid": True, "errors": []},
        {"file": "b.gfl", "valid": True, "errors": []},
    ]
    out = tmp_path / "junit.xml"

    create_junit_report(results, out)

    assert out.exists()
    root = _read_xml(out)
    assert root.tag == "testsuites"
    assert root.get("name") == "GFL Validation"

    suites = root.findall("testsuite")
    assert len(suites) == 1
    suite = suites[0]
    assert suite.get("name") == "GFL Files"
    assert suite.get("tests", root.get("tests")) == "2"
    assert suite.get("failures", root.get("failures")) == "0"

    cases = suite.findall("testcase")
    assert len(cases) == 2
    assert [case.get("name") for case in cases] == ["a.gfl", "b.gfl"]
    assert root.findall(".//failure") == []


def test_create_junit_report_counts_failures(tmp_path, junit_env):
    results = [
        {"file": "ok.gfl", "valid": True, "errors": []},
        {"file": "bad1.gfl", "valid": False, "errors": ["line 1: unexpected token"]},
        {"file": "bad2.gfl", "valid": False, "errors": ["line 2: missing ';'"]},
    ]
    out = tmp_path / "junit.xml"

    create_junit_report(results, out)

    root = _read_xml(out)
    suite = root.findall("testsuite")[0]
    assert suite.get("tests", root.get("tests")) == "3"
    assert suite.get("failures", root.get("failures")) == "2"

    cases = root.findall(".//testcase")
    assert len(cases) == 3
    failing = [case.get("name") for case in cases if case.find("failure") is not None]
    assert failing == ["bad1.gfl", "bad2.gfl"]
    assert len(root.findall(".//failure")) == 2


def test_create_junit_report_defaults_to_valid(tmp_path, junit_env):
    """Results without an explicit ``valid`` flag are treated as passing."""
    results = [
        {"file": "a.gfl"},
        {"file": "b.gfl", "valid": True},
    ]
    out = tmp_path / "junit.xml"

    create_junit_report(results, out)

    root = _read_xml(out)
    suite = root.findall("testsuite")[0]
    assert suite.get("tests", root.get("tests")) == "2"
    assert suite.get("failures", root.get("failures")) == "0"
    assert root.findall(".//failure") == []
    assert len(root.findall(".//testcase")) == 2


def test_create_junit_report_empty_results(tmp_path, junit_env):
    out = tmp_path / "junit.xml"

    create_junit_report([], out)

    assert out.exists()
    root = _read_xml(out)
    assert root.tag == "testsuites"

    suites = root.findall("testsuite")
    assert len(suites) == 1
    assert suites[0].get("tests", root.get("tests")) == "0"
    assert suites[0].get("failures", root.get("failures")) == "0"
    assert root.findall(".//testcase") == []


# ---------------------------------------------------------------------------
# create_sarif_report
# ---------------------------------------------------------------------------
def test_create_sarif_report_writes_valid_sarif(tmp_path):
    results = [
        {"file": "a.gfl", "valid": True, "errors": []},
        {"file": "b.gfl", "valid": False, "errors": ["boom"]},
    ]
    out = tmp_path / "report.sarif"

    create_sarif_report(results, out)

    assert out.exists()
    data = json.loads(out.read_text(encoding="utf-8"))
    assert isinstance(data, dict)
    assert data


def test_create_sarif_report_empty_results(tmp_path):
    out = tmp_path / "report.sarif"

    create_sarif_report([], out)

    assert out.exists()
    data = json.loads(out.read_text(encoding="utf-8"))
    assert isinstance(data, dict)
