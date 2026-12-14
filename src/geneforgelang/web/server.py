"""FastAPI REST API Server for GeneForgeLang Workflows.

This module provides a comprehensive REST API for GFL parsing, validation,
inference, and workflow management with:

- RESTful endpoints for all GFL operations
- Real genomic data lookups (ClinVar / gnomAD / Ensembl REST)
- Real sequence analysis through Biopython
- Enhanced error handling and validation
- Security best practices and rate limiting
- OpenAPI documentation and schema generation
- Integration with the enhanced inference engine
- Asynchronous processing support

Design rule: this module never fabricates scientific results.  When a required
engine or external data source is unavailable the corresponding endpoint fails
closed with :class:`DependencyMissingError` (HTTP 503) or an explicit upstream
error, instead of returning simulated values.
"""

from __future__ import annotations

import asyncio
import dataclasses
import importlib
import inspect
import io
import json
import logging
import math
import os
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Any, Callable, Iterable, Mapping, Sequence

import uvicorn
from fastapi import BackgroundTasks, FastAPI, File, HTTPException, Query, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
)
logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Service metadata / configuration (operational settings, not scientific data)
# ---------------------------------------------------------------------------
SERVICE_NAME = "GeneForgeLang API Server"
SERVICE_VERSION = "1.0.0"

HTTP_TIMEOUT_SECONDS = float(os.getenv("GFL_API_HTTP_TIMEOUT", "20"))
RATE_LIMIT_SPEC = os.getenv("GFL_API_RATE_LIMIT", "100/minute")
MAX_UPLOAD_BYTES = int(os.getenv("GFL_API_MAX_UPLOAD_BYTES", str(5 * 1024 * 1024)))
MAX_VEP_NOTATIONS = int(os.getenv("GFL_API_MAX_VEP_NOTATIONS", "200"))

# External, publicly documented endpoints (overridable for mirrors/proxies).
NCBI_ESEARCH_URL = os.getenv("NCBI_ESEARCH_URL", "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esearch.fcgi")
NCBI_ESUMMARY_URL = os.getenv("NCBI_ESUMMARY_URL", "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/esummary.fcgi")
NCBI_API_KEY = os.getenv("NCBI_API_KEY") or None
NCBI_TOOL = os.getenv("NCBI_TOOL") or SERVICE_NAME.split()[0].lower()
NCBI_EMAIL = os.getenv("NCBI_EMAIL") or None

GNOMAD_GRAPHQL_URL = os.getenv("GNOMAD_GRAPHQL_URL", "https://gnomad.broadinstitute.org/api")
GNOMAD_DATASET = os.getenv("GNOMAD_DATASET", "gnomad_r4")
GNOMAD_VARIANT_QUERY = os.getenv(
    "GNOMAD_VARIANT_QUERY",
    """query VariantFrequency($variantId: String!, $dataset: VariantDataset!) {
  variant(variantId: $variantId, dataset: $dataset) {
    variantId
    selectedTranscript {
      gene {
        gnomadId
        symbol
      }
    }
    genome {
      af
    }
    exome {
      af
    }
  }
}""",
)

ENSEMBL_REST_URL = os.getenv("ENSEMBL_REST_URL", "https://rest.ensembl.org")
ENSEMBL_DEFAULT_SPECIES = os.getenv("ENSEMBL_DEFAULT_SPECIES", "human")

_DEFAULT_HEADERS = {
    "User-Agent": f"{SERVICE_NAME}/{SERVICE_VERSION}",
    "Accept": "application/json",
}


# ---------------------------------------------------------------------------
# Fail-closed dependency errors
# ---------------------------------------------------------------------------
class DependencyMissingError(RuntimeError):
    """Raised when a required optional engine or data source is unavailable."""


# ---------------------------------------------------------------------------
# Optional dependency: GFL core API
# ---------------------------------------------------------------------------
HAS_GFL_API = False
_GFL_IMPORT_ERROR: str | None = None
gfl_api: Any = None
parse: Any = None
validate: Any = None
infer_enhanced: Any = None
compare_inference_models: Any = None
get_api_info: Any = None
get_inference_engine: Any = None
create_genomic_classification_model: Any = None
create_multimodal_genomic_model: Any = None

try:  # pragma: no cover - depends on installation
    import gfl.api as gfl_api  # type: ignore

    from gfl.api import (  # type: ignore
        compare_inference_models,
        get_api_info,
        infer_enhanced,
        parse,
        validate,
    )
    from gfl.enhanced_inference_engine import get_inference_engine  # type: ignore
    from gfl.models.advanced_models import (  # type: ignore
        create_genomic_classification_model,
        create_multimodal_genomic_model,
    )

    HAS_GFL_API = True
except ImportError as exc:  # pragma: no cover - depends on installation
    _GFL_IMPORT_ERROR = str(exc)
    logger.warning("GFL API not available: %s", exc)


def require_gfl_api() -> None:
    """Fail closed when the GFL core API is not importable."""
    if not HAS_GFL_API or gfl_api is None:
        raise DependencyMissingError(
            "GeneForgeLang core API (gfl.api) is not available in this installation; "
            f"import error: {_GFL_IMPORT_ERROR!r}"
        )


# ---------------------------------------------------------------------------
# Optional dependency: rate limiting
# ---------------------------------------------------------------------------
HAS_RATE_LIMITING = False
Limiter: Any = None
RateLimitExceeded: Any = None
_rate_limit_exceeded_handler: Any = None
get_remote_address: Any = None

try:  # pragma: no cover - depends on installation
    from slowapi import Limiter, _rate_limit_exceeded_handler  # type: ignore
    from slowapi.errors import RateLimitExceeded  # type: ignore
    from slowapi.util import get_remote_address  # type: ignore

    HAS_RATE_LIMITING = True
except ImportError:  # pragma: no cover - depends on installation
    logger.info("slowapi not installed; rate limiting disabled")


# ---------------------------------------------------------------------------
# Optional dependency: HTTP client
# ---------------------------------------------------------------------------
HTTPX_AVAILABLE = False
httpx: Any = None

try:  # pragma: no cover - depends on installation
    import httpx  # type: ignore

    HTTPX_AVAILABLE = True
except ImportError:  # pragma: no cover - depends on installation
    logger.info("httpx not installed; falling back to urllib.request for HTTP calls")


# ---------------------------------------------------------------------------
# Optional dependency: Biopython
# ---------------------------------------------------------------------------
HAS_BIOPYTHON = False
_BIOPYTHON_IMPORT_ERROR: str | None = None
SeqIO: Any = None
IUPACData: Any = None
Seq: Any = None
gc_fraction: Any = None
molecular_weight: Any = None
ProtParam: Any = None
crear: Any = None

