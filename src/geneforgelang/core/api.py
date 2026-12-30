"""GeneForgeLang Public API.

This module exposes a small, stable interface intended for consumption by
third-party applications. Internals (lexer, parser variants, demos) may evolve
without breaking this layer.

Example:
    Basic usage of the GFL API:

    >>> from gfl.api import parse, validate, infer
    >>> gfl_text = '''
    ... experiment:
    ...   tool: CRISPR_cas9
    ...   type: gene_editing
    ...   params:
    ...     target_gene: TP53
    ... '''
    >>> ast = parse(gfl_text)
    >>> errors = validate(ast)
    >>> print(f"Valid: {not errors}")
    Valid: True
"""

from __future__ import annotations

import contextlib
import importlib
import logging
from typing import Any, Union, cast

from geneforgelang.core import parser as _parser
from geneforgelang.core.errors import (
    EnhancedValidationError,
    EnhancedValidationResult,
    ErrorCategory,
    ErrorSeverity,
)
from geneforgelang.core.inference import InferenceEngine as _InferenceEngine
from geneforgelang.core.performance import cached, get_monitor
from geneforgelang.core.validator import validate as _validate
from geneforgelang.plugins.plugin_registry import PluginRegistry
from geneforgelang.public_contract import CONTRACT_VERSION, GRAMMAR_VERSION
from geneforgelang.utils.prob_rules import default_rules


class DependencyMissingError(ImportError, RuntimeError):
    """Raised when a required optional dependency or engine is unavailable.

    Subclasses both :class:`ImportError` (so pre-existing ``except ImportError``
    handlers keep working) and :class:`RuntimeError` (so a missing environment
    surfaces as an explicit runtime failure instead of a silent fallback).
    """


_EXECUTION_INSTALL_HINT = (
    "Install the execution extras (for example `pip install geneforgelang[execution]`) "
    "or make ``geneforgelang.core.execution`` importable."
)
_GRAMMAR_INSTALL_HINT = "Install the grammar parser dependency with `pip install ply`."


def _missing_dependency(component: str, install_hint: str) -> DependencyMissingError:
    """Build an actionable error for a missing optional component."""
    return DependencyMissingError(f"{component} is not available in this installation. {install_hint}")


# Optional execution engine import
try:
    from geneforgelang.core.execution import (
        ExecutionError,
        GFLExecutionEngine,
        execute_gfl_ast,
        validate_execution_requirements,
    )

    HAS_EXECUTION_ENGINE = True
    _EXECUTION_IMPORT_ERROR: BaseException | None = None
except ImportError as _exc:
    HAS_EXECUTION_ENGINE = False
    _EXECUTION_IMPORT_ERROR = _exc

    class ExecutionError(DependencyMissingError):  # type: ignore
        """Fail-closed stand-in for the real execution error type."""

        def __init__(self, *args: Any, **kwargs: Any) -> None:
            super().__init__(_missing_dependency("The GFL execution engine", _EXECUTION_INSTALL_HINT))

    class GFLExecutionEngine:  # type: ignore
        """Fail-closed stand-in for the real execution engine."""

        def __init__(self, *args: Any, **kwargs: Any) -> None:
            raise _missing_dependency("The GFL execution engine", _EXECUTION_INSTALL_HINT)

    def execute_gfl_ast(*args: Any, **kwargs: Any) -> dict[str, Any]:
        """Unavailable stand-in; calling it fails closed."""
        raise _missing_dependency("The GFL execution engine", _EXECUTION_INSTALL_HINT) from _EXECUTION_IMPORT_ERROR

    def validate_execution_requirements(*args: Any, **kwargs: Any) -> list[str]:
        """Unavailable stand-in; calling it fails closed."""
        raise _missing_dependency("The GFL execution engine", _EXECUTION_INSTALL_HINT) from _EXECUTION_IMPORT_ERROR

# Optional grammar parser import
try:
    from geneforgelang.utils.grammar_parser import GFLSyntaxError, parse_gfl_grammar

    HAS_GRAMMAR_PARSER = True
    _GRAMMAR_IMPORT_ERROR: BaseException | None = None
