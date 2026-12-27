"""Unit tests for geneforgelang.conformance."""

from __future__ import annotations

import json
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from geneforgelang.conformance import (
    SYNTAX_ERROR_CODE,
    Actual,
    CaseResult,
    ConformanceError,
    Expected,
    SuiteReport,
    evaluate,
    format_report,
    load_expected,
    main,
    matches,
    run_suite,
    write_junit,
)


# --- helpers -----------------------------------------------------------------

def write_expected(suite: Path, name: str, status: str, codes: list[str] | None = None) -> Path:
    path = suite / f"{name}.expected.json"
    path.write_text(json.dumps({"status": status, "codes": codes or []}), encoding="utf-8")
    return path


def write_case(suite: Path, name: str, text: str = "a: 1\n", status: str | None = None,
               codes: list[str] | None = None) -> Path:
    """Write a .gfl case plus a matching expectation (derived from the real run if not given)."""
    gfl = suite / f"{name}.gfl"
    gfl.write_text(text, encoding="utf-8")
    if status is None:
        actual = evaluate(text)
        status, codes = actual.status, list(actual.codes)
    write_expected(suite, name, status, codes)
    return gfl


def write_failing_case(suite: Path, name: str, text: str = "a: 1\n") -> Path:
    """Write a .gfl case whose expectation deliberately does not match the real run."""
    gfl = suite / f"{name}.gfl"
    gfl.write_text(text, encoding="utf-8")
    actual = evaluate(text)
    opposite = "invalid" if actual.status == "valid" else "valid"
    write_expected(suite, name, opposite, [])
    return gfl


def make_suite(tmp_path: Path) -> Path:
    suite = tmp_path / "suite"
    suite.mkdir()
    return suite


def write_known_failures(suite: Path, mapping: dict[str, dict[str, str]]) -> None:
    (suite / "known_failures.json").write_text(json.dumps(mapping), encoding="utf-8")


# --- load_expected -----------------------------------------------------------

def test_load_expected_minimal(tmp_path: Path) -> None:
    path = tmp_path / "case.expected.json"
    path.write_text('{"status": "valid"}', encoding="utf-8")
    assert load_expected(path) == Expected(status="valid", codes=())


def test_load_expected_with_codes(tmp_path: Path) -> None:
    path = tmp_path / "case.expected.json"
    path.write_text('{"status": "invalid", "codes": ["SEMANTIC001", "SEMANTIC002"]}', encoding="utf-8")
    assert load_expected(path) == Expected(status="invalid", codes=("SEMANTIC001", "SEMANTIC002"))


def test_load_expected_empty_codes(tmp_path: Path) -> None:
    path = tmp_path / "case.expected.json"
    path.write_text('{"status": "invalid", "codes": []}', encoding="utf-8")
    assert load_expected(path) == Expected(status="invalid", codes=())


def test_load_expected_broken_json(tmp_path: Path) -> None:
    path = tmp_path / "case.expected.json"
    path.write_text("{not json", encoding="utf-8")
    with pytest.raises(ConformanceError):
        load_expected(path)


def test_load_expected_missing_file(tmp_path: Path) -> None:
    with pytest.raises(ConformanceError):
        load_expected(tmp_path / "nope.expected.json")


def test_load_expected_bad_status(tmp_path: Path) -> None:
    path = tmp_path / "case.expected.json"
    path.write_text('{"status": "maybe"}', encoding="utf-8")
    with pytest.raises(ConformanceError):
        load_expected(path)


def test_load_expected_missing_status(tmp_path: Path) -> None:
    path = tmp_path / "case.expected.json"
    path.write_text('{"codes": []}', encoding="utf-8")
    with pytest.raises(ConformanceError):
        load_expected(path)


def test_load_expected_unknown_key(tmp_path: Path) -> None:
    path = tmp_path / "case.expected.json"
    path.write_text('{"status": "valid", "codes": [], "extra": 1}', encoding="utf-8")
    with pytest.raises(ConformanceError):
        load_expected(path)


def test_load_expected_codes_not_a_list(tmp_path: Path) -> None:
    path = tmp_path / "case.expected.json"
    path.write_text('{"status": "valid", "codes": "SEMANTIC001"}', encoding="utf-8")
    with pytest.raises(ConformanceError):
        load_expected(path)


def test_load_expected_codes_not_strings(tmp_path: Path) -> None:
    path = tmp_path / "case.expected.json"
    path.write_text('{"status": "invalid", "codes": [1, 2]}', encoding="utf-8")
    with pytest.raises(ConformanceError):
        load_expected(path)


# --- evaluate ----------------------------------------------------------------

def test_evaluate_returns_consistent_actual() -> None:
    actual = evaluate("a: 1\n")
    assert isinstance(actual, Actual)
    assert actual.status in ("valid", "invalid")
    assert isinstance(actual.codes, tuple)
    if actual.status == "invalid":
        assert actual.codes
    else:
        assert not actual.codes


