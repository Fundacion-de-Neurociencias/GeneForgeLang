"""Unit tests for ``geneforgelang.plugins.biodecision_plugin``."""

from __future__ import annotations

import dataclasses
import math

import pytest

from geneforgelang.core.gftypes import DecisionContract, DecisionMode
from geneforgelang.plugins.biodecision_plugin import (
    DEFAULT_MIN_MARGIN,
    DEFAULT_TEMPERATURE,
    PLUGIN_TOOL_ID,
    BioDecisionPlugin,
    compute_ece,
    softmax,
)
from geneforgelang.plugins.plugin_registry import PluginPriority


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #

try:  # DecisionStrategy is optional depending on gftypes version
    from geneforgelang.core.gftypes import DecisionStrategy  # type: ignore
except Exception:  # pragma: no cover
    DecisionStrategy = None


def _default_for_field(field: "dataclasses.Field") -> object:
    """Best-effort placeholder value for a required dataclass field."""
    name = field.name.lower()
    if "mode" in name:
        return list(DecisionMode)[0]
    if DecisionStrategy is not None and "strategy" in name:
        return list(DecisionStrategy)[0]
    if any(k in name for k in ("space", "option", "candidate")):
        return ["SUPPORTED", "CONTRADICTED"]
    if "id" in name:
        return "test-contract"
    if any(k in name for k in ("query", "assertion", "statement", "claim", "text", "prompt")):
        return "test query"
    if any(k in name for k in ("budget", "threshold", "margin", "max", "min", "error", "tolerance")):
        return 0.1
    if any(k in name for k in ("label", "name", "title", "description")):
        return "test"
    return ""


def _make_contract(space=("SUPPORTED", "CONTRADICTED"), mode=None, **extra) -> DecisionContract:
    """Build a DecisionContract tolerating differing gftypes field sets."""
    values: dict = dict(extra)
    if mode is not None:
        values["mode"] = mode
    if space is not None:
        values["allowed_space"] = list(space)
        values["allowed_options"] = list(space)

    if dataclasses.is_dataclass(DecisionContract):
        kwargs: dict = {}
        for f in dataclasses.fields(DecisionContract):
            if f.name in values:
                kwargs[f.name] = values[f.name]
            elif f.default is dataclasses.MISSING and f.default_factory is dataclasses.MISSING:
                kwargs[f.name] = _default_for_field(f)
        try:
            return DecisionContract(**kwargs)
        except TypeError:  # pragma: no cover - defensive
            pass

    # Non-dataclass fallbacks: progressively fewer kwargs.
    for candidate in (
        values,
        {k: v for k, v in values.items() if k in ("allowed_space", "allowed_options", "mode")},
        {"allowed_space": list(space or ["SUPPORTED", "CONTRADICTED"])},
    ):
        try:
            return DecisionContract(**candidate)
        except TypeError:
            continue
    raise AssertionError("Unable to construct a DecisionContract for testing")


@pytest.fixture
def plugin() -> BioDecisionPlugin:
    return BioDecisionPlugin()


# --------------------------------------------------------------------------- #
# softmax
# --------------------------------------------------------------------------- #


def test_softmax_empty_returns_empty_list():
    assert softmax([]) == []


def test_softmax_uniform_logits_give_uniform_distribution():
    assert softmax([0.0, 0.0, 0.0, 0.0]) == pytest.approx([0.25] * 4)


def test_softmax_outputs_sum_to_one_and_are_positive():
    probs = softmax([1.3, -2.7, 0.4, 9.9])
    assert all(p > 0.0 for p in probs)
    assert sum(probs) == pytest.approx(1.0)


def test_softmax_is_numerically_stable_for_large_logits():
    probs = softmax([1000.0, 1000.0])
    assert probs == pytest.approx([0.5, 0.5])

    probs = softmax([1000.0, 0.0])
    assert probs[0] == pytest.approx(1.0)
    assert probs[1] == pytest.approx(0.0)

    probs = softmax([-1000.0, -1000.0])
    assert probs == pytest.approx([0.5, 0.5])


def test_softmax_preserves_ordering():
    probs = softmax([0.0, 1.0, 2.0, 3.0])
    assert probs == sorted(probs)
    assert probs[-1] > probs[0]


