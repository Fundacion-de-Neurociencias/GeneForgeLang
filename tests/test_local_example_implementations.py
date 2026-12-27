"""Unit tests for ``geneforgelang.utils.example_implementations``.

These tests exercise the real example plugin implementations (no mocking of the
code under test).  Only lightweight input objects that the plugins merely
consume are constructed here.
"""

from __future__ import annotations

from typing import Any

import pytest

from geneforgelang.plugins.interfaces import (
    DesignCandidate,
    EntityType,
    ExperimentResult,
)
from geneforgelang.plugins.plugin_registry import PluginPriority
from geneforgelang.provenance import ProvenancedList
from geneforgelang.utils.example_implementations import (
    BAYESIAN_OPTIMIZER_PROVENANCE,
    MOLECULE_TRANSFORMER_PROVENANCE,
    PROTEIN_VAE_PROVENANCE,
    BayesianOptimizer,
    MoleculeTransformerGenerator,
    ProteinVAEGenerator,
    register_example_plugins,
)

AMINO_ACIDS = set("ACDEFGHIKLMNPQRSTVWY")


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #
class _StubExperiment:
    """Minimal history entry exposing only the fields the optimizer reads."""

    def __init__(self, parameters: dict[str, Any]):
        self.parameters = parameters


def _experiment(parameters: dict[str, Any]) -> Any:
    """Build an experiment-history entry, preferring the real dataclass."""
    try:
        return ExperimentResult(parameters=parameters)
    except TypeError:  # pragma: no cover - depends on interface signature
        return _StubExperiment(parameters)


def _dep_name(dep: Any) -> str:
    for attr in ("name", "package", "module", "import_name"):
        value = getattr(dep, attr, None)
        if isinstance(value, str) and value:
            return value
    return str(dep)


def _string_fields(obj: Any) -> list[str]:
    """Collect every public string attribute of ``obj`` (best effort)."""
    values: list[str] = []
    for attr in dir(obj):
        if attr.startswith("_"):
            continue
        try:
            value = getattr(obj, attr)
        except Exception:  # pragma: no cover - defensive against properties
            continue
        if isinstance(value, str):
            values.append(value)
    return values


def _make_optimizer() -> BayesianOptimizer:
    try:
        return BayesianOptimizer()
    except TypeError:  # pragma: no cover - tolerate config-taking constructors
        return BayesianOptimizer({})


@pytest.fixture
def protein_vae() -> ProteinVAEGenerator:
    return ProteinVAEGenerator()


@pytest.fixture
def molecule_transformer() -> MoleculeTransformerGenerator:
    return MoleculeTransformerGenerator()


@pytest.fixture
def optimizer() -> BayesianOptimizer:
    return _make_optimizer()


# --------------------------------------------------------------------------- #
# provenance metadata
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    "provenance,component",
    [
        (PROTEIN_VAE_PROVENANCE, "ProteinVAEGenerator"),
        (MOLECULE_TRANSFORMER_PROVENANCE, "MoleculeTransformerGenerator"),
        (BAYESIAN_OPTIMIZER_PROVENANCE, "BayesianOptimizer"),
    ],
)
def test_provenance_objects_are_serialisable_and_marked_simulated(
    provenance: Any, component: str
) -> None:
    payload = provenance.to_dict()
    assert isinstance(payload, dict)
    assert payload, "provenance payload must not be empty"
    assert component in str(payload)

    marker = "simulated"
    assert marker in str(payload).lower() or any(
        marker in value.lower() for value in _string_fields(provenance)
    )


def test_provenance_objects_are_distinct() -> None:
    sources = {
        str(p.to_dict())
        for p in (PROTEIN_VAE_PROVENANCE, MOLECULE_TRANSFORMER_PROVENANCE, BAYESIAN_OPTIMIZER_PROVENANCE)
    }
    assert len(sources) == 3