def test_evaluate_syntax_error() -> None:
    actual = evaluate("a: [1, 2\n")
    assert actual.status == "invalid"
    assert SYNTAX_ERROR_CODE in actual.codes


# --- matches -----------------------------------------------------------------

def test_matches_status_only() -> None:
    assert matches(Expected("valid", ()), Actual("valid", ("ANY", "CODE")))
    assert not matches(Expected("valid", ()), Actual("invalid", ("ANY",)))
    assert not matches(Expected("invalid", ()), Actual("valid", ()))


def test_matches_requires_every_expected_code() -> None:
    assert matches(Expected("invalid", ("A",)), Actual("invalid", ("A", "B")))
    assert matches(Expected("invalid", ("A", "B")), Actual("invalid", ("B", "A")))
    assert not matches(Expected("invalid", ("A", "B")), Actual("invalid", ("A",)))
    assert not matches(Expected("invalid", ("A",)), Actual("invalid", ()))


# --- SuiteReport -------------------------------------------------------------

def test_suite_report_counts_and_ok() -> None:
    report = SuiteReport(results=[
        CaseResult("a.gfl", "pass"),
        CaseResult("b.gfl", "fail"),
        CaseResult("c.gfl", "error"),
        CaseResult("d.gfl", "known-failure"),
        CaseResult("e.gfl", "unexpected-pass"),
    ])
    assert report.count("pass") == 1
    assert report.count("fail") == 1
    assert report.count("error") == 1
    assert report.count("known-failure") == 1
    assert report.count("unexpected-pass") == 1
    assert report.count("nope") == 0
    assert not report.ok


def test_suite_report_ok_variants() -> None:
    assert SuiteReport().ok
    assert SuiteReport(results=[CaseResult("a", "pass"), CaseResult("b", "known-failure")]).ok
    assert not SuiteReport(results=[CaseResult("a", "fail")]).ok
    assert not SuiteReport(results=[CaseResult("a", "error")]).ok
    assert not SuiteReport(results=[CaseResult("a", "unexpected-pass")]).ok


# --- run_suite ---------------------------------------------------------------

def test_run_suite_all_pass(tmp_path: Path) -> None:
    suite = make_suite(tmp_path)
    write_case(suite, "one")
    write_case(suite, "two")
    report = run_suite(suite)
    assert report.ok
    assert report.count("pass") == 2
    assert len(report.results) == 2
    assert {r.case for r in report.results} == {"one.gfl", "two.gfl"}


def test_run_suite_failing_case_fails_run(tmp_path: Path) -> None:
    suite = make_suite(tmp_path)
    write_failing_case(suite, "bad")
    report = run_suite(suite)
    assert not report.ok
    assert report.count("fail") == 1
    assert report.results[0].case == "bad.gfl"
    assert report.results[0].outcome == "fail"


def test_run_suite_known_failure_does_not_fail_run(tmp_path: Path) -> None:
    suite = make_suite(tmp_path)
    write_failing_case(suite, "bad")
    write_known_failures(suite, {"bad.gfl": {"reason": "parser bug", "tracking": "GFL-42"}})
    report = run_suite(suite)
    assert report.ok
    assert report.count("known-failure") == 1
    assert report.count("fail") == 0
    assert report.results[0].tracking == "GFL-42"


def test_run_suite_unexpected_pass_fails_run(tmp_path: Path) -> None:
    suite = make_suite(tmp_path)
    write_case(suite, "good")
    write_known_failures(suite, {"good.gfl": {"reason": "was broken", "tracking": "GFL-7"}})
    report = run_suite(suite)
    assert not report.ok
    assert report.count("unexpected-pass") == 1
    assert report.count("known-failure") == 0


def test_run_suite_stale_known_failure(tmp_path: Path) -> None:
    suite = make_suite(tmp_path)
    write_case(suite, "good")
    write_known_failures(suite, {"gone.gfl": {"reason": "was broken", "tracking": "GFL-7"}})
    report = run_suite(suite)
    assert not report.ok
    assert report.count("error") == 1
    errors = [r for r in report.results if r.outcome == "error"]
    assert errors[0].case == "gone.gfl"
    assert "known_failures.json" in errors[0].detail


def test_run_suite_empty_suite_is_an_error(tmp_path: Path) -> None:
    suite = make_suite(tmp_path)
    report = run_suite(suite)
    assert not report.ok
    assert report.count("error") == 1
    assert report.results[0].case == "."
    assert "no .gfl case" in report.results[0].detail


def test_run_suite_expectation_without_input(tmp_path: Path) -> None:
    suite = make_suite(tmp_path)
    write_case(suite, "real")
    write_expected(suite, "orphan", "valid")
    report = run_suite(suite)
    assert not report.ok
    errors = [r for r in report.results if r.outcome == "error"]
    assert len(errors) == 1
    assert errors[0].case == "orphan.expected.json"
    assert "expectation without a .gfl input" in errors[0].detail


