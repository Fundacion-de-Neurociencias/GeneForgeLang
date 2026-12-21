#!/usr/bin/env python3
"""Unit tests for the HuggingScience connector used by the GFL IR layer."""

from __future__ import annotations

import importlib.util
import os
import sys
from dataclasses import fields

import pytest

# ---------------------------------------------------------------------------
# Import the module under test.
#
# This file lives in <repo_root>/tests/, so the repository root is the
# *parent* directory of this file.  Try the normal package import first and
# fall back to loading the module directly from its file path (useful when the
# package tree has no __init__.py files or is not on sys.path).
# ---------------------------------------------------------------------------

_HERE = os.path.dirname(os.path.abspath(__file__))
_REPO_ROOT = os.path.dirname(_HERE)
_MODULE_PATH = os.path.join(
    _REPO_ROOT, "src", "geneforgelang", "ir", "external", "huggingscience_connector.py"
)

for _candidate in (_REPO_ROOT, _HERE):
    if _candidate not in sys.path:
        sys.path.insert(0, _candidate)


def _load_module():
    try:
        module = importlib.import_module(
            "src.geneforgelang.ir.external.huggingscience_connector"
        )
    except Exception:  # pragma: no cover - fallback loader
        if not os.path.exists(_MODULE_PATH):
            pytest.skip(
                "huggingscience_connector module not found at "
                f"{_MODULE_PATH}"
            )
        spec = importlib.util.spec_from_file_location(
            "huggingscience_connector_under_test", _MODULE_PATH
        )
        if spec is None or spec.loader is None:  # pragma: no cover
            pytest.skip("could not build import spec for connector module")
        module = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = module
        spec.loader.exec_module(module)
    return module


_mod = _load_module()

ReasoningResult = _mod.ReasoningResult
EvidenceSynthesis = _mod.EvidenceSynthesis
HuggingScienceConnector = _mod.HuggingScienceConnector


# ---------------------------------------------------------------------------
# Construction / configuration
# ---------------------------------------------------------------------------


def test_default_constructor_values():
    connector = HuggingScienceConnector()

    assert connector.api_token is None
    assert connector.model_name == "microsoft/biogpt"
    assert connector.enable_caching is True
    assert connector._cache == {}


def test_constructor_stores_supplied_values():
    connector = HuggingScienceConnector(
        api_token="hf_secret",
        model_name="medalpaca/medical_meadow_medqa",
        enable_caching=False,
    )

    assert connector.api_token == "hf_secret"
    assert connector.model_name == "medalpaca/medical_meadow_medqa"
    assert connector.enable_caching is False
    assert connector._cache == {}


def test_each_connector_has_its_own_cache():
    a = HuggingScienceConnector()
    b = HuggingScienceConnector()

    a.reason_about_hypothesis("TP53 knockout hypothesis")

    assert a._cache != {}
    assert b._cache == {}


# ---------------------------------------------------------------------------
# Result dataclasses
# ---------------------------------------------------------------------------


def test_reasoning_result_field_names():
    names = {f.name for f in fields(ReasoningResult)}

    assert names == {"conclusion", "confidence", "evidence", "reasoning_chain"}


def test_evidence_synthesis_field_names():
    names = {f.name for f in fields(EvidenceSynthesis)}

    assert names == {
        "hypothesis",
        "supporting_evidence",
        "contradicting_evidence",
        "confidence_score",
        "knowledge_gaps",
    }


def test_evidence_synthesis_can_be_constructed():
    synthesis = EvidenceSynthesis(
        hypothesis="BRCA1 loss drives homologous recombination deficiency",
        supporting_evidence=[{"source": "pmid:1", "text": "HR defect observed"}],
        contradicting_evidence=[{"source": "pmid:2", "text": "No effect seen"}],
        confidence_score=0.72,
        knowledge_gaps=["Missing in vivo data"],
    )

    assert synthesis.hypothesis.startswith("BRCA1 loss")
    assert synthesis.supporting_evidence[0]["source"] == "pmid:1"
    assert synthesis.contradicting_evidence[0]["source"] == "pmid:2"
    assert synthesis.confidence_score == 0.72
    assert synthesis.knowledge_gaps == ["Missing in vivo data"]


