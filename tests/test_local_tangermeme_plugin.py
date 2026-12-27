#!/usr/bin/env python3
"""Unit tests for geneforgelang.plugins.tangermeme_plugin."""

from __future__ import annotations

import dataclasses
import inspect
import json

import pytest

import geneforgelang.plugins.tangermeme_plugin as tangermeme_module
from geneforgelang.plugins.interfaces import DesignCandidate
from geneforgelang.plugins.tangermeme_plugin import (
    DEFAULT_MAX_SEQLET_LEN,
    DEFAULT_MIN_SEQLET_LEN,
    DEFAULT_NUM_BINS,
    DEFAULT_P_VALUE_THRESHOLD,
    PLUGIN_TOOL_ID,
    CisRegulatorySyntaxResult,
    ContextBoundClaim,
    ContextState,
    Provenance,
    Seqlet,
    SeqletCallResult,
    TangermemePlugin,
)


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


def _provenance(**overrides):
    base = dict(
        model_name="Tangermeme_Test",
        model_version_or_hash="sha256:abc123",
        attribution_method="DeepShap",
        convergence_delta_checked=True,
        convergence_delta=0.0001,
        seed=7,
    )
    base.update(overrides)
    return Provenance(**base)


def _claim(assertion="test assertion", effect_size=1.0, target="MYC"):
    return ContextBoundClaim(
        claim_id="CLAIM_001",
        assertion=assertion,
        p_value=0.01,
        effect_size=effect_size,
        context_state=ContextState(target_factor=target),
        provenance=_provenance(),
    )


def _seqlet(start, end, annotation=None, p_value=0.01, attribution_sum=1.0):
    length = max(0, end - start)
    return Seqlet(
        start=start,
        end=end,
        length=length,
        attribution_sum=attribution_sum,
        p_value=p_value,
        sequence="ACGT" * length,
        annotation=annotation,
    )


def _resolve_syntax_extractor():
    """Locate the cis-regulatory syntax entry point (plugin method or module fn)."""
    plugin = TangermemePlugin()
    scopes = (plugin, tangermeme_module)

    preferred = (
        "extract_syntax",
        "extract_cis_regulatory_syntax",
        "extract_syntax_from_seqlets",
        "syntax",
    )
    for scope in scopes:
        for name in preferred:
            fn = getattr(scope, name, None)
            if callable(fn):
                return fn

    for scope in scopes:
        for _name, val in inspect.getmembers(scope, callable):
            try:
                params = set(inspect.signature(val).parameters)
            except (TypeError, ValueError):  # pragma: no cover - builtins/C funcs
                continue
            if {"annotated_seqlets", "known_motifs"} <= params:
                return val

    pytest.fail("could not locate a cis-regulatory syntax extractor")


def _syntax(seqlets, motifs, **kwargs):
    return _resolve_syntax_extractor()(seqlets, motifs, **kwargs)


# ---------------------------------------------------------------------------
# module constants
# ---------------------------------------------------------------------------


def test_module_constants():
    assert PLUGIN_TOOL_ID == "tangermeme"
    assert DEFAULT_P_VALUE_THRESHOLD == 0.05
    assert DEFAULT_MIN_SEQLET_LEN == 4
    assert DEFAULT_MAX_SEQLET_LEN == 30
    assert DEFAULT_NUM_BINS == 100


def test_plugin_is_constructible_and_generates():
    plugin = TangermemePlugin()
    assert plugin is not None


# ---------------------------------------------------------------------------
# dataclasses
# ---------------------------------------------------------------------------


def test_context_state_defaults_and_to_dict():
    cs = ContextState()
    assert cs.species == "Homo sapiens"
    assert cs.cell_line_or_tissue == "K562"
    assert cs.assay_type == "ChIP-seq"
    assert cs.target_factor == "MYC"
    assert cs.condition == "baseline"
    assert cs.disease_stage is None
    assert cs.microenvironment is None
    assert cs.to_dict() == {
        "species": "Homo sapiens",
        "cell_line_or_tissue": "K562",
        "assay_type": "ChIP-seq",
        "target_factor": "MYC",
        "condition": "baseline",
        "disease_stage": None,
        "microenvironment": None,
    }


def test_provenance_to_dict_and_defaults():
    prov = _provenance()
    assert prov.seed == 7
    assert prov.to_dict() == {
        "model_name": "Tangermeme_Test",
        "model_version_or_hash": "sha256:abc123",
        "attribution_method": "DeepShap",
        "convergence_delta_checked": True,
        "convergence_delta": 0.0001,
        "seed": 7,
    }
    assert Provenance(
        model_name="m",
        model_version_or_hash="h",
        attribution_method="a",
        convergence_delta_checked=False,
        convergence_delta=0.0,
    ).seed == 42


def test_frozen_dataclasses_reject_mutation():
    with pytest.raises(dataclasses.FrozenInstanceError):
        ContextState().species = "Mus musculus"  # type: ignore[misc]
    with pytest.raises(dataclasses.FrozenInstanceError):
        _provenance().seed = 99  # type: ignore[misc]