try:  # pragma: no cover - depends on installation
    from Bio import SeqIO  # type: ignore
    from Bio.Data import IUPACData  # type: ignore
    from Bio.Seq import Seq  # type: ignore
    from Bio.SeqUtils import ProtParam, gc_fraction, molecular_weight  # type: ignore
    from Bio.SeqUtils.CheckSum import crear  # type: ignore

    HAS_BIOPYTHON = True
except ImportError as exc:  # pragma: no cover - depends on installation
    _BIOPYTHON_IMPORT_ERROR = str(exc)
    logger.warning("Biopython not available: %s", exc)


def require_biopython() -> None:
    """Fail closed when Biopython is not importable."""
    if not HAS_BIOPYTHON:
        raise DependencyMissingError(
            "Biopython is required for sequence analysis endpoints; "
            f"import error: {_BIOPYTHON_IMPORT_ERROR!r}"
        )


# ---------------------------------------------------------------------------
# Global state
# ---------------------------------------------------------------------------
inference_engine: Any = None

_STATS_LOCK = threading.Lock()
api_stats: dict[str, Any] = {
    "requests_total": 0,
    "requests_successful": 0,
    "requests_failed": 0,
    "start_time": datetime.now(timezone.utc),
    "endpoints_called": {},
}

limiter: Any = None
if HAS_RATE_LIMITING:
    limiter = Limiter(key_func=get_remote_address)


# ---------------------------------------------------------------------------
# Pydantic request models
# ---------------------------------------------------------------------------
class GFLParseRequest(BaseModel):
    """Request model for GFL parsing."""

    content: str = Field(..., description="GFL source code to parse", min_length=1)
    use_grammar: bool = Field(default=False, description="Use grammar-based parser")
    filename: str = Field(default="<api>", description="Filename for error reporting")


class GFLValidateRequest(BaseModel):
    """Request model for GFL validation."""

    content: str = Field(..., description="GFL source code to validate", min_length=1)
    enhanced: bool = Field(default=True, description="Use enhanced validation")
    filename: str = Field(default="<api>", description="Filename for error reporting")


class GFLInferenceRequest(BaseModel):
    """Request model for GFL inference."""

    content: str = Field(..., description="GFL source code for inference", min_length=1)
    model_name: str = Field(default="heuristic", description="Model to use for inference")
    explain: bool = Field(default=True, description="Include detailed explanations")


class ModelComparisonRequest(BaseModel):
    """Request model for model comparison."""

    content: str = Field(..., description="GFL source code for comparison", min_length=1)
    model_names: list[str] | None = Field(default=None, description="Specific models to compare")


class WorkflowExecutionRequest(BaseModel):
    """Request model for workflow execution."""

    content: str = Field(..., description="GFL workflow to execute", min_length=1)
    parameters: dict[str, Any] = Field(default_factory=dict, description="Execution parameters")
    dry_run: bool = Field(default=True, description="Perform dry run only")


class SequenceAnalysisRequest(BaseModel):
    """Request model for Biopython-backed sequence analysis."""

    sequence: str = Field(..., description="Raw sequence or FASTA document", min_length=1)
    format: str = Field(
        default="auto",
        description="SeqIO format ('auto', 'fasta', 'genbank', 'fastq', ...)",
    )
    translate: bool = Field(default=True, description="Translate nucleotide sequences")
    to_stop: bool = Field(default=True, description="Stop translation at the first stop codon")
    gap: str = Field(default="-", description="Gap character passed to Biopython translation")


class VariantAnnotationRequest(BaseModel):
    """Request model for multi-source variant annotation."""

    query: str = Field(..., description="Variant identifier, accession or HGVS notation", min_length=1)
    sources: list[str] = Field(
        default_factory=lambda: ["clinvar", "gnomad", "ensembl"],
        description="Data sources to query",
    )
    species: str = Field(default=ENSEMBL_DEFAULT_SPECIES, description="Ensembl species")
    gnomad_dataset: str | None = Field(default=None, description="gnomAD dataset identifier")


# ---------------------------------------------------------------------------
# Pydantic response models
# ---------------------------------------------------------------------------
class APIResponse(BaseModel):
    """Base API response model."""

    success: bool
    message: str
    data: Any | None = None
    timestamp: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    execution_time_ms: float | None = None


class ParseResponse(APIResponse):
    """Response model for parsing operations."""

    ast: dict[str, Any] | None = None


class ValidationResponse(APIResponse):
    """Response model for validation operations."""

    is_valid: bool
    errors: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class InferenceResponse(APIResponse):
    """Response model for inference operations."""

    prediction: Any
    confidence: float
    explanation: str
    model_used: str
    features_used: dict[str, Any] | None = None


class ModelInfo(BaseModel):
    """Model information response."""

    name: str
    type: str
    loaded: bool
    description: str | None = None


class APIStats(BaseModel):
    """API statistics response."""

    requests_total: int
    requests_successful: int
    requests_failed: int
    uptime_seconds: float
    endpoints_called: dict[str, int]