except ImportError as _exc:
    HAS_GRAMMAR_PARSER = False
    _GRAMMAR_IMPORT_ERROR = _exc

    class GFLSyntaxError(DependencyMissingError):  # type: ignore
        """Fail-closed stand-in for the grammar parser syntax error type."""

        def __init__(self, *args: Any, **kwargs: Any) -> None:
            super().__init__(_missing_dependency("The GFL grammar parser", _GRAMMAR_INSTALL_HINT))

    def parse_gfl_grammar(*args: Any, **kwargs: Any) -> Any:
        """Unavailable stand-in; calling it fails closed."""
        raise _missing_dependency("The GFL grammar parser", _GRAMMAR_INSTALL_HINT) from _GRAMMAR_IMPORT_ERROR


# Plugin modules that self-register their generators/optimizers at import time.
# Importing them eagerly makes ``list_available_plugins`` and the execution engine
# observe the bundled plugins without requiring the caller to import them first.
_PLUGIN_MODULES: tuple[str, ...] = (
    "geneforgelang.plugins",
    "geneforgelang.plugins.example_plugins",
    "geneforgelang.plugins.builtin",
)


def _auto_register_plugins() -> None:
    """Import bundled plugin modules so their plugins register themselves.

    Missing optional plugin modules are reported at debug level rather than
    silently ignored, so that an incomplete installation is diagnosable.
    """
    for module_name in _PLUGIN_MODULES:
        try:
            importlib.import_module(module_name)
        except ImportError as exc:  # pragma: no cover - depends on install extras
            logging.debug("Optional plugin module %r unavailable: %s", module_name, exc)


# Auto-register example plugins to ensure they're available
_auto_register_plugins()


def parse(text: str, use_grammar: bool = False, filename: str = "<input>") -> dict[str, Any]:
    """Parse GFL source into a Python dict AST.

    Supports both YAML-based parsing (legacy) and grammar-based parsing (advanced).
    Grammar-based parsing provides better error messages and supports more advanced
    syntax features.

    Args:
        text: GFL source code as a string. Must be valid GFL syntax.
        use_grammar: If True, use the grammar-based parser (requires PLY).
                    If False, use the YAML-based parser (legacy).
        filename: Source filename for better error reporting.

    Returns:
        Dictionary representing the AST structure with top-level blocks like
        'experiment', 'analyze', 'simulate', etc.

    Raises:
        yaml.YAMLError: If YAML parsing fails (legacy parser).
        GFLSyntaxError: If grammar parsing fails (grammar parser).
        ValueError: If the input text is empty or malformed.
        DependencyMissingError: If grammar parser is requested but PLY is not available.

    Example:
        YAML-based parsing (legacy):
        >>> ast = parse('''
        ... experiment:
        ...   tool: CRISPR_cas9
        ...   type: gene_editing
        ...   params:
        ...     target_gene: TP53
        ... ''')
        >>> print(ast['experiment']['tool'])
        CRISPR_cas9

        Grammar-based parsing (advanced):
        >>> result = parse('''
        ... experiment:
        ...   tool: CRISPR_cas9
        ...   type: gene_editing
        ... ''', use_grammar=True)
        >>> print(result['type'])
        program
    """
    with get_monitor().time_operation("api_parse"):
        if use_grammar:
            if not HAS_GRAMMAR_PARSER:
                raise _missing_dependency("The GFL grammar parser", _GRAMMAR_INSTALL_HINT)

            parse_result = parse_gfl_grammar(text, filename)

            if not parse_result.is_valid:
                # Convert enhanced errors to simple exception for API compatibility
                error_messages = []
                for error in parse_result.syntax_errors + parse_result.semantic_errors:
                    if error.location:
                        error_messages.append(f"{error.location}: {error.message}")
                    else:
                        error_messages.append(error.message)

                raise GFLSyntaxError("\n".join(error_messages))

            if parse_result.ast is not None:
                return cast(dict[str, Any], parse_result.ast)
            else:
                return {}
        else:
            # parse_gfl will raise yaml.YAMLError on parsing errors
            result = _parser.parse_gfl(text)
            if result is not None:
                return cast(dict[str, Any], result)
            else:
                return {}


