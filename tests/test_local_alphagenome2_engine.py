#!/usr/bin/env python3
"""Unit tests for the AlphaGenome 2 engine (``geneforgelang.core.alphagenome2_engine``).

The tests exercise the real engine objects and result contracts; nothing in the
module under test is monkeypatched or mocked away.
"""

from __future__ import annotations

import dataclasses
import enum
import inspect
import json
import math
import os
import sys
import typing

import pytest

_ROOT = os.path.dirname(os.path.abspath(__file__))
_SRC = os.path.join(_ROOT, "src")
for _p in (_ROOT, _SRC):
    if os.path.isdir(_p) and _p not in sys.path:
        sys.path.insert(0, _p)

from geneforgelang.core import alphagenome2_engine as ag2_module
from geneforgelang.core.alphagenome2_engine import (
    AG2EnhancerGeneLinkResult,
    AG2ImputationResult,
    AG2VariantPredictionResult,
    AlphaGenome2Engine,
    AlphaGenome2SimulationReport,
)
from geneforgelang.core.gftypes import (
    AG2CellularContextContract,
    AG2ConditioningMode,
    AG2EnhancerGeneLinkContract,
    AG2EpigeneticModality,
    AlphaGenome2Contract,
    ReferenceGenomeBuild,
)
from geneforgelang.provenance import Provenance


# --------------------------------------------------------------------------- #
# Generic construction helpers (no mocking: real classes, real engine)
# --------------------------------------------------------------------------- #

def _first_enum_member(cls):
    try:
        members = list(cls)
    except TypeError:
        return None
    return members[0] if members else None


def _annotation_for(cls, name: str):
    try:
        hints = typing.get_type_hints(cls)
    except Exception:  # pragma: no cover - unresolved forward refs
        hints = {}
    return hints.get(name)


def _synth_for_name(name: str, ann=None):
    """Build a plausible value for a parameter/field from its name + annotation."""
    n = name.lower()

    if isinstance(ann, type):
        if issubclass(ann, enum.Enum):
            member = _first_enum_member(ann)
            if member is not None:
                return member
        if dataclasses.is_dataclass(ann):
            return _instantiate(ann)

    origin = typing.get_origin(ann) if ann is not None else None
    if origin in (list, set, frozenset):
        return []
    if origin is tuple:
        return ()
    if origin is dict:
        return {}

    if "curie" in n:
        return "CL:0000857"
    if "gene" in n:
        return "ENSG00000139618"
    if "chrom" in n:
        return "chr1"
    if "build" in n:
        member = _first_enum_member(ReferenceGenomeBuild)
        return member if member is not None else "GRCh38"
    if "window" in n or "locus" in n:
        return "chr1:1,000,000-1,001,000"
    if "start" in n:
        return 1_000_000
    if "end" in n:
        return 1_001_000
    if "distance" in n:
        return 50_000
    if "bp" in n or "pos" in n or "coord" in n:
        return 500_000
    if "prob" in n:
        return 0.5
    if "fold" in n:
        return 1.5
    if "threshold" in n:
        return 10.0
    if "signal" in n or "score" in n or "delta" in n:
        return 1.0
    if "unit" in n:
        return "arbitrary_units"
    if "mode" in n:
        member = _first_enum_member(AG2ConditioningMode)
        return member if member is not None else "ZERO_SHOT"
    if "id" in n:
        return "test-id"
    if "name" in n:
        return "test-name"

    if isinstance(ann, type):
        if issubclass(ann, bool):
            return False
        if issubclass(ann, int):
            return 1
        if issubclass(ann, float):
            return 1.0
        if issubclass(ann, str):
            return "test"
        if issubclass(ann, (list, tuple, set, frozenset)):
            return []
        if issubclass(ann, dict):
            return {}
    return None


def _instantiate(cls, **overrides):
    """Instantiate a dataclass/callable, synthesizing only *required* arguments."""
    if dataclasses.is_dataclass(cls):
        kwargs = {}
        for f in dataclasses.fields(cls):
            if f.name in overrides or not f.init:
                continue
            if f.default is not dataclasses.MISSING:
                continue
            if f.default_factory is not dataclasses.MISSING:
                continue
            kwargs[f.name] = _synth_for_name(f.name, _annotation_for(cls, f.name))
        kwargs.update(overrides)
        return cls(**kwargs)

    sig = inspect.signature(cls)
    kwargs = {}
    for pname, p in sig.parameters.items():
        if pname in overrides or p.kind in (p.VAR_POSITIONAL, p.VAR_KEYWORD):
            continue
        if p.default is not p.empty:
            continue
        kwargs[pname] = _synth_for_name(pname, p.annotation)
    kwargs.update(overrides)
    return cls(**kwargs)