# ---------------------------------------------------------------------------
# Generic helpers
# ---------------------------------------------------------------------------
def _to_jsonable(value: Any, _depth: int = 0) -> Any:
    """Convert arbitrary objects into JSON-serialisable structures."""
    if _depth > 16:
        return str(value)
    if value is None or isinstance(value, (bool, str)):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else str(value)
    if isinstance(value, int):
        return value
    if isinstance(value, Mapping):
        return {str(k): _to_jsonable(v, _depth + 1) for k, v in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        return [_to_jsonable(v, _depth + 1) for v in value]
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return _to_jsonable(dataclasses.asdict(value), _depth + 1)

    model_dump = getattr(value, "model_dump", None)
    if callable(model_dump):
        try:
            return _to_jsonable(model_dump(mode="json"), _depth + 1)
        except Exception:  # pragma: no cover - defensive
            pass

    if hasattr(value, "__dict__"):
        return _to_jsonable(vars(value), _depth + 1)
    return str(value)


def _plan_call(
    func: Callable[..., Any],
    positional: Sequence[Any] = (),
    **named: Any,
) -> tuple[list[Any], dict[str, Any], list[str]]:
    """Bind candidate arguments to a callable's signature.

    Returns ``(args, kwargs, ignored_names)``.  Raises ``TypeError`` when a
    required parameter cannot be bound, so callers never silently drop data.
    """
    try:
        signature = inspect.signature(func)
    except (TypeError, ValueError):
        return list(positional), dict(named), []

    parameters = list(signature.parameters.values())
    var_keyword = next((p for p in parameters if p.kind is inspect.Parameter.VAR_KEYWORD), None)
    var_positional = next((p for p in parameters if p.kind is inspect.Parameter.VAR_POSITIONAL), None)

    keyword_names = {
        p.name
        for p in parameters
        if p.kind in (inspect.Parameter.POSITIONAL_OR_KEYWORD, inspect.Parameter.KEYWORD_ONLY)
    }

    accepted: dict[str, Any] = {}
    ignored: list[str] = []
    if var_keyword is not None:
        accepted.update(named)
    else:
        for key, value in named.items():
            if key in keyword_names:
                accepted[key] = value
            else:
                ignored.append(key)
    ignored.sort()

    pending_positional = list(positional)
    args: list[Any] = []

    for param in parameters:
        if param.kind is inspect.Parameter.POSITIONAL_ONLY:
            if param.name in accepted:
                args.append(accepted.pop(param.name))
            elif param.default is inspect.Parameter.empty:
                if pending_positional:
                    args.append(pending_positional.pop(0))
                else:
                    raise TypeError(
                        f"Cannot bind required positional parameter '{param.name}' "
                        f"of {getattr(func, '__qualname__', func)!r}"
                    )

    for param in parameters:
        if param.kind is not inspect.Parameter.POSITIONAL_OR_KEYWORD:
            continue
        if param.name in accepted:
            continue
        if param.default is not inspect.Parameter.empty:
            continue
        if pending_positional:
            accepted[param.name] = pending_positional.pop(0)
        else:
            raise TypeError(
                f"Cannot bind required parameter '{param.name}' of "
                f"{getattr(func, '__qualname__', func)!r}"
            )

    if pending_positional:
        if var_positional is not None:
            accepted[var_positional.name] = tuple(pending_positional)
        else:
            raise TypeError(
                f"Too many positional arguments for {getattr(func, '__qualname__', func)!r}"
            )

    return args, accepted, ignored


def _invoke(
    func: Callable[..., Any],
    positional: Sequence[Any] = (),
    **named: Any,
) -> tuple[Any, dict[str, Any]]:
    """Invoke ``func`` with signature-aware argument binding."""
    args, kwargs, ignored = _plan_call(func, positional, **named)
    result = func(*args, **kwargs)
    return result, {
        "bound_arguments": sorted(kwargs),
        "ignored_arguments": ignored,
    }


def _resolve_engine_callable(
    module_names: Sequence[str],
    attr_names: Sequence[str],
) -> tuple[Callable[..., Any] | None, str | None]:
    """Prefer an installed engine module; return ``(callable, dotted_name)``."""
    for module_name in module_names:
        try:
            module = importlib.import_module(module_name)
        except ImportError:
            continue
        except Exception as exc:  # pragma: no cover - defensive
            logger.warning("Failed to import %s: %s", module_name, exc)
            continue
        for attr_name in attr_names:
            candidate = getattr(module, attr_name, None)
            if callable(candidate):
                return candidate, f"{module_name}.{attr_name}"
    return None, None


def _normalize_validation(result: Any) -> tuple[bool, list[str], list[str]]:
    """Normalise a validation backend result; fail closed on unknown shapes."""
    if isinstance(result, Mapping):
        raw_valid = result.get("is_valid", result.get("valid", None))
        errors = [str(e) for e in (result.get("errors") or [])]
        warnings = [str(w) for w in (result.get("warnings") or [])]
        if raw_valid is None:
            if not errors and not warnings:
                raise RuntimeError(
                    "Validation backend returned a mapping without an 'is_valid' field"
                )
            return (not errors), errors, warnings
        return bool(raw_valid), errors, warnings

    raw_valid = getattr(result, "is_valid", None)
    if raw_valid is None:
        raw_valid = getattr(result, "valid", None)
    errors_attr = getattr(result, "errors", None) or []
    warnings_attr = getattr(result, "warnings", None) or []
    errors = [str(e) for e in errors_attr]
    warnings = [str(w) for w in warnings_attr]

    if raw_valid is None:
        if errors_attr or warnings_attr:
            return (not errors), errors, warnings
        raise RuntimeError(
            "Validation backend returned an unrecognised result type: "
            f"{type(result).__name__}"
        )
    return bool(raw_valid), errors, warnings


_CONFIDENCE_KEYS = ("confidence", "probability", "score", "certainty")
_PREDICTION_KEYS = ("prediction", "label", "class", "result", "output")


def _normalize_inference(result: Any, model_name: str) -> tuple[Any, float, str, dict[str, Any] | None]:
    """Normalise an inference backend result; fail closed when absent."""
    if isinstance(result, Mapping):
        payload: Mapping[str, Any] = result
    else:
        payload = {
            key: getattr(result, key)
            for key in dir(result)
            if not key.startswith("_") and not callable(getattr(result, key, None))
        } if not isinstance(result, (str, int, float, bool)) else {"prediction": result}

    prediction = None
    for key in _PREDICTION_KEYS:
        if key in payload and payload[key] is not None:
            prediction = payload[key]
            break
    if prediction is None and "prediction" not in payload:
        prediction = result if not isinstance(result, Mapping) else None
    if prediction is None:
        raise RuntimeError(
            f"Inference backend '{model_name}' returned no prediction field: {sorted(payload)}"
        )

    confidence = None
    for key in _CONFIDENCE_KEYS:
        value = payload.get(key)
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            confidence = float(value)
            break
    if confidence is None:
        raise RuntimeError(
            f"Inference backend '{model_name}' returned no numeric confidence field: {sorted(payload)}"
        )

    explanation = payload.get("explanation") or payload.get("reason") or payload.get("rationale")
    explanation_text = str(explanation) if explanation is not None else ""

    features = payload.get("features") or payload.get("features_used") or payload.get("evidence")
    features_json = _to_jsonable(features) if features is not None else None

    return _to_jsonable(prediction), confidence, explanation_text, features_json


# ---------------------------------------------------------------------------
# HTTP transport (httpx when available, stdlib urllib otherwise)
# ---------------------------------------------------------------------------
def _clean_params(params: Mapping[str, Any] | None) -> dict[str, Any] | None:
    if not params:
        return None
    return {k: v for k, v in params.items() if v is not None}


def _fetch_json(
    method: str,
    url: str,
    *,
    params: Mapping[str, Any] | None = None,
    json_body: Any = None,
    headers: Mapping[str, str] | None = None,
    timeout: float = HTTP_TIMEOUT_SECONDS,
) -> Any:
    """Perform a real HTTP request and decode a JSON response."""
    merged_headers = dict(_DEFAULT_HEADERS)
    if headers:
        merged_headers.update(headers)
    clean = _clean_params(params)

    if HTTPX_AVAILABLE:
        with httpx.Client(timeout=timeout, headers=merged_headers) as client:
            response = client.request(method.upper(), url, params=clean, json=json_body)
        if response.status_code >= 400:
            raise RuntimeError(
                f"{url} responded {response.status_code}: {response.text[:400]}"
            )
        if not response.content:
            return None
        try:
            return response.json()
        except ValueError as exc:
            raise RuntimeError(f"{url} returned a non-JSON payload: {exc}") from exc

    query = urllib.parse.urlencode(clean, doseq=True) if clean else None
    target = f"{url}?{query}" if query else url
    data = None
    request_headers = dict(merged_headers)
    if json_body is not None:
        data = json.dumps(json_body).encode("utf-8")
        request_headers["Content-Type"] = "application/json"

    request = urllib.request.Request(target, data=data, headers=request_headers, method=method.upper())
    try:
        with urllib.request.urlopen(request, timeout=timeout) as resp:  # noqa: S310 - fixed HTTPS endpoints
            charset = resp.headers.get_content_charset() or "utf-8"
            payload = resp.read().decode(charset, errors="replace")
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:400]
        raise RuntimeError(f"{url} responded {exc.code}: {detail}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"Network error contacting {url}: {exc.reason}") from exc

    if not payload.strip():
        return None
    try:
        return json.loads(payload)
    except ValueError as exc:
        raise RuntimeError(f"{url} returned a non-JSON payload: {exc}") from exc


# ---------------------------------------------------------------------------
# ClinVar backend (installed engine first, NCBI E-utilities otherwise)
# ---------------------------------------------------------------------------
CLINVAR_MODULES = ("gfl.data_sources.clinvar_api", "clinvar_api", "geneforgelang.data.clinvar_api")
CLINVAR_ATTRS = ("query_clinvar", "fetch_clinvar_record", "get_clinvar_record", "clinvar_lookup")


def _normalize_clinvar_summary(uid: str, entry: Mapping[str, Any]) -> dict[str, Any]:
    germline = entry.get("germline_classification") or {}
    significance = entry.get("clinical_significance") or {}
    traits = entry.get("trait_set") or []
    variations = entry.get("variation_set") or []
    variation = variations[0] if variations else {}
    location = variation.get("variation_loc") or {}
    return {
        "uid": str(uid),
        "accession": entry.get("accession"),
        "title": entry.get("title"),
        "classification": germline.get("description") or significance.get("description"),
        "review_status": germline.get("review_status") or significance.get("review_status"),
        "last_evaluated": germline.get("last_evaluated") or significance.get("last_evaluated"),
        "trait_names": [t.get("trait_name") for t in traits if isinstance(t, Mapping)],
        "variation_name": variation.get("variation_name"),
        "chromosome": location.get("chr"),
        "start": location.get("start"),
        "stop": location.get("stop"),
        "reference_allele": location.get("ref"),
        "alternate_allele": location.get("alt"),
    }


def _clinvar_rest_lookup(term: str) -> dict[str, Any]:
    search_params: dict[str, Any] = {
        "db": "clinvar",
        "term": term,
        "retmode": "json",
        "retmax": 10,
        "tool": NCBI_TOOL,
        "email": NCBI_EMAIL,
        "api_key": NCBI_API_KEY,
    }
    search = _fetch_json("GET", NCBI_ESEARCH_URL, params=search_params) or {}
    result = search.get("result") or {}
    uids = [str(u) for u in (result.get("uids") or [])]
    if not uids:
        return {
            "source": "ncbi-clinvar-eutils",
            "query": term,
            "query_translation": result.get("querytranslation"),
            "record_count": 0,
            "records": [],
        }

    summary = _fetch_json(
        "GET",
        NCBI_ESUMMARY_URL,
        params={"db": "clinvar", "id": ",".join(uids), "retmode": "json", "tool": NCBI_TOOL, "email": NCBI_EMAIL},
    ) or {}
    payload = summary.get("result") or {}
    records = [
        _normalize_clinvar_summary(str(uid), payload.get(str(uid)) or {})
        for uid in (payload.get("uids") or uids)
    ]
    return {
        "source": "ncbi-clinvar-eutils",
        "query": term,
        "query_translation": result.get("querytranslation"),
        "record_count": len(records),
        "records": records,
    }


def _clinvar_lookup(term: str) -> dict[str, Any]:
    engine, engine_name = _resolve_engine_callable(CLINVAR_MODULES, CLINVAR_ATTRS)
    if engine is not None:
        result = engine(term)
        return {"source": engine_name, "query": term, "result": _to_jsonable(result)}
    return _clinvar_rest_lookup(term)


# ---------------------------------------------------------------------------
# gnomAD backend
# ---------------------------------------------------------------------------
GNOMAD_MODULES = ("gfl.data_sources.gnomad_api", "gnomad_api", "geneforgelang.data.gnomad_api")
GNOMAD_ATTRS = ("query_gnomad", "fetch_gnomad_variant", "get_gnomad_variant", "gnomad_lookup")


def _gnomad_lookup(variant_id: str, dataset: str | None = None) -> dict[str, Any]:
    engine, engine_name = _resolve_engine_callable(GNOMAD_MODULES, GNOMAD_ATTRS)
    if engine is not None:
        result = engine(variant_id)
        return {"source": engine_name, "variant_id": variant_id, "result": _to_jsonable(result)}

    response = _fetch_json(
        "POST",
        GNOMAD_GRAPHQL_URL,
        json_body={
            "query": GNOMAD_VARIANT_QUERY,
            "variables": {"variantId": variant_id, "dataset": dataset or GNOMAD_DATASET},
        },
        headers={"Content-Type": "application/json"},
    )
    if not isinstance(response, Mapping):
        raise RuntimeError(f"gnomAD API returned an unexpected payload for {variant_id!r}")
    errors = response.get("errors")
    if errors:
        raise RuntimeError(f"gnomAD GraphQL errors for {variant_id!r}: {errors}")
    return {
        "source": GNOMAD_GRAPHQL_URL,
        "variant_id": variant_id,
        "dataset": dataset or GNOMAD_DATASET,
        "data": _to_jsonable(response.get("data")),
    }


# ---------------------------------------------------------------------------
# Ensembl backend
# ---------------------------------------------------------------------------
ENSEMBL_MODULES = ("gfl.data_sources.ensembl_api", "ensembl_api", "geneforgelang.data.ensembl_api")
ENSEMBL_ATTRS = ("query_ensembl", "fetch_variation", "get_variation", "ensembl_lookup")


def _ensembl_variation(variant_id: str, species: str = ENSEMBL_DEFAULT_SPECIES) -> dict[str, Any]:
    engine, engine_name = _resolve_engine_callable(ENSEMBL_MODULES, ENSEMBL_ATTRS)
    if engine is not None:
        result = engine(variant_id, species)
        return {"source": engine_name, "variant_id": variant_id, "result": _to_jsonable(result)}

    payload = _fetch_json(
        "GET",
        f"{ENSEMBL_REST_URL}/variation/{urllib.parse.quote(species)}/{urllib.parse.quote(variant_id)}",
        headers={"Content-Type": "application/json"},
    )
    if payload is None:
        raise RuntimeError(f"Ensembl REST returned an empty payload for {variant_id!r}")
    return {"source": f"{ENSEMBL_REST_URL}/variation", "variant_id": variant_id, "species": species, "data": _to_jsonable(payload)}


def _ensembl_vep(hgvs_notations: Sequence[str], species: str = ENSEMBL_DEFAULT_SPECIES) -> dict[str, Any]:
    payload = _fetch_json(
        "POST",
        f"{ENSEMBL_REST_URL}/vep/{urllib.parse.quote(species)}/hgvs",
        json_body={"hgvs_notations": list(hgvs_notations)},
        headers={"Content-Type": "application/json"},
    )
    if payload is None:
        raise RuntimeError("Ensembl VEP REST returned an empty payload")
    return {
        "source": f"{ENSEMBL_REST_URL}/vep",
        "species": species,
        "requested": list(hgvs_notations),
        "data": _to_jsonable(payload),
    }


# ---------------------------------------------------------------------------
# Biopython sequence analysis
# ---------------------------------------------------------------------------
def _iupac_letters(*attr_names: str) -> set[str]:
    letters: set[str] = set()
    for name in attr_names:
        value = getattr(IUPACData, name, None)
        if value is None:
            continue
        if isinstance(value, bytes):
            value = value.decode("ascii", errors="ignore")
        if isinstance(value, Mapping):
            for codes in value.values():
                letters.update(str(codes))
        elif isinstance(value, str):
            letters.update(value)
        elif isinstance(value, Iterable):
            letters.update(str(item) for item in value)
    return letters


def _classify_sequence(sequence: str) -> str:
    dna_letters = _iupac_letters("unambiguous_dna_letters", "ambiguous_dna_values")
    rna_letters = _iupac_letters("unambiguous_rna_letters", "ambiguous_rna_values")
    protein_letters = _iupac_letters("standard_protein_letters", "unambiguous_protein_letters")

    if not (dna_letters or rna_letters or protein_letters):
        raise DependencyMissingError(
            "Biopython IUPACData alphabets are unavailable; sequence type cannot be determined"
        )

    observed = set(sequence.upper())
    nucleotide_letters = dna_letters | rna_letters
    if observed and observed <= nucleotide_letters:
        return "dna" if observed <= dna_letters else "rna"
    if observed and observed <= protein_letters:
        return "protein"

    unknown = sorted(observed - (nucleotide_letters | protein_letters))
    raise ValueError(
        "Sequence contains characters outside the IUPAC alphabets: "
        f"{unknown[:20]}{'...' if len(unknown) > 20 else ''}"
    )


def _read_sequence_records(text: str, fmt: str) -> list[tuple[str, str]]:
    require_biopython()
    stripped = text.lstrip()
    if fmt in ("auto", "fasta") and stripped.startswith(">"):
        fmt = "fasta"

    if fmt == "auto":
        cleaned = "".join(text.split())
        if not cleaned:
            raise ValueError("Empty sequence supplied")
        return [("input", cleaned)]

    handle = io.StringIO(text)
    try:
        records = [(rec.id or f"record_{index}", str(rec.seq)) for index, rec in enumerate(SeqIO.parse(handle, fmt))]
    except Exception as exc:
        raise ValueError(f"Could not read sequence as format '{fmt}': {exc}") from exc
    if not records:
        raise ValueError(f"No records found in the supplied '{fmt}' document")
    return records


def _guarded(target: dict[str, Any], key: str, func: Callable[[], Any]) -> None:
    try:
        target[key] = _to_jsonable(func())
    except Exception as exc:  # explicit per-field failure, never a fake value
        target[key] = {"error": f"{type(exc).__name__}: {exc}"}


def _analyze_sequence(
    text: str,
    fmt: str,
    translate: bool,
    to_stop: bool,
    gap: str,
) -> list[dict[str, Any]]:
    require_biopython()
    analyses: list[dict[str, Any]] = []
    for identifier, raw in _read_sequence_records(text, fmt):
        sequence = "".join(raw.split())
        if not sequence:
            analyses.append({"identifier": identifier, "error": "Empty sequence record"})
            continue

        seq_type = _classify_sequence(sequence)
        entry: dict[str, Any] = {
            "identifier": identifier,
            "length": len(sequence),
            "sequence_type": seq_type,
        }
        _guarded(entry, "checksum", lambda s=sequence: crear(s))

        if seq_type in ("dna", "rna"):
            _guarded(entry, "gc_fraction", lambda s=sequence: float(gc_fraction(s)))
            _guarded(
                entry,
                "molecular_weight_da",
                lambda s=sequence: float(molecular_weight(Seq(s), seq_type=seq_type, double_stranded=False)),
            )
            _guarded(entry, "reverse_complement", lambda s=sequence: str(Seq(s).reverse_complement()))
            if translate:
                _guarded(
                    entry,
                    "translation",
                    lambda s=sequence: str(Seq(s).translate(to_stop=to_stop, gap=gap)),
                )
        else:
            _guarded(
                entry,
                "molecular_weight_da",
                lambda s=sequence: float(molecular_weight(Seq(s), seq_type="protein", double_stranded=False)),
            )
            _guarded(
                entry,
                "amino_acid_composition",
                lambda s=sequence: ProtParam.ProteinAnalysis(s).amino_acids_content(),
            )
            _guarded(
                entry,
                "aromaticity",
                lambda s=sequence: ProtParam.ProteinAnalysis(s).aromaticity(),
            )
            _guarded(
                entry,
                "isoelectric_point",
                lambda s=sequence: ProtParam.ProteinAnalysis(s).isoelectric_point(),
            )

        analyses.append(entry)
    return analyses


# ---------------------------------------------------------------------------
# GFL execution runtime resolution
# ---------------------------------------------------------------------------
_EXECUTOR_ATTRS = ("execute_workflow", "run_workflow", "execute", "run")


def _resolve_gfl_executor() -> tuple[Callable[..., Any] | None, str | None]:
    if gfl_api is None:
        return None, None
    for attr in _EXECUTOR_ATTRS:
        candidate = getattr(gfl_api, attr, None)
        if callable(candidate):
            return candidate, f"gfl.api.{attr}"
    return None, None


# ---------------------------------------------------------------------------
# Application lifespan
# ---------------------------------------------------------------------------
@asynccontextmanager
async def lifespan(app: FastAPI):  # noqa: ARG001
    """Application lifespan events."""
    logger.info("Starting %s ...", SERVICE_NAME)

    global inference_engine
    if HAS_GFL_API:
        try:
            inference_engine = get_inference_engine()

            try:
                classification_model = create_genomic_classification_model()
                inference_engine.register_model("genomic_classification", classification_model)
            except Exception as exc:
                logger.warning("Could not register genomic_classification model: %s", exc)

            try:
                multimodal_model = create_multimodal_genomic_model()
                inference_engine.register_model("multimodal", multimodal_model)
            except Exception as exc:
                logger.warning("Could not register multimodal model: %s", exc)

            logger.info("Inference engine initialized with models: %s", inference_engine.list_models())
        except Exception as exc:
            inference_engine = None
            logger.warning("Could not initialize enhanced inference engine: %s", exc)
    else:
        logger.warning("GFL core API unavailable; GFL endpoints will return 503")

    logger.info("%s started successfully", SERVICE_NAME)
    yield

    logger.info("Shutting down %s ...", SERVICE_NAME)
    inference_engine = None


# ---------------------------------------------------------------------------
# FastAPI application
# ---------------------------------------------------------------------------
app = FastAPI(
    title=SERVICE_NAME,
    description="REST API for parsing, validating, and executing GeneForgeLang workflows",
    version=SERVICE_VERSION,
    docs_url="/docs",
    redoc_url="/redoc",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=os.getenv("GFL_API_CORS_ORIGINS", "*").split(","),
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.add_middleware(GZipMiddleware, minimum_size=1000)

if HAS_RATE_LIMITING:
    app.state.limiter = limiter
    app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)


@app.middleware("http")
async def track_requests(request: Request, call_next):
    """Track API requests and performance."""
    start_time = time.perf_counter()
    endpoint = f"{request.method} {request.url.path}"

    with _STATS_LOCK:
        api_stats["requests_total"] += 1
        api_stats["endpoints_called"][endpoint] = api_stats["endpoints_called"].get(endpoint, 0) + 1

    try:
        response = await call_next(request)
        with _STATS_LOCK:
            api_stats["requests_successful"] += 1
    except Exception as exc:
        with _STATS_LOCK:
            api_stats["requests_failed"] += 1
        logger.error("Request failed: %s", exc)
        raise
    finally:
        elapsed_ms = (time.perf_counter() - start_time) * 1000.0
        logger.info("%s completed in %.2fms", endpoint, elapsed_ms)


@app.exception_handler(DependencyMissingError)
async def dependency_missing_handler(request: Request, exc: DependencyMissingError):  # noqa: ARG001
    return create_error_response(str(exc), status_code=503)


@app.exception_handler(RuntimeError)
async def runtime_error_handler(request: Request, exc: RuntimeError):  # noqa: ARG001
    logger.error("Runtime failure on %s: %s", request.url.path, exc)
    return create_error_response(str(exc), status_code=502)


# ---------------------------------------------------------------------------
# Response helpers
# ---------------------------------------------------------------------------
def create_error_response(message: str, status_code: int = 400) -> JSONResponse:
    """Create standardized error response."""
    return JSONResponse(
        status_code=status_code,
        content={
            "success": False,
            "message": message,
            "timestamp": datetime.now(timezone.utc).isoformat(),
        },
    )


def create_success_response(
    data: Any,
    message: str = "Success",
    execution_time: float | None = None,
) -> dict[str, Any]:
    """Create standardized success response."""
    return {
        "success": True,
        "message": message,
        "data": data,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "execution_time_ms": execution_time,
    }


def _elapsed_ms(started: float) -> float:
    return round((time.perf_counter() - started) * 1000.0, 3)


# ---------------------------------------------------------------------------
# Meta endpoints
# ---------------------------------------------------------------------------
@app.get("/", response_model=APIResponse)
async def root() -> dict[str, Any]:
    """Root endpoint with API information."""
    require_gfl_api()

    try:
        gfl_info = _to_jsonable(get_api_info())
    except Exception as exc:
        gfl_info = {"error": f"{type(exc).__name__}: {exc}"}

    return create_success_response(
        data={
            "service": SERVICE_NAME,
            "version": SERVICE_VERSION,
            "gfl_info": gfl_info,
            "endpoints": {
                "parse": "/parse",
                "validate": "/validate",
                "infer": "/infer",
                "compare": "/compare",
                "models": "/models",
                "stats": "/stats",
                "health": "/health",
                "sequence_analyze": "/sequence/analyze",
                "variant_clinvar": "/variant/clinvar/{accession}",
                "variant_gnomad": "/variant/gnomad/{variant_id}",
                "variant_ensembl": "/variant/ensembl/{variant_id}",
                "variant_vep": "/variant/vep",
                "variant_annotate": "/variant/annotate",
                "workflow_execute": "/workflow/execute",
                "upload_parse": "/upload/parse",
            },
        },
        message=f"{SERVICE_NAME} is running",
    )


@app.get("/health")
async def health_check() -> dict[str, Any]:
    """Health check endpoint."""
    with _STATS_LOCK:
        uptime = (datetime.now(timezone.utc) - api_stats["start_time"]).total_seconds()

    available_models: list[str] = []
    if inference_engine is not None:
        try:
            available_models = [str(m) for m in inference_engine.list_models()]
        except Exception as exc:
            logger.warning("Could not list models: %s", exc)

    return create_success_response(
        {
            "status": "healthy" if HAS_GFL_API else "degraded",
            "uptime_seconds": uptime,
            "gfl_api_available": HAS_GFL_API,
            "inference_engine_ready": inference_engine is not None,
            "available_models": available_models,
            "biopython_available": HAS_BIOPYTHON,
            "rate_limiting_enabled": HAS_RATE_LIMITING,
        },
        "Service is healthy",
    )


@app.get("/stats", response_model=APIStats)
async def get_stats() -> APIStats:
    """Return aggregated request statistics."""
    with _STATS_LOCK:
        snapshot = dict(api_stats)
        endpoints = dict(snapshot["endpoints_called"])
    return APIStats(
        requests_total=int(snapshot["requests_total"]),
        requests_successful=int(snapshot["requests_successful"]),
        requests_failed=int(snapshot["requests_failed"]),
        uptime_seconds=(datetime.now(timezone.utc) - snapshot["start_time"]).total_seconds(),
        endpoints_called=endpoints,
    )


@app.get("/models", response_model=list[ModelInfo])
async def list_models() -> list[ModelInfo]:
    """List models registered in the inference engine."""
    if inference_engine is None:
        raise HTTPException(status_code=503, detail="Inference engine is not initialized")

    try:
        registered = list(inference_engine.list_models())
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"Could not list models: {exc}") from exc

    getter = getattr(inference_engine, "get_model", None)
    infos: list[ModelInfo] = []
    for item in registered:
        name = item if isinstance(item, str) else str(getattr(item, "name", type(item).__name__))
        model = None
        if callable(getter):
            try:
                model = getter(name)
            except Exception:
                model = None
        if model is None and not isinstance(item, str):
            model = item
        description = None
        if model is not None:
            description = getattr(model, "description", None) or (getattr(model, "__doc__", None) or None)
        infos.append(
            ModelInfo(
                name=name,
                type=type(model).__name__ if model is not None else "unknown",
                loaded=model is not None,
                description=str(description) if description else None,
            )
        )
    return infos


