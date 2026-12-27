#!/usr/bin/env python3
"""Unit tests for :mod:`geneforgelang.core.single_cell_engine`.

These tests exercise the real single-cell regulatory simulation engine
(state-interaction kinetics, abundance shifts, Wakefield ABF colocalization
and circuit assembly) without mocking any of the logic under test.
"""

from __future__ import annotations

import dataclasses
import enum
import math
import types
import typing

import pytest

from geneforgelang.core import gftypes
from geneforgelang.core.single_cell_engine import (
    AbundanceEvaluationResult,
    ColocalizationEvaluationResult,
    SingleCellRegulatoryEngine,
    SingleCellSimulationResult,
    StatePointEvaluation,
    StateTrajectoryResult,
)

ENGINE = SingleCellRegulatoryEngine()

_UNION_TYPES: tuple = (typing.Union,)
if hasattr(types, "UnionType"):  # Python 3.10+ `X | Y`
    _UNION_TYPES = _UNION_TYPES + (types.UnionType,)


# --------------------------------------------------------------------------- #
# Contract construction helpers (real dataclasses, no mocks)
# --------------------------------------------------------------------------- #
def _unwrap_optional(annotation: typing.Any) -> typing.Any:
    if typing.get_origin(annotation) in _UNION_TYPES:
        args = [a for a in typing.get_args(annotation) if a is not type(None)]
        if len(args) == 1:
            return args[0]
    return annotation


def _first_enum_member(annotation: typing.Any):
    if isinstance(annotation, type) and issubclass(annotation, enum.Enum):
        members = list(annotation)
        return members[0] if members else None
    return None


def _default_for(name: str, annotation: typing.Any):
    n = name.lower()
    ann = _unwrap_optional(annotation)

    member = _first_enum_member(ann)
    if member is not None:
        return member

    # Name-driven defaults (used for `Any`/unannotated fields).
    if "contract_id" in n or n.endswith("_id"):
        return "TEST-001"
    if "gene" in n:
        return "CXCR5"
    if "variant" in n:
        return "chr1:100000:A>G"
    if "trait" in n:
        return "TEST_TRAIT"
    if "axis" in n:
        return "ACTIVATION"
    if "cell_type" in n:
        return "CD4_T_CELL"
    if "distance" in n:
        return 5000
    if "threshold" in n:
        return 0.8
    if "gamma" in n:
        return 0.08
    if "beta" in n:
        return 0.15
    if "standard_error" in n or n.endswith("_se") or "se" in n.split("_"):
        return 0.04
    if "freq" in n:
        return 0.25
    if "effect" in n:
        return 0.1

    # Type-driven defaults.
    if ann is bool:
        return False
    if ann is int:
        return 1
    if ann is float:
        return 0.1
    if ann is str:
        return "TEST"
    if ann is dict or typing.get_origin(ann) is dict:
        return {}
    origin = typing.get_origin(ann)
    if origin is tuple:
        return (0.0, 1.0)
    if origin in (list, set, frozenset) or ann in (list, set, frozenset):
        return []
    return 0.1


def _build(cls, **overrides):
    """Instantiate a gftypes contract dataclass with plausible values."""
    try:
        hints = typing.get_type_hints(cls)
    except Exception:  # pragma: no cover - defensive
        hints = {}

    kwargs: dict[str, typing.Any] = {}
    for f in dataclasses.fields(cls):
        if f.name in overrides:
            kwargs[f.name] = overrides[f.name]
            continue
        if f.default is not dataclasses.MISSING:
            continue
        if f.default_factory is not dataclasses.MISSING:  # type: ignore[misc]
            continue
        kwargs[f.name] = _default_for(f.name, hints.get(f.name, str))
    return cls(**kwargs)


def _field_names(obj) -> set[str]:
    return {f.name for f in dataclasses.fields(obj)}


def _set(obj, name: str, value) -> bool:
    """Set an attribute only when it is a real field of the dataclass."""
    if name in _field_names(obj):
        object.__setattr__(obj, name, value)
        return True
    return False


def _minimal_contract():
    contract = _build(gftypes.SingleCellRegulatoryContract)
    _set(contract, "state_interaction", None)
    _set(contract, "abundance_qtl", None)
    _set(contract, "colocalization_gate", None)
    return contract


