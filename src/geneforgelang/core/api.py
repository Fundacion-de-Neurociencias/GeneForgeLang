"""GeneForgeLang Public API.

This module exposes a small, stable interface intended for consumption by
third-party applications. Internals (lexer, parser variants, demos) may evolve
without breaking this layer.

The API is fail-closed: whenever an optional engine or third-party package is
required for an operation and it is not installed, a ``DependencyMissingError``
(a subclass of both ``ImportError`` and ``RuntimeError``) is raised instead of
returning placeholder or simulated values.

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

import importlib
import json
import logging
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Callable, Mapping, Union, cast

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

try:  # Re-export the canonical exception when the core package provides it.
    from geneforgelang.core.errors import DependencyMissingError
except ImportError:  # pragma: no cover - defensive fallback definition

    class DependencyMissingError(ImportError, RuntimeError):
        """Raised when an optional external engine or package is unavailable.

        Subclasses ``ImportError`` so existing ``except ImportError`` handlers
        keep working, and ``RuntimeError`` so the failure is never mistaken for
        a benign "module not found" condition.
        """


# ---------------------------------------------------------------------------
# Optional execution engine
# ---------------------------------------------------------------------------

_EXECUTION_MISSING_MESSAGE = (
    "The GFL execution engine (geneforgelang.core.execution) is not available. "
    "Install the optional execution extras to enable execute()/check_execution_requirements()."
)

try:
    from geneforgelang.core.execution import (
        ExecutionError,
        GFLExecutionEngine,
        execute_gfl_ast,
        validate_execution_requirements,
    )

    HAS_EXECUTION_ENGINE = True
    _EXECUTION_IMPORT_ERROR: ImportError | None = None
except ImportError as _exc:  # pragma: no cover - depends on optional extras
    HAS_EXECUTION_ENGINE = False
    _EXECUTION_IMPORT_ERROR = _exc
    execute_gfl_ast = None  # type: ignore[assignment]
    validate_execution_requirements = None  # type: ignore[assignment]
    ExecutionError = None  # type: ignore[assignment,misc]
    GFLExecutionEngine = None  # type: ignore[assignment,misc]


# ---------------------------------------------------------------------------
# Optional grammar parser (PLY based)
# ---------------------------------------------------------------------------

_GRAMMAR_MISSING_MESSAGE = (
    "The PLY-based grammar parser (geneforgelang.utils.grammar_parser) is not "
    "available. Install the grammar extras (`pip install ply`) to use "
    "parse(..., use_grammar=True)."
)


class GFLSyntaxError(SyntaxError):
    """Fallback syntax error raised when the grammar parser is unavailable."""


try:
    from geneforgelang.utils.grammar_parser import (
        GFLSyntaxError as _GrammarSyntaxError,
        parse_gfl_grammar as _parse_gfl_grammar,
    )

    HAS_GRAMMAR_PARSER = True
    _GRAMMAR_IMPORT_ERROR: ImportError | None = None
    GFLSyntaxError = _GrammarSyntaxError  # type: ignore[misc,assignment]
except ImportError as _exc:  # pragma: no cover - depends on optional extras
    HAS_GRAMMAR_PARSER = False
    _GRAMMAR_IMPORT_ERROR = _exc
    _parse_gfl_grammar = None  # type: ignore[assignment]


# ---------------------------------------------------------------------------
# Plugin auto-registration
# ---------------------------------------------------------------------------


def _auto_register_example_plugins() -> None:
    """Import bundled example plugins so their registration side effects run.

    Only a missing *module* is tolerated; any error raised while a plugin module
    is being imported is propagated so broken plugins fail loudly.
    """
    try:
        importlib.import_module("geneforgelang.plugins.example_plugins")
    except ModuleNotFoundError as exc:
        if exc.name and not str(exc.name).startswith("geneforgelang"):
            # A third-party dependency of the plugin package is missing.
            raise DependencyMissingError(
                f"Bundled example plugins require '{exc.name}' which is not installed."
            ) from exc
        logging.debug("No bundled example plugin module found; skipping auto-registration.")


def get_plugin_registry() -> PluginRegistry:
    """Return the process-wide :class:`PluginRegistry` instance."""
    factory = getattr(PluginRegistry, "instance", None) or getattr(
        PluginRegistry, "get_instance", None
    )
    if callable(factory):
        return cast(PluginRegistry, factory())
    raise RuntimeError(
        "PluginRegistry does not expose an 'instance'/'get_instance' accessor; "
        "cannot resolve the shared registry."
    )


_auto_register_example_plugins()


# ---------------------------------------------------------------------------
# Contract / metadata helpers
# ---------------------------------------------------------------------------


def contract_versions() -> dict[str, str]:
    """Return the public contract and grammar versions implemented by this API."""
    return {"contract": str(CONTRACT_VERSION), "grammar": str(GRAMMAR_VERSION)}


def get_default_rules() -> Any:
    """Return the default probabilistic rule set used by the inference layer."""
    return default_rules


# ---------------------------------------------------------------------------
# Parsing
# ---------------------------------------------------------------------------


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
        DependencyMissingError: If grammar parsing is requested but PLY is missing.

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
            if not HAS_GRAMMAR_PARSER or _parse_gfl_grammar is None:
                raise DependencyMissingError(_GRAMMAR_MISSING_MESSAGE) from _GRAMMAR_IMPORT_ERROR

            parse_result = _parse_gfl_grammar(text, filename)

            if not parse_result.is_valid:
                # Convert enhanced errors to a simple exception for API compatibility.
                error_messages: list[str] = []
                for error in list(parse_result.syntax_errors) + list(parse_result.semantic_errors):
                    location = getattr(error, "location", None)
                    message = getattr(error, "message", str(error))
                    error_messages.append(f"{location}: {message}" if location else message)

                raise GFLSyntaxError("\n".join(error_messages))

            ast = parse_result.ast
            if ast is None:
                return {}
            if not isinstance(ast, Mapping):
                raise RuntimeError(
                    f"Grammar parser returned a non-mapping AST of type {type(ast).__name__!r}."
                )
            return cast(dict[str, Any], dict(ast))

        # parse_gfl raises yaml.YAMLError on parsing errors.
        result = _parser.parse_gfl(text)
        if result is None:
            return {}
        if not isinstance(result, Mapping):
            raise RuntimeError(
                f"YAML parser returned a non-mapping AST of type {type(result).__name__!r}."
            )
        return cast(dict[str, Any], dict(result))


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------


@cached(cache_name="schema_validation", ttl=600.0, max_size=500)
def validate(
    ast: dict[str, Any], enhanced: bool = False
) -> Union[list[str], EnhancedValidationResult]:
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


# ---------------------------------------------------------------------------
# Execution
# ---------------------------------------------------------------------------


def execute(ast: dict[str, Any], **kwargs: Any) -> Any:
    """Execute a parsed GFL AST with the optional execution engine.

    Raises:
        DependencyMissingError: If the execution engine is not installed.
    """
    if not HAS_EXECUTION_ENGINE or execute_gfl_ast is None:
        raise DependencyMissingError(_EXECUTION_MISSING_MESSAGE) from _EXECUTION_IMPORT_ERROR
    return cast(Callable[..., Any], execute_gfl_ast)(ast, **kwargs)


def check_execution_requirements(ast: dict[str, Any]) -> Any:
    """Validate that all runtime requirements for ``ast`` are satisfied.

    Raises:
        DependencyMissingError: If the execution engine is not installed.
    """
    if not HAS_EXECUTION_ENGINE or validate_execution_requirements is None:
        raise DependencyMissingError(_EXECUTION_MISSING_MESSAGE) from _EXECUTION_IMPORT_ERROR
    return cast(Callable[..., Any], validate_execution_requirements)(ast)


# ---------------------------------------------------------------------------
# Inference
# ---------------------------------------------------------------------------

_LABEL_KEYS = ("label", "prediction", "predicted_class", "class", "outcome", "result")
_CONFIDENCE_KEYS = ("confidence", "probability", "prob", "score")
_PROBABILITY_KEYS = ("probabilities", "probability_map", "probs", "class_probabilities")
_EXPLANATION_KEYS = ("explanation", "reason", "rationale", "description", "summary")

#: Number of extracted features echoed into the generated explanation string.
_FEATURE_PREVIEW = 8


def _extract_features(engine: Any, ast: dict[str, Any]) -> dict[str, Any]:
    """Extract a feature mapping from the AST using the inference engine."""
    for attr in ("extract_features", "_extract_features"):
        extractor = getattr(engine, attr, None)
        if callable(extractor):
            features = extractor(ast)
            if not isinstance(features, Mapping):
                raise RuntimeError(
                    f"InferenceEngine.{attr}() returned {type(features).__name__!r}, "
                    "expected a mapping of features."
                )
            return dict(features)
    raise RuntimeError(
        f"{type(engine).__name__} does not expose a feature extraction method "
        "('extract_features' or '_extract_features')."
    )


def _call_predict(model: Any, features: dict[str, Any]) -> Any:
    """Invoke ``model.predict(features)`` with an explicit capability check."""
    predict = getattr(model, "predict", None)
    if not callable(predict):
        raise AttributeError(
            f"{type(model).__name__} does not implement a callable predict() method."
        )
    return predict(features)


def _as_confidence(value: Any) -> float | None:
    """Coerce a model-reported confidence to float, or None when unavailable."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        confidence = float(value)
        if confidence != confidence:  # NaN
            return None
        return confidence
    return None


