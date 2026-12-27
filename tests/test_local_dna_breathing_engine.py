"""Focused unit tests for the mesoscopic DNA breathing & shape engine.

The engine's public surface is exercised directly (no mocks).  Where the
constructor / keyword surface of the supporting dataclasses is involved, the
tests build objects through small introspection helpers so that the assertions
stay strict while remaining robust to optional-vs-required field ordering.
"""

from __future__ import annotations

import inspect

import pytest

from geneforgelang.core.dna_breathing_engine import (
    DISSOCIATION_ENERGY_AT,
    DISSOCIATION_ENERGY_GC,
    DNABreathingEngine,
)
from geneforgelang.core.gftypes import (
    DNABreathingModel,
    DNADynamicsContract,
    TFBreathingCouplingContract,
    TFBindingCouplingMode,
)

VARIANT_RESULT_KEYS = {
    "variant",
    "coupling_mode",
    "delta_opening_probability",
    "delta_mean_displacement_angstrom",
    "delta_mgw_angstrom",
    "delta_roll_degrees",
    "predicted_binding_delta_ddg_kcal_mol",
    "consequence_explanation",
    "wildtype_profile",
    "mutant_profile",
    "evidence_status",
}


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #
def _mean_opening(profile):
    probs = profile.opening_probabilities
    assert probs, "profile should contain per-base opening probabilities"
    return sum(probs) / len(probs)


def _enum_member(enum_cls, *keywords):
    members = list(enum_cls)
    assert members, f"{enum_cls.__name__} exposes no members"
    for keyword in keywords:
        for member in members:
            if keyword in str(getattr(member, "name", member)).upper():
                return member
    return members[0]


RIGID_MODE = _enum_member(TFBindingCouplingMode, "RIGID")
BALANCED_MODE = _enum_member(TFBindingCouplingMode, "BALANCED")
BREATHING_ASSISTED_MODE = _enum_member(TFBindingCouplingMode, "BREATHING")


def _guess_value(name: str, annotation: object) -> object:
    lowered = name.lower()
    ann = str(annotation).lower()
    if "temperature" in lowered or "temp" in lowered:
        return 310.15
    if "threshold" in lowered:
        return 1.5
    if "model" in lowered:
        return DNABreathingModel.PBD_MESOSCOPIC
    if "sequence" in lowered or "dna" in lowered:
        return "GCGCGCGCGC"
    if "mode" in lowered:
        return BALANCED_MODE
    if "coupling" in lowered or "contract" in lowered or "profile" in lowered:
        return None
    if "dict" in ann or "mapping" in ann:
        return {}
    if "bool" in ann:
        return True
    if "float" in ann or "double" in ann or "int" in ann:
        return 1.0
    if "str" in ann:
        return "TF_TEST"
    return None


def _instantiate(cls, **overrides):
    """Instantiate ``cls``, filling any required field with a sane value."""
    params = inspect.signature(cls).parameters
    names = [
        n
        for n, p in params.items()
        if n != "self" and p.kind not in (p.VAR_POSITIONAL, p.VAR_KEYWORD)
    ]
    kwargs = {}
    for key, value in overrides.items():
        if key in names:
            kwargs[key] = value
            continue
        matches = [
            n for n in names if key.lower() in n.lower() or n.lower() in key.lower()
        ]
        if len(matches) == 1:
            kwargs[matches[0]] = value
            continue
        raise TypeError(f"Cannot map override {key!r} onto {cls.__name__}{names}")
    for name in names:
        if name in kwargs:
            continue
        param = params[name]
        if param.default is not inspect.Parameter.empty:
            continue
        kwargs[name] = _guess_value(name, param.annotation)
    return cls(**kwargs)


def _make_contract(**overrides):
    return _instantiate(DNADynamicsContract, **overrides)


def _make_coupling(mode=BALANCED_MODE, **overrides):
    params = inspect.signature(TFBreathingCouplingContract).parameters
    kwargs = dict(overrides)
    for name, param in params.items():
        if name == "self" or param.kind in (param.VAR_POSITIONAL, param.VAR_KEYWORD):
            continue
        if "mode" in name.lower():
            kwargs.setdefault(name, mode)
            break
    return _instantiate(TFBreathingCouplingContract, **kwargs)


def _mode_of(coupling):
    for value in list(getattr(coupling, "__dict__", {}).values()):
        if isinstance(value, TFBindingCouplingMode):
            return value
    return BALANCED_MODE