def _full_contract() -> gftypes.SingleCellRegulatoryContract:
    contract = _build(gftypes.SingleCellRegulatoryContract)
    _set(contract, "beta_marginal", 0.2)
    _set(contract, "standard_error", 0.05)
    _set(contract, "state_interaction", _build(gftypes.CellStateInteractionContract))
    _set(contract, "abundance_qtl", _build(gftypes.CellAbundanceQTLContract))
    gate = _build(gftypes.ColocalizationGateContract)
    _set(gate, "pp4_threshold", 0.5)
    _set(gate, "gwas_trait_id", "TEST_TRAIT")
    _set(contract, "colocalization_gate", gate)
    return contract


# --------------------------------------------------------------------------- #
# Normal CDF / p-value helpers
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    "x,expected",
    [
        (0.0, 0.5),
        (1.0, 0.8413),
        (1.96, 0.9750),
        (-1.96, 0.0250),
        (-1.0, 0.1587),
    ],
)
def test_normal_cdf_known_values(x: float, expected: float) -> None:
    assert SingleCellRegulatoryEngine._normal_cdf(x) == pytest.approx(expected, abs=1e-3)


def test_normal_cdf_monotonic_and_bounded() -> None:
    xs = [-6.0, -3.0, -1.0, 0.0, 0.5, 1.0, 3.0, 6.0]
    values = [SingleCellRegulatoryEngine._normal_cdf(x) for x in xs]
    assert all(0.0 <= v <= 1.0 for v in values)
    assert values == sorted(values)
    # Symmetry around zero.
    assert SingleCellRegulatoryEngine._normal_cdf(1.5) + SingleCellRegulatoryEngine._normal_cdf(-1.5) == pytest.approx(
        1.0, abs=1e-12
    )


@pytest.mark.parametrize(
    "z,expected",
    [
        (0.0, 1.0),
        (1.96, 0.05),
        (-1.96, 0.05),
        (2.576, 0.01),
        (1.0, 0.3173),
    ],
)
def test_two_tailed_p_value_known_values(z: float, expected: float) -> None:
    assert SingleCellRegulatoryEngine._two_tailed_p_value(z) == pytest.approx(expected, abs=1e-3)


def test_two_tailed_p_value_is_symmetric() -> None:
    for z in (0.3, 1.0, 4.2, 12.5):
        assert SingleCellRegulatoryEngine._two_tailed_p_value(z) == pytest.approx(
            SingleCellRegulatoryEngine._two_tailed_p_value(-z), rel=1e-9
        )


def test_two_tailed_p_value_clamped_for_extreme_z() -> None:
    extreme = SingleCellRegulatoryEngine._two_tailed_p_value(1000.0)
    assert extreme == pytest.approx(1e-300)
    assert extreme > 0.0
    assert SingleCellRegulatoryEngine._two_tailed_p_value(-1000.0) == pytest.approx(1e-300)
    # Never exceeds 1.0 for any input.
    assert SingleCellRegulatoryEngine._two_tailed_p_value(-1e9) <= 1.0


# --------------------------------------------------------------------------- #
# Wakefield ABF colocalization
# --------------------------------------------------------------------------- #
def test_colocalization_posteriors_sum_to_one() -> None:
    res = ENGINE.evaluate_colocalization_abf(
        gwas_beta=0.2,
        gwas_se=0.05,
        eqtl_beta=0.18,
        eqtl_se=0.05,
        pp4_threshold=0.8,
        gwas_trait_id="RA",
        candidate_gene="CXCR5",
    )
    total = res.pp0 + res.pp1 + res.pp2 + res.pp3 + res.pp4
    assert total == pytest.approx(1.0, abs=1e-4)
    for pp in (res.pp0, res.pp1, res.pp2, res.pp3, res.pp4):
        assert 0.0 <= pp <= 1.0


def test_colocalization_strong_concordance_favors_shared_variant() -> None:
    res = ENGINE.evaluate_colocalization_abf(
        gwas_beta=0.4,
        gwas_se=0.02,
        eqtl_beta=0.4,
        eqtl_se=0.02,
        pp4_threshold=0.5,
        gwas_trait_id="SLE",
        candidate_gene="CXCR5",
    )
    # A shared causal variant should dominate the single-trait hypotheses.
    assert res.pp4 > res.pp1
    assert res.pp4 > res.pp2
    assert res.pp4 > res.pp3
    assert res.is_colocalized is True


def test_colocalization_flag_matches_threshold() -> None:
    res = ENGINE.evaluate_colocalization_abf(
        gwas_beta=0.1,
        gwas_se=0.05,
        eqtl_beta=0.05,
        eqtl_se=0.05,
        pp4_threshold=0.99,
        gwas_trait_id="T1D",
        candidate_gene="CXCR5",
    )
    assert res.threshold == pytest.approx(0.99)
    assert res.is_colocalized is (res.pp4 >= res.threshold)

    # A permissive threshold can only make the gate easier to pass.
    permissive = ENGINE.evaluate_colocalization_abf(
        gwas_beta=0.1,
        gwas_se=0.05,
        eqtl_beta=0.05,
        eqtl_se=0.05,
        pp4_threshold=0.0,
        gwas_trait_id="T1D",
        candidate_gene="CXCR5",
    )
    assert permissive.is_colocalized is True


