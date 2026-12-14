"""GFL execution engine with real, grounded plugin integration.

Design rules enforced by this module:

* **No placeholder results.**  Every value returned originates from a registered
  plugin, from an external scientific engine, or from the workflow state.  If a
  plugin or engine cannot produce a value the execution aborts.
* **Fail closed on missing engines.**  Optional scientific engines (Ensembl,
  ClinVar, gnomAD, Biopython) are resolved through :func:`resolve_engine`.  When
  one is unavailable a :class:`DependencyMissingError` is raised instead of
  substituting a stub, an empty result, or a fabricated value.
* **No hardcoded scientific constants.**  Codon tables, molecular weights,
  isoelectric points and stability indices are taken from Biopython; filtering
  thresholds must be supplied by the workflow itself.
"""

from __future__ import annotations

import importlib
from collections.abc import Mapping, Sequence
from typing import Any

from geneforgelang import __version__
from geneforgelang.plugins.plugin_registry import PluginRegistry
from geneforgelang.provenance import (
    SimulatedInputError,
    inherit_provenance,
    require_real_inputs,
)

__all__ = [
    "DependencyMissingError",
    "ExecutionError",
    "GFLExecutionEngine",
    "analyse_protein_sequence",
    "engine_availability",
    "execute_gfl_ast",
    "resolve_codon_table",
    "resolve_engine",
    "translate_nucleotide_sequence",
    "validate_execution_requirements",
]


class ExecutionError(Exception):
    """Exception raised during workflow execution."""


class DependencyMissingError(RuntimeError):
    """Raised when a required external scientific engine is not installed."""


# Workflow defaults (orchestration parameters, *not* scientific constants).
DEFAULT_DESIGN_COUNT = 10
DEFAULT_OPTIMIZER_ITERATIONS = 10

# Provenance labels that mark a payload as non-empirical.
SIMULATED_KINDS = frozenset({"simulated", "stub", "placeholder", "mock", "fake"})


# ---------------------------------------------------------------------------
# External engine resolution
# ---------------------------------------------------------------------------

_ENGINE_MODULES: dict[str, tuple[str, ...]] = {
    "biopython": ("Bio",),
    "clinvar": ("clinvar_api", "clinvar"),
    "ensembl": ("ensembl_api", "ensembl"),
    "gnomad": ("gnomad_api", "gnomad"),
}

_ENGINE_DISTRIBUTIONS: dict[str, str] = {
    "biopython": "biopython",
    "clinvar": "clinvar-api",
    "ensembl": "ensembl-api",
    "gnomad": "gnomad-api",
}

_ENGINE_ALIASES: dict[str, str] = {
    "bio": "biopython",
    "biopy": "biopython",
    "ncbi_clinvar": "clinvar",
    "clinvar_rest": "clinvar",
    "ensembl_rest": "ensembl",
    "rest_ensembl": "ensembl",
    "gnomad_rest": "gnomad",
}

# Documented query entry points exposed by the remote engines.  The first
# callable found is used; if none exists the workflow fails closed.
_QUERY_ENTRY_POINTS: dict[str, tuple[str, ...]] = {
    "ensembl": ("lookup", "lookup_id", "get_gene", "fetch_gene", "query", "search"),
    "clinvar": ("fetch_variants", "query_variants", "get_variants", "fetch", "query", "search"),
    "gnomad": ("fetch_gene", "gene_frequency", "fetch", "query", "search"),
}

_ENGINE_CACHE: dict[str, Any] = {}


def _normalise_engine_name(name: Any) -> str:
    key = str(name).strip().lower().replace("-", "_")
    if key.endswith("_api"):
        key = key[:-4]
    return _ENGINE_ALIASES.get(key, key)