@cached(cache_name="schema_validation", ttl=600.0, max_size=500)
def validate(ast: dict[str, Any], enhanced: bool = False) -> Union[list[str], EnhancedValidationResult]:
    """Return validation errors for the given AST.

    Performs semantic validation on the parsed AST to ensure it follows
    GFL constraints and best practices. Results are cached for performance.

    Args:
        ast: Dictionary AST returned from parse(). Must be a valid AST structure.
        enhanced: If True, return EnhancedValidationResult with rich error context.
                 If False, return legacy list of error strings.

    Returns:
        List of error messages as strings (legacy mode) or EnhancedValidationResult
        with detailed error information, suggested fixes, and context (enhanced mode).

    Example:
        Legacy mode:
        >>> errors = validate(ast)
        >>> if errors:
        ...     print(f"Found {len(errors)} errors")

        Enhanced mode:
        >>> result = validate(ast, enhanced=True)
        >>> if not result.is_valid:
        ...     print(f"Found {len(result.semantic_errors)} errors")
        ...     for error in result.semantic_errors:
        ...         print(f"  {error.location}: {error.message}")
        ...         for fix in error.suggested_fixes:
        ...             print(f"    Suggestion: {fix.description}")
    """
    with get_monitor().time_operation("api_validate"):
        return _validate(ast, enhanced=enhanced)


def infer(
    model,
    ast: dict[str, Any],
    enhanced: bool = False,
    model_name: str | None = None,
    explain: bool = True,
) -> dict[str, Any]:
    """Run probabilistic post-processing with a provided model.

    Executes inference on the validated AST using the provided machine learning
    model to generate predictions and confidence scores. Supports both legacy
    and enhanced inference modes.

    Args:
        model: Machine learning model that must expose a predict() method.
               The predict method should accept Dict[str, Any] features and
               return Dict[str, Any] predictions.
        ast: Dictionary AST from parse(). Should be validated before inference.
        enhanced: If True, use enhanced inference engine if available.
        model_name: Specific enhanced model to use ("heuristic", "protein_generation", etc.)
        explain: If True, include detailed explanations in results.

    Returns:
        Dictionary containing inference results with at least:
        - 'label': Predicted outcome/classification
        - 'confidence': Confidence score (0.0-1.0)
        - 'explanation': Human-readable explanation (optional)

        Enhanced mode may include additional fields:
        - 'enhanced_result': Detailed InferenceResult object
        - 'feature_importance': Feature importance scores
        - 'model_metadata': Model-specific metadata

    Raises:
        AttributeError: If model doesn't have a predict() method.
        ValueError: If AST is malformed or incompatible with model.

    Example:
        Legacy inference:
        >>> from gfl.models.dummy import DummyGeneModel
        >>> model = DummyGeneModel()
        >>> ast = parse('experiment:\\n  tool: CRISPR_cas9\\n  type: gene_editing')
        >>> result = infer(model, ast)
        >>> print(f"Prediction: {result['label']} (confidence: {result['confidence']})")
        Prediction: edited (confidence: 0.85)

        Enhanced inference:
        >>> result = infer(model, ast, enhanced=True, model_name="heuristic")
        >>> print(f"Enhanced: {result['enhanced_result']['explanation']}")
    """
    with get_monitor().time_operation("api_infer"):
        engine = _InferenceEngine(model)

        # Try enhanced inference if requested and available
        if enhanced:
            try:
                # Import here to avoid circular imports
                from geneforgelang.core.enhanced_inference_engine import get_inference_engine

                enhanced_engine = get_inference_engine()

                # Extract features from AST
                features = engine._extract_features(ast)

                # Use enhanced prediction
                model_name = model_name or "heuristic"
                enhanced_result = enhanced_engine.predict(model_name, features, explain=explain)

                # Return enhanced format
                return {
                    "label": str(enhanced_result.prediction),
                    "confidence": enhanced_result.confidence,
                    "explanation": enhanced_result.explanation,
                    "enhanced_result": enhanced_result.to_dict(),
                    "features_used": features,
                    "model_used": model_name,
                }

            except Exception as e:
                # Fall back to legacy inference if enhanced fails
                logging.warning(f"Enhanced inference failed, using legacy: {e}")

        # Legacy inference path
        return engine.predict_effect(ast, enhanced=False)


