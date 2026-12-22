"""Tests with a fake run.sh: no Docker, no GFL and no sequencing data needed."""

import json

import pytest
from gfl_plugin_rnaseq_splam import runner
from gfl_plugin_rnaseq_splam.runner import RnaseqModuleError, execute

FAKE = """#!/usr/bin/env bash
echo "args: $*"
echo "detach: ${TX_DETACH:-none}"
[ -f fail ] && { echo boom; exit 3; }
case " $* " in *" --dry-run "*) exit 0;; esac
[ -n "${TX_DETACH:-}" ] && exit 0
mkdir -p results && echo "transcript_id" > results/dea.tsv
"""


@pytest.fixture
def module(tmp_path, monkeypatch):
    monkeypatch.setattr(runner, "_docker_problem", lambda: None)
    monkeypatch.delenv(runner.MODULE_DIR_ENV, raising=False)
    root = tmp_path / "module with spaces"
    root.mkdir()
    (root / "run.sh").write_text(FAKE)
    (root / "VERSION").write_text("2.0.0\n")
    (root / runner.OUTPUTS_FILE).write_text(json.dumps({"differential_expression": {"dea": "results/*.tsv"}}))
    return root


def call(module, action="run", **extra):
    return execute({"action": action, "target": "differential_expression", "module_dir": str(module), **extra})


def read(path):
    with open(path) as handle:
        return handle.read()


def test_run_collects_outputs(module, monkeypatch):
    monkeypatch.setenv("TX_DETACH", "inherited.log")
    result = call(module)
    assert result["status"] == "completed"
    assert result["module_version"] == "2.0.0"
    assert result["outputs"]["dea"][0]["sha256"]
    log = read(result["log"])
    assert "--rerun-triggers mtime --cores 12 --resources mem_mb=46000" in log
    assert "detach: none" in log
    json.dumps(result)


def test_dry_run_creates_no_results(module):
    assert call(module, "dry_run")["status"] == "dry_run_ok"
    assert not (module / "results").exists()


def test_detached_run_then_collect(module):
    result = call(module, detach_log="run.log")
    assert result["status"] == "started" and result["outputs"] is None
    assert "detach: run.log" in read(result["log"])
    with pytest.raises(RnaseqModuleError, match="incomplete"):
        call(module, "collect")


def test_failure_reports_the_log(module):
    (module / "fail").touch()
    with pytest.raises(RnaseqModuleError, match="code 3(.|\n)*boom"):
        call(module)


@pytest.mark.parametrize("paths", [{"dea": "../x.tsv"}, {"dea": "/x.tsv"}])
def test_bad_output_contract_stops_before_running(module, paths):
    (module / runner.OUTPUTS_FILE).write_text(json.dumps({"differential_expression": paths}))
    with pytest.raises(RnaseqModuleError):
        call(module)
    assert not (module / "results").exists()


@pytest.mark.parametrize("pattern", ["results/none.tsv", "empty.tsv"])
def test_missing_or_empty_output_is_an_error(module, pattern):
    (module / "empty.tsv").touch()
    (module / runner.OUTPUTS_FILE).write_text(json.dumps({"differential_expression": {"dea": pattern}}))
    with pytest.raises(RnaseqModuleError, match="incomplete"):
        call(module)


@pytest.mark.parametrize(
    "extra",
    [{"cores": 0}, {"mem_mb": "1"}, {"configfile": "../c.yaml"}, {"detach_log": "/tmp/x.log"}, {"sequence": "ACGT"}],
)
def test_invalid_requests_are_refused(module, extra):
    with pytest.raises(RnaseqModuleError):
        call(module, **extra)


def test_action_is_mandatory(module):
    with pytest.raises(RnaseqModuleError, match="action"):
        execute({"module_dir": str(module)})
