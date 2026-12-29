#!/usr/bin/env python3
"""Focused unit tests for `geneforgelang.core.wet_lab_engine`.

These tests exercise the real biophysical / bookkeeping helpers of the wet-lab
engine (no mocks): sequence transforms, GC content, homopolymer detection,
k-mer linguistic complexity, hairpin Delta-G estimation, and the report
serialisation contracts.
"""

import json

import pytest

from geneforgelang.core.gftypes import SynthesisChemistry
from geneforgelang.core.wet_lab_engine import (
    BiosecurityScreener,
    SynthesizabilityAnalyzer,
    SynthesizabilityReport,
    TelemetryReconciliationResult,
)


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


def _first_chemistry():
    """Return an arbitrary member of the SynthesisChemistry enum."""
    members = list(SynthesisChemistry)
    assert members, "SynthesisChemistry enum must expose at least one member"
    return members[0]


def _make_report(**overrides):
    defaults = dict(
        passed=True,
        chemistry=_first_chemistry(),
        sequence_length=120,
        gc_content=0.5,
        max_homopolymer_length=3,
        homopolymer_base="A",
        hairpin_delta_g=-7.5,
        linguistic_complexity=0.9,
        issues=[],
        metrics={"k": 3},
    )
    defaults.update(overrides)
    return SynthesizabilityReport(**defaults)


# ---------------------------------------------------------------------------
# reverse_complement
# ---------------------------------------------------------------------------


def test_reverse_complement_basic():
    assert SynthesizabilityAnalyzer.reverse_complement("ATGC") == "GCAT"


def test_reverse_complement_is_involutive():
    seq = "ACGTTGCAACGTTGCA"
    rc = SynthesizabilityAnalyzer.reverse_complement(seq)
    assert SynthesizabilityAnalyzer.reverse_complement(rc) == seq


def test_reverse_complement_normalizes_case_and_whitespace():
    # "ATGCTA" -> reversed "ATCGTA" -> complemented "TAGCAT"
    assert SynthesizabilityAnalyzer.reverse_complement("at gc\n ta") == "TAGCAT"


def test_reverse_complement_maps_unknown_bases_to_n():
    # reversed("ATXZ") == "ZXTA" -> N, N, A, T
    assert SynthesizabilityAnalyzer.reverse_complement("ATXZ") == "NNAT"


def test_reverse_complement_empty_string():
    assert SynthesizabilityAnalyzer.reverse_complement("") == ""


# ---------------------------------------------------------------------------
# GC content
# ---------------------------------------------------------------------------


def test_gc_content_extremes_and_empty():
    assert SynthesizabilityAnalyzer.calculate_gc_content("GGCC") == pytest.approx(1.0)
    assert SynthesizabilityAnalyzer.calculate_gc_content("AATT") == pytest.approx(0.0)
    assert SynthesizabilityAnalyzer.calculate_gc_content("") == 0.0


def test_gc_content_fractional_and_case_insensitive():
    assert SynthesizabilityAnalyzer.calculate_gc_content("GGCCAA") == pytest.approx(4 / 6)
    assert SynthesizabilityAnalyzer.calculate_gc_content("gc") == pytest.approx(1.0)


def test_gc_content_ignores_ambiguous_bases_in_numerator_only():
    # "NN" contributes no GC but still counts toward the denominator
    assert SynthesizabilityAnalyzer.calculate_gc_content("NN") == pytest.approx(0.0)
    assert SynthesizabilityAnalyzer.calculate_gc_content("GCNN") == pytest.approx(0.5)


# ---------------------------------------------------------------------------
# homopolymer detection
# ---------------------------------------------------------------------------


def test_find_longest_homopolymer_picks_longest_run():
    assert SynthesizabilityAnalyzer.find_longest_homopolymer("AAATTTGGGG") == (4, "G")


def test_find_longest_homopolymer_single_base_sequence():
    assert SynthesizabilityAnalyzer.find_longest_homopolymer("A") == (1, "A")