def _variant_delta(wt_seq, ref, alt, pos, coupling, temperature=310.15):
    """Call ``evaluate_variant_breathing_delta`` mapping args onto its real params."""
    fn = DNABreathingEngine.evaluate_variant_breathing_delta
    params = inspect.signature(fn).parameters
    kwargs = {}
    for name, param in params.items():
        if name in ("self", "cls") or param.kind in (
            param.VAR_POSITIONAL,
            param.VAR_KEYWORD,
        ):
            continue
        lowered = name.lower()
        ann = str(param.annotation)
        if "sequence" in lowered or lowered in ("wt", "wildtype", "dna"):
            kwargs[name] = wt_seq
        elif "ref" in lowered:
            kwargs[name] = ref
        elif "alt" in lowered or "mut" in lowered:
            kwargs[name] = alt
        elif "pos" in lowered or "index" in lowered or "site" in lowered:
            kwargs[name] = pos
        elif "coupling" in lowered or "mode" in lowered or "tf" in lowered:
            if "TFBindingCouplingMode" in ann:
                kwargs[name] = _mode_of(coupling)
            else:
                kwargs[name] = coupling
        elif "temperature" in lowered or "temp" in lowered:
            kwargs[name] = temperature
        elif param.default is inspect.Parameter.empty:
            kwargs[name] = _guess_value(name, param.annotation)
    return fn(**kwargs)


# --------------------------------------------------------------------------- #
# module level constants
# --------------------------------------------------------------------------- #
def test_module_constants_are_physically_ordered():
    """GC pairs (3 H-bonds) must be stiffer than AT pairs (2 H-bonds)."""
    assert DISSOCIATION_ENERGY_GC > DISSOCIATION_ENERGY_AT > 0.0


# --------------------------------------------------------------------------- #
# sanitisation
# --------------------------------------------------------------------------- #
class TestSanitizeDNA:
    def test_strips_whitespace_and_uppercases(self):
        assert DNABreathingEngine.sanitize_dna("  atg C\nagt ") == "ATGCAGT"

    def test_allows_ambiguous_n(self):
        assert DNABreathingEngine.sanitize_dna("atgcn") == "ATGCN"

    def test_empty_string_is_valid(self):
        assert DNABreathingEngine.sanitize_dna("") == ""

    @pytest.mark.parametrize("bad", ["ATGX", "ACGTU", "ACGT1", "AT-GC", "ACGT.R"])
    def test_rejects_invalid_characters(self, bad):
        with pytest.raises(ValueError, match="Invalid DNA characters"):
            DNABreathingEngine.sanitize_dna(bad)


# --------------------------------------------------------------------------- #
# breathing profile
# --------------------------------------------------------------------------- #
class TestComputeBreathingProfile:
    def test_empty_sequence_returns_empty_profile(self):
        profile = DNABreathingEngine.compute_breathing_profile("")
        assert profile.sequence == ""
        assert profile.temperature_kelvin == 310.15
        assert profile.displacement_threshold_angstrom == 1.5
        assert profile.mean_displacements == []
        assert profile.opening_probabilities == []

    def test_profile_length_matches_sequence(self):
        seq = "ATGCTAGC"
        profile = DNABreathingEngine.compute_breathing_profile(seq)
        assert profile.sequence == seq
        assert len(profile.mean_displacements) == len(seq)
        assert len(profile.opening_probabilities) == len(seq)

    def test_probabilities_bounded_and_displacements_nonnegative(self):
        profile = DNABreathingEngine.compute_breathing_profile("ATGCTAGCNNGC")
        for p in profile.opening_probabilities:
            assert 0.0 <= p <= 1.0
        for y in profile.mean_displacements:
            assert y >= 0.0

    def test_at_rich_opens_more_than_gc_rich(self):
        at_profile = DNABreathingEngine.compute_breathing_profile("ATATATATAT")
        gc_profile = DNABreathingEngine.compute_breathing_profile("GCGCGCGCGC")
        assert _mean_opening(at_profile) > _mean_opening(gc_profile)

    def test_explicit_model_is_accepted(self):
        profile = DNABreathingEngine.compute_breathing_profile(
            "ATGC", model=DNABreathingModel.PBD_MESOSCOPIC
        )
        assert profile.sequence == "ATGC"
        assert len(profile.opening_probabilities) == 4

    def test_higher_temperature_does_not_reduce_opening(self):
        cold = DNABreathingEngine.compute_breathing_profile(
            "ATGCTAGC", temperature_kelvin=300.0
        )
        hot = DNABreathingEngine.compute_breathing_profile(
            "ATGCTAGC", temperature_kelvin=320.0
        )
        assert _mean_opening(hot) >= _mean_opening(cold)

    def test_profile_serialises_to_dict(self):
        profile = DNABreathingEngine.compute_breathing_profile("ATGCTAGC")
        payload = profile.to_dict()
        assert isinstance(payload, dict)
        assert payload