def parse_enhanced(text: str, use_grammar: bool = True, filename: str = "<input>") -> EnhancedValidationResult:
    """Parse GFL source with enhanced error reporting.

    This function provides detailed parsing results with rich error information,
    source locations, and suggested fixes. Recommended for development tools
    and IDEs.

    Args:
        text: GFL source code as a string.
        use_grammar: If True, use grammar-based parser. If False, use YAML parser
                    with basic error wrapping.
        filename: Source filename for error reporting.

    Returns:
        EnhancedValidationResult with detailed parsing information including:
        - AST if parsing succeeded
        - Detailed error information with locations
        - Suggested fixes for common issues

    Raises:
        DependencyMissingError: If grammar parsing is requested but the grammar
            parser dependency is not installed.

    Example:
        >>> result = parse_enhanced('''
        ... experiment:
        ...   tool: CRISPR_cas9
        ...   invalid_syntax here
        ... ''')
        >>> if not result.is_valid:
        ...     for error in result.syntax_errors:
        ...         print(f"{error.location}: {error.message}")
        ...         for fix in error.suggested_fixes:
        ...             print(f"  Suggestion: {fix.description}")
    """
    with get_monitor().time_operation("api_parse_enhanced"):
        if use_grammar:
            if not HAS_GRAMMAR_PARSER:
                raise _missing_dependency("The GFL grammar parser", _GRAMMAR_INSTALL_HINT)
            return parse_gfl_grammar(text, filename)
        else:
            # Fallback to YAML parser with basic error wrapping
            try:
                ast = _parser.parse_gfl(text)
                result = EnhancedValidationResult(file_path=filename)
                # Add the AST as an attribute instead of constructor param
                result.ast = ast
                return result

            except Exception as e:
                error = EnhancedValidationError(
                    message=str(e),
                    code="YAML_PARSE_ERROR",
                    severity=ErrorSeverity.ERROR,
                    category=ErrorCategory.SYNTAX,
                )
                result = EnhancedValidationResult(file_path=filename)
                result.errors = [error]
                return result


# Enhanced inference convenience functions


def infer_enhanced(ast: dict[str, Any], model_name: str = "heuristic", explain: bool = True) -> dict[str, Any]:
    """Enhanced inference using advanced ML models.

    Convenience function for enhanced inference without requiring a model instance.

    Args:
        ast: Dictionary AST from parse()
        model_name: Model to use ("heuristic", "genomic_classification",
                   "protein_generation", "multimodal")
        explain: Include detailed explanations

    Returns:
        Dictionary with enhanced inference results

    Example:
        >>> ast = parse('experiment:\\n  tool: CRISPR_cas9')
        >>> result = infer_enhanced(ast, "genomic_classification")
        >>> print(result['explanation'])
    """
    try:
        from geneforgelang.core.enhanced_inference_engine import get_inference_engine
        from geneforgelang.core.inference import InferenceEngine
        from geneforgelang.models.dummy import DummyGeneModel

        # Create temporary engine to extract features
        temp_engine = InferenceEngine(DummyGeneModel())
        features = temp_engine._extract_features(ast)

        # Use enhanced inference
        enhanced_engine = get_inference_engine()
        result = enhanced_engine.predict(model_name, features, explain=explain)

        return {
            "label": str(result.prediction),
            "confidence": result.confidence,
            "explanation": result.explanation,
            "enhanced_result": result.to_dict(),
            "features_used": features,
            "model_used": model_name,
        }

    except ImportError as exc:
        raise DependencyMissingError(
            "The enhanced inference engine is not available in this installation. "
            "Install the inference extras or ensure "
            "``geneforgelang.core.enhanced_inference_engine`` is importable."
        ) from exc