# ---------------------------------------------------------------------------
# Core GFL endpoints
# ---------------------------------------------------------------------------
rate_limit_decorator = limiter.limit(RATE_LIMIT_SPEC) if HAS_RATE_LIMITING else (lambda f: f)


@app.post("/parse", response_model=ParseResponse)
@rate_limit_decorator
async def parse_gfl(request: Request, gfl_request: GFLParseRequest) -> dict[str, Any]:  # noqa: ARG001
    """Parse GFL source code into an AST."""
    require_gfl_api()
    started = time.perf_counter()

    try:
        ast_obj, binding = _invoke(
            parse,
            (gfl_request.content,),
            filename=gfl_request.filename,
            use_grammar=gfl_request.use_grammar,
            grammar=gfl_request.use_grammar,
        )
    except TypeError as exc:
        raise HTTPException(status_code=500, detail=f"Parser signature mismatch: {exc}") from exc
    except Exception as exc:
        raise HTTPException(
            status_code=422,
            detail=f"{type(exc).__name__}: {exc}",
        ) from exc

    payload = create_success_response(
        data={"binding": binding},
        message="GFL source parsed successfully",
        execution_time=_elapsed_ms(started),
    )
    payload["ast"] = _to_jsonable(ast_obj)
    return payload


@app.post("/validate", response_model=ValidationResponse)
@rate_limit_decorator
async def validate_gfl(request: Request, gfl_request: GFLValidateRequest) -> dict[str, Any]:  # noqa: ARG001
    """Validate GFL source code."""
    require_gfl_api()
    started = time.perf_counter()

    try:
        result, binding = _invoke(
            validate,
            (gfl_request.content,),
            enhanced=gfl_request.enhanced,
            strict=gfl_request.enhanced,
            filename=gfl_request.filename,
        )
    except TypeError as exc:
        raise HTTPException(status_code=500, detail=f"Validator signature mismatch: {exc}") from exc
    except Exception as exc:
        return {
            **create_success_response(
                data={"binding": None},
                message="GFL source failed validation",
                execution_time=_elapsed_ms(started),
            ),
            "is_valid": False,
            "errors": [f"{type(exc).__name__}: {exc}"],
            "warnings": [],
        }

    is_valid, errors, warnings = _normalize_validation(result)
    return {
        **create_success_response(
            data={"binding": binding},
            message="Validation complete",
            execution_time=_elapsed_ms(started),
        ),
        "is_valid": is_valid,
        "errors": errors,
        "warnings": warnings,
    }


