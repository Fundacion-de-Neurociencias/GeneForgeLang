"""GFL Execution Engine with proper plugin integration."""

import importlib
from typing import Any

from geneforgelang import __version__
from geneforgelang.plugins.plugin_registry import PluginRegistry
from geneforgelang.provenance import (
    SimulatedInputError,
    inherit_provenance,
    require_real_inputs,
)


class ExecutionError(Exception):
    """Exception raised during workflow execution."""


class DependencyMissingError(RuntimeError):
    """Raised when an external data engine required for grounding is unavailable.

    GFL never fabricates reference data: when a workflow declares an external
    source (ClinVar, gnomAD, Ensembl, Biopython) and the corresponding engine is
    not installed, execution fails closed with this error instead of returning
    placeholder values.
    """


#: Optional external engines used to ground GFL designs in real reference data.
_EXTERNAL_ENGINES: dict[str, tuple[str, str]] = {
    "clinvar": ("clinvar_api", "pip install clinvar-api"),
    "gnomad": ("gnomad_api", "pip install gnomad-api"),
    "ensembl": ("ensembl_api", "pip install ensembl-api"),
    "biopython": ("Bio", "pip install biopython"),
}

#: Block keys that identify an external reference, per engine.
_REFERENCE_KEYS: dict[str, tuple[str, ...]] = {
    "ensembl": ("ensembl_id", "ensembl", "gene", "gene_id", "gene_symbol"),
    "clinvar": ("clinvar", "clinvar_id", "clinvar_accession"),
    "gnomad": ("gnomad", "gnomad_id", "gnomad_accession"),
}

#: Block keys that carry a nucleotide/protein sequence.
_SEQUENCE_KEYS: tuple[str, ...] = ("sequence", "protein_sequence", "seq", "cdna", "dna")

#: Cache of successfully imported external engines (name -> module).
_ENGINE_CACHE: dict[str, Any] = {}


def _load_external_engine(name: str) -> Any:
    """Import an external data engine, failing closed when it is missing."""
    if name in _ENGINE_CACHE:
        return _ENGINE_CACHE[name]
    try:
        module_name, install_hint = _EXTERNAL_ENGINES[name]
    except KeyError:
        raise ExecutionError(f"Unknown external engine '{name}'") from None
    try:
        module = importlib.import_module(module_name)
    except ImportError as exc:
        raise DependencyMissingError(
            f"External engine '{name}' (module '{module_name}') is required to ground "
            f"this workflow but is not installed. Install it with: {install_hint}"
        ) from exc
    _ENGINE_CACHE[name] = module
    return module


def _load_external_submodule(name: str, submodule: str) -> Any:
    """Import a submodule of an external engine, failing closed when unavailable."""
    _load_external_engine(name)
    try:
        return importlib.import_module(f"{submodule}")
    except ImportError as exc:
        raise DependencyMissingError(
            f"External engine '{name}' is installed but submodule '{submodule}' is "
            "unavailable; reinstall the package to ground this workflow."
        ) from exc


def _engine_call(module: Any, names: tuple[str, ...], args: tuple[Any, ...]) -> Any:
    """Call the first available entry point exposed by an installed engine."""
    for name in names:
        func = getattr(module, name, None)
        if callable(func):
            return func(*args)
    raise RuntimeError(
        f"Installed engine {getattr(module, '__name__', module)!r} exposes no callable "
        f"entry point among {list(names)}; available attributes: "
        f"{[attr for attr in dir(module) if not attr.startswith('_')]}"
    )


def _string_items(value: Any) -> list[str]:
    """Flatten a block value into a list of identifier strings."""
    if isinstance(value, str):
        return [value] if value.strip() else []
    if isinstance(value, dict):
        return _string_items(list(value.values()))
    if isinstance(value, (list, tuple, set)):
        items: list[str] = []
        for entry in value:
            items.extend(_string_items(entry))
        return items
    return []


