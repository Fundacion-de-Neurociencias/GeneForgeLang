"""Simple optimization plugin."""

import importlib
import math
import random
from typing import Any, Callable

from geneforgelang.plugins.base import BaseOptimizerPlugin
from geneforgelang.provenance import (
    Provenance,
    ProvenancedDict,
    register_simulated_component,
    warn_first_use,
)

try:  # pragma: no cover - depends on the package error hierarchy
    from geneforgelang.exceptions import DependencyMissingError
except ImportError:  # pragma: no cover - fail-closed fallback definition
    class DependencyMissingError(RuntimeError):
        """Raised when a required external engine is unavailable."""


PROVENANCE = Provenance(
    "simulated",
    "geneforgelang.plugins.builtin.simple_optimizer.SimpleOptimizer",
    "1.0.0",
)
register_simulated_component(
    "SimpleOptimizer",
    PROVENANCE,
    "src/geneforgelang/plugins/builtin/simple_optimizer.py",
    "An objective function backed by a real model or assay, with a test that the search beats chance",
)


# Keys under which a caller may pass a real, callable objective.
OBJECTIVE_CALLABLE_KEYS = ("evaluate", "objective", "function", "callable", "score")

# Accepted names for the external evidence engines that can back the objective.
ENGINE_ALIASES = {
    "clinicaltrials": "clinicaltrials_api",
    "clinical_trials": "clinicaltrials_api",
    "clinicaltrials_api": "clinicaltrials_api",
    "ctgov": "clinicaltrials_api",
    "openfda": "openfda_api",
    "open_fda": "openfda_api",
    "openfda_api": "openfda_api",
    "fda": "openfda_api",
}

# Candidate import paths for each supported engine, most specific first.
ENGINE_MODULES = {
    "clinicaltrials_api": (
        "geneforgelang.plugins.builtin.clinicaltrials_api",
        "geneforgelang.data.clinicaltrials_api",
        "geneforgelang.engines.clinicaltrials_api",
        "clinicaltrials_api",
    ),
    "openfda_api": (
        "geneforgelang.plugins.builtin.openfda_api",
        "geneforgelang.data.openfda_api",
        "geneforgelang.engines.openfda_api",
        "openfda_api",
    ),
}

# Attribute names an engine module may expose to score a parameter vector.
ENGINE_SCORERS = ("score", "evaluate", "objective", "score_parameters", "rank")


def _load_engine(name: Any) -> Any:
    """Import an external evidence engine, failing closed when it is missing."""
    key = str(name).strip().lower().replace("-", "_")
    module_name = ENGINE_ALIASES.get(key, key)
    candidates = ENGINE_MODULES.get(module_name, (module_name,))

    attempts = []
    for candidate in candidates:
        try:
            return importlib.import_module(candidate)
        except ImportError as exc:  # pragma: no cover - environment dependent
            attempts.append(f"{candidate}: {exc}")

    supported = "/".join(sorted(set(ENGINE_ALIASES.values())))
    raise DependencyMissingError(
        f"SimpleOptimizer cannot resolve the objective engine {name!r}. "
        f"Attempted imports: {'; '.join(attempts)}. "
        f"Install/enable one of the supported engines ({supported}) or pass an "
        "explicit callable objective."
    )


def _resolve_objective(objective: Any) -> Callable[[dict[str, Any]], float]:
    """Return a real scoring callable, refusing to fabricate scores."""
    if callable(objective):
        return objective

    if not isinstance(objective, dict):
        supported = "/".join(sorted(set(ENGINE_ALIASES.values())))
        raise DependencyMissingError(
            "SimpleOptimizer requires a real objective: pass a callable, or a mapping "
            f"holding an 'evaluate' callable or an 'engine' name ({supported})."
        )

    for key in OBJECTIVE_CALLABLE_KEYS:
        candidate = objective.get(key)
        if callable(candidate):
            return candidate

    engine = objective.get("engine") or objective.get("source") or objective.get("api")
    if engine is None:
        supported = "/".join(sorted(set(ENGINE_ALIASES.values())))
        raise DependencyMissingError(
            "SimpleOptimizer was given an objective mapping with no callable and no "
            f"'engine' entry; supply a callable or name one of ({supported}) so trials "
            "can be scored against real evidence."
        )

    module = _load_engine(engine)
    for attribute in ENGINE_SCORERS:
        scorer = getattr(module, attribute, None)
        if callable(scorer):
            return scorer

    raise RuntimeError(
        f"The {engine!r} engine ({getattr(module, '__name__', engine)}) exposes no "
        f"callable scorer among ({'/'.join(ENGINE_SCORERS)}); trials cannot be "
        "evaluated against it."
    )


