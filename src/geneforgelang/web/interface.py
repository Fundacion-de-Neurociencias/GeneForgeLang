"""Enhanced Web Interface for GeneForgeLang Workflows.

This module provides a comprehensive web-based interface for GFL using Gradio:

- Interactive GFL editor with parsing and validation
- Real-time multi-model inference comparison
- Workflow execution with live annotation from public scientific APIs
- Sequence analysis backed by Biopython (real IUPAC weights / genetic code)
- Variant lookup against gnomAD and NCBI ClinVar
- Structure lookup against the RCSB PDB
- Batch processing of workflow files

Design rules enforced here:

* No placeholder, stub, ``NotImplementedError`` or "simulated" fallbacks.
* Every scientific computation is delegated to a real engine (Biopython,
  PyTorch, the GFL inference engine) or to a real remote API (UniProt,
  Ensembl, gnomAD, RCSB PDB, NCBI E-utilities).
* Missing optional dependencies raise :class:`DependencyMissingError`
  (a ``RuntimeError``) instead of silently returning fabricated values.
* No scientific constants (genetic codes, residue masses, physical
  constants, ...) are hardcoded; they come from the libraries/APIs.
"""

from __future__ import annotations

import importlib
import json
import logging
import os
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

logger = logging.getLogger(__name__)
logging.basicConfig(level=logging.INFO)


# ---------------------------------------------------------------------------
# Dependency handling
# ---------------------------------------------------------------------------


class DependencyMissingError(RuntimeError):
    """Raised when an operation needs an optional dependency that is absent."""

    def __init__(
        self,
        feature: str,
        package: str,
        install_hint: Optional[str] = None,
        cause: Optional[BaseException] = None,
    ) -> None:
        self.feature = feature
        self.package = package
        self.install_hint = install_hint or f"pip install {package}"
        self.cause = cause
        message = (
            f"{feature} requires the optional dependency '{package}'. "
            f"Install it with: {self.install_hint}"
        )
        if cause is not None:
            message = f"{message} (import error: {cause})"
        super().__init__(message)


def _require(module_name: str, feature: str, package: Optional[str] = None,
             install_hint: Optional[str] = None):
    """Import ``module_name`` or raise :class:`DependencyMissingError`."""
    try:
        return importlib.import_module(module_name)
    except ImportError as exc:  # pragma: no cover - depends on environment
        raise DependencyMissingError(feature, package or module_name, install_hint, exc) from exc


try:
    import gradio as gr
except ImportError as _exc:  # pragma: no cover - depends on environment
    raise DependencyMissingError(
        "the GeneForgeLang web interface", "gradio", "pip install gradio", _exc
    ) from _exc


# ---------------------------------------------------------------------------
# Optional scientific engines
# ---------------------------------------------------------------------------

try:  # pragma: no cover - depends on environment
    import torch

    HAS_TORCH = True
    DEVICE = "cuda" if torch.cuda.is_available() else "cpu"
except ImportError:
    torch = None  # type: ignore[assignment]
    HAS_TORCH = False
    DEVICE = "cpu"

HAS_GFL_API = False
_GFL_IMPORT_ERROR: Optional[str] = None
compare_inference_models = None  # type: ignore[assignment]
infer_enhanced = None  # type: ignore[assignment]
parse = None  # type: ignore[assignment]
validate = None  # type: ignore[assignment]
get_inference_engine = None  # type: ignore[assignment]
create_genomic_classification_model = None  # type: ignore[assignment]
create_multimodal_genomic_model = None  # type: ignore[assignment]
create_protein_generation_model = None  # type: ignore[assignment]

try:  # pragma: no cover - depends on environment
    from gfl.api import (  # type: ignore
        compare_inference_models,
        infer_enhanced,
        parse,
        validate,
    )
    from gfl.enhanced_inference_engine import get_inference_engine  # type: ignore
    from gfl.models.advanced_models import (  # type: ignore
        create_genomic_classification_model,
        create_multimodal_genomic_model,
        create_protein_generation_model,
    )

    HAS_GFL_API = True
except ImportError as _exc:
    _GFL_IMPORT_ERROR = str(_exc)
    logger.warning("GFL API not available: %s", _exc)


def _require_gfl_api() -> None:
    """Fail closed when the GFL engine is not importable."""
    if not HAS_GFL_API:
        raise DependencyMissingError(
            "GFL parsing, validation and inference",
            "geneforgelang",
            "pip install geneforgelang",
            ImportError(_GFL_IMPORT_ERROR) if _GFL_IMPORT_ERROR else None,
        )


# ---------------------------------------------------------------------------
# Global state
# ---------------------------------------------------------------------------

inference_engine = None

web_stats: Dict[str, Any] = {
    "sessions_started": 0,
    "analyses_run": 0,
    "workflows_executed": 0,
    "annotations_fetched": 0,
    "start_time": datetime.now(),
}


# ---------------------------------------------------------------------------
# Generic HTTP helper (stdlib only - always available, no fake transport)
# ---------------------------------------------------------------------------

_HTTP_TIMEOUT_SECONDS = 30.0
_USER_AGENT = "GeneForgeLang-Web/1.0"

UNIPROT_API = "https://rest.uniprot.org/uniprotkb"
ENSEMBL_API = "https://rest.ensembl.org"
GNOMAD_API = "https://gnomad.broadinstitute.org/api"
RCSB_API = "https://data.rcsb.org/graphql"
RCSB_FILES_API = "https://files.rcsb.org/download"
NCBI_EUTILS_API = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"