# --------------------------------------------------------------------------- #
# plugin metadata
# --------------------------------------------------------------------------- #
def test_protein_vae_metadata(protein_vae: ProteinVAEGenerator) -> None:
    assert protein_vae.name == "ProteinVAEGenerator"
    assert protein_vae.version == "1.2.0"
    assert protein_vae.priority == PluginPriority.HIGH
    assert protein_vae.provenance is PROTEIN_VAE_PROVENANCE
    assert EntityType.PROTEIN_SEQUENCE in protein_vae.supported_entities
    assert EntityType.PEPTIDE in protein_vae.supported_entities

    dep_names = {_dep_name(dep) for dep in protein_vae.dependencies}
    assert {"torch", "numpy"} <= dep_names


def test_molecule_transformer_metadata(molecule_transformer: MoleculeTransformerGenerator) -> None:
    assert molecule_transformer.name == "MoleculeTransformerGenerator"
    assert molecule_transformer.version == "2.1.0"
    assert isinstance(molecule_transformer.priority, PluginPriority)
    assert molecule_transformer.provenance is MOLECULE_TRANSFORMER_PROVENANCE
    assert molecule_transformer.supported_entities
    assert molecule_transformer.dependencies
    assert all(_dep_name(dep) for dep in molecule_transformer.dependencies)


def test_optimizer_metadata(optimizer: BayesianOptimizer) -> None:
    assert optimizer.name == "BayesianOptimizer"
    assert optimizer.version == "1.5.0"
    assert isinstance(optimizer.priority, PluginPriority)
    assert optimizer.provenance is BAYESIAN_OPTIMIZER_PROVENANCE
    strategies = optimizer.supported_strategies
    assert strategies
    assert all(hasattr(strategy, "value") for strategy in strategies)


# --------------------------------------------------------------------------- #
# protein VAE generator
# --------------------------------------------------------------------------- #
def test_protein_vae_generate_returns_requested_candidates(protein_vae: ProteinVAEGenerator) -> None:
    result = protein_vae.generate(EntityType.PROTEIN_SEQUENCE.value, {}, [], 4)

    assert isinstance(result, ProvenancedList)
    assert len(result) == 4
    for index, candidate in enumerate(result):
        assert isinstance(candidate, DesignCandidate)
        assert isinstance(candidate.sequence, str)
        assert candidate.sequence
        assert set(candidate.sequence) <= AMINO_ACIDS
        assert isinstance(candidate.properties, dict)
        assert isinstance(candidate.confidence, (int, float))
        assert 0.0 <= candidate.confidence <= 1.0
        assert candidate.metadata["generation_method"] == "VAE"
        assert candidate.metadata["model_version"] == "protein_vae_v1.2"
        assert candidate.metadata["iteration"] == index + 1
        assert candidate.metadata["generation_temperature"] == 0.8
        assert isinstance(candidate.metadata["provenance"], dict)


def test_protein_vae_generate_supports_peptide_entity(protein_vae: ProteinVAEGenerator) -> None:
    result = protein_vae.generate(EntityType.PEPTIDE.value, {}, [], 2)
    assert len(result) == 2
    assert all(isinstance(candidate.sequence, str) and candidate.sequence for candidate in result)


def test_protein_vae_generate_zero_count_returns_empty(protein_vae: ProteinVAEGenerator) -> None:
    assert len(protein_vae.generate(EntityType.PROTEIN_SEQUENCE.value, {}, [], 0)) == 0


def test_protein_vae_generate_honours_temperature_kwarg(protein_vae: ProteinVAEGenerator) -> None:
    result = protein_vae.generate(
        EntityType.PROTEIN_SEQUENCE.value, {}, [], 1, temperature=0.25
    )
    assert result[0].metadata["generation_temperature"] == 0.25


def test_protein_vae_generate_rejects_unsupported_entity(protein_vae: ProteinVAEGenerator) -> None:
    with pytest.raises(ValueError):
        protein_vae.generate("not_a_supported_entity", {}, [], 1)