def test_run_suite_nested_cases(tmp_path: Path) -> None:
    suite = make_suite(tmp_path)
    nested = suite / "sub"
    nested.mkdir()
    write_case(nested, "deep")
    report = run_suite(suite)
    assert report.ok
    assert report.count("pass") == 1
    assert report.results[0].case == "sub/deep.gfl"


def test_run_suite_known_failures_missing_fields(tmp_path: Path) -> None:
    suite = make_suite(tmp_path)
    write_case(suite, "ok")
    write_known_failures(suite, {"ok.gfl": {"reason": "still broken"}})
    with pytest.raises(ConformanceError, match="tracking"):
        run_suite(suite)


def test_run_suite_known_failures_empty_reason(tmp_path: Path) -> None:
    suite = make_suite(tmp_path)
    write_case(suite, "ok")
    write_known_failures(suite, {"ok.gfl": {"reason": "", "tracking": "GFL-1"}})
    with pytest.raises(ConformanceError):
        run_suite(suite)


def test_run_suite_known_failures_empty_tracking(tmp_path: Path) -> None:
    suite = make_suite(tmp_path)
    write_case(suite, "ok")
    write_known_failures(suite, {"ok.gfl": {"reason": "broken", "tracking": ""}})
    with pytest.raises(ConformanceError):
        run_suite(suite)


def test_run_suite_without_known_failures_file(tmp_path: Path) -> None:
    suite = make_suite(tmp_path)
    write_case(suite, "ok")
    assert not (suite / "known_failures.json").exists()
    report = run_suite(suite)
    assert report.ok
    assert report.count("pass") == 1


# --- write_junit -------------------------------------------------------------

def test_write_junit(tmp_path: Path) -> None:
    report = SuiteReport(results=[
        CaseResult("a.gfl", "pass"),
        CaseResult("b.gfl", "fail", detail="boom"),
        CaseResult("c.gfl", "error", detail="no expectation"),
        CaseResult("d.gfl", "known-failure", detail="boom", tracking="GFL-9"),
        CaseResult("e.gfl", "unexpected-pass", detail="now passing"),
    ])
    out = tmp_path / "nested" / "report.xml"
    write_junit(report, out)
    root = ET.parse(out).getroot()
    assert root.tag == "testsuite"
    assert root.get("tests") == "5"
    assert root.get("failures") == "2"
    assert root.get("errors") == "1"
    assert root.get("skipped") == "1"
    cases = root.findall("testcase")
    assert [c.get("name") for c in cases] == ["a.gfl", "b.gfl", "c.gfl", "d.gfl", "e.gfl"]
    assert cases[0].find("failure") is None
    assert cases[1].find("failure") is not None
    assert cases[2].find("error") is not None
    skipped = cases[3].find("skipped")
    assert skipped is not None
    assert "GFL-9" in (skipped.get("message") or "")
    assert cases[4].find("failure") is not None


# --- format_report -----------------------------------------------------------

def test_format_report_lists_only_non_passes() -> None:
    report = SuiteReport(results=[
        CaseResult("a.gfl", "pass"),
        CaseResult("b.gfl", "fail", detail="boom"),
    ])
    text = format_report(report)
    assert "FAIL" in text
    assert "b.gfl: boom" in text
    assert "a.gfl" not in text
    assert "2 cases" in text
    assert "1 pass" in text
    assert "1 fail" in text


# --- main --------------------------------------------------------------------

def test_main_returns_zero_for_passing_suite(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    suite = make_suite(tmp_path)
    write_case(suite, "ok")
    assert main([str(suite)]) == 0
    out = capsys.readouterr().out
    assert "conformance:" in out
    assert "1 pass" in out


def test_main_returns_one_for_failing_suite(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    suite = make_suite(tmp_path)
    write_failing_case(suite, "bad")
    assert main([str(suite)]) == 1
    assert "1 fail" in capsys.readouterr().out


def test_main_returns_two_for_malformed_suite(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    suite = make_suite(tmp_path)
    write_case(suite, "ok")
    write_known_failures(suite, {"ok.gfl": {"reason": "broken"}})
    assert main([str(suite)]) == 2
    captured = capsys.readouterr()
    assert "conformance:" in captured.err


def test_main_writes_junit(tmp_path: Path) -> None:
    suite = make_suite(tmp_path)
    write_case(suite, "ok")
    out = tmp_path / "report.xml"
    assert main([str(suite), "--junit", str(out)]) == 0
    root = ET.parse(out).getroot()
    assert root.tag == "testsuite"
    assert root.get("tests") == "1"
    assert root.get("failures") == "0"
    assert root.get("errors") == "0"