def resolve_engine(name: Any) -> Any:
    """Import and return an external scientific engine, or fail closed.

    Raises:
        ExecutionError: If ``name`` is not a known engine.
        DependencyMissingError: If the engine is known but not importable.
    """
    key = _normalise_engine_name(name)
    if key not in _ENGINE_MODULES:
        raise ExecutionError(
            f"Unknown external engine '{name}'. Known engines: {sorted(_ENGINE_MODULES)}"
        )

    cached = _ENGINE_CACHE.get(key)
    if cached is not None:
        return cached

    failures: list[str] = []
    for module_name in _ENGINE_MODULES[key]:
        try:
            module = importlib.import_module(module_name)
        except ImportError as exc:
            failures.append(f"{module_name}: {exc}")
            continue
        _ENGINE_CACHE[key] = module
        return module

    raise DependencyMissingError(
        f"External engine '{key}' is required by this workflow but no importable "
        f"module was found (tried: {', '.join(_ENGINE_MODULES[key])}). "
        f"Install it with `pip install {_ENGINE_DISTRIBUTIONS[key]}`. "
        f"Import failures: {'; '.join(failures)}"
    )


def engine_availability() -> dict[str, bool]:
    """Report which external engines can currently be imported."""
    availability: dict[str, bool] = {}
    for key in sorted(_ENGINE_MODULES):
        try:
            resolve_engine(key)
        except (DependencyMissingError, ExecutionError):
            availability[key] = False
        else:
            availability[key] = True
    return availability


# ---------------------------------------------------------------------------
# Biopython-backed sequence analysis (real empirical values only)
# ---------------------------------------------------------------------------


def _import_biopython(dotted_module: str) -> Any:
    try:
        return importlib.import_module(dotted_module)
    except ImportError as exc:
        raise DependencyMissingError(
            "Biopython is required to validate sequence results but module "
            f"'{dotted_module}' could not be imported ({exc}). Install it with "
            "`pip install biopython`."
        ) from exc


def resolve_codon_table(table_name: str | int | None = None) -> Any:
    """Return a Biopython codon table; tables are never reimplemented here."""
    codon_table = _import_biopython("Bio.Data.CodonTable")

    if table_name is None:
        table = getattr(codon_table, "standard_dna_table", None)
        if table is None:
            raise ExecutionError(
                "Biopython does not expose a standard DNA codon table; "
                "translation is not possible."
            )
        return table

    by_name = getattr(codon_table, "unambiguous_dna_by_name", {}) or {}
    if isinstance(table_name, str) and table_name in by_name:
        return by_name[table_name]

    by_id = getattr(codon_table, "unambiguous_dna_by_id", {}) or {}
    try:
        table_id = int(table_name)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        table_id = None
    if table_id is not None and table_id in by_id:
        return by_id[table_id]

    raise ExecutionError(
        f"Unknown codon table '{table_name}'. Available tables: {sorted(by_name)}"
    )


def translate_nucleotide_sequence(
    nucleotides: str, table_name: str | int | None = None
) -> str:
    """Translate a nucleotide sequence using Biopython's codon tables."""
    if not isinstance(nucleotides, str) or not nucleotides.strip():
        raise ExecutionError("Nucleotide sequence must be a non-empty string")

    seq_module = _import_biopython("Bio.Seq")
    table = resolve_codon_table(table_name)
    return str(seq_module.Seq(nucleotides.strip()).translate(table=table))


def analyse_protein_sequence(sequence: str) -> dict[str, Any]:
    """Compute real biophysical descriptors for a protein sequence.

    All descriptors come from Biopython (``Bio.Seq``, ``Bio.SeqUtils``); no
    residue-mass or stability constant is hardcoded in this module.
    """
    if not isinstance(sequence, str) or not sequence.strip():
        raise ExecutionError("Protein sequence must be a non-empty string")

    seq_module = _import_biopython("Bio.Seq")
    seq_utils = _import_biopython("Bio.SeqUtils")

    protein = seq_module.Seq(sequence.strip().upper())
    metrics: dict[str, Any] = {
        "length": len(protein),
        "molecular_weight": seq_utils.molecular_weight(protein, seq_type="protein"),
    }

    isoelectric_point = getattr(seq_utils, "IsoelectricPoint", None)
    if isoelectric_point is not None:
        metrics["isoelectric_point"] = isoelectric_point.IsoelectricPoint(protein).pi()

    prot_param = getattr(seq_utils, "ProtParam", None)
    protein_analysis = getattr(prot_param, "ProteinAnalysis", None) if prot_param else None
    if protein_analysis is not None:
        analysis = protein_analysis(str(protein))
        metrics["instability_index"] = analysis.instability_index()
        metrics["aromaticity"] = analysis.aromaticity()
        metrics["gravy"] = analysis.gravy()

    return metrics