def _iter_nodes(node: Any, depth: int = 0):
    """Yield every mapping nested inside a block (bounded depth)."""
    if depth > 6:
        return
    if isinstance(node, dict):
        yield node
        for value in node.values():
            yield from _iter_nodes(value, depth + 1)
    elif isinstance(node, (list, tuple)):
        for value in node:
            yield from _iter_nodes(value, depth + 1)


def _collect_external_references(block: dict[str, Any]) -> dict[str, list[str]]:
    """Collect the external identifiers/sequences a block asks to be grounded on."""
    references: dict[str, list[str]] = {
        "ensembl": [],
        "clinvar": [],
        "gnomad": [],
        "sequences": [],
    }
    for node in _iter_nodes(block):
        for engine, keys in _REFERENCE_KEYS.items():
            for key in keys:
                if key in node:
                    for item in _string_items(node[key]):
                        if item not in references[engine]:
                            references[engine].append(item)
        for key in _SEQUENCE_KEYS:
            if key in node:
                for item in _string_items(node[key]):
                    if item not in references["sequences"]:
                        references["sequences"].append(item)
    return {name: values for name, values in references.items() if values}


def _as_mapping(record: Any, identifier: str) -> dict[str, Any]:
    """Normalise an engine record into a plain dictionary."""
    if isinstance(record, dict):
        return dict(record)
    attrs = getattr(record, "__dict__", None)
    if attrs:
        return dict(attrs)
    return {"identifier": identifier, "value": record}


def _as_records(records: Any) -> list[dict[str, Any]]:
    """Normalise an engine result set into a list of dictionaries."""
    if records is None:
        return []
    if isinstance(records, dict):
        return [dict(records)]
    if isinstance(records, (list, tuple)):
        return [_as_mapping(item, "") for item in records]
    return [_as_mapping(records, "")]


def _resolve_ensembl_gene(identifier: str) -> dict[str, Any]:
    """Resolve a gene symbol / Ensembl ID through the installed Ensembl engine."""
    ensembl = _load_external_engine("ensembl")
    try:
        record = _engine_call(
            ensembl,
            ("lookup_id", "lookup", "get_gene", "fetch_gene", "gene"),
            (identifier,),
        )
    except DependencyMissingError:
        raise
    except Exception as exc:  # engine present but query failed
        raise ExecutionError(
            f"Ensembl engine failed to resolve '{identifier}': {exc}. Refusing to "
            "continue with ungrounded reference data."
        ) from exc
    resolved = _as_mapping(record, identifier)
    if not resolved:
        raise ExecutionError(
            f"Ensembl engine returned no record for '{identifier}'; refusing to "
            "continue with ungrounded reference data."
        )
    resolved.setdefault("identifier", identifier)
    return resolved


def _fetch_clinvar_records(query: str) -> list[dict[str, Any]]:
    """Fetch ClinVar records for a variant/gene query from the installed engine."""
    clinvar = _load_external_engine("clinvar")
    try:
        records = _engine_call(
            clinvar,
            ("fetch_variants", "get_variants", "search", "query", "fetch"),
            (query,),
        )
    except DependencyMissingError:
        raise
    except Exception as exc:  # engine present but query failed
        raise ExecutionError(
            f"ClinVar engine failed for query '{query}': {exc}. Refusing to "
            "continue with ungrounded reference data."
        ) from exc
    return _as_records(records)


def _fetch_gnomad_frequencies(query: str) -> list[dict[str, Any]]:
    """Fetch gnomAD allele-frequency records from the installed engine."""
    gnomad = _load_external_engine("gnomad")
    try:
        records = _engine_call(
            gnomad,
            ("fetch_frequencies", "get_frequencies", "fetch_variant", "query", "fetch"),
            (query,),
        )
    except DependencyMissingError:
        raise
    except Exception as exc:  # engine present but query failed
        raise ExecutionError(
            f"gnomAD engine failed for query '{query}': {exc}. Refusing to "
            "continue with ungrounded reference data."
        ) from exc
    return _as_records(records)