def test_colocalization_echoes_identifiers_and_rounds() -> None:
    res = ENGINE.evaluate_colocalization_abf(
        gwas_beta=0.25,
        gwas_se=0.04,
        eqtl_beta=0.22,
        eqtl_se=0.04,
        pp4_threshold=0.7,
        gwas_trait_id="AUTOIMMUNE",
        candidate_gene="CXCR5",
    )
    assert isinstance(res, ColocalizationEvaluationResult)
    assert res.gwas_trait_id == "AUTOIMMUNE"
    assert res.candidate_gene == "CXCR5"
    for pp in (res.pp0, res.pp1, res.pp2, res.pp3, res.pp4):
        assert round(pp, 6) == pp


def test_colocalization_is_numerically_stable_with_tiny_se() -> None:
    res = ENGINE.evaluate_colocalization_abf(
        gwas_beta=0.2,
        gwas_se=1e-12,
        eqtl_beta=0.2,
        eqtl_se=1e-12,
        pp4_threshold=0.5,
        gwas_trait_id="STABLE",
        candidate_gene="CXCR5",
    )
    total = res.pp0 + res.pp1 + res.pp2 + res.pp3 + res.pp4
    assert math.isfinite(total)
    assert total == pytest.approx(1.0, abs=1e-4)


def test_colocalization_handles_null_signals() -> None:
    res = ENGINE.evaluate_colocalization_abf(
        gwas_beta=0.0,
        gwas_se=0.1,
        eqtl_beta=0.0,
        eqtl_se=0.1,
        pp4_threshold=0.8,
        gwas_trait_id="NULL",
        candidate_gene="CXCR5",
    )
    total = res.pp0 + res.pp1 + res.pp2 + res.pp3 + res.pp4
    assert total == pytest.approx(1.0, abs=1e-4)
    # With no signal at all, "neither trait associated" should dominate.
    assert res.pp0 > res.pp4


# --------------------------------------------------------------------------- #
# Cell-state trajectory kinetics
# --------------------------------------------------------------------------- #
def test_state_trajectory_structure() -> None:
    interaction = _build(gftypes.CellStateInteractionContract)
    res = ENGINE.evaluate_state_trajectory(interaction, steps=11, baseline_se=0.05)

    assert isinstance(res, StateTrajectoryResult)
    assert isinstance(res.state_axis, str)
    assert len(res.state_points) == 11
    assert len({p.state_value for p in res.state_points}) == 11

    betas = [p.effective_beta for p in res.state_points]
    assert res.max_beta == pytest.approx(max(betas))
    assert res.min_beta == pytest.approx(min(betas))
    assert res.dynamic_range_delta == pytest.approx(res.max_beta - res.min_beta)
    assert res.dynamic_range_delta >= 0.0
    assert isinstance(res.state_sensitivity_gamma, float)


def test_state_trajectory_single_step_has_zero_dynamic_range() -> None:
    interaction = _build(gftypes.CellStateInteractionContract)
    res = ENGINE.evaluate_state_trajectory(interaction, steps=1, baseline_se=0.05)
    assert len(res.state_points) == 1
    assert res.max_beta == pytest.approx(res.min_beta)
    assert res.dynamic_range_delta == pytest.approx(0.0)


def test_state_trajectory_points_are_self_consistent() -> None:
    interaction = _build(gftypes.CellStateInteractionContract)
    res = ENGINE.evaluate_state_trajectory(interaction, steps=7, baseline_se=0.04)

    for point in res.state_points:
        assert isinstance(point, StatePointEvaluation)
        assert isinstance(point.is_significant, bool)
        assert 0.0 <= point.p_value <= 1.0
        assert point.standard_error > 0.0
        assert point.z_score == pytest.approx(point.effective_beta / point.standard_error, rel=1e-6)
        expected_p = SingleCellRegulatoryEngine._two_tailed_p_value(point.z_score)
        assert point.p_value == pytest.approx(expected_p, rel=1e-6, abs=1e-300)