def _sample_parameters(rng: random.Random, search_space: dict[str, Any]) -> dict[str, Any]:
    """Draw one trial from the declared search space."""
    trial_params: dict[str, Any] = {}
    for param_name, spec in search_space.items():
        if isinstance(spec, dict):
            if "range" in spec:
                low, high = spec["range"]
                trial_params[param_name] = rng.uniform(float(low), float(high))
            elif "min" in spec or "max" in spec:
                low = float(spec.get("min", spec.get("low", 0.0)))
                high = float(spec.get("max", spec.get("high", low)))
                trial_params[param_name] = rng.uniform(low, high)
            else:
                choices = spec.get("choices") or spec.get("values") or spec.get("options")
                if not choices:
                    raise ValueError(
                        f"Search space entry {param_name!r} declares neither a range nor "
                        "a non-empty list of choices."
                    )
                trial_params[param_name] = rng.choice(list(choices))
        elif isinstance(spec, (list, tuple, set)):
            if not spec:
                raise ValueError(f"Search space entry {param_name!r} is empty.")
            trial_params[param_name] = rng.choice(list(spec))
        else:
            # A bare scalar is a fixed parameter, not a dimension to search.
            trial_params[param_name] = spec
    return trial_params


class SimpleOptimizer(BaseOptimizerPlugin):
    """
    Simple optimization plugin for demonstration purposes.

    This implements a basic random search optimization strategy.
    For production use, more sophisticated methods like Bayesian
    optimization or genetic algorithms would be used.

    The search is stochastic, but every trial score comes from a real objective:
    a caller-supplied callable, or a scoring function taken from an external
    evidence engine (``clinicaltrials_api`` / ``openfda_api``). When no real
    objective can be resolved the optimizer fails closed with
    ``DependencyMissingError`` rather than inventing scores.
    """

    provenance = PROVENANCE

    def __init__(self):
        super().__init__()
        self.name = "SimpleOptimizer"
        self.description = "Basic random search optimizer"

    def optimize(self, params: dict[str, Any]) -> dict[str, Any]:
        """Perform optimization using random search over a real objective."""
        warn_first_use(self.name, PROVENANCE)

        search_space = params.get("search_space", {})
        max_iterations = int(params.get("max_iterations", 10))
        objective = params.get("objective", {})

        if max_iterations < 0:
            raise ValueError("max_iterations must be non-negative.")

        evaluate = _resolve_objective(objective)

        direction = None
        if isinstance(objective, dict):
            direction = objective.get("direction")
            if direction is None:
                if "maximize" in objective:
                    direction = "maximize"
                elif "minimize" in objective:
                    direction = "minimize"
        if direction is None:
            direction = "maximize"
        direction = str(direction).lower()
        if direction not in ("maximize", "minimize"):
            raise ValueError(f"Unsupported optimization direction {direction!r}.")

        seed = params.get("seed")
        rng = random.Random(seed) if seed is not None else random.Random()

        results = []
        best_score = float("-inf") if direction == "maximize" else float("inf")
        best_params = None

        for i in range(max_iterations):
            # Sample random parameters from search space
            trial_params = _sample_parameters(rng, search_space)

            # Evaluate the real objective for this trial
            try:
                score = float(evaluate(trial_params))
            except TypeError as exc:
                raise RuntimeError(
                    f"The objective returned a non-numeric score for trial {i + 1}: {exc}"
                ) from exc

            results.append({"iteration": i + 1, "parameters": trial_params, "score": score})

            # Update best result
            improved = math.isfinite(score) and (
                (direction == "maximize" and score > best_score)
                or (direction == "minimize" and score < best_score)
            )
            if improved:
                best_score = score
                best_params = trial_params

        return ProvenancedDict(
            {
                "best_parameters": best_params,
                "best_score": best_score,
                "all_results": results,
                "iterations": len(results),
                "method": "SimpleOptimizer",
            },
            PROVENANCE,
        )
