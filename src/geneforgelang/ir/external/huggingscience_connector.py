"""HuggingScience Connector for GFL IR.

This module provides *grounded* scientific reasoning for the GFL IR layer.
It never fabricates scientific content:

* Text generation is delegated to a real Hugging Face backend
  (``transformers`` local pipeline, or the hosted Hugging Face Inference API
  through ``huggingface_hub``).  If neither is available the connector fails
  closed with :class:`DependencyMissingError` instead of returning canned text.
* Biological grounding is retrieved from live public services:
  Ensembl REST (gene symbol -> stable ID / coordinates), NCBI ClinVar E-utilities
  (germline classifications) and the gnomAD GraphQL API (gene constraint).
* Remote failures are surfaced as :class:`ExternalServiceError` and recorded in
  the returned payloads (``errors`` / ``knowledge_gaps``) so downstream code can
  see exactly which evidence is missing.

No scientific constants are hard-coded: thresholds, weights, timeouts and
endpoints are constructor parameters.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import asdict, dataclass, field
from typing import Any, Iterable, Sequence

logger = logging.getLogger(__name__)

__all__ = [
    "DependencyMissingError",
    "ExternalServiceError",
    "ReasoningResult",
    "EvidenceSynthesis",
    "HuggingScienceConnector",
]

# ---------------------------------------------------------------------------
# Endpoints / defaults (configuration, not scientific constants)
# ---------------------------------------------------------------------------

DEFAULT_ENSEMBL_BASE = "https://rest.ensembl.org"
DEFAULT_CLINVAR_EUTILS = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"
DEFAULT_GNOMAD_API = "https://gnomad.broadinstitute.org/api"
DEFAULT_MODEL = "microsoft/biogpt"
DEFAULT_SPECIES = "homo_sapiens"

_USER_AGENT = "geneforgelang-huggingscience-connector/1.0"

# NCBI asks for <= 3 requests/second without an API key.
_EUTILS_MIN_INTERVAL = 1.0 / 3.0

# Ensembl symbol-lookup POST accepts batches; stay well below the limit.
_ENSEMBL_BATCH = 90

_GNOMAD_CONSTRAINT_QUERY = """
query GeneConstraint($geneId: String!) {
  gene(gene_id: $geneId) {
    gene_id
    canonical_transcript_id
    gnomadGenomes {
      gnomadGenes {
        id
        constraint {
          obs
          exp
          pLI
          lof_z
          mis_z
          syn_z
          lof { obs exp oe_ci }
          mis { obs exp oe_ci }
          syn { obs exp oe_ci }
        }
      }
    }
  }
}
"""

_GNOMAD_MINIMAL_QUERY = """
query GeneIdentity($geneId: String!) {
  gene(gene_id: $geneId) {
    gene_id
    canonical_transcript_id
  }
}
"""

_SYMBOL_RE = re.compile(r"\b[A-Za-z][A-Za-z0-9]*(?:-[A-Za-z0-9]+)*\b")
_TOKEN_RE = re.compile(r"[a-z0-9]{2,}")

# Tokens that look like gene symbols but are not (acronyms / English words).
# This list only reduces API traffic; Ensembl performs the authoritative check.
_NON_GENE_TOKENS = frozenset(
    t.lower()
    for t in (
        "DNA", "RNA", "MRNA", "TRNA", "SNRNA", "LNA", "ATP", "ADP", "AMP", "GTP",
        "GDP", "GMP", "NAD", "NADH", "FAD", "PCR", "ELISA", "WB", "MRI", "CT",
        "XRAY", "HIV", "HPV", "HBV", "HCV", "EBV", "CMV", "FDA", "NIH", "WHO",
        "USA", "UK", "EU", "ID", "OS", "PFS", "ORR", "HR", "QOL", "IC", "GC",
        "THE", "AND", "OR", "NOT", "IF", "THEN", "ELSE", "IN", "ON", "AT", "BY",
        "FOR", "WITH", "FROM", "AS", "IS", "ARE", "WAS", "WERE", "BE", "BEEN",
        "OF", "TO", "IT", "ITS", "THIS", "THESE", "THAT", "THOSE", "THERE",
        "THEIR", "WHICH", "WHO", "WHOM", "WHOSE", "HOW", "WHAT", "WHEN", "WHERE",
        "WHY", "ALL", "ANY", "EACH", "OTHER", "SUCH", "MAY", "MIGHT", "SHOULD",
        "WOULD", "COULD", "CAN", "CANNOT", "WILL", "JUST", "ALSO", "ONLY",
        "EVEN", "STILL", "YET", "BOTH", "EITHER", "NEITHER", "VIA", "PER",
        "YES", "NO", "NULL", "TRUE", "FALSE", "NONE", "SOME", "MOST", "MANY",
        "FEW", "LESS", "MORE", "VERY", "RATHER", "ABOUT", "AFTER", "BEFORE",
        "BETWEEN", "INTO", "OVER", "UNDER", "AGAINST", "THROUGH", "DURING",
    )
)

# Direction-agnostic magnitude of a ClinVar germline classification.
_CLINVAR_STRENGTH = {
    "pathogenic": "strong",
    "likely pathogenic": "strong",
    "pathogenic/likely pathogenic": "strong",
    "benign": "strong",
    "likely benign": "strong",
    "benign/likely benign": "strong",
    "uncertain significance": "moderate",
    "conflicting classifications of pathogenicity": "mixed",
    "not provided": "unknown",
}

# Stance assumed for a *pathogenicity* hypothesis (documented assumption).
_CLINVAR_STANCE = {
    "pathogenic": "supporting",
    "likely pathogenic": "supporting",
    "pathogenic/likely pathogenic": "supporting",
    "benign": "contradicting",
    "likely benign": "contradicting",
    "benign/likely benign": "contradicting",
    "uncertain significance": "neutral",
    "conflicting classifications of pathogenicity": "neutral",
    "not provided": "neutral",
}

_SUPPORTING_WORDS = frozenset({"supporting", "support", "pro", "for", "positive", "consistent"})
_CONTRADICTING_WORDS = frozenset({"contradicting", "contradiction", "con", "against", "negative", "inconsistent"})
_NEUTRAL_WORDS = frozenset({"neutral", "irrelevant", "unknown", "unrelated"})

_EXPERIMENTAL_MARKERS = ("experimental", "wet-lab", "wetlab", "in vitro", "in vivo", "assay", "functional")


# ---------------------------------------------------------------------------
# Errors
# ---------------------------------------------------------------------------


class DependencyMissingError(RuntimeError):
    """Raised when an optional dependency required for real inference is absent."""


class ExternalServiceError(RuntimeError):
    """Raised when a remote scientific data source fails or is unreachable."""


# ---------------------------------------------------------------------------
# Result containers
# ---------------------------------------------------------------------------


@dataclass
class ReasoningResult:
    """Result from scientific reasoning over grounded evidence."""

    conclusion: str
    confidence: float
    evidence: list[dict[str, Any]]
    reasoning_chain: list[str]
    genes: list[str] = field(default_factory=list)
    grounding: dict[str, Any] = field(default_factory=dict)
    model: str | None = None
    raw_output: str | None = None
    errors: list[str] = field(default_factory=list)


@dataclass
class EvidenceSynthesis:
    """Synthesized evidence from multiple sources."""

    hypothesis: str
    supporting_evidence: list[dict[str, Any]]
    contradicting_evidence: list[dict[str, Any]]
    confidence_score: float
    knowledge_gaps: list[str]
    neutral_evidence: list[dict[str, Any]] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    weights: dict[str, float] = field(default_factory=dict)


# ---------------------------------------------------------------------------
# Generation backends
# ---------------------------------------------------------------------------


class _TransformersBackend:
    """Local ``transformers`` causal-LM backend."""

    kind = "transformers"

    def __init__(self, model_name: str, pipe: Any, max_new_tokens: int) -> None:
        self.model_name = model_name
        self._pipe = pipe
        self.max_new_tokens = max_new_tokens

    def generate(self, prompt: str, *, max_new_tokens: int | None = None, stop: Sequence[str] = ()) -> str:
        tokens = max_new_tokens or self.max_new_tokens
        outputs = self._pipe(
            prompt,
            max_new_tokens=tokens,
            do_sample=False,
            truncation=True,
        )
        if isinstance(outputs, list) and outputs:
            first = outputs[0]
            text = first.get("generated_text", "") if isinstance(first, dict) else str(first)
        else:
            text = str(outputs)
        if text.startswith(prompt):
            text = text[len(prompt):]
        return _apply_stop(text, stop).strip()

    def close(self) -> None:
        self._pipe = None


class _InferenceAPIBackend:
    """Hosted Hugging Face Inference API backend (``huggingface_hub``)."""

    kind = "huggingface_hub.inference"

    def __init__(self, model_name: str, client: Any) -> None:
        self.model_name = model_name
        self._client = client

    def generate(self, prompt: str, *, max_new_tokens: int | None = None, stop: Sequence[str] = ()) -> str:
        params: dict[str, Any] = {"max_new_tokens": max_new_tokens or 128, "do_sample": False}
        if stop:
            params["stop"] = list(stop)
        try:
            try:
                text = self._client.text_generation(prompt, parameters=params)
            except TypeError:  # older huggingface_hub signatures
                text = self._client.text_generation(
                    prompt,
                    max_new_tokens=params["max_new_tokens"],
                    stop=params.get("stop"),
                )
        except Exception as exc:  # network / quota / model errors
            raise ExternalServiceError(f"Hugging Face Inference API call failed: {exc}") from exc
        return _apply_stop(str(text), stop).strip()

    def close(self) -> None:
        self._client = None


def _apply_stop(text: str, stop: Sequence[str]) -> str:
    for marker in stop or ():
        idx = text.find(marker)
        if idx >= 0:
            text = text[:idx]
    return text


def _chunks(items: Sequence[Any], size: int) -> Iterable[Sequence[Any]]:
    for start in range(0, len(items), size):
        yield items[start:start + size]


# ---------------------------------------------------------------------------
# Connector
# ---------------------------------------------------------------------------


class HuggingScienceConnector:
    """Grounded scientific-reasoning connector.

    Parameters
    ----------
    api_token:
        Hugging Face token.  Falls back to ``HF_TOKEN`` / ``HUGGING_FACE_HUB_TOKEN`` /
        ``HUGGINGFACE_TOKEN`` environment variables.
    model_name:
        Model identifier used for generation (local pipeline or Inference API).
    enable_caching:
        Enable an in-memory TTL cache for reasoning/QA results.
    cache_ttl:
        Cache lifetime in seconds (``None`` disables expiry).
    cache_max_entries:
        Maximum number of cached entries (oldest evicted first).
    timeout / max_retries / retry_backoff:
        HTTP behaviour for the external scientific services.
    species:
        Ensembl species for symbol lookup.
    relevance_thresholds:
        ``(high, low)`` cut-offs used when a caller supplies an explicit
        ``relevance`` value for an evidence item.
    significance_alpha:
        p-value cut-off used when inferring stance from statistical evidence.
    strength_weights / source_weights / coverage_weights:
        Aggregation weights (direction-agnostic policy, not scientific constants).
    """

    def __init__(
        self,
        api_token: str | None = None,
        model_name: str = DEFAULT_MODEL,
        enable_caching: bool = True,
        *,
        cache_ttl: float | None = 900.0,
        cache_max_entries: int = 128,
        timeout: float = 30.0,
        max_retries: int = 2,
        retry_backoff: float = 1.0,
        species: str = DEFAULT_SPECIES,
        ensembl_base: str = DEFAULT_ENSEMBL_BASE,
        clinvar_eutils: str = DEFAULT_CLINVAR_EUTILS,
        gnomad_api: str = DEFAULT_GNOMAD_API,
        ncbi_api_key: str | None = None,
        device: Any = None,
        max_new_tokens: int = 160,
        prefer_remote: bool = False,
        relevance_thresholds: tuple[float, float] = (0.7, 0.3),
        significance_alpha: float = 0.05,
        clinvar_max_results: int = 10,
        max_gene_candidates: int = 25,
        min_supporting_for_coverage: int = 3,
        strength_weights: dict[str, float] | None = None,
        source_weights: dict[str, float] | None = None,
        coverage_weights: dict[str, float] | None = None,
    ) -> None:
        self.api_token = api_token
        self.model_name = model_name
        self.enable_caching = enable_caching
        self.cache_ttl = cache_ttl
        self.cache_max_entries = max(1, int(cache_max_entries))

        self.timeout = float(timeout)
        self.max_retries = max(0, int(max_retries))
        self.retry_backoff = float(retry_backoff)

        self.species = species
        self.ensembl_base = ensembl_base.rstrip("/")
        self.clinvar_eutils = clinvar_eutils.rstrip("/")
        self.gnomad_api = gnomad_api.rstrip("/")
        self.ncbi_api_key = ncbi_api_key

        self.device = device
        self.max_new_tokens = int(max_new_tokens)
        self.prefer_remote = bool(prefer_remote)

        high, low = relevance_thresholds
        self.relevance_high = float(high)
        self.relevance_low = float(low)
        self.significance_alpha = float(significance_alpha)
        self.clinvar_max_results = int(clinvar_max_results)
        self.max_gene_candidates = int(max_gene_candidates)
        self.min_supporting_for_coverage = int(min_supporting_for_coverage)

        self.strength_weights = {
            "strong": 1.0,
            "moderate": 0.6,
            "mixed": 0.5,
            "weak": 0.3,
            "unknown": 0.2,
            **(strength_weights or {}),
        }
        self.source_weights = {
            "peer_reviewed": 1.0,
            "journal": 1.0,
            "curated": 0.9,
            "database": 0.8,
            "preprint": 0.6,
            "computational": 0.5,
            "model": 0.4,
            "default": 0.7,
            **(source_weights or {}),
        }
        self.coverage_weights = {
            "ensembl": 0.5,
            "clinvar": 0.3,
            "gnomad": 0.2,
            **(coverage_weights or {}),
        }

        self._cache: dict[str, tuple[float, Any]] = {}
        self._backend: _TransformersBackend | _InferenceAPIBackend | None = None
        self._last_eutils_call = 0.0

    # ------------------------------------------------------------------
    # Context management
    # ------------------------------------------------------------------

    def __enter__(self) -> "HuggingScienceConnector":
        return self

    def __exit__(self, *exc_info: Any) -> None:
        self.close()

    def close(self) -> None:
        """Release the loaded model (if any)."""
        if self._backend is not None:
            try:
                self._backend.close()
            finally:
                self._backend = None

    # ------------------------------------------------------------------
    # Backend resolution (fail closed)
    # ------------------------------------------------------------------

    def _resolve_token(self) -> str | None:
        if self.api_token:
            return self.api_token
        for env in ("HF_TOKEN", "HUGGING_FACE_HUB_TOKEN", "HUGGINGFACE_TOKEN"):
            value = os.environ.get(env)
            if value:
                return value
        return None

    def _build_backend(self) -> _TransformersBackend | _InferenceAPIBackend:
        if self._backend is not None:
            return self._backend

        token = self._resolve_token()
        if self.prefer_remote and token:
            self._backend = self._build_inference_backend(token)
        else:
            try:
                self._backend = self._build_transformers_backend(token)
            except DependencyMissingError:
                if not token:
                    raise
                self._backend = self._build_inference_backend(token)
        logger.debug("HuggingScience backend ready: %s (%s)", self._backend.kind, self.model_name)
        return self._backend

    def _build_transformers_backend(self, token: str | None) -> _TransformersBackend:
        try:
            from transformers import pipeline as _hf_pipeline  # type: ignore
        except ImportError as exc:
            raise DependencyMissingError(
                "Scientific text generation requires the optional 'transformers' dependency "
                "(plus a torch backend). Install it with `pip install transformers torch` "
                "or provide a Hugging Face API token to use the hosted Inference API."
            ) from exc

        kwargs: dict[str, Any] = {
            "model": self.model_name,
            "tokenizer": self.model_name,
            "trust_remote_code": False,
        }
        if token:
            kwargs["token"] = token
        if self.device is not None:
            kwargs["device"] = self.device

        try:
            pipe = _hf_pipeline("text-generation", **kwargs)
        except Exception as exc:
            raise ExternalServiceError(
                f"Failed to load HuggingScience model '{self.model_name}': {exc}"
            ) from exc
        return _TransformersBackend(self.model_name, pipe, self.max_new_tokens)

    def _build_inference_backend(self, token: str) -> _InferenceAPIBackend:
        try:
            from huggingface_hub import InferenceClient  # type: ignore
        except ImportError as exc:
            raise DependencyMissingError(
                "Hosted scientific text generation requires 'huggingface_hub'. "
                "Install it with `pip install huggingface_hub`, or install "
                "`transformers` for local inference."
            ) from exc
        try:
            client = InferenceClient(model=self.model_name, token=token)
        except Exception as exc:
            raise ExternalServiceError(
                f"Failed to initialise Hugging Face Inference client for '{self.model_name}': {exc}"
            ) from exc
        return _InferenceAPIBackend(self.model_name, client)

    # ------------------------------------------------------------------
    # HTTP plumbing
    # ------------------------------------------------------------------

    def _http_request(
        self,
        url: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: Any = None,
        headers: dict[str, str] | None = None,
        service: str = "remote service",
    ) -> Any:
        target = url
        if params:
            sep = "&" if "?" in target else "?"
            target = f"{target}{sep}{urllib.parse.urlencode(params)}"

        data = None
        hdrs = {"User-Agent": _USER_AGENT, "Accept": "application/json"}
        if json_body is not None:
            data = json.dumps(json_body).encode("utf-8")
            hdrs["Content-Type"] = "application/json"
        if headers:
            hdrs.update(headers)

        last_error: Exception | None = None
        for attempt in range(self.max_retries + 1):
            request = urllib.request.Request(
                target,
                data=data,
                headers=hdrs,
                method="POST" if data is not None else "GET",
            )
            try:
                with urllib.request.urlopen(request, timeout=self.timeout) as response:
                    payload = response.read()
                    content_type = response.headers.get("Content-Type", "")
                    if "json" in content_type.lower():
                        return json.loads(payload.decode("utf-8"))
                    return payload.decode("utf-8", errors="replace")
            except urllib.error.HTTPError as exc:
                body = ""
                try:
                    body = exc.read().decode("utf-8", errors="replace")[:400]
                except Exception:  # pragma: no cover - best effort
                    body = ""
                if exc.code in (408, 429, 500, 502, 503, 504) and attempt < self.max_retries:
                    last_error = exc
                    time.sleep(self.retry_backoff * (2 ** attempt))
                    continue
                raise ExternalServiceError(
                    f"{service} request failed: HTTP {exc.code} {exc.reason} for {target}. {body}"
                ) from exc
            except OSError as exc:  # URLError / timeout / DNS
                last_error = exc
                if attempt < self.max_retries:
                    time.sleep(self.retry_backoff * (2 ** attempt))
                    continue
                raise ExternalServiceError(
                    f"{service} unreachable: {exc} for {target}"
                ) from exc

        raise ExternalServiceError(f"{service} request failed for {target}: {last_error}")

    def _eutils_throttle(self) -> None:
        elapsed = time.monotonic() - self._last_eutils_call
        if elapsed < _EUTILS_MIN_INTERVAL:
            time.sleep(_EUTILS_MIN_INTERVAL - elapsed)
        self._last_eutils_call = time.monotonic()

    # ------------------------------------------------------------------
    # Gene symbol resolution (Ensembl REST)
    # ------------------------------------------------------------------

    def _candidate_symbols(self, text: str) -> list[str]:
        seen: set[str] = set()
        candidates: list[str] = []
        for match in _SYMBOL_RE.finditer(text or ""):
            token = match.group(0).strip("-")
            if len(token) < 2 or len(token) > 15:
                continue
            if token.lower() in _NON_GENE_TOKENS:
                continue
            key = token.upper()
            if key in seen:
                continue
            seen.add(key)
            candidates.append(token)
            if len(candidates) >= self.max_gene_candidates:
                break
        return candidates

    def resolve_genes(
        self,
        text: str,
        *,
        species: str | None = None,
        errors: list[str] | None = None,
    ) -> dict[str, dict[str, Any]]:
        """Return ``{canonical_symbol: ensembl_record}`` for symbols found in *text*."""
        problems = errors if errors is not None else []
        candidates = self._candidate_symbols(text)
        if not candidates:
            return {}

        species = species or self.species
        url = f"{self.ensembl_base}/lookup/symbol/{urllib.parse.quote(species)}"
        resolved: dict[str, dict[str, Any]] = {}

        for chunk in _chunks(candidates, _ENSEMBL_BATCH):
            try:
                data = self._http_request(url, json_body={"symbols": list(chunk)}, service="Ensembl REST")
            except ExternalServiceError as exc:
                problems.append(str(exc))
                if errors is None:
                    raise
                continue

            if not isinstance(data, dict):
                problems.append(f"Ensembl REST returned unexpected payload type {type(data).__name__}")
                continue

            for symbol, info in data.items():
                if not isinstance(info, dict):
                    continue
                if info.get("error"):
                    problems.append(f"Ensembl REST: {symbol}: {info['error']}")
                    continue
                resolved[symbol] = info

        return resolved

    def resolve_gene_symbols(
        self,
        text: str,
        *,
        species: str | None = None,
        errors: list[str] | None = None,
    ) -> list[str]:
        """Return the Ensembl-validated gene symbols mentioned in *text*."""
        return list(self.resolve_genes(text, species=species, errors=errors))

    # ------------------------------------------------------------------
    # ClinVar (NCBI E-utilities)
    # ------------------------------------------------------------------

    def clinvar_evidence_for_gene(self, gene_symbol: str, max_results: int | None = None) -> list[dict[str, Any]]:
        """Retrieve germline ClinVar records for *gene_symbol*."""
        limit = int(max_results or self.clinvar_max_results)
        term = f"{gene_symbol}[gene] AND {self.species}[orgn]"
        search_params: dict[str, Any] = {
            "db": "clinvar",
            "term": term,
            "retmax": limit,
            "retmode": "json",
        }
        if self.ncbi_api_key:
            search_params["api_key"] = self.ncbi_api_key

        self._eutils_throttle()
        search = self._http_request(
            f"{self.clinvar_eutils}/esearch.fcgi", params=search_params, service="ClinVar esearch"
        )
        uids = (search or {}).get("esearchresult", {}).get("idlist", []) if isinstance(search, dict) else []
        if not uids:
            return []

        summary_params: dict[str, Any] = {
            "db": "clinvar",
            "id": ",".join(uids[:limit]),
            "retmode": "json",
        }
        if self.ncbi_api_key:
            summary_params["api_key"] = self.ncbi_api_key

        self._eutils_throttle()
        summary = self._http_request(
            f"{self.clinvar_eutils}/esummary.fcgi", params=summary_params, service="ClinVar esummary"
        )
        result = (summary or {}).get("result", {}) if isinstance(summary, dict) else {}
        records: list[dict[str, Any]] = []

        for uid in result.get("uids", []) if isinstance(result, dict) else []:
            rec = result.get(uid) or {}
            germline = rec.get("germline_classification") or {}
            significance = (
                germline.get("description")
                or (rec.get("clinical_significance") or {}).get("description")
                or "not provided"
            )
            significance_norm = " ".join(str(significance).lower().split())
            variation_name = None
            for entry in rec.get("variation_set", []) or []:
                if isinstance(entry, dict) and entry.get("variation_name"):
                    variation_name = entry["variation_name"]
                    break
            records.append(
                {
                    "source": "clinvar",
                    "source_type": "database",
                    "source_id": f"ClinVar:{uid}",
                    "gene": gene_symbol,
                    "title": rec.get("title"),
                    "variation_name": variation_name,
                    "clinical_significance": significance_norm,
                    "review_status": rec.get("review_status") or germline.get("review_status"),
                    "strength": _CLINVAR_STRENGTH.get(significance_norm, "unknown"),
                    "evidence_type": "curated database record",
                }
            )
        return records

    # ------------------------------------------------------------------
    # gnomAD (GraphQL)
    # ------------------------------------------------------------------

    def gnomad_constraint(self, ensembl_gene_id: str, symbol: str | None = None) -> dict[str, Any]:
        """Retrieve gnomAD gene-constraint statistics for an Ensembl gene ID."""
        variables = {"geneId": ensembl_gene_id}
        try:
            data = self._http_request(
                self.gnomad_api,
                json_body={"query": _GNOMAD_CONSTRAINT_QUERY, "variables": variables},
                service="gnomAD API",
            )
        except ExternalServiceError as exc:
            # Fall back to the minimal identity query rather than inventing numbers.
            logger.debug("gnomAD constraint query failed (%s); retrying minimal query", exc)
            data = self._http_request(
                self.gnomad_api,
                json_body={"query": _GNOMAD_MINIMAL_QUERY, "variables": variables},
                service="gnomAD API",
            )
            gene = (data or {}).get("gene") if isinstance(data, dict) else None
            if not isinstance(gene, dict):
                raise ExternalServiceError(f"gnomAD API returned no gene record for {ensembl_gene_id}")
            return {
                "source": "gnomad",
                "source_type": "database",
                "source_id": f"gnomAD:{gene.get('gene_id', ensembl_gene_id)}",
                "gene": symbol,
                "gene_id": gene.get("gene_id"),
                "canonical_transcript_id": gene.get("canonical_transcript_id"),
                "constraint": None,
                "note": "constraint fields unavailable from this gnomAD API version",
            }

        if isinstance(data, dict) and data.get("errors"):
            messages = "; ".join(str(e.get("message", e)) for e in data["errors"])
            raise ExternalServiceError(f"gnomAD API returned errors for {ensembl_gene_id}: {messages}")

        gene = (data or {}).get("gene") if isinstance(data, dict) else None
        if not isinstance(gene, dict):
            raise ExternalServiceError(f"gnomAD API returned no gene record for {ensembl_gene_id}")

        constraint = None
        transcript = gene.get("canonical_transcript_id")
        for block in gene.get("gnomadGenomes") or []:
            for entry in (block or {}).get("gnomadGenes") or []:
                if isinstance(entry, dict) and entry.get("constraint"):
                    constraint = entry["constraint"]
                    transcript = transcript or entry.get("id")
                    break
            if constraint:
                break

        return {
            "source": "gnomad",
            "source_type": "database",
            "source_id": f"gnomAD:{gene.get('gene_id', ensembl_gene_id)}",
            "gene": symbol,
            "gene_id": gene.get("gene_id"),
            "canonical_transcript_id": transcript,
            "constraint": constraint,
        }

    # ------------------------------------------------------------------
    # Grounding
    # ------------------------------------------------------------------

    def gather_grounding(
        self,
        gene_map: dict[str, dict[str, Any]],
        errors: list[str] | None = None,
    ) -> dict[str, Any]:
        """Collect Ensembl/ClinVar/gnomAD evidence for resolved genes."""
        problems = errors if errors is not None else []
        reports: list[dict[str, Any]] = []

        for symbol, info in gene_map.items():
            report: dict[str, Any] = {
                "gene": symbol,
                "ensembl": {
                    key: info[key]
                    for key in ("id", "biotype", "seq_region_name", "start", "end", "strand", "description")
                    if key in info
                },
                "clinvar": [],
                "gnomad": None,
            }
            try:
                report["clinvar"] = self.clinvar_evidence_for_gene(symbol)
            except ExternalServiceError as exc:
                problems.append(f"ClinVar lookup failed for {symbol}: {exc}")

            ensembl_id = info.get("id") or info.get("ensembl_gene_id")
            if ensembl_id:
                try:
                    report["gnomad"] = self.gnomad_constraint(str(ensembl_id), symbol=symbol)
                except ExternalServiceError as exc:
                    problems.append(f"gnomAD lookup failed for {symbol} ({ensembl_id}): {exc}")
            else:
                problems.append(f"gnomAD lookup skipped for {symbol}: no Ensembl stable ID returned")

            reports.append(report)

        return {"genes": reports, "errors": list(problems)}

    def _coverage_confidence(self, reports: list[dict[str, Any]]) -> float:
        """Fraction of requested grounding sources that returned usable data."""
        if not reports:
            return 0.0
        weight_sum = sum(self.coverage_weights.values()) or 1.0
        total = 0.0
        for report in reports:
            score = 0.0
            if report.get("ensembl"):
                score += self.coverage_weights.get("ensembl", 0.0)
            if report.get("clinvar"):
                score += self.coverage_weights.get("clinvar", 0.0)
            if report.get("gnomad"):
                score += self.coverage_weights.get("gnomad", 0.0)
            total += score
        return max(0.0, min(1.0, total / (len(reports) * weight_sum)))

    # ------------------------------------------------------------------
    # Prompt construction
    # ------------------------------------------------------------------

    @staticmethod
    def _evidence_text(item: Any) -> str:
        if isinstance(item, str):
            return item
        if not isinstance(item, dict):
            return str(item)
        parts: list[str] = []
        for key in ("text", "summary", "title", "description", "claim", "content", "answer", "snippet", "name"):
            value = item.get(key)
            if isinstance(value, str) and value.strip():
                parts.append(value.strip())
        if not parts:
            try:
                return json.dumps(item, default=str)[:400]
            except TypeError:
                return str(item)[:400]
        return " ".join(parts)

    def _grounding_blocks(self, grounding: dict[str, Any]) -> list[str]:
        blocks: list[str] = []
        for report in grounding.get("genes", []):
            symbol = report.get("gene")
            ensembl = report.get("ensembl") or {}
            if ensembl:
                blocks.append(
                    f"[ensembl] {symbol}: {ensembl.get('id', 'n/a')} "
                    f"({ensembl.get('biotype', 'n/a')}) at {ensembl.get('seq_region_name', 'n/a')}:"
                    f"{ensembl.get('start', 'n/a')}-{ensembl.get('end', 'n/a')} "
                    f"strand {ensembl.get('strand', 'n/a')}. {ensembl.get('description', '')}".strip()
                )
            clinvar = report.get("clinvar") or []
            if clinvar:
                for record in clinvar[:5]:
                    blocks.append(
                        f"[clinvar] {record.get('source_id')} {record.get('gene')}: "
                        f"{record.get('title') or record.get('variation_name') or 'untitled'} "
                        f"- germline classification: {record.get('clinical_significance')} "
                        f"(review: {record.get('review_status') or 'n/a'})"
                    )
                if len(clinvar) > 5:
                    blocks.append(f"[clinvar] ... {len(clinvar) - 5} additional record(s) for {symbol}")
            else:
                blocks.append(f"[clinvar] no germline records retrieved for {symbol}")
            gnomad = report.get("gnomad")
            if gnomad:
                constraint = gnomad.get("constraint")
                if constraint:
                    blocks.append(
                        f"[gnomad] {gnomad.get('gene_id')} constraint: {json.dumps(constraint, default=str)}"
                    )
                else:
                    blocks.append(f"[gnomad] {gnomad.get('gene_id')} identity resolved; constraint unavailable")
            else:
                blocks.append(f"[gnomad] no constraint data retrieved for {symbol}")
        return blocks

    def _build_reasoning_prompt(
        self,
        hypothesis: str,
        context: list[dict[str, Any]],
        grounding: dict[str, Any],
    ) -> str:
        lines = [
            "You are a biomedical research assistant. Use only the evidence provided below.",
            "If the evidence is insufficient, state that explicitly instead of guessing.",
            "",
            f"HYPOTHESIS: {hypothesis.strip()}",
            "",
            "RETRIEVED EVIDENCE:",
        ]
        blocks = self._grounding_blocks(grounding)
        for index, item in enumerate(context, start=1):
            blocks.append(f"[caller context {index}] {self._evidence_text(item)}")
        lines.extend(blocks if blocks else ["(no external evidence retrieved)"])
        lines.extend(["", "REASONING:", "1.", "2.", "3.", "", "CONCLUSION:"])
        return "\n".join(lines)

    def _build_qa_prompt(
        self,
        question: str,
        context: str | None,
        grounding: dict[str, Any],
    ) -> str:
        lines = [
            "You are a biomedical research assistant. Answer using only the evidence provided.",
            "If the evidence does not answer the question, say so.",
            "",
            f"QUESTION: {question.strip()}",
            "",
            "RETRIEVED EVIDENCE:",
        ]
        blocks = self._grounding_blocks(grounding)
        if context:
            blocks.append(f"[caller context] {context}")
        lines.extend(blocks if blocks else ["(no external evidence retrieved)"])
        lines.extend(["", "ANSWER:"])
        return "\n".join(lines)

    # ------------------------------------------------------------------
    # Scientific reasoning
    # ------------------------------------------------------------------

    def reason_about_hypothesis(
        self,
        hypothesis: str,
        context: list[dict[str, Any]] | None = None,
    ) -> ReasoningResult:
        """Reason about *hypothesis* using live Ensembl/ClinVar/gnomAD grounding.

        Raises
        ------
        DependencyMissingError
            If no generation backend (``transformers`` or ``huggingface_hub``) is available.
        ExternalServiceError
            If the generation backend itself fails.
        """
        context_items = list(context or [])
        cache_key = self._cache_key("reason", hypothesis, context_items)
        cached = self._cache_get(cache_key)
        if cached is not None:
            return cached

        backend = self._build_backend()  # fail closed before spending network calls

        errors: list[str] = []
        retrieval_text = " ".join([hypothesis] + [self._evidence_text(item) for item in context_items])
        gene_map = self.resolve_genes(retrieval_text, errors=errors)
        grounding = self.gather_grounding(gene_map, errors=errors)

        prompt = self._build_reasoning_prompt(hypothesis, context_items, grounding)
        output = backend.generate(
            prompt,
            max_new_tokens=self.max_new_tokens,
            stop=("\n\n\n", "HYPOTHESIS:", "USER:", "###"),
        )

        reports = grounding.get("genes", [])
        confidence = self._coverage_confidence(reports)
        genes = list(gene_map)
        clinvar_total = sum(len(r.get("clinvar") or []) for r in reports)
        gnomad_total = sum(1 for r in reports if r.get("gnomad"))

        chain = [
            f"Extracted {len(genes)} Ensembl-validated gene symbol(s): {', '.join(genes) if genes else 'none'}",
            (
                f"Ensembl resolved {len(gene_map)} candidate symbol(s) to stable IDs"
                if gene_map
                else "No gene symbols detected; reasoning limited to caller-supplied context"
            ),
            f"ClinVar retrieved {clinvar_total} germline record(s) across {sum(1 for r in reports if r.get('clinvar'))} gene(s)",
            f"gnomAD constraint retrieved for {gnomad_total}/{len(reports)} gene(s)" if reports else "gnomAD not queried",
            f"Generated conclusion with backend '{backend.kind}' model '{self.model_name}'",
            f"Grounding coverage confidence: {confidence:.3f}",
        ]
        if errors:
            chain.append(f"Grounding issues: {len(errors)} (see 'errors' field)")

        evidence: list[dict[str, Any]] = []
        for report in reports:
            evidence.extend(report.get("clinvar") or [])
            if report.get("gnomad"):
                evidence.append(report["gnomad"])
            if report.get("ensembl"):
                evidence.append(
                    {
                        "source": "ensembl",
                        "source_type": "database",
                        "source_id": report["ensembl"].get("id"),
                        "gene": report["gene"],
                        **report["ensembl"],
                    }
                )
        evidence.extend(context_items)

        result = ReasoningResult(
            conclusion=output or "Model returned an empty completion.",
            confidence=confidence,
            evidence=evidence,
            reasoning_chain=chain,
            genes=genes,
            grounding=grounding,
            model=f"{backend.kind}:{self.model_name}",
            raw_output=output,
            errors=errors,
        )
        self._cache_set(cache_key, result)
        return result

    # ------------------------------------------------------------------
    # Evidence synthesis
    # ------------------------------------------------------------------

    @staticmethod
    def _tokenize(text: str) -> set[str]:
        return {t for t in _TOKEN_RE.findall((text or "").lower()) if t not in _NON_GENE_TOKENS}

    def _lexical_relevance(self, hypothesis: str, evidence_text: str) -> float:
        hypothesis_terms = self._tokenize(hypothesis)
        if not hypothesis_terms:
            return 0.0
        evidence_terms = self._tokenize(evidence_text)
        if not evidence_terms:
            return 0.0
        return len(hypothesis_terms & evidence_terms) / len(hypothesis_terms)

    def _infer_stance(self, item: dict[str, Any]) -> str:
        for key in ("direction", "stance", "polarity"):
            value = str(item.get(key, "")).strip().lower()
            if value in _SUPPORTING_WORDS:
                return "supporting"
            if value in _CONTRADICTING_WORDS:
                return "contradicting"
            if value in _NEUTRAL_WORDS:
                return "neutral"
        if isinstance(item.get("supports"), bool):
            return "supporting" if item["supports"] else "contradicting"

        significance = " ".join(str(item.get("clinical_significance", "")).lower().split())
        if significance and significance in _CLINVAR_STANCE:
            return _CLINVAR_STANCE[significance]

        p_value = item.get("p_value")
        if isinstance(p_value, (int, float)) and p_value <= self.significance_alpha:
            effect = str(
                item.get("effect_direction")
                or item.get("direction_of_effect")
                or item.get("effect")
                or ""
            ).strip().lower()
            if effect in _SUPPORTING_WORDS:
                return "supporting"
            if effect in _CONTRADICTING_WORDS:
                return "contradicting"
            odds = item.get("odds_ratio") or item.get("hazard_ratio")
            if isinstance(odds, (int, float)) and odds != 1.0:
                return "supporting" if odds > 1.0 else "contradicting"
        return "neutral"

    def _source_weight(self, item: dict[str, Any]) -> float:
        raw = str(item.get("source_type") or item.get("source") or "").strip().lower()
        for key, weight in self.source_weights.items():
            if key != "default" and key in raw:
                return weight
        return self.source_weights["default"]

    def _item_strength(self, item: dict[str, Any]) -> str:
        strength = str(item.get("strength", "")).strip().lower()
        if strength in self.strength_weights:
            return strength
        significance = " ".join(str(item.get("clinical_significance", "")).lower().split())
        return _CLINVAR_STRENGTH.get(significance, "unknown")

    def synthesize_evidence(
        self,
        hypothesis: str,
        evidence_sources: list[dict[str, Any]],
        *,
        enrich: bool = True,
    ) -> dict[str, Any]:
        """Weigh supporting vs contradicting evidence and report knowledge gaps.

        Confidence is ``support_weight / (support_weight + contradict_weight)`` and is
        ``0.0`` when no directional evidence exists (fail closed, never 0.5 by default).
        """
        errors: list[str] = []
        sources = [dict(item) for item in (evidence_sources or []) if isinstance(item, dict)]

        if enrich:
            try:
                gene_map = self.resolve_genes(hypothesis, errors=errors)
                grounding = self.gather_grounding(gene_map, errors=errors)
                for report in grounding.get("genes", []):
                    sources.extend(report.get("clinvar") or [])
                    if report.get("gnomad"):
                        sources.append(report["gnomad"])
            except ExternalServiceError as exc:
                errors.append(str(exc))

        supporting: list[dict[str, Any]] = []
        contradicting: list[dict[str, Any]] = []
        neutral: list[dict[str, Any]] = []
        support_weight = 0.0
        contradict_weight = 0.0

        for item in sources:
            text = self._evidence_text(item)
            relevance = item.get("relevance")
            if not isinstance(relevance, (int, float)):
                relevance = self._lexical_relevance(hypothesis, text)
            relevance = max(0.0, min(1.0, float(relevance)))

            stance = self._infer_stance(item)
            weight = relevance * self.strength_weights.get(self._item_strength(item), 0.2) * self._source_weight(item)

            enriched = dict(item)
            enriched.setdefault("computed_relevance", round(relevance, 4))
            enriched["stance"] = stance
            enriched["weight"] = round(weight, 6)

            if stance == "supporting":
                supporting.append(enriched)
                support_weight += weight
            elif stance == "contradicting":
                contradicting.append(enriched)
                contradict_weight += weight
            else:
                neutral.append(enriched)

        denominator = support_weight + contradict_weight
        confidence = (support_weight / denominator) if denominator > 0 else 0.0

        gaps: list[str] = []
        if not sources:
            gaps.append("No evidence supplied and no external records could be retrieved")
        if not supporting:
            gaps.append("No supporting evidence identified")
        if not contradicting:
            gaps.append("No contradicting evidence identified")
        if len(supporting) < self.min_supporting_for_coverage:
            gaps.append(
                f"Supporting evidence limited to {len(supporting)} item(s) "
                f"(target >= {self.min_supporting_for_coverage})"
            )
        if not any(
            any(marker in self._evidence_text(item).lower() for marker in _EXPERIMENTAL_MARKERS)
            or "experimental" in str(item.get("evidence_type", "")).lower()
            for item in sources
        ):
            gaps.append("No direct experimental validation found among the evidence items")
        for message in errors:
            gaps.append(f"Grounding unavailable: {message}")

        synthesis = EvidenceSynthesis(
            hypothesis=hypothesis,
            supporting_evidence=supporting,
            contradicting_evidence=contradicting,
            confidence_score=round(confidence, 6),
            knowledge_gaps=gaps,
            neutral_evidence=neutral,
            errors=errors,
            weights={
                "support": round(support_weight, 6),
                "contradict": round(contradict_weight, 6),
                "neutral_items": len(neutral),
            },
        )
        return asdict(synthesis)

    # ------------------------------------------------------------------
    # Biomedical QA
    # ------------------------------------------------------------------

    def answer_question(self, question: str, context: str | None = None) -> dict[str, Any]:
        """Answer a biomedical question from retrieved evidence via a real model."""
        cache_key = self._cache_key("qa", question, context)
        cached = self._cache_get(cache_key)
        if cached is not None:
            return cached

        backend = self._build_backend()

        errors: list[str] = []
        gene_map = self.resolve_genes(f"{question} {context or ''}", errors=errors)
        grounding = self.gather_grounding(gene_map, errors=errors)

        prompt = self._build_qa_prompt(question, context, grounding)
        answer = backend.generate(
            prompt,
            max_new_tokens=self.max_new_tokens,
            stop=("\n\n\n", "QUESTION:", "USER:", "###"),
        )

        reports = grounding.get("genes", [])
        payload = {
            "question": question,
            "answer": answer or "Model returned an empty completion.",
            "confidence": round(self._coverage_confidence(reports), 6),
            "model": f"{backend.kind}:{self.model_name}",
            "context_used": context is not None,
            "genes": list(gene_map),
            "grounding": grounding,
            "errors": errors,
        }
        self._cache_set(cache_key, payload)
        return payload

    # ------------------------------------------------------------------
    # Batch processing / cache
    # ------------------------------------------------------------------

    def batch_reason(
        self,
        hypotheses: list[str],
        max_batch_size: int = 10,
        context: list[dict[str, Any]] | None = None,
    ) -> list[ReasoningResult]:
        """Reason over up to ``max_batch_size`` hypotheses (extras are dropped with a warning)."""
        if len(hypotheses) > max_batch_size:
            logger.warning(
                "batch_reason received %d hypotheses but max_batch_size=%d; %d dropped",
                len(hypotheses),
                max_batch_size,
                len(hypotheses) - max_batch_size,
            )
        return [
            self.reason_about_hypothesis(hypothesis, context)
            for hypothesis in hypotheses[:max_batch_size]
        ]

    def _cache_key(self, *parts: Any) -> str:
        digest = hashlib.sha256()
        digest.update(self.model_name.encode("utf-8"))
        for part in parts:
            digest.update(b"\x00")
            digest.update(json.dumps(part, sort_keys=True, default=str).encode("utf-8"))
        return digest.hexdigest()

    def _cache_get(self, key: str) -> Any:
        if not self.enable_caching:
            return None
        entry = self._cache.get(key)
        if entry is None:
            return None
        expires_at, value = entry
        if self.cache_ttl is not None and time.monotonic() > expires_at:
            self._cache.pop(key, None)
            return None
        return value

    def _cache_set(self, key: str, value: Any) -> None:
        if not self.enable_caching:
            return
        if len(self._cache) >= self.cache_max_entries:
            oldest = min(self._cache.items(), key=lambda kv: kv[1][0])[0]
            self._cache.pop(oldest, None)
        ttl = self.cache_ttl if self.cache_ttl is not None else float("inf")
        self._cache[key] = (time.monotonic() + ttl, value)

    def clear_cache(self) -> None:
        """Clear the reasoning/QA cache."""
        self._cache.clear()
        logger.info("HuggingScience connector cache cleared")
