"""Real Gaussian Process Bayesian optimizer backend using NumPy (no SciPy/Optuna required).

Computes exact posterior mean and variance with an RBF (squared-exponential) kernel
and Cholesky factorization, and selects next candidates via Expected Improvement (EI)
or Upper Confidence Bound (UCB) acquisition functions.

Output carries ``provenance.kind == "computed"``.
"""

from __future__ import annotations

import logging
import math
from typing import Any

from geneforgelang.plugins.interfaces import (
    BayesianOptimizerPlugin,
    ExperimentResult,
    OptimizationStep,
    PluginDependency,
)
from geneforgelang.provenance import Provenance

logger = logging.getLogger(__name__)

GP_BAYESIAN_OPTIMIZER_PROVENANCE = Provenance(
    "computed",
    "geneforgelang.plugins.builtin.gp_bayesian_optimizer.GaussianProcessBayesianOptimizer",
    "1.0.0",
)


def _std_normal_pdf(z: float) -> float:
    return math.exp(-0.5 * z * z) / math.sqrt(2.0 * math.pi)


def _std_normal_cdf(z: float) -> float:
    return 0.5 * (1.0 + math.erf(z / math.sqrt(2.0)))


class GaussianProcessBayesianOptimizer(BayesianOptimizerPlugin):
    """Bayesian optimization plugin backed by a NumPy RBF-kernel Gaussian Process."""

    provenance = GP_BAYESIAN_OPTIMIZER_PROVENANCE

    def __init__(
        self,
        *,
        lengthscale: float = 0.35,
        noise_variance: float = 1e-4,
        signal_variance: float = 1.0,
        num_candidates: int = 256,
        seed: int | None = None,
    ) -> None:
        super().__init__()
        if lengthscale <= 0.0:
            raise ValueError("lengthscale must be positive")
        if noise_variance <= 0.0:
            raise ValueError("noise_variance must be positive")
        if signal_variance <= 0.0:
            raise ValueError("signal_variance must be positive")
        if num_candidates < 1:
            raise ValueError("num_candidates must be at least 1")

        self._lengthscale = float(lengthscale)
        self._noise_variance = float(noise_variance)
        self._signal_variance = float(signal_variance)
        self._num_candidates = int(num_candidates)
        self._seed = seed

        self._search_space: dict[str, dict[str, Any]] = {}
        self._strategy_config: dict[str, Any] = {}
        self._objective_config: dict[str, Any] = {}
        self._budget_config: dict[str, Any] = {}
        self._iteration_count = 0

        # Fitted GP state (populated on update)
        self._X_train: Any = None
        self._y_train: Any = None
        self._y_mean = 0.0
        self._y_std = 1.0
        self._L: Any = None
        self._alpha: Any = None

    @property
    def name(self) -> str:
        return "GaussianProcessBayesianOptimizer"

    @property
    def version(self) -> str:
        return "1.0.0"

    @property
    def dependencies(self) -> list[PluginDependency]:
        return [
            PluginDependency("numpy", ">=1.20.0", optional=False),
        ]

    def _require_numpy(self) -> Any:
        try:
            import numpy as np
        except ImportError as exc:
            raise ImportError(
                "numpy is required for GaussianProcessBayesianOptimizer. Install with: pip install numpy"
            ) from exc
        return np

    def setup(
        self,
        search_space: dict[str, str],
        strategy: dict[str, Any],
        objective: dict[str, Any],
        budget: dict[str, Any],
    ) -> None:
        """Initialize the Gaussian Process optimizer with a search space specification."""
        self._require_numpy()
        validation_errors = self.validate_search_space(search_space)
        if validation_errors:
            raise ValueError(f"Invalid search space: {'; '.join(validation_errors)}")

        self._search_space = self._parse_search_space(search_space)
        self._strategy_config = dict(strategy)
        self._objective_config = dict(objective)
        self._budget_config = dict(budget)
        self._iteration_count = 0
        self._X_train = None
        self._y_train = None
        self._L = None
        self._alpha = None
        logger.info(
            "Initialized GaussianProcessBayesianOptimizer with %d parameters",
            len(self._search_space),
        )

    def _is_minimize(self) -> bool:
        return "minimize" in self._objective_config and "maximize" not in self._objective_config

    def _rng(self) -> Any:
        np = self._require_numpy()
        if self._seed is None:
            return np.random.default_rng()
        return np.random.default_rng(self._seed + self._iteration_count)

    def _parse_search_space(self, search_space: dict[str, str]) -> dict[str, dict[str, Any]]:
        parsed: dict[str, dict[str, Any]] = {}
        for param, definition in search_space.items():
            if definition.startswith("range(") and definition.endswith(")"):
                parts = [float(p.strip()) for p in definition[6:-1].split(",")]
                if len(parts) != 2 or parts[0] >= parts[1]:
                    raise ValueError(f"Invalid continuous range for '{param}': {definition}")
                parsed[param] = {"type": "continuous", "bounds": (parts[0], parts[1])}
            elif definition.startswith("choice(") and definition.endswith(")"):
                content = definition[7:-1].strip("[]")
                choices = [x.strip().strip("'\"") for x in content.split(",") if x.strip()]
                if not choices:
                    raise ValueError(f"Empty choice list for '{param}': {definition}")
                parsed[param] = {"type": "discrete", "choices": choices}
            else:
                raise ValueError(f"Unsupported search space definition for '{param}': {definition}")
        return parsed

    def _encode_parameters(self, parameters: dict[str, Any]) -> list[float]:
        """Encode continuous and discrete parameters into normalized [0, 1] coordinates."""
        encoded: list[float] = []
        for param, cfg in self._search_space.items():
            value = parameters[param]
            if cfg["type"] == "continuous":
                lo, hi = cfg["bounds"]
                encoded.append((float(value) - lo) / (hi - lo))
            else:
                choices = cfg["choices"]
                if len(choices) == 1:
                    encoded.append(0.5)
                else:
                    idx = choices.index(str(value)) if str(value) in choices else 0
                    encoded.append(idx / (len(choices) - 1))
        return encoded

    def _sample_random_parameters(self, rng: Any) -> dict[str, Any]:
        params: dict[str, Any] = {}
        for param, cfg in self._search_space.items():
            if cfg["type"] == "continuous":
                lo, hi = cfg["bounds"]
                params[param] = float(rng.uniform(lo, hi))
            else:
                idx = int(rng.integers(0, len(cfg["choices"])))
                params[param] = cfg["choices"][idx]
        return params

    def _rbf_kernel(self, X1: Any, X2: Any) -> Any:
        np = self._require_numpy()
        sq_dists = np.sum((X1[:, None, :] - X2[None, :, :]) ** 2, axis=-1)
        return self._signal_variance * np.exp(-0.5 * sq_dists / (self._lengthscale**2))

    def _fit_gp(self, history: list[ExperimentResult]) -> None:
        np = self._require_numpy()
        X = np.asarray([self._encode_parameters(r.parameters) for r in history], dtype=float)
        raw_y = np.asarray(
            [-float(r.objective_value) if self._is_minimize() else float(r.objective_value) for r in history],
            dtype=float,
        )
        self._y_mean = float(np.mean(raw_y))
        std = float(np.std(raw_y))
        self._y_std = std if std > 1e-12 else 1.0
        y_norm = (raw_y - self._y_mean) / self._y_std

        K = self._rbf_kernel(X, X) + (self._noise_variance * np.eye(len(X)))
        jitter = 0.0
        for _ in range(5):
            try:
                L = np.linalg.cholesky(K + jitter * np.eye(len(X)))
                break
            except np.linalg.LinAlgError:
                jitter = 1e-6 if jitter == 0.0 else jitter * 10.0
        else:
            raise RuntimeError("Failed to factorize Gaussian Process kernel matrix")

        tmp = np.linalg.solve(L, y_norm)
        alpha = np.linalg.solve(L.T, tmp)

        self._X_train = X
        self._y_train = y_norm
        self._L = L
        self._alpha = alpha

    def predict_posterior(self, parameters: dict[str, Any]) -> tuple[float, float]:
        """Return posterior (mean, std) in original objective units."""
        np = self._require_numpy()
        if self._X_train is None or self._L is None or self._alpha is None:
            return 0.0, math.sqrt(self._signal_variance)

        x_star = np.asarray([self._encode_parameters(parameters)], dtype=float)
        k_star = self._rbf_kernel(self._X_train, x_star)[:, 0]
        mu_norm = float(np.dot(k_star, self._alpha))
        v = np.linalg.solve(self._L, k_star)
        var_norm = max(0.0, self._signal_variance - float(np.dot(v, v)))
        mu = mu_norm * self._y_std + self._y_mean
        if self._is_minimize():
            mu = -mu
        std = math.sqrt(var_norm) * self._y_std
        return mu, std

    def _acquisition_value(
        self,
        parameters: dict[str, Any],
        y_best_norm: float,
        acquisition: str,
        exploration_weight: float,
    ) -> tuple[float, float, float]:
        """Return (acquisition_score, expected_improvement, posterior_std_norm)."""
        np = self._require_numpy()
        x_star = np.asarray([self._encode_parameters(parameters)], dtype=float)
        k_star = self._rbf_kernel(self._X_train, x_star)[:, 0]
        mu_norm = float(np.dot(k_star, self._alpha))
        v = np.linalg.solve(self._L, k_star)
        var_norm = max(0.0, self._signal_variance - float(np.dot(v, v)))
        std_norm = math.sqrt(var_norm)

        xi = exploration_weight
        if std_norm <= 1e-12:
            ei = 0.0
        else:
            improvement = mu_norm - y_best_norm - xi
            z = improvement / std_norm
            ei = max(0.0, improvement * _std_normal_cdf(z) + std_norm * _std_normal_pdf(z))

        score = mu_norm + max(exploration_weight, 1.0) * std_norm if acquisition == "ucb" else ei
        return score, ei, std_norm

    def suggest_next(self, experiment_history: list[ExperimentResult]) -> OptimizationStep:
        """Suggest next experiment parameters using the fitted RBF Gaussian Process."""
        if not self._search_space:
            raise ValueError("Optimizer is not configured. Call setup() first.")

        self._iteration_count += 1
        rng = self._rng()
        acquisition = str(self._strategy_config.get("acquisition", "expected_improvement")).lower()
        exploration_weight = float(self._strategy_config.get("exploration_weight", 0.01))

        if len(experiment_history) < 2:
            best_params = self._sample_random_parameters(rng)
            ei_value: float | None = None
            uncertainty = 1.0
            mode = "initial_exploration"
        else:
            self._fit_gp(experiment_history)
            y_best_norm = float(self._y_train.max())
            best_params = self._sample_random_parameters(rng)
            best_score, best_ei, best_std = self._acquisition_value(
                best_params, y_best_norm, acquisition, exploration_weight
            )
            for _ in range(self._num_candidates - 1):
                candidate = self._sample_random_parameters(rng)
                score, ei, std_norm = self._acquisition_value(candidate, y_best_norm, acquisition, exploration_weight)
                if score > best_score:
                    best_score = score
                    best_params = candidate
                    best_ei = ei
                    best_std = std_norm
            ei_value = best_ei * self._y_std
            uncertainty = min(1.0, best_std / math.sqrt(self._signal_variance))
            mode = "gp_acquisition"

        return OptimizationStep(
            parameters=best_params,
            iteration=self._iteration_count,
            expected_improvement=ei_value,
            uncertainty=uncertainty,
            metadata={
                "backend": "numpy_gp_rbf",
                "mode": mode,
                "acquisition_function": acquisition,
                "gp_lengthscale": self._lengthscale,
                "noise_variance": self._noise_variance,
                "exploration_weight": exploration_weight,
                "provenance": self.provenance.to_dict(),
            },
        )

    def get_optimization_state(self) -> dict[str, Any]:
        """Serialize optimizer configuration and iteration state."""
        return {
            "iteration_count": self._iteration_count,
            "search_space": self._search_space,
            "strategy_config": self._strategy_config,
            "objective_config": self._objective_config,
            "budget_config": self._budget_config,
            "lengthscale": self._lengthscale,
            "noise_variance": self._noise_variance,
            "signal_variance": self._signal_variance,
            "num_candidates": self._num_candidates,
            "seed": self._seed,
        }

    def load_optimization_state(self, state: dict[str, Any]) -> None:
        """Restore optimizer configuration and iteration state."""
        self._iteration_count = int(state.get("iteration_count", 0))
        self._search_space = dict(state.get("search_space", {}))
        self._strategy_config = dict(state.get("strategy_config", {}))
        self._objective_config = dict(state.get("objective_config", {}))
        self._budget_config = dict(state.get("budget_config", {}))
        self._lengthscale = float(state.get("lengthscale", self._lengthscale))
        self._noise_variance = float(state.get("noise_variance", self._noise_variance))
        self._signal_variance = float(state.get("signal_variance", self._signal_variance))
        self._num_candidates = int(state.get("num_candidates", self._num_candidates))
        self._seed = state.get("seed", self._seed)
        self._X_train = None
        self._y_train = None
        self._L = None
        self._alpha = None