def _make_engine() -> AlphaGenome2Engine:
    try:
        return AlphaGenome2Engine()
    except TypeError:  # constructor may require configuration
        return _instantiate(AlphaGenome2Engine)


def _link_contract_has_gene_field() -> bool:
    if not dataclasses.is_dataclass(AG2EnhancerGeneLinkContract):
        return True
    return any("gene" in f.name.lower() for f in dataclasses.fields(AG2EnhancerGeneLinkContract))


def _make_link_contract(**overrides) -> AG2EnhancerGeneLinkContract:
    """Build a real enhancer-gene link contract with a populated gene identity."""
    contract = _instantiate(AG2EnhancerGeneLinkContract, **overrides)
    if not dataclasses.is_dataclass(contract):
        return contract

    updates = {}
    for f in dataclasses.fields(contract):
        if "gene" not in f.name.lower():
            continue
        if not f.init:
            continue
        if getattr(contract, f.name, None) is None:
            updates[f.name] = "ENSG00000139618"

    if not updates:
        return contract

    params = getattr(contract, "__dataclass_params__", None)
    if params is not None and getattr(params, "frozen", False):
        return dataclasses.replace(contract, **updates)
    for key, value in updates.items():
        setattr(contract, key, value)
    return contract


def _imputation(modality=None, baseline=1.0, delta=-0.5, imputed=0.5, conf=0.9):
    return AG2ImputationResult(
        modality=modality or AG2EpigeneticModality.CHROMATIN_ACCESSIBILITY,
        baseline_signal=baseline,
        variant_delta=delta,
        imputed_signal=imputed,
        confidence_score=conf,
        assay_unit="reads_per_bp",
    )


def _prediction(**overrides) -> AG2VariantPredictionResult:
    base = dict(
        variant="chr1:1000000:G>A",
        locus_window_1mb="chr1:1,000,000-1,001,000",
        cell_type_curie="CL:0000857",
        cell_type_name="T cell",
        avi_phred=14.25,
        is_pathogenic_candidate=True,
        top_modality=AG2EpigeneticModality.HISTONE_H3K27AC,
    )
    base.update(overrides)
    return AG2VariantPredictionResult(**base)


def _report(**overrides) -> AlphaGenome2SimulationReport:
    base = dict(
        contract_id="ag2-contract-1",
        locus_window_1mb="chr1:1,000,000-1,001,000",
        genome_build="GRCh38",
        chromosome="chr1",
        start_bp=1_000_000,
        end_bp=1_001_000,
        span_bp=1_000,
        cell_type_curie="CL:0000857",
        conditioning_mode="ZERO_SHOT",
    )
    base.update(overrides)
    return AlphaGenome2SimulationReport(**base)


# --------------------------------------------------------------------------- #
# Result dataclass contracts
# --------------------------------------------------------------------------- #

def test_imputation_result_holds_modalities_and_signals():
    result = _imputation(
        modality=AG2EpigeneticModality.HISTONE_H3K27AC,
        baseline=2.5,
        delta=-1.25,
        imputed=1.25,
        conf=0.87,
    )
    assert result.modality is AG2EpigeneticModality.HISTONE_H3K27AC
    assert result.baseline_signal == pytest.approx(2.5)
    assert result.variant_delta == pytest.approx(-1.25)
    assert result.imputed_signal == pytest.approx(1.25)
    assert result.confidence_score == pytest.approx(0.87)
    assert result.assay_unit == "reads_per_bp"
    assert dataclasses.is_dataclass(result)


def test_enhancer_gene_link_result_holds_contact_metrics():
    result = AG2EnhancerGeneLinkResult(
        target_gene_id="ENSG00000139618",
        enhancer_coordinate_bp=500_000,
        promoter_tss_bp=450_000,
        distance_bp=50_000,
        loop_contact_probability=0.42,
        expression_fold_change=1.8,
        is_functionally_linked=True,
        direction="ACTIVATION",
    )
    assert result.target_gene_id == "ENSG00000139618"
    assert result.distance_bp == abs(result.enhancer_coordinate_bp - result.promoter_tss_bp)
    assert result.is_functionally_linked is True
    assert result.direction == "ACTIVATION"