def compare_inference_models(ast: dict[str, Any], model_names: list[str] | None = None) -> dict[str, Any]:
    """Compare predictions across multiple inference models.

    Args:
        ast: Dictionary AST from parse()
        model_names: List of model names to compare. If None, uses all available.

    Returns:
        Dictionary with comparison results for each model

    Example:
        >>> ast = parse('experiment:\\n  tool: CRISPR_cas9')
        >>> results = compare_inference_models(ast)
        >>> for model, result in results['comparisons'].items():
        ...     print(f"{model}: {result['prediction']} ({result['confidence']:.2%})")
    """
    try:
        from geneforgelang.core.enhanced_inference_engine import get_inference_engine
        from geneforgelang.core.inference import InferenceEngine
        from geneforgelang.models.dummy import DummyGeneModel

        # Extract features
        temp_engine = InferenceEngine(DummyGeneModel())
        features = temp_engine._extract_features(ast)

        # Compare models
        enhanced_engine = get_inference_engine()
        results = enhanced_engine.compare_models(features, model_names)

        return {
            "comparisons": {k: v.to_dict() for k, v in results.items()},
            "features_used": features,
            "available_models": enhanced_engine.list_models(),
        }

    except ImportError as exc:
        raise DependencyMissingError(
            "The enhanced inference engine is not available in this installation. "
            "Install the inference extras or ensure "
            "``geneforgelang.core.enhanced_inference_engine`` is importable."
        ) from exc


def execute(
    ast: dict[str, Any],
    registry: PluginRegistry = None,
    validate_first: bool = True,
    allow_simulated: bool = False,
) -> dict[str, Any]:
    """Execute a GFL workflow by dispatching to appropriate plugins.

    This function orchestrates the execution of design and optimize blocks
    by finding and invoking the appropriate plugin implementations.

    Args:
        ast: Dictionary AST from parse(). Should contain 'design' and/or 'optimize' blocks.
        registry: Plugin registry to use. If None, uses the default plugin registry.
        validate_first: If True, validate AST and plugin requirements before execution.
        allow_simulated: Every plugin shipped with the library returns simulated or stub
            output. By default a plugin or intermediate result labelled ``simulated`` or
            ``stub`` is refused. Pass True to accept it knowingly; the returned
            dictionary then carries ``provenance`` with kind ``simulated``.

    Returns:
        Dictionary containing execution results:
        - 'design': Results from design block execution (if present)
        - 'optimize': Results from optimize block execution (if present)
        - 'workflow_state': Information about workflow variables and history

    Raises:
        ImportError: If execution engine is not available.
        SimulatedInputError: If a plugin or intermediate result is simulated or stub and
            ``allow_simulated`` is not True.
        ExecutionError: If execution fails due to plugin issues or configuration errors.
        ValueError: If AST is invalid or missing required plugins.

    Example:
        Design block execution:
        >>> ast = parse('''
        ... design:
        ...   entity: ProteinSequence
        ...   model: ProteinVAEGenerator
        ...   objective:
        ...     maximize: stability
        ...   count: 10
        ...   output: designed_proteins
        ... ''')
        >>> result = execute(ast)
        >>> print(f"Generated {result['design']['count']} candidates")
        Generated 10 candidates

        Optimize block execution:
        >>> ast = parse('''
        ... optimize:
        ...   search_space:
        ...     temperature: range(25, 42)
        ...     concentration: range(10, 100)
        ...   strategy:
        ...     name: BayesianOptimization
        ...   objective:
        ...     maximize: efficiency
        ...   budget:
        ...     max_experiments: 20
        ...   run:
        ...       experiment:
        ...         tool: CRISPR_cas9
        ...         params:
        ...           temp: ${temperature}
        ...           conc: ${concentration}
        ... ''')
        >>> result = execute(ast)
        >>> best = result['optimize']['best_parameters']
        >>> print(f"Best parameters: {best}")
        Best parameters: {'temperature': 37.2, 'concentration': 75.5}
    """
    if not HAS_EXECUTION_ENGINE:
        raise _missing_dependency("The GFL execution engine", _EXECUTION_INSTALL_HINT)

    with get_monitor().time_operation("api_execute"):
        if validate_first:
            # Validate AST first
            validation_errors = validate(ast)
            if validation_errors:
                # Handle both list and EnhancedValidationResult types
                if isinstance(validation_errors, EnhancedValidationResult):
                    error_list = validation_errors.to_legacy_format()
                else:
                    error_list = validation_errors
                error_msg = "; ".join(error_list[:3])  # Show first 3 errors
                raise ValueError(f"AST validation failed: {error_msg}")

            # Validate plugin requirements
            plugin_errors = validate_execution_requirements(ast, registry)
            if plugin_errors:
                error_msg = "; ".join(plugin_errors)
                raise ValueError(f"Plugin requirements not met: {error_msg}")

        # Execute workflow
        return execute_gfl_ast(ast, registry, allow_simulated)