@app.post("/infer", response_model=InferenceResponse)
@rate_limit_decorator
async def infer_gfl(request: Request, gfl_request: GFLInferenceRequest) -> dict[str, Any]:  # noqa: ARG001
    """Run inference on GFL source code using the requested model."""
    require_gfl_api()
    started = time.perf_counter()

    try:
        result, binding = _invoke(
            infer_enhanced,
            (gfl_request.content,),
            model_name=gfl_request.model_name,
            model=gfl_request.model_name,
            explain=gfl_request.explain,
        )
    except TypeError as exc:
        raise HTTPException(status_code=500, detail=f"Inference signature mismatch: {exc}") from exc
    except Exception as exc:
        raise HTTPException(
            status_code=500,
            detail=f"Inference failed: {type(exc).__name__}: {exc}",
        ) from exc

    prediction, confidence, explanation, features = _normalize_inference(result, gfl_request.model_name)
    return {
        **create_success_response(
            data={"binding": binding},
            message="Inference complete",
            execution_time=_elapsed_ms(started),
        ),
        "prediction": prediction,
        "confidence": confidence,
        "explanation": explanation,
        "model_used": gfl_request.model_name,
        "features_used": features,
    }


@app.post("/compare", response_model=APIResponse)
@rate_limit_decorator
async def compare_models(request: Request, comparison: ModelComparisonRequest) -> dict[str, Any]:  # noqa: ARG001
    """Compare several inference models on the same GFL source."""
    require_gfl_api()
    started = time.perf_counter()

    try:
        result, binding = _invoke(
            compare_inference_models,
            (comparison.content,),
            model_names=comparison.model_names,
            models=comparison.model_names,
        )
    except TypeError as exc:
        raise HTTPException(status_code=500, detail=f"Comparison signature mismatch: {exc}") from exc
    except Exception as exc:
        raise HTTPException(
            status_code=500,
            detail=f"Model comparison failed: {type(exc).__name__}: {exc}",
        ) from exc

    return create_success_response(
        data={"comparison": _to_jsonable(result), "binding": binding},
        message="Model comparison complete",
        execution_time=_elapsed_ms(started),
    )