def test_softmax_higher_temperature_flattens_distribution():
    logits = [2.0, 0.0]
    sharp = softmax(logits, temperature=0.5)
    neutral = softmax(logits, temperature=1.0)
    flat = softmax(logits, temperature=4.0)

    assert sharp[0] > neutral[0] > flat[0]
    for probs in (sharp, neutral, flat):
        assert sum(probs) == pytest.approx(1.0)


@pytest.mark.parametrize("bad_temp", [0.0, -1.0, -0.001])
def test_softmax_rejects_non_positive_temperature(bad_temp):
    with pytest.raises(ValueError):
        softmax([1.0, 2.0], temperature=bad_temp)


# --------------------------------------------------------------------------- #
# compute_ece
# --------------------------------------------------------------------------- #


def test_compute_ece_empty_sequences_return_zero():
    assert compute_ece([], []) == 0.0
    assert compute_ece([0.5], []) == 0.0
    assert compute_ece([], [True]) == 0.0


def test_compute_ece_rejects_mismatched_lengths():
    with pytest.raises(ValueError):
        compute_ece([0.5, 0.6], [True])


@pytest.mark.parametrize("bad_bins", [0, -1, -10])
def test_compute_ece_rejects_non_positive_bins(bad_bins):
    with pytest.raises(ValueError):
        compute_ece([0.5, 0.6], [True, False], num_bins=bad_bins)


def test_compute_ece_zero_for_perfectly_calibrated_predictions():
    confidences = [0.5, 0.5]
    accuracies = [True, False]
    assert compute_ece(confidences, accuracies) == pytest.approx(0.0)


def test_compute_ece_measures_overconfidence():
    # All predictions land in the [0.8, 0.9) bin, all are wrong.
    confidences = [0.85] * 10
    accuracies = [False] * 10
    assert compute_ece(confidences, accuracies) == pytest.approx(0.85)


def test_compute_ece_weighted_across_bins():
    confidences = [0.15, 0.15, 0.85, 0.85]
    accuracies = [True, False, True, False]
    # bin [0.1,0.2): |0.5 - 0.15| * 0.5 = 0.175 ; bin [0.8,0.9): same = 0.175
    assert compute_ece(confidences, accuracies) == pytest.approx(0.35)


def test_compute_ece_includes_confidence_of_exactly_one_in_last_bin():
    assert compute_ece([1.0], [True]) == pytest.approx(0.0)
    assert compute_ece([1.0], [False]) == pytest.approx(1.0)


def test_compute_ece_ignores_confidences_outside_unit_interval():
    assert compute_ece([1.5, -0.2], [True, False]) == pytest.approx(0.0)


def test_compute_ece_is_bounded_between_zero_and_one():
    confidences = [0.05, 0.33, 0.66, 0.99, 0.5]
    accuracies = [True, False, True, True, False]
    ece = compute_ece(confidences, accuracies)
    assert 0.0 <= ece <= 1.0


# --------------------------------------------------------------------------- #
# Plugin metadata
# --------------------------------------------------------------------------- #


def test_plugin_identity_and_priority(plugin):
    assert plugin.name == PLUGIN_TOOL_ID == "biodecision-4b"
    assert isinstance(plugin.version, str) and plugin.version
    assert isinstance(plugin.description, str) and plugin.description
    assert plugin.priority is PluginPriority.HIGH


def test_plugin_default_temperature_is_applied(plugin):
    contract = _make_contract(space=("A", "B"))
    hot = BioDecisionPlugin(default_temperature=3.0)
    assert hot._default_temperature == 3.0  # noqa: SLF001 - configuration check

    via_default = hot.evaluate_decision(contract, query="q", custom_logits=[2.0, 0.0])
    via_explicit = hot.evaluate_decision(contract, query="q", custom_logits=[2.0, 0.0], temperature=3.0)
    assert via_default.confidence == pytest.approx(via_explicit.confidence)
    assert via_default.selected_option_id == via_explicit.selected_option_id


# --------------------------------------------------------------------------- #
# evaluate_decision
# --------------------------------------------------------------------------- #