# --------------------------------------------------------------------------- #
# molecule transformer generator
# --------------------------------------------------------------------------- #
def test_molecule_transformer_generate(molecule_transformer: MoleculeTransformerGenerator) -> None:
    entity = molecule_transformer.supported_entities[0].value
    candidates = molecule_transformer.generate(entity, {}, [], 3)

    assert len(candidates) == 3
    for candidate in candidates:
        assert isinstance(candidate, DesignCandidate)
        assert isinstance(candidate.sequence, str)
        assert candidate.sequence
        assert isinstance(candidate.properties, dict)
        assert isinstance(candidate.confidence, (int, float))
        assert 0.0 <= candidate.confidence <= 1.0
        assert isinstance(candidate.metadata, dict)


def test_molecule_transformer_generate_zero_count(molecule_transformer: MoleculeTransformerGenerator) -> None:
    entity = molecule_transformer.supported_entities[0].value
    assert len(molecule_transformer.generate(entity, {}, [], 0)) == 0


def test_molecule_transformer_rejects_unsupported_entity(
    molecule_transformer: MoleculeTransformerGenerator,
) -> None:
    with pytest.raises(ValueError):
        molecule_transformer.generate("not_a_supported_entity", {}, [], 1)


# --------------------------------------------------------------------------- #
# bayesian optimizer
# --------------------------------------------------------------------------- #
def test_optimizer_process_reports_strategies(optimizer: BayesianOptimizer) -> None:
    result = optimizer.process({"anything": True})
    assert result["plugin_type"] == "optimizer"
    assert result["strategies"] == [strategy.value for strategy in optimizer.supported_strategies]


def test_optimizer_state_round_trip(optimizer: BayesianOptimizer) -> None:
    state = optimizer.get_optimization_state()
    assert {"iteration_count", "search_space", "strategy_config"} <= set(state)

    restored = _make_optimizer()
    restored.load_optimization_state(state)
    reloaded = restored.get_optimization_state()
    assert reloaded["iteration_count"] == state["iteration_count"]
    assert reloaded["search_space"] == state["search_space"]
    assert reloaded["strategy_config"] == state["strategy_config"]


def test_optimizer_load_state_with_empty_dict(optimizer: BayesianOptimizer) -> None:
    optimizer.load_optimization_state({})
    state = optimizer.get_optimization_state()
    assert state["iteration_count"] == 0
    assert state["search_space"] == {}
    assert state["strategy_config"] == {}


def test_optimizer_estimate_remaining_time(optimizer: BayesianOptimizer) -> None:
    history = [_experiment({"x": float(i)}) for i in range(2)]

    # 3 experiments left, 300 s each
    assert optimizer.estimate_remaining_time(history, {"max_experiments": 5}) == pytest.approx(900.0)
    # budget already exhausted
    assert optimizer.estimate_remaining_time(history, {"max_experiments": 2}) == 0.0
    assert optimizer.estimate_remaining_time(history, {"max_experiments": 1}) == 0.0
    # no budget information / too little history to estimate
    assert optimizer.estimate_remaining_time(history, {}) is None
    assert optimizer.estimate_remaining_time([], {"max_experiments": 5}) is None


def test_optimizer_estimate_remaining_time_is_never_negative(optimizer: BayesianOptimizer) -> None:
    history = [_experiment({"x": float(i)}) for i in range(3)]
    for budget in ({"max_experiments": 10}, {"max_experiments": 3}, {"max_experiments": 0}):
        estimate = optimizer.estimate_remaining_time(history, budget)
        assert estimate is None or estimate >= 0.0


# --------------------------------------------------------------------------- #
# registration helper
# --------------------------------------------------------------------------- #
def test_register_example_plugins_is_safe_to_call_repeatedly() -> None:
    register_example_plugins()
    register_example_plugins()