@app.post("/workflow/execute", response_model=APIResponse)
@rate_limit_decorator
async def execute_workflow(
    request: Request,  # noqa: ARG001
    payload: WorkflowExecutionRequest,
    background: BackgroundTasks,
) -> dict[str, Any]:
    """Execute (or dry-run) a GFL workflow using the installed runtime."""
    require_gfl_api()
    started = time.perf_counter()

    executor, executor_name = _resolve_gfl_executor()
    if executor is None:
        raise DependencyMissingError(
            "No GFL workflow execution runtime is available in this installation; "
            "refusing to simulate workflow execution."
        )

    args, kwargs, ignored = _plan_call(
        executor,
        (payload.content,),
        parameters=payload.parameters,
        params=payload.parameters,
        context=payload.parameters,
        dry_run=payload.dry_run,
        dry=payload.dry_run,
    )

    if not payload.dry_run and "dry_run" not in kwargs and "dry" not in kwargs:
        raise DependencyMissingError(
            f"The execution runtime '{executor_name}' does not expose a dry_run control; "
            "non-dry-run execution cannot be guaranteed and was refused."
        )

    try:
        result = executor(*args, **kwargs)
    except Exception as exc:
        raise HTTPException(
            status_code=500,
            detail=f"Workflow execution failed: {type(exc).__name__}: {exc}",
        ) from exc

    background.add_task(
        logger.info,
        "Workflow executed via %s in %.2fms (dry_run=%s)",
        executor_name,
        _elapsed_ms(started),
        payload.dry_run,
    )

    return create_success_response(
        data={
            "executor": executor_name,
            "dry_run": payload.dry_run,
            "bound_arguments": sorted(kwargs),
            "ignored_arguments": ignored,
            "result": _to_jsonable(result),
        },
        message="Workflow execution complete",
        execution_time=_elapsed_ms(started),
    )


