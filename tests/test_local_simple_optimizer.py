"""Unit tests for geneforgelang.plugins.builtin.simple_optimizer."""

import math
import random

import pytest

from geneforgelang.plugins.builtin.simple_optimizer import (
    ENGINE_ALIASES,
    OBJECTIVE_CALLABLE_KEYS,
    SimpleOptimizer,
    DependencyMissingError,
    _load_engine,
    _resolve_objective,
    _sample_parameters,
)


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------

def _scripted_objective(scores):
    """Build an objective that returns ``scores`` in call order.

    Returns ``(objective, seen)`` where ``seen`` collects every parameter
    vector the optimizer handed to the objective.
    """
    seen = []

    def objective(params):
        seen.append(params)
        index = len(seen) - 1
        if index >= len(scores):
            raise AssertionError(
                f"objective called {len(seen)} times but only {len(scores)} scores scripted"
            )
        return scores[index]

    return objective, seen


# ---------------------------------------------------------------------------
# _resolve_objective
# ---------------------------------------------------------------------------

def test_resolve_objective_callable_passthrough():
    fn = lambda p: 1.0
    assert _resolve_objective(fn) is fn


@pytest.mark.parametrize("key", OBJECTIVE_CALLABLE_KEYS)
def test_resolve_objective_dict_callable_keys(key):
    fn = lambda p: 2.0
    assert _resolve_objective({key: fn}) is fn


def test_resolve_objective_non_dict_non_callable_raises():
    with pytest.raises(DependencyMissingError):
        _resolve_objective(42)


def test_resolve_objective_none_raises():
    with pytest.raises(DependencyMissingError):
        _resolve_objective(None)


def test_resolve_objective_dict_no_callable_no_engine_raises():
    with pytest.raises(DependencyMissingError):
        _resolve_objective({"foo": "bar"})


def test_resolve_objective_empty_dict_raises():
    with pytest.raises(DependencyMissingError):
        _resolve_objective({})


def test_resolve_objective_unknown_engine_raises():
    with pytest.raises(DependencyMissingError):
        _resolve_objective({"engine": "definitely_not_a_real_engine_xyz"})


@pytest.mark.parametrize("key", ["engine", "source", "api"])
def test_resolve_objective_unknown_engine_alias_keys_raise(key):
    with pytest.raises(DependencyMissingError):
        _resolve_objective({key: "definitely_not_a_real_engine_xyz"})


def test_resolve_objective_engine_alias_resolves_or_fails_closed():
    # Every alias must map to a known module name; resolution either succeeds
    # (engine installed) or fails closed with DependencyMissingError.
    for alias, target in ENGINE_ALIASES.items():
        assert target in ENGINE_ALIASES.values()
        try:
            fn = _resolve_objective({"engine": alias})
            assert callable(fn)
        except DependencyMissingError:
            pass  # engine not installed in this environment: acceptable


# ---------------------------------------------------------------------------
# _load_engine
# ---------------------------------------------------------------------------

def test_load_engine_unknown_raises_dependency_missing():
    with pytest.raises(DependencyMissingError):
        _load_engine("no_such_engine_module_xyz")


def test_load_engine_normalizes_name():
    # Hyphens/whitespace/case are normalized; unknown still fails closed.
    with pytest.raises(DependencyMissingError):
        _load_engine("  NO-SUCH-ENGINE  ")


# ---------------------------------------------------------------------------
# _sample_parameters
# ---------------------------------------------------------------------------

def test_sample_parameters_empty_space_returns_empty_dict():
    assert _sample_parameters(random.Random(0), {}) == {}


def test_sample_parameters_returns_a_dict():
    sampled = _sample_parameters(random.Random(1), {})
    assert isinstance(sampled, dict)


def test_sample_parameters_is_deterministic_for_a_fixed_seed():
    first = _sample_parameters(random.Random(1234), {})
    second = _sample_parameters(random.Random(1234), {})
    assert first == second


# ---------------------------------------------------------------------------
# SimpleOptimizer.optimize
# ---------------------------------------------------------------------------

def test_optimize_basic_structure():
    objective, seen = _scripted_objective([1.0, 2.0, 3.0])
    result = SimpleOptimizer().optimize(
        {"max_iterations": 3, "objective": objective}
    )

    assert result["method"] == "SimpleOptimizer"
    assert result["iterations"] == 3
    assert len(result["all_results"]) == 3
    assert [r["iteration"] for r in result["all_results"]] == [1, 2, 3]
    assert [r["score"] for r in result["all_results"]] == [1.0, 2.0, 3.0]
    assert len(seen) == 3
    assert result["best_score"] == 3.0


def test_optimize_defaults_to_ten_iterations():
    objective, seen = _scripted_objective([float(i) for i in range(10)])
    result = SimpleOptimizer().optimize({"objective": objective})

    assert result["iterations"] == 10
    assert len(seen) == 10
    assert result["best_score"] == 9.0


def test_optimize_passes_parameter_dicts_to_objective():
    seen = []

    def objective(params):
        seen.append(params)
        return 1.0

    SimpleOptimizer().optimize({"max_iterations": 2, "objective": objective})

    assert len(seen) == 2
    assert all(isinstance(p, dict) for p in seen)


def test_optimize_maximize_picks_highest():
    objective, seen = _scripted_objective([1.5, 9.25, -3.0, 4.0])
    result = SimpleOptimizer().optimize(
        {"max_iterations": 4, "objective": objective}
    )

    assert result["best_score"] == 9.25
    assert result["best_parameters"] == seen[1]
    assert result["iterations"] == 4