def test_variant_prediction_result_defaults_are_independent():
    first = _prediction()
    second = _prediction()

    assert first.imputations == []
    assert first.enhancer_gene_link is None
    assert first.thermodynamic_delta_g_open == 0.0
    assert first.is_pathogenic_candidate is True

    first.imputations.append(_imputation())
    assert second.imputations == []  # default_factory, not a shared list

    link = AG2EnhancerGeneLinkResult(
        target_gene_id="ENSG00000139618",
        enhancer_coordinate_bp=10,
        promoter_tss_bp=0,
        distance_bp=10,
        loop_contact_probability=0.1,
        expression_fold_change=1.0,
        is_functionally_linked=False,
        direction="NEUTRAL",
    )
    first.enhancer_gene_link = link
    assert second.enhancer_gene_link is None


def test_simulation_report_defaults_and_to_dict():
    report = _report()
    assert report.prediction is None
    assert report.cached is False
    assert report.evidence_status == "IN_SILICO_PERTURBATION_VALIDATED"
    assert report.metadata == {}

    payload = report.to_dict()
    assert isinstance(payload, dict)
    for key in (
        "contract_id",
        "locus_window_1mb",
        "genome_build",
        "chromosome",
        "start_bp",
        "end_bp",
        "span_bp",
        "cell_type_curie",
        "conditioning_mode",
        "evidence_status",
        "cached",
        "prediction",
    ):
        assert key in payload
    assert payload["contract_id"] == "ag2-contract-1"
    assert payload["span_bp"] == 1_000
    assert payload["prediction"] is None
    assert json.loads(json.dumps(payload)) == payload


def test_simulation_report_to_dict_serializes_prediction():
    imputations = [
        _imputation(modality=AG2EpigeneticModality.HISTONE_H3K27AC, baseline=3.0, delta=-1.0, imputed=2.0),
        _imputation(
            modality=AG2EpigeneticModality.CHROMATIN_ACCESSIBILITY,
            baseline=1.0,
            delta=0.25,
            imputed=1.25,
            conf=0.5,
        ),
    ]
    link = AG2EnhancerGeneLinkResult(
        target_gene_id="ENSG00000139618",
        enhancer_coordinate_bp=500_000,
        promoter_tss_bp=0,
        distance_bp=500_000,
        loop_contact_probability=0.3,
        expression_fold_change=1.1,
        is_functionally_linked=False,
        direction="NEUTRAL",
    )
    prediction = _prediction(imputations=imputations, enhancer_gene_link=link, avi_phred=19.5)
    report = _report(prediction=prediction, cached=True, metadata={"run": "abc"})

    payload = report.to_dict()
    assert payload["cached"] is True
    assert payload["metadata"] == {"run": "abc"}

    pred_payload = payload["prediction"]
    assert pred_payload["variant"] == "chr1:1000000:G>A"
    assert pred_payload["avi_phred"] == pytest.approx(19.5)
    assert pred_payload["is_pathogenic_candidate"] is True
    assert pred_payload["top_modality"] == str(AG2EpigeneticModality.HISTONE_H3K27AC)

    assert isinstance(pred_payload["imputations"], list)
    assert len(pred_payload["imputations"]) == 2
    for entry in pred_payload["imputations"]:
        assert set(entry) >= {"modality", "baseline", "delta", "imputed", "confidence", "unit"}

    round_tripped = json.loads(json.dumps(payload))
    assert round_tripped["prediction"]["variant"] == "chr1:1000000:G>A"


# --------------------------------------------------------------------------- #
# Engine surface
# --------------------------------------------------------------------------- #

def test_module_exports_engine_and_result_types():
    assert isinstance(ag2_module.PROVENANCE, Provenance)
    for name in (
        "AlphaGenome2Engine",
        "AG2ImputationResult",
        "AG2EnhancerGeneLinkResult",
        "AG2VariantPredictionResult",
        "AlphaGenome2SimulationReport",
    ):
        assert hasattr(ag2_module, name), name
    assert inspect.isclass(AlphaGenome2Engine)


def test_engine_exposes_documented_api():
    engine = _make_engine()
    assert isinstance(engine, AlphaGenome2Engine)
    for method in (
        "impute_epigenetic_modalities",
        "compute_enhancer_gene_contact",
        "compute_thermodynamic_dna_coupling",
    ):
        assert callable(getattr(engine, method, None)), method


# --------------------------------------------------------------------------- #
# Enhancer-to-gene contact modelling
# --------------------------------------------------------------------------- #