def test_state_trajectory_gamma_scales_dynamic_range() -> None:
    gamma_field = next(
        (
            name
            for name in ("sensitivity_gamma", "gamma", "state_sensitivity_gamma", "gamma_effect")
            if name in _field_names(_build(gftypes.CellStateInteractionContract))
        ),
        None,
    )
    if gamma_field is None:  # pragma: no cover - depends on contract schema
        pytest.skip("CellStateInteractionContract exposes no gamma field")

    low = _build(gftypes.CellStateInteractionContract)
    high = _build(gftypes.CellStateInteractionContract)
    _set(low, gamma_field, 0.01)
    _set(high, gamma_field, 1.0)

    res_low = ENGINE.evaluate_state_trajectory(low, steps=11, baseline_se=0.05)
    res_high = ENGINE.evaluate_state_trajectory(high, steps=11, baseline_se=0.05)
    assert res_high.dynamic_range_delta > res_low.dynamic_range_delta


# --------------------------------------------------------------------------- #
# Cell abundance (caQTL) shifts
# --------------------------------------------------------------------------- #
def test_abundance_shift_is_consistent() -> None:
    qtl = _build(gftypes.CellAbundanceQTLContract)
    res = ENGINE.evaluate_abundance_shift(qtl)

    assert isinstance(res, AbundanceEvaluationResult)
    assert isinstance(res.target_cell_type, str)
    assert isinstance(res.is_statistically_significant, bool)
    assert res.direction in {"EXPANSION", "DEPLETION", "STABLE"}
    assert res.absolute_delta == pytest.approx(abs(res.perturbed_frequency - res.baseline_frequency))
    assert res.absolute_delta >= 0.0
    if res.baseline_frequency > 0:
        assert res.relative_fold_change == pytest.approx(
            res.perturbed_frequency / res.baseline_frequency, rel=1e-6
        )


def test_abundance_shift_direction_matches_delta_sign() -> None:
    qtl = _build(gftypes.CellAbundanceQTLContract)
    res = ENGINE.evaluate_abundance_shift(qtl)
    delta = res.perturbed_frequency - res.baseline_frequency
    if res.direction == "EXPANSION":
        assert delta > 0.0
    elif res.direction == "DEPLETION":
        assert delta < 0.0
    else:
        assert delta == pytest.approx(0.0, abs=1e-9)


# --------------------------------------------------------------------------- #
# Full circuit simulation
# --------------------------------------------------------------------------- #
def test_simulate_circuit_without_optional_components() -> None:
    contract = _minimal_contract()
    result = ENGINE.simulate_circuit(contract)

    assert isinstance(result, SingleCellSimulationResult)
    assert result.contract_id == contract.contract_id
    assert result.target_gene == contract.target_gene
    assert result.variant == contract.variant
    assert result.marginal_beta == contract.beta_marginal
    assert result.distance_to_tss_bp == contract.distance_to_tss_bp
    assert result.state_trajectory is None
    assert result.abundance_result is None
    assert result.colocalization_result is None
    assert isinstance(result.metadata, dict)


def test_simulate_circuit_distal_enhancer_threshold() -> None:
    contract = _minimal_contract()
    _set(contract, "is_distal_enhancer", False)

    _set(contract, "distance_to_tss_bp", 25000)
    assert ENGINE.simulate_circuit(contract).is_distal_enhancer is True

    _set(contract, "distance_to_tss_bp", 20000)
    assert ENGINE.simulate_circuit(contract).is_distal_enhancer is True

    _set(contract, "distance_to_tss_bp", 500)
    assert ENGINE.simulate_circuit(contract).is_distal_enhancer is False

    # An explicit flag always wins.
    _set(contract, "distance_to_tss_bp", 100)
    _set(contract, "is_distal_enhancer", True)
    assert ENGINE.simulate_circuit(contract).is_distal_enhancer is True


def test_simulate_circuit_with_all_components() -> None:
    contract = _full_contract()
    result = ENGINE.simulate_circuit(contract, gwas_summary=(0.2, 0.05))

    assert result.state_trajectory is not None
    assert len(result.state_trajectory.state_points) == 11
    assert result.abundance_result is not None
    assert result.colocalization_result is not None
    assert result.colocalization_result.threshold == pytest.approx(0.5)
    assert result.metadata == dict(contract.metadata)


def test_simulate_circuit_uses_provided_gwas_summary() -> None:
    contract = _full_contract()
    null_gwas = ENGINE.simulate_circuit(contract, gwas_summary=(0.0, 0.5))
    strong_gwas = ENGINE.simulate_circuit(contract, gwas_summary=(1.5, 0.01))

    a = null_gwas.colocalization_result
    b = strong_gwas.colocalization_result
    assert a is not None and b is not None
    assert (a.pp0, a.pp1, a.pp2, a.pp3, a.pp4) != (b.pp0, b.pp1, b.pp2, b.pp3, b.pp4)