def test_evaluate_decision_with_custom_logits_selects_top_option(plugin):
    contract = _make_contract(space=("SUPPORTED", "CONTRADICTED"))
    outcome = plugin.evaluate_decision(
        contract, query="q", evidence="e", custom_logits=[5.0, -5.0]
    )

    assert outcome.selected_option_id == "SUPPORTED"
    assert outcome.confidence == pytest.approx(softmax([5.0, -5.0])[0])
    assert outcome.is_ambiguous is False
    assert outcome.ece is None
    assert outcome.calibration_method == "temperature_scaling"
    assert outcome.latency_ms >= 0.0


def test_evaluate_decision_options_are_sorted_and_probabilities_sum_to_one(plugin):
    contract = _make_contract(space=("A", "B", "C"))
    outcome = plugin.evaluate_decision(contract, query="q", custom_logits=[0.0, 3.0, 1.0])

    probs = [o.calibrated_probability for o in outcome.options_evaluated]
    assert [o.option_id for o in outcome.options_evaluated] == ["B", "C", "A"]
    assert probs == sorted(probs, reverse=True)
    assert sum(probs) == pytest.approx(1.0)
    assert outcome.confidence == pytest.approx(max(probs))


def test_evaluate_decision_option_labels_mirror_option_ids(plugin):
    contract = _make_contract(space=("PASS", "FAIL"))
    outcome = plugin.evaluate_decision(contract, query="q", custom_logits=[1.0, 0.0])
    assert [(o.option_id, o.label) for o in outcome.options_evaluated] == [
        ("PASS", "PASS"),
        ("FAIL", "FAIL"),
    ]


def test_evaluate_decision_is_deterministic(plugin):
    contract = _make_contract(space=("SUPPORTED", "CONTRADICTED", "UNKNOWN"))
    first = plugin.evaluate_decision(contract, query="gene X drives phenotype", evidence="trial 42")
    second = plugin.evaluate_decision(contract, query="gene X drives phenotype", evidence="trial 42")

    assert first.selected_option_id == second.selected_option_id
    assert first.confidence == pytest.approx(second.confidence)
    assert [o.raw_score for o in first.options_evaluated] == [
        o.raw_score for o in second.options_evaluated
    ]


def test_evaluate_decision_accepts_evidence_as_sequence(plugin):
    contract = _make_contract(space=("A", "B"))
    as_list = plugin.evaluate_decision(contract, query="q", evidence=["alpha", "beta"])
    as_str = plugin.evaluate_decision(contract, query="q", evidence="alpha beta")
    assert [o.raw_score for o in as_list.options_evaluated] == [
        o.raw_score for o in as_str.options_evaluated
    ]


def test_evaluate_decision_flags_ambiguous_margin(plugin):
    contract = _make_contract(space=("A", "B"))
    logits = [1.0, 0.9]  # softmax margin ~0.05 < DEFAULT_MIN_MARGIN

    ambiguous = plugin.evaluate_decision(contract, query="q", custom_logits=logits)
    assert ambiguous.is_ambiguous is True
    assert ambiguous.confidence - ambiguous.options_evaluated[1].calibrated_probability < DEFAULT_MIN_MARGIN

    forced = plugin.evaluate_decision(contract, query="q", custom_logits=logits, min_margin=0.0)
    assert forced.is_ambiguous is False


def test_evaluate_decision_single_option_is_never_ambiguous(plugin):
    contract = _make_contract(space=("ONLY",))
    outcome = plugin.evaluate_decision(contract, query="q", custom_logits=[2.0])

    assert len(outcome.options_evaluated) == 1
    assert outcome.selected_option_id == "ONLY"
    assert outcome.confidence == pytest.approx(1.0)
    assert outcome.is_ambiguous is False


def test_evaluate_decision_falls_back_to_default_binary_space(plugin):
    contract = _make_contract(space=[])
    outcome = plugin.evaluate_decision(contract, query="q", evidence="")

    assert {o.option_id for o in outcome.options_evaluated} == {"SUPPORTED", "CONTRADICTED"}
    assert outcome.selected_option_id in {"SUPPORTED", "CONTRADICTED"}


def test_evaluate_decision_ignores_mismatched_custom_logits(plugin):
    contract = _make_contract(space=("A", "B"))
    outcome = plugin.evaluate_decision(contract, query="q", custom_logits=[1.0, 2.0, 3.0, 4.0])

    assert len(outcome.options_evaluated) == 2
    assert sum(o.calibrated_probability for o in outcome.options_evaluated) == pytest.approx(1.0)
    assert outcome.selected_option_id in {"A", "B"}