def _validate_sequence(sequence: str) -> dict[str, Any]:
    """Validate and characterise a sequence with Biopython's ``Bio.Seq``."""
    text = str(sequence).strip()
    if not text:
        raise ExecutionError("Empty sequence supplied for grounding; nothing to validate.")

    bio_seq = _load_external_submodule("biopython", "Bio.Seq")
    seq_class = getattr(bio_seq, "Seq", None)
    if not callable(seq_class):
        raise DependencyMissingError(
            "Biopython is installed but 'Bio.Seq.Seq' is unavailable; reinstall "
            "biopython to validate sequence data."
        )
    try:
        seq = seq_class(text)
    except DependencyMissingError:
        raise
    except Exception as exc:  # malformed sequence for the Biopython alphabet
        raise ExecutionError(
            f"Biopython could not parse the supplied sequence: {exc}. Refusing to "
            "continue with ungrounded sequence data."
        ) from exc
    report: dict[str, Any] = {
        "length": len(seq),
        "alphabet": str(getattr(seq, "alphabet", "")),
    }
    seq_utils = _load_external_submodule("biopython", "Bio.SeqUtils")

    molecular_weight = getattr(seq_utils, "molecular_weight", None)
    if callable(molecular_weight):
        for seq_type in ("protein", "DNA"):
            try:
                report["molecular_weight"] = float(molecular_weight(seq, seq_type=seq_type))
                break
            except (TypeError, ValueError):
                continue

    gc_fraction = getattr(seq_utils, "gc_fraction", None)
    if callable(gc_fraction):
        try:
            report["gc_fraction"] = float(gc_fraction(seq))
        except (TypeError, ValueError):
            pass

    return report


def _ground_block(block: dict[str, Any]) -> dict[str, Any]:
    """Ground a block against real external engines; empty dict when nothing declared."""
    references = _collect_external_references(block)
    if not references:
        return {}

    report: dict[str, Any] = {}
    for identifier in references.get("ensembl", []):
        report.setdefault("ensembl", {})[identifier] = _resolve_ensembl_gene(identifier)
    for query in references.get("clinvar", []):
        report.setdefault("clinvar", {})[query] = _fetch_clinvar_records(query)
    for query in references.get("gnomad", []):
        report.setdefault("gnomad", {})[query] = _fetch_gnomad_frequencies(query)
    for index, sequence in enumerate(references.get("sequences", [])):
        report.setdefault("sequences", {})[f"sequence_{index}"] = _validate_sequence(sequence)
    return report