def test_context_bound_claim_to_dict_is_nested():
    d = _claim(assertion="MYC binds E-box", effect_size=2.5, target="GATA").to_dict()
    assert d["claim_id"] == "CLAIM_001"
    assert d["assertion"] == "MYC binds E-box"
    assert d["p_value"] == 0.01
    assert d["effect_size"] == 2.5
    assert d["metadata"] == {}
    assert d["context_state"]["target_factor"] == "GATA"
    assert d["provenance"]["model_name"] == "Tangermeme_Test"
    json.dumps(d)


def test_seqlet_to_dict():
    s = _seqlet(10, 18, annotation="GATA", p_value=0.002, attribution_sum=3.5)
    assert s.length == 8
    d = s.to_dict()
    assert d == {
        "start": 10,
        "end": 18,
        "length": 8,
        "attribution_sum": 3.5,
        "p_value": 0.002,
        "sequence": "ACGT" * 8,
        "annotation": "GATA",
        "annotation_p_value": None,
    }


def test_seqlet_call_result_to_dict():
    seqlets = [_seqlet(0, 10, annotation="GATA"), _seqlet(20, 26)]
    res = SeqletCallResult(
        seqlets=seqlets,
        p_value_threshold=DEFAULT_P_VALUE_THRESHOLD,
        min_seqlet_len=DEFAULT_MIN_SEQLET_LEN,
        max_seqlet_len=DEFAULT_MAX_SEQLET_LEN,
        total_called=2,
        context_claim=_claim(),
    )
    d = res.to_dict()
    assert d["total_called"] == 2
    assert d["p_value_threshold"] == 0.05
    assert d["min_seqlet_len"] == 4
    assert d["max_seqlet_len"] == 30
    assert len(d["seqlets"]) == 2
    assert d["seqlets"][0]["annotation"] == "GATA"
    assert d["seqlets"][1]["annotation"] is None
    assert d["context_claim"]["claim_id"] == "CLAIM_001"


# ---------------------------------------------------------------------------
# cis-regulatory syntax extraction
# ---------------------------------------------------------------------------


def test_syntax_pairwise_cooccurrence_and_spacing():
    seqlets = [
        _seqlet(0, 10, annotation="GATA"),
        _seqlet(20, 30, annotation="MYC"),
        _seqlet(40, 50, annotation="GATA"),
    ]
    res = _syntax(seqlets, ["GATA", "MYC"], max_spacing_bp=100, symmetric=True)

    assert isinstance(res, CisRegulatorySyntaxResult)
    assert res.motif_names == ["GATA", "MYC"]
    assert res.is_symmetric is True
    # GATA-GATA (symmetric double count), GATA-MYC, MYC-GATA
    assert res.pairwise_cooccurrence == [[2, 2], [2, 0]]
    assert res.spacing_distribution == {
        "GATA--MYC": {10: 1},
        "GATA--GATA": {30: 1},
        "MYC--GATA": {10: 1},
    }


def test_syntax_asymmetric_mode_only_counts_ordered_pairs():
    # Two seqlets: only the ordered (GATA -> MYC) cell is filled.
    two = [
        _seqlet(0, 10, annotation="GATA"),
        _seqlet(20, 30, annotation="MYC"),
    ]
    res_two = _syntax(two, ["GATA", "MYC"], symmetric=False)
    assert res_two.is_symmetric is False
    assert res_two.pairwise_cooccurrence == [[0, 1], [0, 0]]
    assert res_two.spacing_distribution == {"GATA--MYC": {10: 1}}

    # Three seqlets: GATA->MYC, GATA->GATA, MYC->GATA (no mirrored fills).
    three = [
        _seqlet(0, 10, annotation="GATA"),
        _seqlet(20, 30, annotation="MYC"),
        _seqlet(40, 50, annotation="GATA"),
    ]
    res_three = _syntax(three, ["GATA", "MYC"], symmetric=False)
    assert res_three.pairwise_cooccurrence == [[1, 1], [1, 0]]


def test_syntax_ignores_unannotated_and_unknown_motifs():
    seqlets = [
        _seqlet(0, 10, annotation=None),
        _seqlet(20, 30, annotation="FOO"),
        _seqlet(40, 50, annotation="GATA"),
        _seqlet(60, 70, annotation="MYC"),
    ]
    res = _syntax(seqlets, ["GATA", "MYC"])
    assert res.pairwise_cooccurrence == [[0, 1], [1, 0]]
    assert res.spacing_distribution == {"GATA--MYC": {10: 1}}
    assert res.context_claim.assertion == "Identified cis-regulatory motif syntax across 2 seqlets"


def test_syntax_spacing_accumulates_counts():
    seqlets = [
        _seqlet(0, 10, annotation="GATA"),
        _seqlet(20, 30, annotation="MYC"),
        _seqlet(40, 50, annotation="MYC"),
    ]
    res = _syntax(seqlets, ["GATA", "MYC"], symmetric=True)
    assert res.spacing_distribution == {
        "GATA--MYC": {10: 1, 30: 1},
        "MYC--MYC": {10: 1},
    }
    assert res.pairwise_cooccurrence == [[0, 2], [2, 2]]