def test_find_longest_homopolymer_empty_sequence():
    assert SynthesizabilityAnalyzer.find_longest_homopolymer("") == (0, "")


def test_find_longest_homopolymer_is_case_insensitive():
    assert SynthesizabilityAnalyzer.find_longest_homopolymer("aaAA") == (4, "A")


def test_find_longest_homopolymer_no_repeat():
    assert SynthesizabilityAnalyzer.find_longest_homopolymer("ACGTTTACG") == (3, "T")


def test_find_longest_homopolymer_tie_returns_first_longest_run():
    # Implementation only updates the base when a strictly longer run is found.
    assert SynthesizabilityAnalyzer.find_longest_homopolymer("TTTAAA") == (3, "T")


# ---------------------------------------------------------------------------
# linguistic complexity
# ---------------------------------------------------------------------------


def test_linguistic_complexity_short_sequence_is_trivially_complex():
    assert SynthesizabilityAnalyzer.calculate_linguistic_complexity("AC") == pytest.approx(1.0)
    assert SynthesizabilityAnalyzer.calculate_linguistic_complexity("") == pytest.approx(1.0)


def test_linguistic_complexity_repetitive_sequence_is_low():
    # "AAAA": 1 distinct 3-mer over min(4**3, 2) = 2 slots
    assert SynthesizabilityAnalyzer.calculate_linguistic_complexity("AAAA") == pytest.approx(0.5)
    # "ACGTACGTACGT": 4 distinct 3-mers over 10 slots
    assert SynthesizabilityAnalyzer.calculate_linguistic_complexity("ACGTACGTACGT") == pytest.approx(0.4)


def test_linguistic_complexity_ambiguous_bases_are_excluded():
    # every 3-mer contains an 'N' -> empty vocabulary
    assert SynthesizabilityAnalyzer.calculate_linguistic_complexity("NNNN") == pytest.approx(0.0)


def test_linguistic_complexity_saturates_at_one():
    # "ACGTA": 3 distinct 3-mers over min(64, 3) = 3 slots
    assert SynthesizabilityAnalyzer.calculate_linguistic_complexity("ACGTA") == pytest.approx(1.0)


def test_linguistic_complexity_respects_custom_k():
    # "ACGTTGCA" with k=4 -> 5 distinct 4-mers over 5 slots
    assert SynthesizabilityAnalyzer.calculate_linguistic_complexity("ACGTTGCA", k=4) == pytest.approx(1.0)


# ---------------------------------------------------------------------------
# hairpin Delta G
# ---------------------------------------------------------------------------


def test_hairpin_delta_g_returns_float_for_degenerate_input():
    assert isinstance(SynthesizabilityAnalyzer.calculate_hairpin_delta_g(""), float)
    assert isinstance(SynthesizabilityAnalyzer.calculate_hairpin_delta_g("A"), float)


def test_hairpin_delta_g_detects_perfect_stem_loop():
    # 5' GCGCG + AAAAA loop + CGCGC 3' forms a perfect 5 bp GC stem-loop.
    hairpin = "GCGCGAAAAACGCGC"
    # No G/T present -> no Watson-Crick stem is possible at all.
    flat = "AAAAACCCCCAAAAA"

    dg_hairpin = SynthesizabilityAnalyzer.calculate_hairpin_delta_g(hairpin)
    dg_flat = SynthesizabilityAnalyzer.calculate_hairpin_delta_g(flat)

    assert isinstance(dg_hairpin, float)
    assert isinstance(dg_flat, float)
    assert dg_hairpin < dg_flat
    assert dg_hairpin <= 0.0


def test_hairpin_delta_g_accepts_custom_geometry():
    hairpin = "GCGCGAAAAACGCGC"
    default = SynthesizabilityAnalyzer.calculate_hairpin_delta_g(hairpin)
    relaxed = SynthesizabilityAnalyzer.calculate_hairpin_delta_g(hairpin, min_stem=3, min_loop=2)
    assert isinstance(default, float)
    assert isinstance(relaxed, float)