@app.post("/upload/parse", response_model=ParseResponse)
@rate_limit_decorator
async def upload_and_parse(
    request: Request,  # noqa: ARG001
    file: UploadFile = File(...),
) -> dict[str, Any]:
    """Upload a GFL source file and parse it."""
    require_gfl_api()
    started = time.perf_counter()

    content = await file.read()
    if len(content) > MAX_UPLOAD_BYTES:
        raise HTTPException(
            status_code=413,
            detail=f"Upload exceeds the {MAX_UPLOAD_BYTES} byte limit",
        )

    try:
        text = content.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise HTTPException(status_code=422, detail=f"File is not valid UTF-8: {exc}") from exc

    try:
        ast_obj, binding = _invoke(
            parse,
            (text,),
            filename=file.filename or "<upload>",
            use_grammar=False,
            grammar=False,
        )
    except TypeError as exc:
        raise HTTPException(status_code=500, detail=f"Parser signature mismatch: {exc}") from exc
    except Exception as exc:
        raise HTTPException(status_code=422, detail=f"{type(exc).__name__}: {exc}") from exc

    payload = create_success_response(
        data={"filename": file.filename, "bytes": len(content), "binding": binding},
        message="Uploaded GFL source parsed successfully",
        execution_time=_elapsed_ms(started),
    )
    payload["ast"] = _to_jsonable(ast_obj)
    return payload