def validate_plugins(ast: dict[str, Any]) -> list[str]:
    """Validate that required plugins are available for AST execution.

    Args:
        ast: Dictionary AST from parse()

    Returns:
        List of validation error messages (empty if all plugins available)

    Raises:
        DependencyMissingError: If the execution engine is not installed.

    Example:
        >>> ast = parse('''
        ... design:
        ...   entity: ProteinSequence
        ...   model: NonExistentModel
        ...   count: 10
        ...   output: results
        ... ''')
        >>> errors = validate_plugins(ast)
        >>> if errors:
        ...     print(f"Missing plugins: {errors[0]}")
        Missing plugins: Design model 'NonExistentModel' not available
    """
    if not HAS_EXECUTION_ENGINE:
        raise _missing_dependency("The GFL execution engine", _EXECUTION_INSTALL_HINT)

    return validate_execution_requirements(ast)


def list_available_plugins() -> dict[str, list[str]]:
    """List all available plugins for design and optimize blocks.

    Returns:
        Dictionary with 'generators' and 'optimizers' keys containing
        lists of available plugin names.

    Raises:
        DependencyMissingError: If the execution engine or plugin registry is
            not installed.

    Example:
        >>> plugins = list_available_plugins()
        >>> print(f"Available generators: {plugins['generators']}")
        >>> print(f"Available optimizers: {plugins['optimizers']}")
        Available generators: ['ProteinVAEGenerator', 'MoleculeTransformerGenerator']
        Available optimizers: ['BayesianOptimizer']
    """
    if not HAS_EXECUTION_ENGINE:
        raise _missing_dependency("The GFL execution engine", _EXECUTION_INSTALL_HINT)

    try:
        from geneforgelang.plugins import get_available_generators, get_available_optimizers

        generators = get_available_generators()
        optimizers = get_available_optimizers()

        return {
            "generators": list(generators.keys()),
            "optimizers": list(optimizers.keys()),
        }
    except ImportError as exc:  # pragma: no cover - depends on install extras
        raise _missing_dependency("The GFL plugin registry", _EXECUTION_INSTALL_HINT) from exc


def get_api_info() -> dict[str, Any]:
    """Get information about the GFL API and available features.

    Returns:
        Dictionary containing API version, available features, and system info.
    """
    info = {
        "api_version": CONTRACT_VERSION,
        "gfl_version": GRAMMAR_VERSION,
        "features": {
            "basic_parsing": True,
            "grammar_parsing": HAS_GRAMMAR_PARSER,
            "enhanced_inference": True,
            "model_comparison": True,
            "workflow_execution": HAS_EXECUTION_ENGINE,
            "plugin_system": HAS_EXECUTION_ENGINE,
        },
        "available_parsers": ["yaml"],
        "inference_models": ["heuristic"],
        "execution_blocks": [],
    }

    if HAS_GRAMMAR_PARSER:
        info["available_parsers"].append("grammar")

    if HAS_EXECUTION_ENGINE:
        info["execution_blocks"] = ["design", "optimize"]

        # Add plugin information
        try:
            plugins = list_available_plugins()
            info["available_plugins"] = plugins
        except Exception:
            info["available_plugins"] = {"generators": [], "optimizers": []}

    try:
        from geneforgelang.core.enhanced_inference_engine import get_inference_engine

        engine = get_inference_engine()
        info["inference_models"] = engine.list_models()
    except ImportError as exc:  # pragma: no cover - optional engine
        logging.debug("Enhanced inference engine unavailable: %s", exc)

    return info


