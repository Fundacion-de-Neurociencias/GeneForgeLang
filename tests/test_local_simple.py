"""Unit tests for geneforgelang.models.simple.SimpleHeuristicModel."""

import sys
from pathlib import Path
from typing import Any

import pytest

# ---------------------------------------------------------------------------
# Make the package importable regardless of where pytest is invoked from.
# ---------------------------------------------------------------------------
_HERE = Path(__file__).resolve()
_CANDIDATE_ROOTS = [
    _HERE.parent / "src",
    _HERE.parent.parent / "src",
    _HERE.parent.parent.parent / "src",
    Path.cwd() / "src",
    Path.cwd(),
    _HERE.parent.parent,
    _HERE.parent.parent.parent,
]
for _root in _CANDIDATE_ROOTS:
    try:
        if _root.is_dir() and str(_root) not in sys.path:
            sys.path.insert(0, str(_root))
    except OSError:  # pragma: no cover - defensive
        continue

from geneforgelang.models import simple as simple_module  # noqa: E402
from geneforgelang.models.simple import SimpleHeuristicModel  # noqa: E402

VALID_LABELS = {"significant", "edited", "simulated", "benign"}


@pytest.fixture()
def model() -> SimpleHeuristicModel:
    return SimpleHeuristicModel()


# ---------------------------------------------------------------------------
# Module / class surface
# ---------------------------------------------------------------------------


def test_module_exports_simple_heuristic_model():
    assert "SimpleHeuristicModel" in simple_module.__all__


def test_exported_name_resolves_to_same_class():
    assert getattr(simple_module, "SimpleHeuristicModel") is SimpleHeuristicModel


def test_model_is_instantiable_without_arguments():
    assert isinstance(SimpleHeuristicModel(), SimpleHeuristicModel)


def test_predict_is_a_callable_method(model):
    assert callable(model.predict)


# ---------------------------------------------------------------------------
# Return-shape contract
# ---------------------------------------------------------------------------


def test_predict_returns_dict_with_only_label_key(model):
    result = model.predict({})
    assert isinstance(result, dict)
    assert set(result) == {"label"}


def test_predict_label_is_always_a_known_string(model):
    cases: list[dict[str, Any]] = [
        {},
        {"p_value": 0.0},
        {"p_value": 0.5},
        {"experiment_tool": "CRISPR"},
        {"experiment_type": "gene_edit"},
        {"simulate": True},
        {"unknown_feature": "whatever"},
    ]
    for features in cases:
        result = model.predict(features)
        assert isinstance(result["label"], str)
        assert result["label"] in VALID_LABELS


def test_predict_returns_a_fresh_dict_each_call(model):
    first = model.predict({})
    second = model.predict({})
    assert first == second
    assert first is not second


def test_predict_does_not_mutate_input(model):
    features: dict[str, Any] = {
        "p_value": 0.001,
        "experiment_tool": "CRISPR",
        "experiment_type": "gene_edit",
        "simulate": True,
    }
    snapshot = dict(features)
    model.predict(features)
    assert features == snapshot


def test_predict_is_deterministic(model):
    features: dict[str, Any] = {"p_value": 0.02, "simulate": True}
    assert model.predict(features) == model.predict(features)


# ---------------------------------------------------------------------------
# "significant" branch (p_value < 0.01)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("p_value", [0.0, 0.001, 0.0099, 1e-9, 1e-300, -1.0, -0.5])
def test_significant_for_p_value_below_threshold(model, p_value):
    assert model.predict({"p_value": p_value}) == {"label": "significant"}


@pytest.mark.parametrize("p_value", [0.01, 0.0100001, 0.02, 0.5, 1.0, 100.0])
def test_not_significant_at_or_above_threshold(model, p_value):
    assert model.predict({"p_value": p_value}) != {"label": "significant"}


def test_significant_takes_precedence_over_edited_and_simulated(model):
    features = {
        "p_value": 0.0001,
        "experiment_tool": "CRISPR-Cas9",
        "experiment_type": "gene_edit",
        "simulate": True,
    }
    assert model.predict(features) == {"label": "significant"}


# ---------------------------------------------------------------------------
# Non-numeric / missing p_value must not be treated as significant
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "p_value",
    [None, "0.001", "abc", [], {}, object(), float("nan")],
)
def test_non_numeric_p_value_is_not_significant(model, p_value):
    assert model.predict({"p_value": p_value}) != {"label": "significant"}


def test_missing_p_value_falls_through_to_benign(model):
    assert model.predict({}) == {"label": "benign"}


def test_none_p_value_falls_through(model):
    assert model.predict({"p_value": None}) == {"label": "benign"}


# ---------------------------------------------------------------------------
# "edited" branch
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "tool",
    ["CRISPR", "crispr", "CRISPR-Cas9", "a crispr variant", "CrisprCas12a"],
)
def test_crispr_tool_yields_edited(model, tool):
    assert model.predict({"experiment_tool": tool}) == {"label": "edited"}


@pytest.mark.parametrize(
    "exp_type",
    ["gene_edit", "edit", "gene_editing", "GENE_EDIT", "some Edit step"],
)
def test_editing_experiment_type_yields_edited(model, exp_type):
    assert model.predict({"experiment_type": exp_type}) == {"label": "edited"}


def test_edited_takes_precedence_over_simulated(model):
    assert model.predict(
        {"experiment_tool": "CRISPR", "simulate": True}
    ) == {"label": "edited"}


# ---------------------------------------------------------------------------
# "simulated" branch
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("simulate", [True, 1, "yes", "true", [1, 2], {"a": 1}, 3.5])
def test_truthy_simulate_yields_simulated(model, simulate):
    assert model.predict({"simulate": simulate}) == {"label": "simulated"}


@pytest.mark.parametrize("simulate", [False, 0, 0.0, "", None, [], {}])
def test_falsy_simulate_does_not_yield_simulated(model, simulate):
    assert model.predict({"simulate": simulate}) != {"label": "simulated"}


# ---------------------------------------------------------------------------
# "benign" fallback
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "features",
    [
        {},
        {"p_value": 0.5},
        {"experiment_tool": "sequencing"},
        {"experiment_type": "rna_seq"},
        {"p_value": 0.2, "experiment_tool": "western blot", "simulate": False},
        {"notes": "nothing relevant here"},
    ],
)
def test_benign_fallback(model, features):
    assert model.predict(features) == {"label": "benign"}


def test_non_string_tool_and_type_do_not_crash(model):
    assert model.predict(
        {"experiment_tool": 123, "experiment_type": None}
    ) == {"label": "benign"}


def test_unrelated_keys_are_ignored(model):
    assert model.predict(
        {"p_value": 0.9, "experiment_tool": "qPCR", "simulate": False, "extra": "x"}
    ) == {"label": "benign"}


def test_instances_are_independent(model):
    other = SimpleHeuristicModel()
    assert model.predict({"p_value": 0.0}) == other.predict({"p_value": 0.0})
    assert model.predict({"simulate": True}) == other.predict({"simulate": True})