# ---------------------------------------------------------------------------
# Sequence analysis (Biopython)
# ---------------------------------------------------------------------------
@app.post("/sequence/analyze", response_model=APIResponse)
@rate_limit_decorator
async def analyze_sequence(
    request: Request,  # noqa: ARG001
    payload: SequenceAnalysisRequest,
) -> dict[str, Any]:
    """Compute real sequence metrics with Biopython."""
    require_biopython()
    started = time.perf_counter()

    try:
        analyses = _analyze_sequence(
            payload.sequence,
            payload.format,
            payload.translate,
            payload.to_stop,
            payload.gap,
        )
    except DependencyMissingError:
        raise
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    return create_success_response(
        data={"records": analyses, "record_count": len(analyses)},
        message="Sequence analysis complete",
        execution_time=_elapsed_ms(started),
    )


# ---------------------------------------------------------------------------
# Variant annotation (ClinVar / gnomAD / Ensembl)
# ---------------------------------------------------------------------------
ALLOWED_VARIANT_SOURCES = ("clinvar", "gnomad", "ensembl")


@app.get("/variant/clinvar/{accession}", response_model=APIResponse)
@rate_limit_decorator
async def clinvar_record(accession: str) -> dict[str, Any]:
    """Fetch a ClinVar record by accession or search term."""
    started = time.perf_counter()
    try:
        result = await asyncio.to_thread(_clinvar_lookup, accession)
    except RuntimeError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return create_success_response(
        data=result,
        message="ClinVar lookup complete",
        execution_time=_elapsed_ms(started),
    )


@app.get("/variant/gnomad/{variant_id}", response_model=APIResponse)
@rate_limit_decorator
async def gnomad_variant(
    variant_id: str,
    dataset: str | None = Query(default=None, description="gnomAD dataset identifier"),
) -> dict[str, Any]:
    """Fetch gnomAD allele frequency data for a variant."""
    started = time.perf_counter()
    try:
        result = await asyncio.to_thread(_gnomad_lookup, variant_id, dataset)
    except RuntimeError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return create_success_response(
        data=result,
        message="gnomAD lookup complete",
        execution_time=_elapsed_ms(started),
    )


@app.get("/variant/ensembl/{variant_id}", response_model=APIResponse)
@rate_limit_decorator
async def ensembl_variation(
    variant_id: str,
    species: str = Query(default=ENSEMBL_DEFAULT_SPECIES, description="Ensembl species"),
) -> dict[str, Any]:
    """Fetch Ensembl variation data for a variant identifier."""
    started = time.perf_counter()
    try:
        result = await asyncio.to_thread(_ensembl_variation, variant_id, species)
    except RuntimeError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return create_success_response(
        data=result,
        message="Ensembl variation lookup complete",
        execution_time=_elapsed_ms(started),
    )


@app.post("/variant/vep", response_model=APIResponse)
@rate_limit_decorator
async def vep_annotations(payload: dict[str, Any]) -> dict[str, Any]:
    """Run Ensembl VEP on a list of HGVS notations."""
    started = time.perf_counter()
    notations = payload.get("hgvs_notations")
    species = payload.get("species", ENSEMBL_DEFAULT_SPECIES)
    if not isinstance(notations, list) or not notations:
        raise HTTPException(status_code=422, detail="'hgvs_notations' must be a non-empty list")
    if len(notations) > MAX_VEP_NOTATIONS:
        raise HTTPException(status_code=422, detail=f"At most {MAX_VEP_NOTATIONS} notations per request")

    try:
        result = await asyncio.to_thread(_ensembl_vep, [str(n) for n in notations], str(species))
    except RuntimeError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return create_success_response(
        data=result,
        message="VEP annotation complete",
        execution_time=_elapsed_ms(started),
    )


@app.post("/variant/annotate", response_model=APIResponse)
@rate_limit_decorator
async def annotate_variant(payload: VariantAnnotationRequest) -> dict[str, Any]:
    """Query every requested variant source, reporting per-source failures explicitly."""
    started = time.perf_counter()

    unknown = [s for s in payload.sources if s not in ALLOWED_VARIANT_SOURCES]
    if unknown:
        raise HTTPException(
            status_code=422,
            detail=f"Unknown sources {unknown}; allowed: {list(ALLOWED_VARIANT_SOURCES)}",
        )
    if not payload.sources:
        raise HTTPException(status_code=422, detail="At least one source must be requested")

    jobs: dict[str, Any] = {}
    if "clinvar" in payload.sources:
        jobs["clinvar"] = asyncio.to_thread(_clinvar_lookup, payload.query)
    if "gnomad" in payload.sources:
        jobs["gnomad"] = asyncio.to_thread(_gnomad_lookup, payload.query, payload.gnomad_dataset)
    if "ensembl" in payload.sources:
        jobs["ensembl"] = asyncio.to_thread(_ensembl_variation, payload.query, payload.species)

    outcomes = await asyncio.gather(*jobs.values(), return_exceptions=True)

    results: dict[str, Any] = {}
    for (source, _), outcome in zip(jobs.items(), outcomes):
        if isinstance(outcome, BaseException):
            results[source] = {"status": "error", "error": f"{type(outcome).__name__}: {outcome}"}
        else:
            results[source] = {"status": "ok", **outcome}

    succeeded = sum(1 for r in results.values() if r["status"] == "ok")
    return create_success_response(
        data={"query": payload.query, "results": results, "sources_ok": succeeded, "sources_total": len(results)},
        message=f"Annotation complete for {succeeded}/{len(results)} sources",
        execution_time=_elapsed_ms(started),
    )


# ---------------------------------------------------------------------------
# Entrypoint
# ---------------------------------------------------------------------------
def main() -> None:
    """Run the API server with uvicorn."""
    host = os.getenv("GFL_API_HOST", "127.0.0.1")
    port = int(os.getenv("GFL_API_PORT", "8000"))
    reload = os.getenv("GFL_API_RELOAD", "").lower() in {"1", "true", "yes", "on"}
    log_level = os.getenv("GFL_API_LOG_LEVEL", "info")

    uvicorn.run(app, host=host, port=port, reload=reload, log_level=log_level)


if __name__ == "__main__":
    main()