# ---------------------------------------------------------------------------
# Grounding helpers
# ---------------------------------------------------------------------------


def _require_mapping(value: Any, description: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise ExecutionError(
            f"{description} must be a mapping, got {type(value).__name__}"
        )
    return value


def requested_engines(block: Mapping[str, Any]) -> list[str]:
    """Return the external engines a block declares it depends on."""
    raw = block.get("data_sources")
    if raw is None:
        raw = block.get("evidence_sources")
    if raw is None:
        return []
    if isinstance(raw, Mapping):
        return [_normalise_engine_name(key) for key in raw]
    if isinstance(raw, str):
        return [_normalise_engine_name(raw)]
    if isinstance(raw, Sequence):
        return [_normalise_engine_name(item) for item in raw]
    raise ExecutionError(
        "'data_sources' must be a list of engine names or a mapping of engine -> query"
    )


def _query_engine(engine_key: str, module: Any, query: Any) -> Any:
    entry_points = _QUERY_ENTRY_POINTS.get(engine_key)
    if entry_points is None:
        # Biopython performs local validation, it is not a remote query engine.
        return None

    for entry_point in entry_points:
        candidate = getattr(module, entry_point, None)
        if not callable(candidate):
            continue
        try:
            return candidate(query)
        except TypeError as exc:
            raise ExecutionError(
                f"Engine '{engine_key}' entry point '{entry_point}' could not be "
                f"called with the workflow query {query!r}: {exc}"
            ) from exc

    raise ExecutionError(
        f"Engine '{engine_key}' does not expose a supported query entry point "
        f"(looked for: {', '.join(entry_points)}); this workflow cannot be grounded."
    )


def _provenance_kind(payload: Any) -> str | None:
    if isinstance(payload, Mapping):
        provenance = payload.get("provenance")
        if isinstance(provenance, Mapping):
            kind = provenance.get("kind") or provenance.get("type")
            if kind is not None:
                return str(kind).strip().lower()
    return None


def _ground_with_engines(result: Any, block: Mapping[str, Any]) -> Any:
    """Attach real evidence from the engines declared by the block."""
    sources = requested_engines(block)
    if not sources:
        return result

    query = block.get("query")
    if query is None:
        query = block.get("entity_query")
    if query is None:
        query = block.get("entity")
    if query is None:
        raise ExecutionError(
            "Block declares 'data_sources' but provides no 'query'/'entity' to look up"
        )

    if not isinstance(result, Mapping):
        raise ExecutionError(
            "Plugin returned a non-mapping result; evidence cannot be attached"
        )

    evidence: dict[str, Any] = {}
    for source in sources:
        module = resolve_engine(source)
        evidence[source] = _query_engine(source, module, query)

    grounded = dict(result)
    grounded["evidence"] = evidence
    grounded["evidence_engines"] = sources
    return grounded


def _validate_candidate_sequences(
    result: Any, block: Mapping[str, Any]
) -> Any:
    """Validate returned candidates with Biopython when requested."""
    if not block.get("validate_sequences", False):
        return result
    if not isinstance(result, Mapping):
        raise ExecutionError(
            "validate_sequences requires a mapping result from the plugin"
        )

    candidates = result.get("candidates")
    if candidates is None:
        candidates = result.get("sequences")
    if candidates is None:
        raise ExecutionError(
            "validate_sequences requested but the plugin result contains no "
            "'candidates'/'sequences' payload"
        )
    if isinstance(candidates, (str, bytes)) or not isinstance(candidates, Sequence):
        raise ExecutionError("'candidates' must be a sequence of candidates")

    validated: list[dict[str, Any]] = []
    for candidate in candidates:
        if isinstance(candidate, Mapping):
            entry = dict(candidate)
            sequence = entry.get("sequence")
        else:
            entry = {}
            sequence = candidate
        if not isinstance(sequence, str):
            raise ExecutionError(
                "Candidate is missing a 'sequence' string; cannot validate it"
            )
        entry["biophysical_metrics"] = analyse_protein_sequence(sequence)
        validated.append(entry)

    grounded = dict(result)
    grounded["candidates"] = validated
    grounded["sequence_validation"] = "biopython"
    return grounded


# ---------------------------------------------------------------------------
# Execution engine
# ---------------------------------------------------------------------------


class GFLExecutionEngine:
    """Engine for executing GFL workflows against real plugins and engines."""

    def __init__(self, *, require_engines: Sequence[Any] | None = None) -> None:
        self.workflow_state: dict[str, Any] = {}
        self.required_engines: list[str] = []
        for name in require_engines or ():
            # Fail closed at construction time rather than mid-workflow.
            resolve_engine(name)
            self.required_engines.append(_normalise_engine_name(name))

    # -- helpers ---------------------------------------------------------
    def _reject_simulated_result(self, result: Any, origin: str, allow_simulated: bool) -> None:
        kind = _provenance_kind(result)
        if kind in SIMULATED_KINDS and not allow_simulated:
            raise SimulatedInputError(
                f"Plugin '{origin}' returned a '{kind}' result. Refusing to execute "
                "with non-empirical data: install/enable the real engine, or re-run "
                "with allow_simulated=True to label the output as simulated."
            )

    # -- blocks ----------------------------------------------------------
    def execute_design_block(
        self,
        design_block: dict[str, Any],
        registry: PluginRegistry,
        allow_simulated: bool = False,
    ) -> dict[str, Any]:
        """Execute a design block.

        Raises:
            ExecutionError: If the block is malformed or the model is unknown.
            DependencyMissingError: If a declared external engine is missing.
            SimulatedInputError: If the generator or the workflow state is labelled
                ``simulated`` or ``stub`` and ``allow_simulated`` is not ``True``.
                When it is, the result is labelled ``simulated``.
        """
        block = _require_mapping(design_block, "Design block")
        model_name = block.get("model")
        if not model_name:
            raise ExecutionError("Design block missing 'model' parameter")

        try:
            generator = registry.get_generator(model_name)
        except (ValueError, KeyError) as exc:
            available = registry.list_generators()
            raise ExecutionError(
                f"Design model '{model_name}' not available. Available: {available}"
            ) from exc

        require_real_inputs(
            generator,
            block,
            self.workflow_state,
            consumer="design block",
            allow_simulated=allow_simulated,
        )

        result = generator.generate(
            entity=block.get("entity", "ProteinSequence"),
            objective=block.get("objective", {}),
            constraints=block.get("constraints", []),
            count=block.get("count", DEFAULT_DESIGN_COUNT),
        )

        self._reject_simulated_result(result, model_name, allow_simulated)
        result = _ground_with_engines(result, block)
        result = _validate_candidate_sequences(result, block)

        result = inherit_provenance(
            result,
            generator,
            block,
            self.workflow_state,
            source="geneforgelang.core.execution.design",
            version=__version__,
        )

        output_var = block.get("output")
        if output_var:
            self.workflow_state[output_var] = result

        return result

    def execute_optimize_block(
        self,
        optimize_block: dict[str, Any],
        registry: PluginRegistry,
        allow_simulated: bool = False,
    ) -> dict[str, Any]:
        """Execute an optimize block.

        Raises:
            ExecutionError: If the block is malformed or the strategy is unknown.
            DependencyMissingError: If a declared external engine is missing.
            SimulatedInputError: If the optimizer or the workflow state is labelled
                ``simulated`` or ``stub`` and ``allow_simulated`` is not ``True``.
                When it is, the result is labelled ``simulated``.
        """
        block = _require_mapping(optimize_block, "Optimize block")
        strategy = block.get("strategy", {})
        strategy_name = strategy.get("name") if isinstance(strategy, Mapping) else strategy

        if not strategy_name:
            raise ExecutionError("Optimize block missing strategy name")

        try:
            optimizer = registry.get_optimizer(strategy_name)
        except (ValueError, KeyError) as exc:
            available = registry.list_optimizers()
            raise ExecutionError(
                f"Optimization strategy '{strategy_name}' not supported. "
                f"Available: {available}"
            ) from exc

        require_real_inputs(
            optimizer,
            block,
            self.workflow_state,
            consumer="optimize block",
            allow_simulated=allow_simulated,
        )

        budget = block.get("budget", {})
        if not isinstance(budget, Mapping):
            raise ExecutionError("'budget' must be a mapping")

        params = {
            "search_space": block.get("search_space", {}),
            "objective": block.get("objective", {}),
            "budget": budget,
            "max_iterations": budget.get("max_experiments", DEFAULT_OPTIMIZER_ITERATIONS),
        }

        result = optimizer.optimize(params)
        self._reject_simulated_result(result, strategy_name, allow_simulated)
        result = _ground_with_engines(result, block)

        return inherit_provenance(
            result,
            optimizer,
            block,
            self.workflow_state,
            source="geneforgelang.core.execution.optimize",
            version=__version__,
        )


def execute_gfl_ast(
    ast: dict[str, Any], registry: PluginRegistry, allow_simulated: bool = False
) -> dict[str, Any]:
    """Execute a complete GFL AST.

    Raises:
        ExecutionError: If the AST is malformed or a referenced plugin is unknown.
        DependencyMissingError: If a declared external engine is not installed.
        SimulatedInputError: If a plugin or an intermediate result is labelled
            ``simulated`` or ``stub`` and ``allow_simulated`` is not ``True``. When it
            is, the returned dictionary carries ``provenance`` with kind ``simulated``.
    """
    tree = _require_mapping(ast, "GFL AST")
    engine = GFLExecutionEngine()
    results: dict[str, Any] = {}

    if "design" in tree:
        results["design"] = engine.execute_design_block(tree["design"], registry, allow_simulated)

    if "optimize" in tree:
        results["optimize"] = engine.execute_optimize_block(
            tree["optimize"], registry, allow_simulated
        )

    results["workflow_state"] = engine.workflow_state
    return inherit_provenance(
        results,
        results.get("design"),
        results.get("optimize"),
        source="geneforgelang.core.execution",
        version=__version__,
    )


def validate_execution_requirements(ast: dict[str, Any], registry: PluginRegistry) -> list[str]:
    """Validate that required plugins and external engines are available."""
    tree = _require_mapping(ast, "GFL AST")
    errors: list[str] = []

    for block_name in ("design", "optimize"):
        block = tree.get(block_name)
        if block is None:
            continue
        if not isinstance(block, Mapping):
            errors.append(f"'{block_name}' block must be a mapping")
            continue

        # Plugin availability.
        if block_name == "design":
            model_name = block.get("model")
            if model_name:
                available_generators = registry.list_generators()
                if model_name not in available_generators:
                    errors.append(
                        f"Design model '{model_name}' not available. "
                        f"Available: {available_generators}"
                    )
        else:
            strategy = block.get("strategy", {})
            strategy_name = strategy.get("name") if isinstance(strategy, Mapping) else strategy
            if strategy_name:
                available_optimizers = registry.list_optimizers()
                if strategy_name not in available_optimizers:
                    errors.append(
                        f"Optimization strategy '{strategy_name}' not supported. "
                        f"Available: {available_optimizers}"
                    )

        # External engine availability (fail closed, reported as a validation error).
        try:
            sources = requested_engines(block)
        except ExecutionError as exc:
            errors.append(str(exc))
            continue
        for source in sources:
            try:
                resolve_engine(source)
            except (ExecutionError, DependencyMissingError) as exc:
                errors.append(str(exc))

        # Sequence validation requires Biopython.
        if block.get("validate_sequences", False):
            try:
                _import_biopython("Bio.Seq")
            except DependencyMissingError as exc:
                errors.append(str(exc))

    return errors