def test_reasoning_result_can_be_constructed():
    result = ReasoningResult(
        conclusion="supported",
        confidence=0.9,
        evidence=[{"source": "pmid:3"}],
        reasoning_chain=["step 1", "step 2"],
    )

    assert result.conclusion == "supported"
    assert result.confidence == 0.9
    assert result.evidence == [{"source": "pmid:3"}]
    assert result.reasoning_chain == ["step 1", "step 2"]


# ---------------------------------------------------------------------------
# reason_about_hypothesis
# ---------------------------------------------------------------------------


def test_reason_about_hypothesis_returns_reasoning_result():
    connector = HuggingScienceConnector()

    result = connector.reason_about_hypothesis("Does TP53 loss promote apoptosis?")

    assert isinstance(result, ReasoningResult)
    assert isinstance(result.conclusion, str)
    assert result.conclusion != ""
    assert isinstance(result.confidence, float)
    assert 0.0 <= result.confidence <= 1.0
    assert isinstance(result.evidence, list)
    assert isinstance(result.reasoning_chain, list)


def test_reason_about_hypothesis_accepts_context():
    connector = HuggingScienceConnector()
    context = [{"source": "pmid:42", "text": "TP53 is a tumour suppressor"}]

    result = connector.reason_about_hypothesis(
        "TP53 knockout hypothesis", context=context
    )

    assert isinstance(result, ReasoningResult)


def test_reason_about_hypothesis_handles_unknown_hypothesis():
    connector = HuggingScienceConnector()

    result = connector.reason_about_hypothesis("Something entirely unrelated")

    assert isinstance(result, ReasoningResult)
    assert isinstance(result.conclusion, str)


def test_reason_about_hypothesis_tp53_knockout_conclusion():
    connector = HuggingScienceConnector()

    result = connector.reason_about_hypothesis("TP53 knockout hypothesis")

    assert result.conclusion == (
        "TP53 knockout likely disrupts apoptosis and cell cycle control"
    )


def test_caching_returns_identical_object_on_repeat_call():
    connector = HuggingScienceConnector()
    hypothesis = "KRAS mutation drives proliferation"

    first = connector.reason_about_hypothesis(hypothesis)
    second = connector.reason_about_hypothesis(hypothesis)

    assert first is second
    assert f"reason:{hypothesis}" in connector._cache


def test_caching_disabled_does_not_populate_cache():
    connector = HuggingScienceConnector(enable_caching=False)
    hypothesis = "MYC amplification in lymphoma"

    first = connector.reason_about_hypothesis(hypothesis)
    second = connector.reason_about_hypothesis(hypothesis)

    assert connector._cache == {}
    assert first is not second
    assert isinstance(first, ReasoningResult)
    assert isinstance(second, ReasoningResult)


def test_cache_entries_are_keyed_per_hypothesis():
    connector = HuggingScienceConnector()

    connector.reason_about_hypothesis("BRCA1 loss hypothesis")
    connector.reason_about_hypothesis("EGFR amplification hypothesis")

    assert "reason:BRCA1 loss hypothesis" in connector._cache
    assert "reason:EGFR amplification hypothesis" in connector._cache
    assert len(connector._cache) == 2


# ---------------------------------------------------------------------------
# _mock_reasoning
# ---------------------------------------------------------------------------


def test_mock_reasoning_returns_reasoning_result():
    connector = HuggingScienceConnector()

    result = connector._mock_reasoning("BRCA2 loss hypothesis", [])

    assert isinstance(result, ReasoningResult)
    assert isinstance(result.evidence, list)
    assert isinstance(result.reasoning_chain, list)


def test_mock_reasoning_accepts_context_list():
    connector = HuggingScienceConnector()
    context = [{"source": "pmid:7", "text": "context entry"}]

    result = connector._mock_reasoning("EGFR mutation", context)

    assert isinstance(result, ReasoningResult)