class GFLExecutionEngine:
    """Engine for executing GFL workflows."""

    def __init__(self):
        self.workflow_state = {}

    def execute_design_block(
        self,
        design_block: dict[str, Any],
        registry: PluginRegistry,
        allow_simulated: bool = False,
    ) -> dict[str, Any]:
        """Execute a design block.

        Raises:
            SimulatedInputError: If the generator or the workflow state is labelled
                ``simulated`` or ``stub`` and ``allow_simulated`` is not ``True``.
                When it is, the result is labelled ``simulated``.
            DependencyMissingError: If the block declares an external reference
                (Ensembl/ClinVar/gnomAD/Biopython) whose engine is not installed.
        """
        model_name = design_block.get("model")
        if not model_name:
            raise ExecutionError("Design block missing 'model' parameter")

        try:
            generator = registry.get_generator(model_name)
            require_real_inputs(
                generator,
                design_block,
                self.workflow_state,
                consumer="design block",
                allow_simulated=allow_simulated,
            )
            grounding = _ground_block(design_block)
            result = generator.generate(
                entity=design_block.get("entity", "ProteinSequence"),
                objective=design_block.get("objective", {}),
                constraints=design_block.get("constraints", []),
                count=design_block.get("count", 10),
            )
            if grounding:
                if isinstance(result, dict):
                    result["grounding"] = grounding
                else:
                    self.workflow_state.setdefault("_grounding", {})["design"] = grounding
            result = inherit_provenance(
                result,
                generator,
                design_block,
                self.workflow_state,
                source="geneforgelang.core.execution.design",
                version=__version__,
            )

            # Store in workflow state if output specified
            output_var = design_block.get("output")
            if output_var:
                self.workflow_state[output_var] = result

            return result

        except SimulatedInputError:
            raise
        except ValueError as exc:
            available = registry.list_generators()
            raise ExecutionError(f"Design model '{model_name}' not available. Available: {available}") from exc

    def execute_optimize_block(
        self,
        optimize_block: dict[str, Any],
        registry: PluginRegistry,
        allow_simulated: bool = False,
    ) -> dict[str, Any]:
        """Execute an optimize block.

        Raises:
            SimulatedInputError: If the optimizer or the workflow state is labelled
                ``simulated`` or ``stub`` and ``allow_simulated`` is not ``True``.
                When it is, the result is labelled ``simulated``.
            DependencyMissingError: If the block declares an external reference
                (Ensembl/ClinVar/gnomAD/Biopython) whose engine is not installed.
        """
        strategy = optimize_block.get("strategy", {})
        strategy_name = strategy.get("name") if isinstance(strategy, dict) else strategy

        if not strategy_name:
            raise ExecutionError("Optimize block missing strategy name")

        try:
            optimizer = registry.get_optimizer(strategy_name)
            require_real_inputs(
                optimizer,
                optimize_block,
                self.workflow_state,
                consumer="optimize block",
                allow_simulated=allow_simulated,
            )
            grounding = _ground_block(optimize_block)
            params = {
                "search_space": optimize_block.get("search_space", {}),
                "objective": optimize_block.get("objective", {}),
                "budget": optimize_block.get("budget", {}),
                "max_iterations": optimize_block.get("budget", {}).get("max_experiments", 10),
            }

            result = optimizer.optimize(params)
            if grounding:
                if isinstance(result, dict):
                    result["grounding"] = grounding
                else:
                    self.workflow_state.setdefault("_grounding", {})["optimize"] = grounding
            return inherit_provenance(
                result,
                optimizer,
                optimize_block,
                self.workflow_state,
                source="geneforgelang.core.execution.optimize",
                version=__version__,
            )

        except SimulatedInputError:
            raise
        except ValueError as exc:
            available = registry.list_optimizers()
            raise ExecutionError(
                f"Optimization strategy '{strategy_name}' not supported. Available: {available}"
            ) from exc


def execute_gfl_ast(ast: dict[str, Any], registry: PluginRegistry, allow_simulated: bool = False) -> dict[str, Any]:
    """Execute a complete GFL AST.

    Raises:
        SimulatedInputError: If a plugin or an intermediate result is labelled
            ``simulated`` or ``stub`` and ``allow_simulated`` is not ``True``. When it
            is, the returned dictionary carries ``provenance`` with kind ``simulated``.
        DependencyMissingError: If a declared external data engine is unavailable.
    """
    engine = GFLExecutionEngine()
    results = {}

    # Execute design blocks
    if "design" in ast:
        results["design"] = engine.execute_design_block(ast["design"], registry, allow_simulated)

    # Execute optimize blocks
    if "optimize" in ast:
        results["optimize"] = engine.execute_optimize_block(ast["optimize"], registry, allow_simulated)

    results["workflow_state"] = engine.workflow_state
    return inherit_provenance(
        results,
        results.get("design"),
        results.get("optimize"),
        source="geneforgelang.core.execution",
        version=__version__,
    )


def validate_execution_requirements(ast: dict[str, Any], registry: PluginRegistry) -> list[str]:
    """Validate that required plugins are available."""
    errors = []

    # Check design block requirements
    if "design" in ast:
        model_name = ast["design"].get("model")
        if model_name:
            available_generators = registry.list_generators()
            if model_name not in available_generators:
                errors.append(f"Design model '{model_name}' not available. Available: {available_generators}")

    # Check optimize block requirements
    if "optimize" in ast:
        strategy = ast["optimize"].get("strategy", {})
        strategy_name = strategy.get("name") if isinstance(strategy, dict) else strategy
        if strategy_name:
            available_optimizers = registry.list_optimizers()
            if strategy_name not in available_optimizers:
                errors.append(
                    f"Optimization strategy '{strategy_name}' not supported. Available: {available_optimizers}"
                )

    return errors