def _first_present(mapping: Mapping[str, Any], keys: tuple[str, ...]) -> Any:
    for key in keys:
        if key in mapping:
            return mapping[key]
    return None


def _describe_prediction(
    model_name: str,
    label: str,
    confidence: float | None,
    features: Mapping[str, Any],
) -> str:
    """Build a factual explanation from the actual model inputs/outputs."""
    parts = [f"model={model_name}", f"label={label}"]
    if confidence is not None:
        parts.append(f"confidence={confidence:.4f}")
    if features:
        items = sorted(((str(k), v) for k, v in features.items()), key=lambda kv: kv[0])
        preview = ", ".join(f"{k}={v}" for k, v in items[:_FEATURE_PREVIEW])
        parts.append(f"features[{len(items)}]: {preview}")
    return "; ".join(parts)


def _normalize_prediction(
    raw: Any,
    features: Mapping[str, Any],
    model_name: str,
    explain: bool,
) -> dict[str, Any]:
    """Normalise heterogeneous model outputs into the documented API shape.

    ``confidence`` is ``None`` when the model does not report one; no value is
    ever invented to fill the gap.
    """
    label: Any = None
    confidence: float | None = None
    explanation: Any = None

    if isinstance(raw, Mapping):
        label = _first_present(raw, _LABEL_KEYS)
        confidence = _as_confidence(_first_present(raw, _CONFIDENCE_KEYS))
        explanation = _first_present(raw, _EXPLANATION_KEYS)
        probabilities = _first_present(raw, _PROBABILITY_KEYS)
        if confidence is None and isinstance(probabilities, Mapping):
            values = [_as_confidence(v) for v in probabilities.values()]
            values = [v for v in values if v is not None]
            if values:
                confidence = max(values)
    elif isinstance(raw, (tuple, list)) and len(raw) == 2:
        label, confidence = raw[0], _as_confidence(raw[1])
    else:
        label = raw

    if label is None:
        raise ValueError(
            "Model prediction did not include a label/prediction field; "
            f"received {type(raw).__name__!r}."
        )

    if explanation is None and explain:
        explanation = _describe_prediction(model_name, str(label), confidence, features)

    return {
        "label": str(label),
        "confidence": confidence,
        "explanation": str(explanation) if explanation is not None else "",
    }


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
        - 'confidence': Confidence score (0.0-1.0) or None when the model does
          not report one (never synthesised)
        - 'explanation': Human-readable explanation (optional)

        Enhanced mode may include additional fields:
        - 'enhanced_result': Detailed InferenceResult object
        - 'features_used': Feature mapping handed to the model
        - 'model_used': Model identifier

    Raises:
        AttributeError: If model doesn't have a predict() method.
        TypeError: If ``ast`` is not a mapping.
        ValueError: If the model output cannot be interpreted as a prediction.
        RuntimeError: If features cannot be extracted from the AST.

    Example:
        Legacy inference:
        >>> from gfl.models.dummy import DummyGeneModel
        >>> model = DummyGeneModel()
        >>> ast = parse('experiment:\\n  tool: CRISPR_cas9\\n  type: gene_editing')
        >>> result = infer(model, ast)
        >>> print(f"Prediction: {result['label']} (confidence: {result['confidence']})")

        Enhanced inference:
        >>> result = infer(model, ast, enhanced=True, model_name="heuristic")
        >>> print(f"Enhanced: {result['enhanced_result']['explanation']}")
    """
    with get_monitor().time_operation("api_infer"):
        if not isinstance(ast, Mapping):
            raise TypeError(
                f"ast must be a mapping produced by parse(), got {type(ast).__name__!r}."
            )

        engine = _InferenceEngine(model)
        resolved_name = model_name or type(model).__name__

        # Try enhanced inference if requested.
        if enhanced:
            try:
                # Imported here to avoid circular imports.
                from geneforgelang.core.enhanced_inference_engine import get_inference_engine

                enhanced_engine = get_inference_engine()
                features = _extract_features(engine, ast)
                enhanced_model_name = model_name or "heuristic"
                enhanced_result = enhanced_engine.predict(
                    enhanced_model_name, features, explain=explain
                )

                return {
                    "label": str(enhanced_result.prediction),
                    "confidence": _as_confidence(
                        getattr(enhanced_result, "confidence", None)
                    ),
                    "explanation": str(getattr(enhanced_result, "explanation", "") or ""),
                    "enhanced_result": enhanced_result.to_dict(),
                    "features_used": features,
                    "model_used": enhanced_model_name,
                }
            except Exception as exc:  # noqa: BLE001 - fall back to the real legacy path
                logging.warning(
                    "Enhanced inference failed, using legacy inference: %s", exc, exc_info=True
                )

        # Legacy inference path: real model invocation, no simulated values.
        features = _extract_features(engine, ast)
        raw_prediction = _call_predict(model, features)
        result = _normalize_prediction(raw_prediction, features, resolved_name, explain)
        result["features_used"] = features
        result["model_used"] = resolved_name
        return result


# ---------------------------------------------------------------------------
# External reference-data helpers (Ensembl / ClinVar / gnomAD / Biopython)
# ---------------------------------------------------------------------------

_ENSEMBL_REST = "https://rest.ensembl.org"
_NCBI_EUTILS = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"
_GNOMAD_GRAPHQL = "https://gnomad.broadinstitute.org/api"

#: HTTP timeout in seconds (network configuration, not a scientific constant).
_HTTP_TIMEOUT = 30.0
_USER_AGENT = "geneforgelang-public-api"

_GNOMAD_VARIANT_QUERY = """
query VariantFrequencies($variantId: String!, $dataset: DatasetId!) {
  variant(variantId: $variantId, dataset: $dataset) {
    variantId
    genome { af ac an }
    exome { af ac an }
  }
}
"""


def _require_module(module_name: str, distribution: str | None = None) -> Any:
    """Import ``module_name`` or raise :class:`DependencyMissingError`."""
    try:
        return importlib.import_module(module_name)
    except ImportError as exc:  # pragma: no cover - depends on environment
        raise DependencyMissingError(
            f"'{module_name}' is required for this operation but is not installed. "
            f"Install it with: pip install {distribution or module_name}"
        ) from exc


def _request_json(
    url: str,
    *,
    params: Mapping[str, Any] | None = None,
    payload: Mapping[str, Any] | None = None,
    timeout: float = _HTTP_TIMEOUT,
) -> Any:
    """Perform an HTTP request and decode the JSON response, failing loudly."""
    headers = {"Accept": "application/json", "User-Agent": _USER_AGENT}

    if payload is not None:
        request = urllib.request.Request(
            url,
            data=json.dumps(dict(payload)).encode("utf-8"),
            headers={**headers, "Content-Type": "application/json"},
            method="POST",
        )
    else:
        query = urllib.parse.urlencode(
            {k: v for k, v in (params or {}).items() if v is not None}
        )
        full_url = f"{url}?{query}" if query else url
        request = urllib.request.Request(full_url, headers=headers, method="GET")

    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            body = response.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:500]
        raise RuntimeError(f"HTTP {exc.code} error from {url}: {detail}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"Network error contacting {url}: {exc.reason}") from exc

    try:
        return json.loads(body)
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"Non-JSON response from {url}: {body[:200]!r}") from exc


def lookup_gene(symbol: str, species: str = "homo_sapiens") -> dict[str, Any]:
    """Resolve a gene symbol to Ensembl gene metadata via the Ensembl REST API.

    Args:
        symbol: Gene symbol or stable Ensembl identifier (e.g. ``"TP53"``).
        species: Species name used by Ensembl (default: human).

    Returns:
        The decoded Ensembl lookup record for the gene.

    Raises:
        ValueError: If ``symbol`` is empty.
        RuntimeError: If Ensembl returns no record or an unusable payload.
    """
    if not symbol or not symbol.strip():
        raise ValueError("symbol must be a non-empty gene symbol or identifier")

    path = (
        f"{_ENSEMBL_REST}/lookup/symbol/"
        f"{urllib.parse.quote(species.strip(), safe='')}/"
        f"{urllib.parse.quote(symbol.strip(), safe='')}"
    )
    data = _request_json(path)
    if not isinstance(data, Mapping) or "id" not in data:
        raise RuntimeError(f"Ensembl returned no gene record for {symbol!r} in {species!r}.")
    return dict(data)


def fetch_gene_sequence(gene_id: str, sequence_type: str = "cdna") -> Any:
    """Fetch a nucleotide sequence from Ensembl and return a ``Bio.Seq.Seq``.

    Requires Biopython; raises :class:`DependencyMissingError` when absent.
    """
    seq_module = _require_module("Bio.Seq", "biopython")
    if not gene_id or not gene_id.strip():
        raise ValueError("gene_id must be a non-empty Ensembl gene/transcript identifier")

    data = _request_json(
        f"{_ENSEMBL_REST}/sequence/id/{urllib.parse.quote(gene_id.strip(), safe='')}",
        params={"type": sequence_type},
    )
    record = data[0] if isinstance(data, list) and data else data
    if not isinstance(record, Mapping) or "seq" not in record:
        raise RuntimeError(
            f"Ensembl returned no '{sequence_type}' sequence for {gene_id!r}."
        )
    return seq_module.Seq(str(record["seq"]), identifier=str(record.get("id", gene_id)))


def search_clinvar(term: str, max_results: int = 20) -> list[dict[str, Any]]:
    """Search ClinVar through the NCBI E-utilities (esearch + esummary).

    Args:
        term: ClinVar search term (e.g. ``"BRCA1[gene]"`` or a variant name).
        max_results: Maximum number of records to retrieve.

    Returns:
        A list of ClinVar summary records (empty when nothing matches).
    """
    if not term or not term.strip():
        raise ValueError("term must be a non-empty ClinVar search term")
    if max_results <= 0:
        raise ValueError("max_results must be a positive integer")

    search = _request_json(
        f"{_NCBI_EUTILS}/esearch.fcgi",
        params={
            "db": "clinvar",
            "term": term.strip(),
            "retmax": int(max_results),
            "retmode": "json",
        },
    )
    id_list = (search.get("esearchresult") or {}).get("idlist") or []
    if not id_list:
        return []

    summary = _request_json(
        f"{_NCBI_EUTILS}/esummary.fcgi",
        params={"db": "clinvar", "id": ",".join(id_list), "retmode": "json"},
    )
    result = summary.get("result") or {}
    return [dict(result[uid]) for uid in result.get("uidlist", []) if uid in result]


def fetch_gnomad_allele_frequency(
    variant_id: str, dataset: str = "gnomad_r2_1"
) -> dict[str, Any]:
    """Query the gnomAD GraphQL API for allele counts/frequencies of a variant.

    Args:
        variant_id: gnomAD-style variant identifier, e.g. ``"17-7577120-TC-T"``.
        dataset: gnomAD dataset identifier (``gnomad_r2_1``, ``gnomad_r3``, ...).

    Returns:
        The decoded ``variant`` object from the gnomAD API.

    Raises:
        RuntimeError: If the API reports errors or the variant is absent.
    """
    if not variant_id or not variant_id.strip():
        raise ValueError("variant_id must be a non-empty gnomAD variant identifier")

    data = _request_json(
        _GNOMAD_GRAPHQL,
        payload={
            "query": _GNOMAD_VARIANT_QUERY,
            "variables": {"variantId": variant_id.strip(), "dataset": dataset},
        },
    )

    errors = data.get("errors") if isinstance(data, Mapping) else None
    if errors:
        messages = "; ".join(str(e.get("message", e)) for e in errors)
        raise RuntimeError(f"gnomAD API errors for {variant_id!r}: {messages}")

    payload = data.get("data") if isinstance(data, Mapping) else None
    variant = (payload or {}).get("variant")
    if variant is None:
        raise RuntimeError(
            f"gnomAD has no record for variant {variant_id!r} in dataset {dataset!r}."
        )
    return dict(variant)


def analyze_sequence(sequence: str, identifier: str | None = None) -> dict[str, Any]:
    """Compute nucleotide sequence statistics with Biopython.

    All values are computed by Biopython from the supplied sequence; nothing is
    assumed or hardcoded.

    Raises:
        DependencyMissingError: If Biopython is not installed.
        ValueError: If the sequence is empty.
    """
    if not sequence:
        raise ValueError("sequence must be a non-empty nucleotide string")

    seq_module = _require_module("Bio.Seq", "biopython")
    seq_utils = _require_module("Bio.SeqUtils", "biopython")

    seq = seq_module.Seq(sequence)
    gc_fraction = getattr(seq_utils, "gc_fraction", None) or seq_utils.GC

    return {
        "identifier": identifier or "",
        "length": len(seq),
        "alphabet": str(seq.alphabet),
        "gc_fraction": float(gc_fraction(seq)),
        "molecular_weight": float(seq_utils.molecular_weight(seq)),
    }


def analyze_protein_sequence(sequence: str, identifier: str | None = None) -> dict[str, Any]:
    """Compute protein sequence statistics with Biopython's ProteinAnalysis.

    Raises:
        DependencyMissingError: If Biopython is not installed.
        ValueError: If the sequence is empty.
    """
    if not sequence:
        raise ValueError("sequence must be a non-empty protein string")

    prot_param = _require_module("Bio.SeqUtils.ProtParam", "biopython")
    analysis = prot_param.ProteinAnalysis(sequence)

    return {
        "identifier": identifier or "",
        "length": int(analysis.length),
        "molecular_weight": float(analysis.molecular_weight()),
        "aromaticity": float(analysis.aromaticity()),
        "instability_index": float(analysis.instability_index()),
        "gravy": float(analysis.gravy()),
        "amino_acid_content": dict(analysis.amino_acids()),
    }


__all__ = [
    "CONTRACT_VERSION",
    "GRAMMAR_VERSION",
    "DependencyMissingError",
    "EnhancedValidationError",
    "EnhancedValidationResult",
    "ErrorCategory",
    "ErrorSeverity",
    "GFLSyntaxError",
    "HAS_EXECUTION_ENGINE",
    "HAS_GRAMMAR_PARSER",
    "analyze_protein_sequence",
    "analyze_sequence",
    "check_execution_requirements",
    "contract_versions",
    "execute",
    "fetch_gnomad_allele_frequency",
    "fetch_gene_sequence",
    "get_default_rules",
    "get_plugin_registry",
    "infer",
    "lookup_gene",
    "parse",
    "search_clinvar",
    "validate",
]