def _require_numpy():
    """Return the NumPy module or fail closed with an actionable error."""
    try:
        import numpy as np
    except ImportError as exc:  # pragma: no cover - depends on install extras
        raise RuntimeError(
            "NumPy is required for structural computations but is not installed. "
            "Install it with `pip install numpy`."
        ) from exc
    return np


def _coordinates_from_structure(structure: Any) -> Any:
    """Extract atomic coordinates from a Biopython structure-like entity.

    Accepts ``Bio.PDB`` entities (``Atom``, ``Residue``, ``Chain``, ``Model``,
    ``Structure``) and returns their Cartesian coordinates as a float64 array of
    shape ``[N, 3]``. Biopython is a hard requirement for this path: when it is
    missing the call fails closed with :class:`DependencyMissingError` instead of
    fabricating coordinates.
    """
    np = _require_numpy()

    try:
        from Bio.PDB import Atom, Chain, Model, Residue, Structure  # type: ignore
    except ImportError as exc:  # pragma: no cover - depends on install extras
        raise DependencyMissingError(
            "Biopython is required to extract coordinates from structure objects. "
            "Install it with `pip install biopython`."
        ) from exc

    points: list[Any] = []

    if isinstance(structure, Atom):
        points.append(structure.get_vector().get_array())
    elif isinstance(structure, (Residue, Chain, Model, Structure)):
        for atom in structure.get_atoms():
            points.append(atom.get_vector().get_array())
    else:
        get_atoms = getattr(structure, "get_atoms", None)
        if callable(get_atoms):
            for atom in get_atoms():
                points.append(atom.get_vector().get_array())

    if not points:
        raise ValueError("No atomic coordinates could be extracted from the supplied structure.")

    return np.asarray(points, dtype=np.float64)


def _as_coordinate_array(coords: Any) -> Any:
    """Coerce *coords* into a float64 ``[N, 3]`` NumPy array.

    Array-likes are converted directly. Structure objects are handled through
    Biopython when available; anything else raises a descriptive error rather
    than returning placeholder data.
    """
    np = _require_numpy()

    try:
        return np.asarray(coords, dtype=np.float64)
    except (TypeError, ValueError):
        pass

    return _coordinates_from_structure(coords)


def compute_pairwise_distances(coords: Any) -> Any:
    """Compute pairwise Euclidean distance matrix for 3D atomic coordinates.

    Uses ``scipy.spatial.distance.cdist`` when SciPy is available and falls back
    to an exact NumPy broadcasting computation otherwise. The diagonal is exactly
    zero (no numerical epsilon is injected into the metric).

    Args:
        coords: Array-like of shape [N, 3] representing 3D spatial points, or a
            Biopython structure entity (``Atom``/``Residue``/``Chain``/``Model``/
            ``Structure``) whose atomic coordinates are used.

    Returns:
        Distance matrix of shape [N, N].
    """
    np = _require_numpy()

    arr = _as_coordinate_array(coords)
    if arr.ndim != 2 or arr.shape[-1] != 3:
        raise ValueError(f"Expected coordinates shape [N, 3], got {arr.shape}")

    try:
        from scipy.spatial.distance import cdist
    except ImportError:
        cdist = None

    if cdist is not None:
        return cdist(arr, arr, metric="euclidean")

    diff = arr[:, np.newaxis, :] - arr[np.newaxis, :, :]
    return np.sqrt(np.einsum("ijk,ijk->ij", diff, diff))


def compute_contact_map(coords: Any, threshold: float = 8.0) -> Any:
    """Compute binary residue contact map at given distance threshold (e.g. 8.0 Angstroms).

    Args:
        coords: C-alpha coordinates of shape [N, 3], or a Biopython structure
            entity whose atomic coordinates are used.
        threshold: Distance threshold in Angstroms (default: 8.0).

    Returns:
        Binary contact map of shape [N, N] where True indicates contact.
    """
    np = _require_numpy()

    if not np.isfinite(threshold) or threshold <= 0.0:
        raise ValueError(f"Contact threshold must be a positive finite value, got {threshold!r}")

    # Compute pairwise distances
    distances = compute_pairwise_distances(coords)

    # Create binary contact map
    contact_map = distances <= threshold

    return contact_map