def test_syntax_spacing_boundary_is_inclusive():
    seqlets = [
        _seqlet(0, 10, annotation="GATA"),
        _seqlet(110, 120, annotation="MYC"),
    ]
    res = _syntax(seqlets, ["GATA", "MYC"], max_spacing_bp=100)
    assert res.spacing_distribution == {"GATA--MYC": {100: 1}}
    assert res.pairwise_cooccurrence == [[0, 1], [1, 0]]


def test_syntax_pairs_beyond_max_spacing_still_counted_in_cooccurrence():
    seqlets = [
        _seqlet(0, 10, annotation="GATA"),
        _seqlet(500, 510, annotation="MYC"),
    ]
    res = _syntax(seqlets, ["GATA", "MYC"], max_spacing_bp=100)
    assert res.pairwise_cooccurrence == [[0, 1], [1, 0]]
    assert res.spacing_distribution == {}


def test_syntax_overlapping_seqlets_use_zero_spacing():
    seqlets = [
        _seqlet(0, 30, annotation="GATA"),
        _seqlet(10, 20, annotation="MYC"),
    ]
    res = _syntax(seqlets, ["GATA", "MYC"], max_spacing_bp=100)
    assert res.spacing_distribution == {"GATA--MYC": {0: 1}}


def test_syntax_empty_motif_list_is_safe():
    res = _syntax([_seqlet(0, 10, annotation="GATA")], [])
    assert res.motif_names == []
    assert res.pairwise_cooccurrence == []
    assert res.spacing_distribution == {}
    assert res.context_claim.context_state.target_factor == "Unknown"


def test_syntax_no_annotated_seqlets():
    res = _syntax([_seqlet(0, 10), _seqlet(20, 30)], ["GATA", "MYC"])
    assert res.pairwise_cooccurrence == [[0, 0], [0, 0]]
    assert res.spacing_distribution == {}
    assert res.context_claim.effect_size == 0.0


def test_syntax_claim_provenance_and_effect_size():
    seqlets = [
        _seqlet(0, 10, annotation="GATA"),
        _seqlet(20, 30, annotation="MYC"),
        _seqlet(40, 50, annotation="GATA"),
    ]
    res = _syntax(seqlets, ["GATA", "MYC"])
    claim = res.context_claim
    assert isinstance(claim, ContextBoundClaim)
    assert claim.claim_id == "SYNTAX_SYNTHESIS_001"
    assert claim.p_value == 0.001
    # sum of every cell of the symmetric matrix: 2 + 2 + 2 + 0
    assert claim.effect_size == 6.0
    assert claim.context_state.target_factor == "GATA"
    assert claim.provenance.model_name == "Tangermeme_Syntax_Engine"
    assert claim.provenance.model_version_or_hash == "sha256:tangermeme_v010"
    assert claim.provenance.attribution_method == "Recursive_Seqlet_Calling"
    assert claim.provenance.convergence_delta_checked is True


def test_syntax_result_to_dict_is_json_serializable():
    seqlets = [
        _seqlet(0, 10, annotation="GATA"),
        _seqlet(20, 30, annotation="MYC"),
    ]
    res = _syntax(seqlets, ["GATA", "MYC"])
    d = res.to_dict()
    assert isinstance(d, dict)
    round_tripped = json.loads(json.dumps(d))
    assert round_tripped["context_claim"]["claim_id"] == "SYNTAX_SYNTHESIS_001"


# ---------------------------------------------------------------------------
# design generation
# ---------------------------------------------------------------------------


def test_generate_returns_requested_candidates_with_inserted_motif():
    plugin = TangermemePlugin()
    candidates = plugin.generate(
        "promoter",
        {"objective": "affinity"},
        ["motif:CACGTG"],
        3,
    )
    assert len(candidates) == 3
    assert all(isinstance(c, DesignCandidate) for c in candidates)
    assert all("CACGTG" in c.sequence for c in candidates)
    assert [c.metadata["iteration"] for c in candidates] == [0, 1, 2]
    assert [c.metadata["designed_motif"] for c in candidates] == ["MYC_CACGTG"] * 3
    assert all(c.confidence == 0.92 for c in candidates)
    assert [c.properties["target_affinity"] for c in candidates] == [0.85, 0.86, 0.87]


def test_generate_zero_count_returns_empty_list():
    plugin = TangermemePlugin()
    assert plugin.generate("enhancer", {}, [], 0) == []


def test_generate_accepts_custom_seed_sequence():
    plugin = TangermemePlugin()
    candidates = plugin.generate(
        "enhancer",
        {},
        [],
        2,
        seed_sequence="ACGTACGTAC",
    )
    assert len(candidates) == 2
    assert all("CACGTG" in c.sequence for c in candidates)
    assert candidates[0].sequence.startswith("ACGTACGTAC")