def test_enhancer_gene_contact_result_is_well_formed():
    engine = _make_engine()
    contract = _make_link_contract()

    result = engine.compute_enhancer_gene_contact(
        enhancer_pos_bp=500_000,
        link_contract=contract,
        active_histone_signal=1.0,
    )

    assert isinstance(result, AG2EnhancerGeneLinkResult)
    assert isinstance(result.enhancer_coordinate_bp, int)
    assert result.enhancer_coordinate_bp == 500_000
    assert isinstance(result.promoter_tss_bp, int)
    assert result.distance_bp == abs(result.enhancer_coordinate_bp - result.promoter_tss_bp)
    assert result.distance_bp >= 0
    assert 0.0 <= result.loop_contact_probability <= 1.0
    assert math.isfinite(result.expression_fold_change)
    assert result.expression_fold_change >= 0.0
    assert isinstance(result.is_functionally_linked, bool)
    assert result.direction in {"ACTIVATION", "REPRESSION", "NEUTRAL"}

    if _link_contract_has_gene_field():
        assert isinstance(result.target_gene_id, str)
        assert result.target_gene_id


@pytest.mark.parametrize("enhancer_bp", [10_000, 250_000, 500_000, 900_000])
def test_enhancer_gene_contact_distance_tracks_enhancer_position(enhancer_bp):
    engine = _make_engine()
    contract = _make_link_contract()

    result = engine.compute_enhancer_gene_contact(
        enhancer_pos_bp=enhancer_bp,
        link_contract=contract,
        active_histone_signal=1.0,
    )

    assert result.enhancer_coordinate_bp == enhancer_bp
    assert result.distance_bp == abs(result.enhancer_coordinate_bp - result.promoter_tss_bp)
    assert result.distance_bp >= 0
    assert 0.0 <= result.loop_contact_probability <= 1.0
    assert math.isfinite(result.expression_fold_change)
    assert result.direction in {"ACTIVATION", "REPRESSION", "NEUTRAL"}


def test_enhancer_gene_contact_is_deterministic_for_identical_inputs():
    engine = _make_engine()
    contract = _make_link_contract()

    first = engine.compute_enhancer_gene_contact(
        enhancer_pos_bp=500_000,
        link_contract=contract,
        active_histone_signal=1.0,
    )
    second = engine.compute_enhancer_gene_contact(
        enhancer_pos_bp=500_000,
        link_contract=contract,
        active_histone_signal=1.0,
    )

    assert first == second


# --------------------------------------------------------------------------- #
# Thermodynamic PBD coupling
# --------------------------------------------------------------------------- #

def test_thermodynamic_dna_coupling_is_finite_for_empty_and_populated_inputs():
    engine = _make_engine()

    empty = engine.compute_thermodynamic_dna_coupling([])
    assert isinstance(empty, (int, float)) and not isinstance(empty, bool)
    assert math.isfinite(float(empty))

    populated = engine.compute_thermodynamic_dna_coupling(
        [
            _imputation(modality=AG2EpigeneticModality.HISTONE_H3K27AC, delta=-1.5),
            _imputation(
                modality=AG2EpigeneticModality.CHROMATIN_ACCESSIBILITY,
                baseline=2.0,
                delta=0.75,
                imputed=2.75,
            ),
        ]
    )
    assert isinstance(populated, (int, float)) and not isinstance(populated, bool)
    assert math.isfinite(float(populated))


# --------------------------------------------------------------------------- #
# Contract types referenced by the engine remain importable and usable
# --------------------------------------------------------------------------- #

def test_ag2_contract_types_are_available():
    assert AG2EpigeneticModality.CHROMATIN_ACCESSIBILITY is not None
    assert AG2EpigeneticModality.HISTONE_H3K27AC is not None
    assert _first_enum_member(AG2ConditioningMode) is not None
    assert _first_enum_member(ReferenceGenomeBuild) is not None

    for cls in (
        AG2CellularContextContract,
        AG2EnhancerGeneLinkContract,
        AlphaGenome2Contract,
    ):
        assert cls is not None
        assert dataclasses.is_dataclass(cls) or inspect.isclass(cls)

    link = _make_link_contract()
    assert link is not None
    if _link_contract_has_gene_field():
        gene_values = [
            getattr(link, f.name)
            for f in dataclasses.fields(link)
            if "gene" in f.name.lower()
        ]
        assert any(isinstance(value, str) and value for value in gene_values)