# --------------------------------------------------------------------------- #
# variant breathing delta
# --------------------------------------------------------------------------- #
class TestEvaluateVariantBreathingDelta:
    WT = "GGGGGGGGGG"  # homopolymer: position 2 is 'G' under 0- or 1-based indexing

    def test_returns_full_impact_payload(self):
        result = _variant_delta(self.WT, "G", "A", 2, _make_coupling(BALANCED_MODE))
        assert VARIANT_RESULT_KEYS <= set(result)
        assert result["evidence_status"] == "analytical_mesoscopic"
        assert isinstance(result["wildtype_profile"], dict)
        assert isinstance(result["mutant_profile"], dict)
        assert "A" in result["variant"]
        assert isinstance(result["consequence_explanation"], str)
        assert result["consequence_explanation"]

    def test_rigid_mode_penalty_is_nonnegative(self):
        result = _variant_delta(self.WT, "G", "A", 2, _make_coupling(RIGID_MODE))
        assert result["predicted_binding_delta_ddg_kcal_mol"] >= 0.0

    def test_balanced_mode_penalty_is_nonnegative(self):
        result = _variant_delta(self.WT, "G", "A", 2, _make_coupling(BALANCED_MODE))
        assert result["predicted_binding_delta_ddg_kcal_mol"] >= 0.0

    def test_breathing_assisted_mode_rewards_opening_more_than_rigid(self):
        rigid = _variant_delta(self.WT, "G", "A", 2, _make_coupling(RIGID_MODE))
        breathing = _variant_delta(
            self.WT, "G", "A", 2, _make_coupling(BREATHING_ASSISTED_MODE)
        )
        assert breathing["delta_opening_probability"] > 0.0
        assert (
            breathing["predicted_binding_delta_ddg_kcal_mol"]
            < rigid["predicted_binding_delta_ddg_kcal_mol"]
        )


# --------------------------------------------------------------------------- #
# contract execution
# --------------------------------------------------------------------------- #
class TestExecuteContract:
    def test_sets_verified_profile(self):
        contract = _make_contract(sequence="ATGCTAGC", temperature_kelvin=310.15)
        profile = DNABreathingEngine.execute_contract(contract)
        assert contract.verified_profile is profile
        assert profile.sequence == "ATGCTAGC"
        assert len(profile.opening_probabilities) == 8
        assert len(profile.mean_displacements) == 8
        assert all(0.0 <= p <= 1.0 for p in profile.opening_probabilities)

    def test_variant_delta_without_coupling_skips_impact_metadata(self):
        contract = _make_contract(
            sequence="ATGCTAGC",
            variant_delta={"ref": "C", "alt": "T", "pos": 3},
            target_tf_coupling=None,
        )
        profile = DNABreathingEngine.execute_contract(contract)
        assert contract.verified_profile is profile
        assert "variant_impact" not in contract.metadata

    def test_variant_delta_with_coupling_attaches_impact_metadata(self):
        coupling = _make_coupling(BALANCED_MODE)
        contract = _make_contract(
            sequence="GGGGGGGGGG",
            variant_delta={"ref": "G", "alt": "A", "pos": 2},
            target_tf_coupling=coupling,
        )
        profile = DNABreathingEngine.execute_contract(contract)
        assert contract.verified_profile is profile
        impact = contract.metadata["variant_impact"]
        assert VARIANT_RESULT_KEYS <= set(impact)
        if hasattr(coupling, "binding_affinity_delta_kcal"):
            assert (
                coupling.binding_affinity_delta_kcal
                == impact["predicted_binding_delta_ddg_kcal_mol"]
            )

    def test_contract_respects_custom_threshold(self):
        contract = _make_contract(
            sequence="ATGCTAGC",
            temperature_kelvin=310.15,
            displacement_threshold_angstrom=2.75,
        )
        profile = DNABreathingEngine.execute_contract(contract)
        assert profile.displacement_threshold_angstrom == 2.75
        assert profile.temperature_kelvin == 310.15
        assert len(profile.opening_probabilities) == 8

    def test_contract_sanitises_whitespace_sequence(self):
        contract = _make_contract(sequence="  atg c\nagt ", temperature_kelvin=310.15)
        profile = DNABreathingEngine.execute_contract(contract)
        assert profile.sequence == "ATGCAGT"
        assert len(profile.opening_probabilities) == 7