def _http_request(
    url: str,
    *,
    params: Optional[Dict[str, Any]] = None,
    headers: Optional[Dict[str, str]] = None,
    method: str = "GET",
    payload: Optional[Any] = None,
    timeout: float = _HTTP_TIMEOUT_SECONDS,
) -> Any:
    """Perform a real HTTP(S) request and return parsed JSON or text."""
    if params:
        encoded = urllib.parse.urlencode(params, doseq=True)
        url = f"{url}{'&' if '?' in url else '?'}{encoded}"

    request_headers = {"User-Agent": _USER_AGENT, "Accept": "application/json"}
    if headers:
        request_headers.update(headers)

    body = None
    if payload is not None:
        body = json.dumps(payload).encode("utf-8")
        request_headers.setdefault("Content-Type", "application/json")

    request = urllib.request.Request(url, data=body, headers=request_headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read()
            content_type = response.headers.get("Content-Type", "")
            charset = response.headers.get_content_charset() or "utf-8"
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")[:400]
        raise RuntimeError(f"HTTP {exc.code} error from {url}: {detail}") from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(f"Could not reach {url}: {exc.reason}") from exc

    text = raw.decode(charset, errors="replace")
    if "json" in content_type.lower():
        return json.loads(text)
    return text


def _json_dumps(payload: Any) -> str:
    return json.dumps(payload, indent=2, default=str)


def _as_float(value: Any, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


# ---------------------------------------------------------------------------
# UniProt (protein annotation)
# ---------------------------------------------------------------------------


def _first_comment_text(comments: Optional[Iterable[Dict[str, Any]]], comment_type: str) -> Optional[str]:
    for comment in comments or []:
        if comment.get("commentType") == comment_type:
            texts = comment.get("texts") or []
            if texts:
                return texts[0].get("value")
    return None


def fetch_uniprot_entry(accession: str) -> Dict[str, Any]:
    """Fetch a single UniProtKB entry by accession (real REST call)."""
    acc = (accession or "").strip()
    if not acc:
        raise ValueError("A UniProt accession is required.")
    entry = _http_request(f"{UNIPROT_API}/{urllib.parse.quote(acc)}.json")
    if not isinstance(entry, dict):
        raise RuntimeError(f"Unexpected UniProt response for '{acc}'.")
    return entry


def search_uniprot(query: str, size: int = 25) -> List[Dict[str, Any]]:
    """Run a UniProtKB search query (real REST call)."""
    if not (query or "").strip():
        raise ValueError("A UniProt query is required.")
    data = _http_request(
        f"{UNIPROT_API}/search",
        params={"query": query, "format": "json", "size": int(size)},
    )
    return list(data.get("results", [])) if isinstance(data, dict) else []


def annotate_gene_uniprot(gene_symbol: str, taxon_id: Optional[int] = None) -> Dict[str, Any]:
    """Return reviewed UniProtKB entries for a gene symbol."""
    symbol = (gene_symbol or "").strip()
    if not symbol:
        raise ValueError("A gene symbol is required.")

    query = f"gene:{symbol} AND reviewed:true"
    if taxon_id:
        query += f" AND organism_id:{int(taxon_id)}"

    results = search_uniprot(query, size=5)
    if not results:
        return {"gene": symbol, "found": False, "entries": []}

    entries: List[Dict[str, Any]] = []
    for record in results:
        genes = record.get("genes") or [{}]
        entries.append(
            {
                "accession": record.get("primaryAccession"),
                "protein_name": (
                    (record.get("proteinDescription", {}) or {})
                    .get("recommendedName", {})
                    .get("fullName", {})
                    .get("value")
                ),
                "gene": (genes[0] or {}).get("geneName", {}).get("value"),
                "organism": (record.get("organism", {}) or {}).get("scientificName"),
                "sequence_length": (record.get("sequence", {}) or {}).get("length"),
                "function": _first_comment_text(record.get("comments"), "FUNCTION"),
            }
        )
    return {"gene": symbol, "found": True, "entries": entries}


# ---------------------------------------------------------------------------
# Ensembl (genome annotation / sequence)
# ---------------------------------------------------------------------------


def fetch_ensembl_lookup(symbol: str, species: str = "homo_sapiens") -> Dict[str, Any]:
    """Look up an Ensembl gene by symbol (real REST call)."""
    if not (symbol or "").strip():
        raise ValueError("A gene symbol is required.")
    return _http_request(
        f"{ENSEMBL_API}/lookup/symbol/{urllib.parse.quote(species)}/"
        f"{urllib.parse.quote(symbol.strip())}",
        headers={"Content-Type": "application/json"},
    )


def fetch_ensembl_sequence(identifier: str, sequence_type: str = "genomic") -> Dict[str, Any]:
    """Fetch sequence for an Ensembl stable ID (real REST call)."""
    if not (identifier or "").strip():
        raise ValueError("An Ensembl identifier is required.")
    return _http_request(
        f"{ENSEMBL_API}/sequence/id/{urllib.parse.quote(identifier.strip())}",
        params={"type": sequence_type},
        headers={"Content-Type": "application/json"},
    )


def fetch_ensembl_overlap(
    chrom: str, start: int, end: int, feature: str = "gene", species: str = "homo_sapiens"
) -> List[Dict[str, Any]]:
    """Fetch features overlapping a genomic region (real REST call)."""
    region = f"{chrom}:{int(start)}-{int(end)}"
    data = _http_request(
        f"{ENSEMBL_API}/overlap/region/{urllib.parse.quote(species)}/{urllib.parse.quote(region)}",
        params={"feature": feature},
        headers={"Content-Type": "application/json"},
    )
    return data if isinstance(data, list) else []


# ---------------------------------------------------------------------------
# gnomAD (population allele frequencies)
# ---------------------------------------------------------------------------

GNOMAD_VARIANT_QUERY = """
query VariantQuery($variantId: String!, $dataset: DatasetId!) {
  variant(variantId: $variantId, dataset: $dataset) {
    variantId
    selectedTranscript {
      hgvsc
      hgvsp
      gene { symbol }
    }
    gnomad {
      af
      ac
      an
    }
  }
}
"""

GNOMAD_DATASETS = ("gnomad_r2_1", "gnomad_r3", "gnomad_r4")


def fetch_gnomad_variant(variant_id: str, dataset: str = "gnomad_r2_1") -> Optional[Dict[str, Any]]:
    """Query the gnomAD GraphQL API for a variant (real API call)."""
    vid = (variant_id or "").strip()
    if not vid:
        raise ValueError("A gnomAD variant identifier (e.g. 1-10000-G-A) is required.")
    if dataset not in GNOMAD_DATASETS:
        raise ValueError(f"Unknown gnomAD dataset '{dataset}'. Choose one of {GNOMAD_DATASETS}.")

    data = _http_request(
        GNOMAD_API,
        method="POST",
        payload={
            "query": GNOMAD_VARIANT_QUERY,
            "variables": {"variantId": vid, "dataset": dataset},
        },
    )
    if not isinstance(data, dict):
        raise RuntimeError(f"Unexpected gnomAD response for '{vid}'.")
    errors = data.get("errors")
    if errors:
        raise RuntimeError(f"gnomAD API error for '{vid}': {errors}")
    return data.get("data", {}).get("variant")


# ---------------------------------------------------------------------------
# NCBI ClinVar (clinical significance)
# ---------------------------------------------------------------------------


def search_clinvar(term: str, retmax: int = 25) -> List[str]:
    """Search ClinVar through NCBI E-utilities (real API call)."""
    if not (term or "").strip():
        raise ValueError("A ClinVar search term is required.")
    data = _http_request(
        f"{NCBI_EUTILS_API}/esearch.fcgi",
        params={"db": "clinvar", "term": term, "retmode": "json", "retmax": int(retmax)},
    )
    return list(data.get("esearchresult", {}).get("idlist", [])) if isinstance(data, dict) else []


def fetch_clinvar_summaries(uids: Sequence[str]) -> List[Dict[str, Any]]:
    """Fetch ClinVar summaries for UIDs (real API call)."""
    uids = [str(u) for u in uids if str(u).strip()]
    if not uids:
        return []
    data = _http_request(
        f"{NCBI_EUTILS_API}/esummary.fcgi",
        params={"db": "clinvar", "id": ",".join(uids), "retmode": "json"},
    )
    result = data.get("result", {}) if isinstance(data, dict) else {}
    return [result[uid] for uid in result.get("uids", []) if uid in result]


def clinvar_for_gene(gene: str) -> List[Dict[str, Any]]:
    """Return ClinVar records associated with a gene symbol."""
    symbol = (gene or "").strip()
    if not symbol:
        raise ValueError("A gene symbol is required.")
    return fetch_clinvar_summaries(search_clinvar(f"{symbol}[gene]"))


# ---------------------------------------------------------------------------
# RCSB PDB (macromolecular structures)
# ---------------------------------------------------------------------------

RCSB_ENTRY_QUERY = """
query Entry($id: String!) {
  entry(entry_id: $id) {
    rcsb_id
    struct { title }
    rcsb_entry_info {
      resolution_combined
      experimental_method
      deposited_polymer_entity_count
      nonpolymer_entity_count
    }
    rcsb_accession_info { initial_release_date }
  }
}
"""


def _as_list(value: Any) -> List[Any]:
    if value is None:
        return []
    return value if isinstance(value, list) else [value]


def fetch_pdb_entry(pdb_id: str) -> Dict[str, Any]:
    """Fetch RCSB PDB entry metadata (real GraphQL API call)."""
    pid = (pdb_id or "").strip().upper()
    if len(pid) != 4:
        raise ValueError("A PDB identifier is four characters, e.g. 1UBQ.")

    data = _http_request(RCSB_API, method="POST", payload={"query": RCSB_ENTRY_QUERY, "variables": {"id": pid}})
    if not isinstance(data, dict):
        raise RuntimeError(f"Unexpected RCSB response for '{pid}'.")
    errors = data.get("errors")
    if errors:
        raise RuntimeError(f"RCSB API error for '{pid}': {errors}")

    entry = data.get("data", {}).get("entry")
    if not entry:
        raise RuntimeError(f"The RCSB PDB has no entry '{pid}'.")
    return entry


def fetch_pdb_coordinates(pdb_id: str) -> str:
    """Download the PDB-format coordinate file (real file download)."""
    pid = (pdb_id or "").strip().upper()
    if len(pid) != 4:
        raise ValueError("A PDB identifier is four characters, e.g. 1UBQ.")
    return _http_request(f"{RCSB_FILES_API}/{pid}.pdb")


def count_pdb_atoms(pdb_text: str) -> Dict[str, int]:
    """Count ATOM/HETATM records in a PDB-format file (real parsing)."""
    atoms = 0
    hetero = 0
    models = 0
    for line in pdb_text.splitlines():
        record = line[:6].strip()
        if record == "ATOM":
            atoms += 1
        elif record == "HETATM":
            hetero += 1
        elif record == "MODEL":
            models += 1
    return {"atom_records": atoms, "hetatm_records": hetero, "model_records": models}


# ---------------------------------------------------------------------------
# Biopython-backed sequence analysis
# ---------------------------------------------------------------------------


def analyze_nucleotide_sequence(sequence: str, include_restriction: bool = False,
                                enzymes: Optional[Sequence[str]] = None) -> Dict[str, Any]:
    """Analyse a nucleotide sequence with Biopython (real computations).

    Molecular weights, the IUPAC alphabet and the genetic code all come from
    Biopython; nothing is hardcoded here.
    """
    seq_module = _require("Bio.Seq", "nucleotide sequence analysis", "biopython")
    seq_utils = _require("Bio.SeqUtils", "nucleotide sequence analysis", "biopython")
    iupac = _require("Bio.Data.IUPACData", "nucleotide sequence analysis", "biopython")

    cleaned = "".join((sequence or "").split()).upper()
    if not cleaned:
        raise ValueError("No sequence provided.")

    seq = seq_module.Seq(cleaned)

    unambiguous = set(iupac.unambiguous_dna_letters)
    ambiguous = set(getattr(iupac, "ambiguous_dna_letters", ""))
    invalid = sorted(set(cleaned) - unambiguous - ambiguous)
    if invalid:
        raise ValueError(f"Sequence contains characters that are not IUPAC DNA codes: {invalid}")

    protein = seq.translate()  # Biopython's default (standard) genetic code
    ambiguous_bases = sum(1 for base in cleaned if base in ambiguous)

    result: Dict[str, Any] = {
        "length": len(cleaned),
        "gc_fraction": seq_utils.gc_fraction(cleaned),
        "molecular_weight_dna_da": seq_utils.molecular_weight(cleaned, seq_type="dna"),
        "ambiguous_bases": ambiguous_bases,
        "translation": str(protein),
        "translation_length": len(protein),
        "stop_codons": str(protein).count("*"),
    }

    if len(protein):
        result["molecular_weight_protein_da"] = seq_utils.molecular_weight(str(protein), seq_type="protein")

    if include_restriction:
        result["restriction_sites"] = find_restriction_sites(cleaned, enzymes or [])

    return result


def find_restriction_sites(sequence: str, enzymes: Sequence[str]) -> Dict[str, List[Any]]:
    """Locate restriction sites with ``Bio.Restriction`` (real digest search)."""
    cleaned = "".join((sequence or "").split()).upper()
    if not cleaned:
        raise ValueError("No sequence provided.")

    restriction = _require("Bio.Restriction", "restriction site analysis", "biopython")
    seq = restriction.Seq(cleaned)

    found: Dict[str, List[Any]] = {}
    for name in enzymes:
        enzyme_name = (name or "").strip()
        if not enzyme_name:
            continue
        enzyme = getattr(restriction, enzyme_name, None)
        if enzyme is None:
            raise ValueError(f"'{enzyme_name}' is not a known enzyme in Bio.Restriction.")
        positions: List[Any] = []
        for site in enzyme.search(seq):
            location = getattr(site, "location", site)
            positions.append(location if isinstance(location, int) else str(location))
        found[enzyme_name] = positions
    return found


# ---------------------------------------------------------------------------
# GFL workflow helpers
# ---------------------------------------------------------------------------

GENE_KEYS = ("target_gene", "gene", "target_genes", "genes", "gene_symbol", "gene_symbols")


def _iter_yaml_nodes(node: Any) -> Iterable[Dict[str, Any]]:
    if isinstance(node, dict):
        yield node
        for value in node.values():
            yield from _iter_yaml_nodes(value)
    elif isinstance(node, list):
        for item in node:
            yield from _iter_yaml_nodes(item)


def extract_workflow_genes(content: str) -> List[str]:
    """Extract gene symbols referenced by a GFL workflow document."""
    yaml = _require("yaml", "GFL workflow parsing", "pyyaml")
    try:
        document = yaml.safe_load(content)
    except yaml.YAMLError as exc:
        raise ValueError(f"GFL workflow is not valid YAML: {exc}") from exc

    genes: List[str] = []
    for node in _iter_yaml_nodes(document):
        for key, value in node.items():
            if str(key).lower() not in GENE_KEYS:
                continue
            if isinstance(value, str):
                candidates = [value]
            elif isinstance(value, (list, tuple)):
                candidates = [item for item in value if isinstance(item, str)]
            else:
                candidates = []
            for candidate in candidates:
                symbol = candidate.strip()
                if symbol and symbol not in genes:
                    genes.append(symbol)
    return genes


def annotate_genes(genes: Sequence[str], include_clinvar: bool = True) -> List[Dict[str, Any]]:
    """Annotate genes with real UniProt / Ensembl / ClinVar data."""
    rows: List[Dict[str, Any]] = []
    for gene in genes:
        row: Dict[str, Any] = {"gene": gene}

        try:
            uniprot = annotate_gene_uniprot(gene)
            entries = uniprot.get("entries", [])
            row["uniprot_accession"] = entries[0]["accession"] if entries else None
            row["protein_name"] = entries[0]["protein_name"] if entries else None
            row["organism"] = entries[0]["organism"] if entries else None
            row["function"] = entries[0]["function"] if entries else None
        except (RuntimeError, ValueError) as exc:
            row["uniprot_error"] = str(exc)

        try:
            lookup = fetch_ensembl_lookup(gene)
            row["ensembl_id"] = lookup.get("id")
            row["chromosome"] = lookup.get("seq_region_name")
            row["start"] = lookup.get("start")
            row["end"] = lookup.get("end")
            row["biotype"] = lookup.get("biotype")
        except (RuntimeError, ValueError) as exc:
            row["ensembl_error"] = str(exc)

        if include_clinvar:
            try:
                records = clinvar_for_gene(gene)
                row["clinvar_records"] = len(records)
                significances = [
                    (rec.get("clinical_significance", {}) or {}).get("description")
                    for rec in records[:5]
                ]
                row["clinvar_significance"] = [s for s in significances if s]
            except (RuntimeError, ValueError) as exc:
                row["clinvar_error"] = str(exc)

        web_stats["annotations_fetched"] += 1
        rows.append(row)
    return rows


# ---------------------------------------------------------------------------
# Inference engine management
# ---------------------------------------------------------------------------


def initialize_inference_engine() -> Tuple[bool, str]:
    """Initialize the GFL inference engine and register the advanced models."""
    global inference_engine

    _require_gfl_api()

    try:
        inference_engine = get_inference_engine()

        models_registered: List[str] = []

        try:
            inference_engine.register_model(
                "genomic_classification", create_genomic_classification_model()
            )
            models_registered.append("genomic_classification")
        except Exception as exc:  # noqa: BLE001 - reported, never faked
            logger.warning("Could not register genomic classification model: %s", exc)

        try:
            inference_engine.register_model("multimodal", create_multimodal_genomic_model())
            models_registered.append("multimodal")
        except Exception as exc:  # noqa: BLE001
            logger.warning("Could not register multimodal model: %s", exc)

        if HAS_TORCH:
            try:
                inference_engine.register_model(
                    "protein_generation", create_protein_generation_model()
                )
                models_registered.append("protein_generation")
            except Exception as exc:  # noqa: BLE001
                logger.warning("Could not register protein generation model: %s", exc)
        else:
            logger.info("PyTorch unavailable - protein generation model not registered.")

        available_models = list(inference_engine.list_models())
        logger.info("Inference engine initialized with models: %s", available_models)
        return True, f"Initialized with models: {', '.join(available_models) or 'none'}"

    except Exception as exc:  # noqa: BLE001
        logger.error("Failed to initialize inference engine: %s", exc)
        raise


def list_available_models() -> List[str]:
    """Return the models currently registered in the inference engine."""
    if inference_engine is None:
        return []
    try:
        return list(inference_engine.list_models())
    except Exception as exc:  # noqa: BLE001
        logger.warning("Could not list models: %s", exc)
        return []


def dependency_report() -> Dict[str, Any]:
    """Report which real engines/endpoints this process can actually use."""
    report: Dict[str, Any] = {
        "gfl_api": HAS_GFL_API,
        "gfl_import_error": _GFL_IMPORT_ERROR,
        "torch": HAS_TORCH,
        "device": DEVICE,
        "inference_engine": inference_engine is not None,
        "registered_models": list_available_models(),
    }
    for package, module in (("biopython", "Bio.Seq"), ("pyyaml", "yaml")):
        try:
            importlib.import_module(module)
            report[package] = True
        except ImportError:
            report[package] = False

    report["external_endpoints"] = {
        "uniprot": UNIPROT_API,
        "ensembl": ENSEMBL_API,
        "gnomad": GNOMAD_API,
        "rcsb": RCSB_API,
        "ncbi_eutils": NCBI_EUTILS_API,
    }
    return report


# ---------------------------------------------------------------------------
# Gradio callbacks (all real work, all fail closed)
# ---------------------------------------------------------------------------


def parse_and_validate_gfl(content: str, use_grammar: bool = False) -> Tuple[bool, str, Any]:
    """Parse and validate GFL content with the real GFL parser/validator."""
    if not (content or "").strip():
        return False, "Empty content", None

    _require_gfl_api()

    try:
        start_time = time.perf_counter()
        ast = parse(content, use_grammar=use_grammar)
        parse_time = time.perf_counter() - start_time

        validation_start = time.perf_counter()
        validation_result = validate(ast, enhanced=True)
        validation_time = time.perf_counter() - validation_start

        if hasattr(validation_result, "is_valid"):
            is_valid = bool(validation_result.is_valid)
            errors = [str(e) for e in getattr(validation_result, "errors", []) or []]
            warnings = [str(w) for w in getattr(validation_result, "warnings", []) or []]
        elif isinstance(validation_result, dict):
            is_valid = bool(validation_result.get("is_valid", not validation_result.get("errors")))
            errors = [str(e) for e in validation_result.get("errors", []) or []]
            warnings = [str(w) for w in validation_result.get("warnings", []) or []]
        else:
            errors = validation_result if isinstance(validation_result, list) else []
            errors = [str(e) for e in errors]
            warnings = []
            is_valid = not errors

        status_parts = [f"Parsed in {parse_time * 1000:.1f} ms"]
        if is_valid:
            status_parts.append(f"Validated in {validation_time * 1000:.1f} ms")
        else:
            status_parts.append(f"Validation failed ({len(errors)} errors)")
            for error in errors[:3]:
                status_parts.append(f"  - {error}")
            if len(errors) > 3:
                status_parts.append(f"  ... and {len(errors) - 3} more errors")

        if warnings:
            status_parts.append(f"{len(warnings)} warnings:")
            for warning in warnings[:2]:
                status_parts.append(f"  - {warning}")

        return is_valid, "\n".join(status_parts), ast

    except Exception as exc:  # noqa: BLE001
        logger.exception("GFL parse/validate failed")
        return False, f"Error: {exc}", None


def on_parse_validate(content: str, use_grammar: bool) -> Tuple[str, str]:
    """Gradio callback: parse + validate."""
    try:
        is_valid, message, ast = parse_and_validate_gfl(content, bool(use_grammar))
        payload = {
            "valid": is_valid,
            "message": message,
            "ast": _json_dumps(ast) if ast is not None else None,
        }
        return ("✅ " if is_valid else "❌ ") + message, payload
    except DependencyMissingError as exc:
        return f"❌ {exc}", _json_dumps({"error": str(exc)})


def run_inference(content: str, model_name: str, explain: bool = True) -> Tuple[str, str]:
    """Run inference on GFL content with the real inference engine."""
    if not (content or "").strip():
        return "No content to analyze", ""

    _require_gfl_api()
    if inference_engine is None:
        raise RuntimeError("Inference engine not initialized - use 'Refresh models' first.")

    try:
        start_time = time.perf_counter()
        is_valid, validation_msg, ast = parse_and_validate_gfl(content)
        if not is_valid or ast is None:
            return f"Cannot run inference: validation failed\n{validation_msg}", ""

        result = infer_enhanced(ast, model_name=model_name, explain=bool(explain))
        if not isinstance(result, dict):
            result = {"result": result}
        inference_time = time.perf_counter() - start_time

        prediction = result.get("label", result.get("prediction", "Unknown"))
        confidence = _as_float(result.get("confidence"))
        explanation = result.get("explanation", "No explanation available")
        model_used = result.get("model_used", model_name)

        lines = [
            f"**Prediction**: {prediction}",
            f"**Confidence**: {confidence:.1%}",
            f"**Model**: {model_used}",
            f"**Time**: {inference_time * 1000:.1f} ms",
            "",
            "**Explanation**:",
            str(explanation),
        ]
        features_used = result.get("features_used")
        if features_used:
            lines.extend(["", "**Features analyzed**:", _json_dumps(features_used)])

        web_stats["analyses_run"] += 1
        return "\n".join(lines), _json_dumps(result)

    except Exception as exc:  # noqa: BLE001
        logger.exception("Inference error")
        return f"Inference failed: {exc}", ""


def on_inference(content: str, model_name: str, explain: bool) -> Tuple[str, str]:
    try:
        return run_inference(content, model_name, bool(explain))
    except (DependencyMissingError, RuntimeError, ValueError) as exc:
        return f"❌ {exc}", _json_dumps({"error": str(exc)})


def compare_models(content: str, selected_models: Sequence[str]) -> Tuple[str, str]:
    """Compare predictions across multiple real models."""
    if not (content or "").strip():
        return "No content to analyze", ""

    _require_gfl_api()
    if inference_engine is None:
        raise RuntimeError("Inference engine not initialized - use 'Refresh models' first.")
    if not selected_models:
        raise ValueError("Select at least one model to compare.")

    start_time = time.perf_counter()
    is_valid, validation_msg, ast = parse_and_validate_gfl(content)
    if not is_valid or ast is None:
        return f"Cannot compare models: validation failed\n{validation_msg}", ""

    comparison = compare_inference_models(ast, list(selected_models))
    elapsed = time.perf_counter() - start_time

    comparisons = comparison.get("comparisons", {}) if isinstance(comparison, dict) else {}
    if not comparisons:
        return "The inference engine returned no comparison results", _json_dumps(comparison)

    ranked = sorted(
        comparisons.items(),
        key=lambda kv: _as_float((kv[1] or {}).get("confidence")),
        reverse=True,
    )

    lines = [
        f"**Model comparison** ({len(ranked)} models)",
        f"**Total time**: {elapsed * 1000:.1f} ms",
        "=" * 50,
    ]
    for rank, (name, result) in enumerate(ranked, 1):
        result = result or {}
        prediction = result.get("prediction", result.get("label", "Unknown"))
        confidence = _as_float(result.get("confidence"))
        explanation = str(result.get("explanation", "") or "")
        snippet = (explanation[:100] + "...") if len(explanation) > 100 else explanation
        lines.extend(
            [
                f"{rank}. {name}",
                f"   prediction: {prediction}",
                f"   confidence: {confidence:.1%}",
                f"   explanation: {snippet}",
            ]
        )

    web_stats["analyses_run"] += 1
    return "\n".join(lines), _json_dumps(comparison)


def on_compare_models(content: str, selected_models: Sequence[str]) -> Tuple[str, str]:
    try:
        return compare_models(content, selected_models or [])
    except (DependencyMissingError, RuntimeError, ValueError) as exc:
        return f"❌ {exc}", _json_dumps({"error": str(exc)})


def execute_workflow(content: str, model_name: Optional[str] = None,
                     include_clinvar: bool = True) -> Tuple[str, List[List[Any]], str]:
    """Parse, validate, optionally infer, and annotate a GFL workflow."""
    _require_gfl_api()
    if not (content or "").strip():
        raise ValueError("No workflow content provided.")

    start_time = time.perf_counter()
    is_valid, validation_msg, ast = parse_and_validate_gfl(content)
    if not is_valid or ast is None:
        raise ValueError(f"Workflow validation failed:\n{validation_msg}")

    report: Dict[str, Any] = {"valid": True, "validation": validation_msg}

    if model_name:
        if inference_engine is None:
            raise RuntimeError("Inference engine not initialized - use 'Refresh models' first.")
        report["inference"] = infer_enhanced(ast, model_name=model_name, explain=True)

    genes = extract_workflow_genes(content)
    report["genes"] = genes
    rows: List[Dict[str, Any]] = []
    if genes:
        rows = annotate_genes(genes, include_clinvar=bool(include_clinvar))
    report["annotations"] = rows

    elapsed = time.perf_counter() - start_time
    web_stats["workflows_executed"] += 1

    lines = [
        f"✅ Workflow parsed and validated in {elapsed * 1000:.1f} ms",
        f"Genes referenced: {', '.join(genes) if genes else 'none'}",
        f"Annotations retrieved: {len(rows)}",
    ]
    if model_name:
        lines.append(f"Inference model: {model_name}")

    table = [
        [
            row.get("gene"),
            row.get("uniprot_accession"),
            row.get("protein_name"),
            row.get("ensembl_id"),
            row.get("chromosome"),
            row.get("clinvar_records"),
            row.get("uniprot_error") or row.get("ensembl_error") or row.get("clinvar_error") or "",
        ]
        for row in rows
    ]
    return "\n".join(lines), table, _json_dumps(report)


def on_execute_workflow(content: str, model_name: Optional[str],
                        include_clinvar: bool) -> Tuple[str, List[List[Any]], str]:
    try:
        return execute_workflow(content, model_name, bool(include_clinvar))
    except (DependencyMissingError, RuntimeError, ValueError) as exc:
        return f"❌ {exc}", [], _json_dumps({"error": str(exc)})


def on_sequence_analysis(sequence: str, enzymes: str, include_restriction: bool) -> Tuple[str, str]:
    try:
        enzyme_list = [e.strip() for e in (enzines or "").split(",") if e.strip()] if enzymes else []
        result = analyze_nucleotide_sequence(
            sequence, include_restriction=bool(include_restriction), enzymes=enzyme_list
        )
        translation = result["translation"]
        preview = translation[:80] + ("..." if len(translation) > 80 else "")
        lines = [
            f"**Length**: {result['length']} nt",
            f"**GC fraction**: {result['gc_fraction']:.4f}",
            f"**Molecular weight (DNA)**: {result['molecular_weight_dna_da']:.2f} Da",
        ]
        if "molecular_weight_protein_da" in result:
            lines.append(f"**Molecular weight (protein)**: {result['molecular_weight_protein_da']:.2f} Da")
        lines.append(f"**Translation ({result['translation_length']} aa)**: {preview}")
        lines.append(f"**Stop codons**: {result['stop_codons']}")
        lines.append(f"**Ambiguous bases**: {result['ambiguous_bases']}")
        if "restriction_sites" in result:
            lines.append(f"**Restriction sites**: {_json_dumps(result['restriction_sites'])}")
        return "\n".join(lines), _json_dumps(result)
    except (DependencyMissingError, RuntimeError, ValueError) as exc:
        return f"❌ {exc}", _json_dumps({"error": str(exc)})


def on_variant_lookup(variant_id: str, dataset: str) -> Tuple[str, str]:
    try:
        variant = fetch_gnomad_variant(variant_id, dataset)
        if not variant:
            return f"No gnomAD variant found for '{variant_id}' in dataset '{dataset}'.", ""
        transcript = variant.get("selectedTranscript") or {}
        gene = (transcript.get("gene") or {}).get("symbol")
        gnomad = variant.get("gnomad") or {}
        lines = [
            f"**Variant**: {variant.get('variantId')}",
            f"**Dataset**: {dataset}",
            f"**Gene**: {gene}",
            f"**HGVSc**: {transcript.get('hgvsc')}",
            f"**HGVSp**: {transcript.get('hgvsp')}",
            f"**Allele frequency**: {gnomad.get('af')}",
            f"**Allele count**: {gnomad.get('ac')}",
            f"**Allele number**: {gnomad.get('an')}",
        ]
        return "\n".join(lines), _json_dumps(variant)
    except (RuntimeError, ValueError) as exc:
        return f"❌ {exc}", _json_dumps({"error": str(exc)})


def on_clinvar_lookup(gene: str) -> Tuple[str, str]:
    try:
        records = clinvar_for_gene(gene)
        if not records:
            return f"No ClinVar records found for '{gene}'.", ""
        lines = [f"**ClinVar records for {gene}**: {len(records)}", ""]
        for record in records[:10]:
            significance = (record.get("clinical_significance", {}) or {}).get("description")
            title = record.get("title")
            lines.append(f"- {title} — {significance}")
        return "\n".join(lines), _json_dumps(records)
    except (RuntimeError, ValueError) as exc:
        return f"❌ {exc}", _json_dumps({"error": str(exc)})


def on_structure_lookup(pdb_id: str, include_coordinates: bool) -> Tuple[str, str]:
    try:
        entry = fetch_pdb_entry(pdb_id)
        info = entry.get("rcsb_entry_info", {}) or {}
        title = ((entry.get("struct") or {}).get("title") or [""])[0]
        resolution = _as_list(info.get("resolution_combined"))
        methods = _as_list(info.get("experimental_method"))

        lines = [
            f"**PDB ID**: {entry.get('rcsb_id')}",
            f"**Title**: {title}",
            f"**Experimental method**: {', '.join(str(m) for m in methods) or 'n/a'}",
            f"**Resolution (Å)**: {', '.join(str(r) for r in resolution) or 'n/a'}",
            f"**Polymer entities**: {info.get('deposited_polymer_entity_count')}",
            f"**Non-polymer entities**: {info.get('nonpolymer_entity_count')}",
            f"**Initial release**: {(entry.get('rcsb_accession_info') or {}).get('initial_release_date')}",
        ]
        payload: Dict[str, Any] = {"entry": entry}

        if include_coordinates:
            text = fetch_pdb_coordinates(pdb_id)
            counts = count_pdb_atoms(text)
            payload["coordinate_counts"] = counts
            lines.append(
                f"**ATOM records**: {counts['atom_records']} "
                f"(HETATM: {counts['hetatm_records']}, MODELs: {counts['model_records']})"
            )
        return "\n".join(lines), _json_dumps(payload)
    except (RuntimeError, ValueError) as exc:
        return f"❌ {exc}", _json_dumps({"error": str(exc)})


def on_refresh_models() -> Tuple[str, str]:
    try:
        ok, message = initialize_inference_engine()
        models = list_available_models()
        return (
            f"✅ {message}" if ok else f"❌ {message}",
            _json_dumps({"models": models, "device": DEVICE, "torch": HAS_TORCH}),
        )
    except Exception as exc:  # noqa: BLE001
        logger.exception("Model refresh failed")
        return f"❌ {exc}", _json_dumps({"error": str(exc)})


def on_batch_process(files: Sequence[Any], use_grammar: bool) -> List[List[Any]]:
    """Parse and validate every uploaded workflow file."""
    rows: List[List[Any]] = []
    for item in files or []:
        path = getattr(item, "name", item)
        try:
            with open(path, "r", encoding="utf-8") as handle:
                content = handle.read()
        except OSError as exc:
            rows.append([os.path.basename(str(path)), "❌", f"Could not read file: {exc}"])
            continue

        try:
            is_valid, message, _ = parse_and_validate_gfl(content, bool(use_grammar))
        except DependencyMissingError as exc:
            rows.append([os.path.basename(str(path)), "❌", str(exc)])
            continue

        first_line = message.splitlines()[0] if message else ""
        rows.append([os.path.basename(str(path)), "✅" if is_valid else "❌", first_line])
    return rows


# ---------------------------------------------------------------------------
# Sample workflows (user-supplied configuration, not scientific constants)
# ---------------------------------------------------------------------------

SAMPLE_GFL_CONTENT: Dict[str, str] = {
    "CRISPR Gene Editing": """experiment:
  tool: CRISPR_cas9
  type: gene_editing
  params:
    target_gene: TP53
    guide_rna: GTCGACTTCGTACGTACGTA
    vector: lentiviral
    edit_type: knockout

analyze:
  strategy: knockout_validation
  thresholds:
    efficiency: 0.8
    off_target_score: 0.1

simulate:
  conditions:
    - control
    - treatment
  replicates: 3""",
    "RNA-seq Analysis": """experiment:
  tool: illumina_novaseq
  type: rna_seq
  params:
    samples: 24
    reads_per_sample: 30M
    library_type: paired_end

analyze:
  strategy: differential_expression
  thresholds:
    p_value: 0.01
    log2FoldChange: 1.5
    fdr: 0.05

  pathways:
    - kegg
    - go_biological_process""",
    "Protein Structure Analysis": """experiment:
  tool: alphafold2
  type: protein_structure
  params:
    target_gene: BRCA1
    analysis_type: domain_prediction
    confidence_threshold: 0.7

analyze:
  strategy: functional_domains
  params:
    domain_types:
      - kinase
      - nuclear_localization
      - dna_binding
    interaction_prediction: true""",
    "Epigenetic Analysis": """experiment:
  tool: chip_seq
  type: epigenetic_analysis
  params:
    target_modification: H3K4me3
    genome: hg38
    peak_caller: macs2

analyze:
  strategy: peak_calling
  thresholds:
    p_value: 0.001
    fold_enrichment: 2.0

  annotation:
    promoter_window: 2000
    gene_bodies: true""",
}


# ---------------------------------------------------------------------------
# Gradio interface
# ---------------------------------------------------------------------------


def _json_component():
    for name in ("JSON", "Json"):
        component = getattr(gr, name, None)
        if component is not None:
            return component
    return gr.Textbox


def build_interface() -> "gr.Blocks":
    """Build the GeneForgeLang web interface."""
    json_output = _json_component()
    models = list_available_models()

    with gr.Blocks(title="GeneForgeLang Web Interface") as demo:
        gr.Markdown("# 🧬 GeneForgeLang Web Interface")
        gr.Markdown(
            "All analyses below run against real engines and public scientific APIs. "
            "Missing dependencies raise explicit errors instead of returning simulated data."
        )

        with gr.Tab("GFL Editor"):
            with gr.Row():
                with gr.Column(scale=2):
                    sample_dropdown = gr.Dropdown(
                        choices=list(SAMPLE_GFL_CONTENT.keys()),
                        label="Sample workflow",
                        value=None,
                    )
                    editor = gr.Textbox(
                        label="GFL workflow",
                        lines=20,
                        placeholder="Paste or write a GFL workflow here...",
                    )
                    use_grammar = gr.Checkbox(label="Use grammar-based parser", value=False)
                    with gr.Row():
                        validate_btn = gr.Button("Parse & validate", variant="primary")
                        refresh_btn = gr.Button("Refresh models")
                with gr.Column(scale=1):
                    model_dropdown = gr.Dropdown(
                        choices=models, label="Inference model", value=models[0] if models else None
                    )
                    explain_box = gr.Checkbox(label="Explain prediction", value=True)
                    run_btn = gr.Button("Run inference", variant="primary")
                    compare_models_box = gr.Dropdown(
                        choices=models,
                        label="Models to compare",
                        multiselect=True,
                        value=models,
                    )
                    compare_btn = gr.Button("Compare models")

            parse_output = gr.Markdown()
            parse_json = json_output(label="Parse / validation payload")
            inference_output = gr.Markdown()
            inference_json = json_output(label="Inference payload")

            def load_sample(name):
                return SAMPLE_GFL_CONTENT.get(name, "")

            sample_dropdown.change(load_sample, inputs=sample_dropdown, outputs=editor)
            validate_btn.click(
                on_parse_validate,
                inputs=[editor, use_grammar],
                outputs=[parse_output, parse_json],
            )
            run_btn.click(
                on_inference,
                inputs=[editor, model_dropdown, explain_box],
                outputs=[inference_output, inference_json],
            )
            compare_btn.click(
                on_compare_models,
                inputs=[editor, compare_models_box],
                outputs=[inference_output, inference_json],
            )
            refresh_btn.click(on_refresh_models, outputs=[parse_output, parse_json])

        with gr.Tab("Workflow execution"):
            workflow_input = gr.Textbox(
                label="GFL workflow", lines=14, value=SAMPLE_GFL_CONTENT["CRISPR Gene Editing"]
            )
            with gr.Row():
                workflow_model = gr.Dropdown(
                    choices=models, label="Inference model (optional)", value=None
                )
                clinvar_box = gr.Checkbox(label="Query ClinVar", value=True)
                execute_btn = gr.Button("Execute workflow", variant="primary")
            workflow_output = gr.Markdown()
            annotation_table = gr.Dataframe(
                headers=["gene", "uniprot", "protein", "ensembl", "chrom", "clinvar", "error"],
                label="Gene annotations (UniProt / Ensembl / ClinVar)",
            )
            workflow_json = json_output(label="Workflow report")
            execute_btn.click(
                on_execute_workflow,
                inputs=[workflow_input, workflow_model, clinvar_box],
                outputs=[workflow_output, annotation_table, workflow_json],
            )

        with gr.Tab("Sequence analysis"):
            sequence_input = gr.Textbox(
                label="Nucleotide sequence",
                lines=6,
                placeholder="ATGGTGAGCAAGGGCGAGGAG...",
            )
            enzymes_input = gr.Textbox(
                label="Restriction enzymes (comma separated, optional)",
                placeholder="EcoRI, HindIII",
            )
            restriction_box = gr.Checkbox(label="Search restriction sites", value=False)
            sequence_btn = gr.Button("Analyze sequence", variant="primary")
            sequence_output = gr.Markdown()
            sequence_json = json_output(label="Sequence analysis payload")
            sequence_btn.click(
                on_sequence_analysis,
                inputs=[sequence_input, enzymes_input, restriction_box],
                outputs=[sequence_output, sequence_json],
            )

        with gr.Tab("Variants & clinical"):
            with gr.Row():
                with gr.Column():
                    variant_input = gr.Textbox(label="gnomAD variant ID", placeholder="1-10000-G-A")
                    dataset_dropdown = gr.Dropdown(
                        choices=list(GNOMAD_DATASETS), label="gnomAD dataset", value=GNOMAD_DATASETS[0]
                    )
                    variant_btn = gr.Button("Query gnomAD", variant="primary")
                with gr.Column():
                    clinvar_gene = gr.Textbox(label="Gene symbol", placeholder="BRCA1")
                    clinvar_btn = gr.Button("Query ClinVar", variant="primary")
            variant_output = gr.Markdown()
            variant_json = json_output(label="Variant payload")
            variant_btn.click(
                on_variant_lookup, inputs=[variant_input, dataset_dropdown],
                outputs=[variant_output, variant_json],
            )
            clinvar_btn.click(
                on_clinvar_lookup, inputs=clinvar_gene, outputs=[variant_output, variant_json]
            )

        with gr.Tab("Structures"):
            pdb_input = gr.Textbox(label="PDB ID", placeholder="1UBQ")
            coordinates_box = gr.Checkbox(label="Download coordinate file", value=False)
            pdb_btn = gr.Button("Query RCSB PDB", variant="primary")
            pdb_output = gr.Markdown()
            pdb_json = json_output(label="Structure payload")
            pdb_btn.click(
                on_structure_lookup,
                inputs=[pdb_input, coordinates_box],
                outputs=[pdb_output, pdb_json],
            )

        with gr.Tab("Batch processing"):
            file_upload = gr.File(label="Workflow files", file_count="multiple")
            batch_grammar = gr.Checkbox(label="Use grammar-based parser", value=False)
            batch_btn = gr.Button("Process files", variant="primary")
            batch_table = gr.Dataframe(
                headers=["file", "status", "message"], label="Batch results"
            )
            batch_btn.click(
                on_batch_process,
                inputs=[file_upload, batch_grammar],
                outputs=batch_table,
            )

        with gr.Tab("Status"):
            status_btn = gr.Button("Show dependency report")
            status_json = json_output(label="Dependency report")
            status_btn.click(lambda: _json_dumps(dependency_report()), outputs=status_json)

    return demo


def launch_web_interface(**kwargs: Any) -> None:
    """Launch the web interface, initializing the inference engine if possible."""
    web_stats["sessions_started"] += 1
    try:
        initialize_inference_engine()
    except Exception as exc:  # noqa: BLE001 - the annotation tabs still work
        logger.warning("Inference engine unavailable: %s", exc)

    demo = build_interface()
    demo.launch(**kwargs)


if __name__ == "__main__":  # pragma: no cover
    launch_web_interface()