def test_simulate_circuit_derives_gwas_when_summary_missing() -> None:
    contract = _full_contract()
    result = ENGINE.simulate_circuit(contract)
    assert result.colocalization_result is not None
    assert result.colocalization_result.gwas_trait_id == "TEST_TRAIT"
    assert result.colocalization_result.candidate_gene == contract.target_gene


# --------------------------------------------------------------------------- #
# Serialization
# --------------------------------------------------------------------------- #
def _bare_result(**overrides) -> SingleCellSimulationResult:
    kwargs: dict[str, typing.Any] = dict(
        contract_id="SC-1",
        target_gene="CXCR5",
        variant="chr1:1:A>G",
        cell_type="CD4_T_CELL",
        qtl_type="cis",
        is_cell_type_specific=True,
        distance_to_tss_bp=120,
        is_distal_enhancer=False,
        marginal_beta=0.11,
    )
    kwargs.update(overrides)
    return SingleCellSimulationResult(**kwargs)


def test_to_dict_with_no_sub_results() -> None:
    payload = _bare_result().to_dict()
    assert payload["contract_id"] == "SC-1"
    assert payload["target_gene"] == "CXCR5"
    assert payload["variant"] == "chr1:1:A>G"
    assert payload["cell_type"] == "CD4_T_CELL"
    assert payload["qtl_type"] == "cis"
    assert payload["is_cell_type_specific"] is True
    assert payload["distance_to_tss_bp"] == 120
    assert payload["is_distal_enhancer"] is False
    assert payload["marginal_beta"] == pytest.approx(0.11)
    assert payload["state_trajectory"] is None
    assert payload["abundance_result"] is None
    assert payload["colocalization_result"] is None
    assert payload["metadata"] == {}


def test_to_dict_with_all_sub_results() -> None:
    trajectory = StateTrajectoryResult(
        state_axis="ACTIVATION",
        state_points=[
            StatePointEvaluation(0.0, 0.1, 0.05, 2.0, 0.0455, True),
            StatePointEvaluation(1.0, 0.3, 0.05, 6.0, 1e-9, True),
        ],
        max_beta=0.3,
        min_beta=0.1,
        dynamic_range_delta=0.2,
        state_sensitivity_gamma=0.2,
    )
    abundance = AbundanceEvaluationResult(
        target_cell_type="NK_CELL",
        baseline_frequency=0.2,
        perturbed_frequency=0.3,
        absolute_delta=0.1,
        relative_fold_change=1.5,
        direction="EXPANSION",
        is_statistically_significant=True,
    )
    coloc = ColocalizationEvaluationResult(
        gwas_trait_id="RA",
        candidate_gene="CXCR5",
        pp0=0.01,
        pp1=0.02,
        pp2=0.03,
        pp3=0.04,
        pp4=0.9,
        is_colocalized=True,
        threshold=0.8,
    )
    result = _bare_result(
        state_trajectory=trajectory,
        abundance_result=abundance,
        colocalization_result=coloc,
        metadata={"dataset": "TenK10K"},
    )

    payload = result.to_dict()

    assert payload["state_trajectory"] == {
        "state_axis": "ACTIVATION",
        "max_beta": 0.3,
        "min_beta": 0.1,
        "dynamic_range_delta": 0.2,
        "state_sensitivity_gamma": 0.2,
        "points_count": 2,
    }
    assert payload["abundance_result"] == {
        "target_cell_type": "NK_CELL",
        "baseline_frequency": 0.2,
        "perturbed_frequency": 0.3,
        "absolute_delta": 0.1,
        "relative_fold_change": 1.5,
        "direction": "EXPANSION",
    }
    assert payload["colocalization_result"] == {
        "gwas_trait_id": "RA",
        "candidate_gene": "CXCR5",
        "pp4": 0.9,
        "is_colocalized": True,
        "threshold": 0.8,
    }
    assert payload["metadata"] == {"dataset": "TenK10K"}


def test_to_dict_metadata_is_a_defensive_copy() -> None:
    result = _bare_result(metadata={"dataset": "TenK10K"})
    payload = result.to_dict()
    payload["metadata"]["dataset"] = "MUTATED"
    payload["metadata"]["extra"] = 1

    assert result.metadata == {"dataset": "TenK10K"}
    assert "extra" not in result.metadata
    assert result.to_dict()["metadata"] == {"dataset": "TenK10K"}
