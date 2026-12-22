import math

import pytest

from geneforgelang.plugins.builtin.gp_bayesian_optimizer import (
    GP_BAYESIAN_OPTIMIZER_PROVENANCE,
    GaussianProcessBayesianOptimizer,
)
from geneforgelang.plugins.interfaces import ExperimentResult

pytest.importorskip("numpy")


def test_provenance_is_computed():
    opt = GaussianProcessBayesianOptimizer(seed=42)
    assert opt.provenance == GP_BAYESIAN_OPTIMIZER_PROVENANCE
    assert opt.provenance.kind == "computed"


def test_gp_posterior_uncertainty_shrinks_at_observed_points():
    opt = GaussianProcessBayesianOptimizer(lengthscale=0.25, noise_variance=1e-4, seed=0)
    opt.setup(
        search_space={"x": "range(0, 10)"},
        strategy={"acquisition": "expected_improvement", "exploration_weight": 0.01},
        objective={"maximize": "y"},
        budget={"max_experiments": 10},
    )
    history = [
        ExperimentResult(parameters={"x": 2.0}, objective_value=1.0),
        ExperimentResult(parameters={"x": 5.0}, objective_value=4.0),
    ]
    opt._fit_gp(history)

    mu_obs, std_obs = opt.predict_posterior({"x": 5.0})
    _, std_far = opt.predict_posterior({"x": 9.5})

    assert math.isclose(mu_obs, 4.0, abs_tol=0.05)
    assert std_obs < std_far


def test_gp_optimizer_converges_on_1d_quadratic_maximize():
    opt = GaussianProcessBayesianOptimizer(lengthscale=0.3, num_candidates=128, seed=7)
    opt.setup(
        search_space={"x": "range(0, 10)"},
        strategy={"acquisition": "expected_improvement", "exploration_weight": 0.01},
        objective={"maximize": "score"},
        budget={"max_experiments": 12},
    )

    def objective(x: float) -> float:
        return -((x - 7.0) ** 2) + 10.0

    history: list[ExperimentResult] = []
    for _ in range(12):
        step = opt.suggest_next(history)
        assert step.metadata["provenance"]["kind"] == "computed"
        x = step.parameters["x"]
        history.append(ExperimentResult(parameters=step.parameters, objective_value=objective(x)))

    best = max(r.objective_value for r in history)
    assert best > 9.5


def test_gp_optimizer_supports_minimize_and_ucb_with_discrete_param():
    opt = GaussianProcessBayesianOptimizer(num_candidates=64, seed=11)
    opt.setup(
        search_space={"temp": "range(25, 42)", "buffer": "choice(['PBS', 'Tris', 'HEPES'])"},
        strategy={"acquisition": "ucb", "exploration_weight": 1.5},
        objective={"minimize": "loss"},
        budget={"max_experiments": 6},
    )
    history = [
        ExperimentResult(parameters={"temp": 26.0, "buffer": "PBS"}, objective_value=5.0),
        ExperimentResult(parameters={"temp": 37.0, "buffer": "Tris"}, objective_value=0.5),
    ]
    step = opt.suggest_next(history)
    assert step.metadata["backend"] == "numpy_gp_rbf"
    assert step.metadata["acquisition_function"] == "ucb"
    assert step.parameters["buffer"] in {"PBS", "Tris", "HEPES"}
    assert 25.0 <= step.parameters["temp"] <= 42.0


def test_checkpoint_save_and_restore():
    opt = GaussianProcessBayesianOptimizer(lengthscale=0.4, seed=123)
    opt.setup(
        search_space={"x": "range(0, 1)"},
        strategy={"acquisition": "expected_improvement"},
        objective={"maximize": "y"},
        budget={"max_experiments": 5},
    )
    opt.suggest_next([])
    state = opt.get_optimization_state()

    restored = GaussianProcessBayesianOptimizer()
    restored.load_optimization_state(state)
    assert restored.get_optimization_state() == state


def test_invalid_search_space_raises():
    opt = GaussianProcessBayesianOptimizer()
    with pytest.raises(ValueError):
        opt.setup(
            search_space={"x": "range(10, 5)"},
            strategy={},
            objective={"maximize": "y"},
            budget={},
        )