def test_optimize_minimize_picks_lowest():
    objective, seen = _scripted_objective([5.0, 1.25, 3.75, 0.5])
    result = SimpleOptimizer().optimize(
        {
            "max_iterations": 4,
            "objective": {"evaluate": objective, "direction": "minimize"},
        }
    )

    assert result["best_score"] == 0.5
    assert result["best_parameters"] == seen[3]
    assert result["iterations"] == 4


def test_optimize_minimize_flag_key_selects_lowest():
    objective, _ = _scripted_objective([4.0, 2.0, 6.0])
    result = SimpleOptimizer().optimize(
        {
            "max_iterations": 3,
            "objective": {"evaluate": objective, "minimize": True},
        }
    )

    assert result["best_score"] == 2.0


@pytest.mark.parametrize("direction", ["MAXIMIZE", "Maximize", "mAxImIzE"])
def test_optimize_direction_is_case_insensitive(direction):
    objective, _ = _scripted_objective([1.0, 3.0, 2.0])
    result = SimpleOptimizer().optimize(
        {
            "max_iterations": 3,
            "objective": {"evaluate": objective, "direction": direction},
        }
    )

    assert result["best_score"] == 3.0


@pytest.mark.parametrize("direction", ["maximise", "up", "min", "sideways", ""])
def test_optimize_invalid_direction_raises(direction):
    with pytest.raises(ValueError):
        SimpleOptimizer().optimize(
            {
                "max_iterations": 2,
                "objective": {"evaluate": lambda p: 1.0, "direction": direction},
            }
        )


@pytest.mark.parametrize("bad", [None, {"a": 1}, [1, 2], object()])
def test_optimize_non_numeric_score_raises_runtime_error(bad):
    def objective(params):
        return bad

    with pytest.raises(RuntimeError, match="non-numeric"):
        SimpleOptimizer().optimize({"max_iterations": 1, "objective": objective})


@pytest.mark.parametrize(
    "direction,expected",
    [("maximize", float("-inf")), ("minimize", float("inf"))],
)
def test_optimize_all_nan_scores_leaves_best_none(direction, expected):
    def objective(params):
        return float("nan")

    result = SimpleOptimizer().optimize(
        {
            "max_iterations": 3,
            "objective": {"evaluate": objective, "direction": direction},
        }
    )

    assert result["iterations"] == 3
    assert len(result["all_results"]) == 3
    assert all(math.isnan(r["score"]) for r in result["all_results"])
    assert result["best_parameters"] is None
    assert not math.isfinite(result["best_score"])
    assert result["best_score"] == expected


def test_optimize_non_finite_scores_are_never_selected():
    objective, seen = _scripted_objective(
        [float("inf"), 2.0, float("-inf"), 1.0]
    )
    result = SimpleOptimizer().optimize(
        {"max_iterations": 4, "objective": objective}
    )

    assert result["best_score"] == 2.0
    assert result["best_parameters"] == seen[1]


def test_optimize_zero_iterations_returns_empty_results():
    result = SimpleOptimizer().optimize(
        {"max_iterations": 0, "objective": lambda p: 1.0}
    )

    assert result["iterations"] == 0
    assert result["all_results"] == []
    assert result["best_parameters"] is None
    assert result["best_score"] == float("-inf")


def test_optimize_negative_max_iterations_raises():
    with pytest.raises(ValueError):
        SimpleOptimizer().optimize(
            {"max_iterations": -1, "objective": lambda p: 1.0}
        )


def test_optimize_without_objective_fails_closed():
    with pytest.raises(DependencyMissingError):
        SimpleOptimizer().optimize({"max_iterations": 3})


def test_optimize_empty_objective_mapping_fails_closed():
    with pytest.raises(DependencyMissingError):
        SimpleOptimizer().optimize(
            {"max_iterations": 3, "objective": {"not_a_scorer": "yes"}}
        )


def test_optimize_unknown_engine_fails_closed():
    with pytest.raises(DependencyMissingError):
        SimpleOptimizer().optimize(
            {
                "max_iterations": 1,
                "objective": {"engine": "definitely_not_a_real_engine_xyz"},
            }
        )


@pytest.mark.parametrize("key", OBJECTIVE_CALLABLE_KEYS)
def test_optimize_accepts_objective_under_each_callable_key(key):
    objective, _ = _scripted_objective([1.0, 2.0])
    result = SimpleOptimizer().optimize(
        {"max_iterations": 2, "objective": {key: objective}}
    )

    assert result["best_score"] == 2.0
    assert result["iterations"] == 2


def test_optimize_same_seed_is_reproducible():
    def make_objective():
        scores = iter([1.0, 2.0, 3.0])
        return lambda params: next(scores)

    first = SimpleOptimizer().optimize(
        {"max_iterations": 3, "seed": 7, "objective": make_objective()}
    )
    second = SimpleOptimizer().optimize(
        {"max_iterations": 3, "seed": 7, "objective": make_objective()}
    )

    assert [r["score"] for r in first["all_results"]] == [
        r["score"] for r in second["all_results"]
    ]
    assert [r["parameters"] for r in first["all_results"]] == [
        r["parameters"] for r in second["all_results"]
    ]
    assert first["best_score"] == second["best_score"] == 3.0


def test_optimize_result_records_every_trial():
    objective, _ = _scripted_objective([0.0, -1.0, 5.0, 5.0])
    result = SimpleOptimizer().optimize(
        {"max_iterations": 4, "objective": objective}
    )

    assert len(result["all_results"]) == 4
    for index, record in enumerate(result["all_results"], start=1):
        assert record["iteration"] == index
        assert "parameters" in record
        assert "score" in record
    assert result["best_score"] == 5.0