def test_evaluate_decision_temperature_changes_confidence(plugin):
    contract = _make_contract(space=("A", "B"))
    hot = plugin.evaluate_decision(contract, query="q", custom_logits=[2.0, 0.0], temperature=0.25)
    cold = plugin.evaluate_decision(contract, query="q", custom_logits=[2.0, 0.0], temperature=8.0)

    assert hot.confidence > cold.confidence
    assert 0.0 < cold.confidence < 1.0


def test_evaluate_decision_propagates_invalid_temperature(plugin):
    contract = _make_contract(space=("A", "B"))
    with pytest.raises(ValueError):
        plugin.evaluate_decision(contract, query="q", custom_logits=[1.0, 0.0], temperature=0.0)


def test_evaluate_decision_reports_mode_from_contract(plugin):
    contract = _make_contract(space=("YES", "NO"), mode=DecisionMode.BINARY)
    outcome = plugin.evaluate_decision(contract, query="q", custom_logits=[1.0, 0.0])

    expected = contract.mode.value if isinstance(contract.mode, DecisionMode) else str(contract.mode)
    assert isinstance(outcome.mode, str)
    assert outcome.mode == expected


def test_evaluate_decision_synthetic_logits_are_bounded(plugin):
    contract = _make_contract(space=("SUPPORTED", "CONTRADICTED", "UNKNOWN"))
    outcome = plugin.evaluate_decision(contract, query="some biological claim", evidence="paper 1")

    for opt in outcome.options_evaluated:
        # synthetic logits are scaled to [-2, 5] with an optional +3.5 keyword boost
        assert -2.0 - 1e-9 <= opt.raw_score <= 8.5 + 1e-9
        assert 0.0 <= opt.calibrated_probability <= 1.0


def test_synthetic_logits_apply_keyword_boost(plugin):
    logits = plugin._generate_synthetic_forward_logits(  # noqa: SLF001 - internal invariant
        "the gate is PASS", "", ["PASS", "FAIL"]
    )
    assert len(logits) == 2
    # "PASS" appears in the query -> boosted above the un-boosted minimum (-2.0 + 3.5)
    assert logits[0] >= 1.5 - 1e-9
    # "FAIL" is absent -> stays within the un-boosted range
    assert -2.0 - 1e-9 <= logits[1] <= 5.0 + 1e-9


def test_synthetic_logits_empty_space(plugin):
    assert plugin._generate_synthetic_forward_logits("q", "e", []) == []  # noqa: SLF001


# --------------------------------------------------------------------------- #
# process
# --------------------------------------------------------------------------- #


def test_process_returns_dict_for_dict_contract(plugin):
    result = plugin.process(
        {
            "query": "does the variant pass?",
            "evidence": "trial data",
            "contract": {"allowed_space": ["PASS", "FAIL"]},
        }
    )
    assert isinstance(result, dict)


def test_process_accepts_decision_contract_instance(plugin):
    contract = _make_contract(space=("PASS", "FAIL"))
    result = plugin.process({"query": "q", "evidence": "e", "contract": contract})
    assert isinstance(result, dict)


def test_process_handles_missing_fields(plugin):
    result = plugin.process({})
    assert isinstance(result, dict)


def test_process_accepts_decision_key(plugin):
    result = plugin.process(
        {"query": "q", "decision": {"allowed_options": ["A", "B"]}}
    )
    assert isinstance(result, dict)


def test_softmax_helper_used_by_plugin_is_consistent(plugin):
    contract = _make_contract(space=("A", "B", "C"))
    logits = [0.5, -1.5, 2.5]
    outcome = plugin.evaluate_decision(contract, query="q", custom_logits=logits)
    expected = softmax(logits, temperature=DEFAULT_TEMPERATURE)
    by_id = {o.option_id: o.calibrated_probability for o in outcome.options_evaluated}
    for opt_id, prob in zip(("A", "B", "C"), expected):
        assert by_id[opt_id] == pytest.approx(prob)
    assert not math.isnan(outcome.confidence)