# ---------------------------------------------------------------------------
# report serialisation
# ---------------------------------------------------------------------------


def test_synthesizability_report_to_dict_rounds_and_is_json_safe():
    report = _make_report(
        gc_content=0.123456,
        hairpin_delta_g=-7.456,
        linguistic_complexity=0.987654,
        issues=["homopolymer run of 8"],
        metrics={"k": 3, "stem": 5},
    )
    payload = report.to_dict()

    assert payload["passed"] is True
    assert payload["sequence_length"] == 120
    assert payload["gc_content"] == 0.1235
    assert payload["hairpin_delta_g"] == -7.46
    assert payload["linguistic_complexity"] == 0.9877
    assert payload["issues"] == ["homopolymer run of 8"]
    assert payload["metrics"] == {"k": 3, "stem": 5}
    assert payload["chemistry"] == str(report.chemistry)

    # must survive a JSON round trip untouched
    assert json.loads(json.dumps(payload)) == payload


def test_synthesizability_report_to_dict_returns_copies():
    report = _make_report(issues=["a"], metrics={"x": 1})
    payload = report.to_dict()

    payload["issues"].append("b")
    payload["metrics"]["y"] = 2

    assert report.issues == ["a"]
    assert report.metrics == {"x": 1}


def test_synthesizability_report_mutable_defaults_are_not_shared():
    first = _make_report()
    second = _make_report()
    first.issues.append("boom")

    assert second.issues == []
    assert first.issues is not second.issues


def test_synthesizability_report_to_dict_handles_none_yield_style_metrics():
    report = _make_report(passed=False, issues=[])
    payload = report.to_dict()
    assert payload["passed"] is False
    assert payload["issues"] == []


# ---------------------------------------------------------------------------
# telemetry reconciliation result serialisation
# ---------------------------------------------------------------------------


def test_telemetry_result_to_dict_with_observed_yield():
    result = TelemetryReconciliationResult(
        reconciled=True,
        concordance_rate=0.998765,
        observed_yield=0.987654,
        promoted_evidence_status="EMPIRICAL_VERIFIED",
        audit_proof_hash="ab" * 32,
        detailed_findings=["ok"],
        summary={"protocol_id": "P-1"},
    )
    payload = result.to_dict()

    assert payload["reconciled"] is True
    assert payload["concordance_rate"] == 0.9988
    assert payload["observed_yield"] == 0.9877
    assert payload["promoted_evidence_status"] == "EMPIRICAL_VERIFIED"
    assert payload["audit_proof_hash"] == "ab" * 32
    assert payload["summary"] == {"protocol_id": "P-1"}
    assert json.loads(json.dumps(payload)) == payload


def test_telemetry_result_to_dict_with_missing_yield():
    result = TelemetryReconciliationResult(
        reconciled=False,
        concordance_rate=0.42,
        observed_yield=None,
        promoted_evidence_status="SYNTHESIS_DISCORDANT",
        audit_proof_hash="cd" * 32,
    )
    payload = result.to_dict()

    assert payload["observed_yield"] is None
    assert payload["concordance_rate"] == 0.42
    assert payload["detailed_findings"] == []
    assert payload["summary"] == {}


# ---------------------------------------------------------------------------
# biosecurity screening surface
# ---------------------------------------------------------------------------


def test_biosecurity_screen_returns_serializable_clearance():
    clearance = BiosecurityScreener.screen_sequence(
        "ACGTACGTACGT",
        operator_id="unit_test_operator",
        chemistry="enzymatic_tdt",
    )

    assert isinstance(clearance.screening_passed, bool)

    payload = clearance.to_dict()
    assert isinstance(payload, dict)
    assert json.loads(json.dumps(payload)) == payload
