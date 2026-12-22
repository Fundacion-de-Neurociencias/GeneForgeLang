"""Enhanced Web Interface for GeneForgeLang Workflows.

This module provides a comprehensive web-based interface for GFL using Gradio:
- Interactive GFL editor with syntax highlighting
- Real-time parsing and validation
- Multi-model inference comparison
- Workflow visualization and execution
- Model management and configuration
- Batch processing capabilities
"""

from __future__ import annotations

import io
import json
import logging
import os
import time
from datetime import datetime

import gradio as gr

# Import GFL components with fallbacks
try:
    from gfl.api import (
        compare_inference_models,
        infer_enhanced,
        parse,
        validate,
    )
    from gfl.enhanced_inference_engine import get_inference_engine
    from gfl.models.advanced_models import (
        create_genomic_classification_model,
        create_multimodal_genomic_model,
        create_protein_generation_model,
    )

    HAS_GFL_API = True
except ImportError as e:
    HAS_GFL_API = False
    logging.warning(f"GFL API not available: {e}")

try:
    import torch

    HAS_TORCH = True
    DEVICE = "cuda" if torch.cuda.is_available() else "cpu"
except ImportError:
    HAS_TORCH = False
    DEVICE = "cpu"

# Optional dependencies used by the genomic data lookup tools
try:
    import requests

    HAS_REQUESTS = True
except ImportError:
    requests = None
    HAS_REQUESTS = False

try:
    from Bio import SeqIO, SeqUtils
    from Bio.Seq import Seq

    HAS_BIOPYTHON = True
except ImportError:
    HAS_BIOPYTHON = False

# Set up logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)


class DependencyMissingError(RuntimeError):
    """Raised when an operation requires an optional dependency that is unavailable."""


# Global state
inference_engine = None
web_stats = {
    "sessions_started": 0,
    "analyses_run": 0,
    "workflows_executed": 0,
    "start_time": datetime.now(),
}

# Sample GFL content for demos
SAMPLE_GFL_CONTENT = {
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


def initialize_inference_engine():
    """Initialize the inference engine with advanced models."""
    global inference_engine

    if not HAS_GFL_API:
        return False, "GFL API not available"

    try:
        inference_engine = get_inference_engine()

        # Register advanced models
        models_registered = []

        # Genomic classification model
        try:
            classification_model = create_genomic_classification_model()
            inference_engine.register_model("genomic_classification", classification_model)
            models_registered.append("genomic_classification")
        except Exception as e:
            logger.warning(f"Could not register genomic classification model: {e}")

        # Multimodal model
        try:
            multimodal_model = create_multimodal_genomic_model()
            inference_engine.register_model("multimodal", multimodal_model)
            models_registered.append("multimodal")
        except Exception as e:
            logger.warning(f"Could not register multimodal model: {e}")

        # Protein generation model (if PyTorch available)
        if HAS_TORCH:
            try:
                protein_model = create_protein_generation_model()
                inference_engine.register_model("protein_generation", protein_model)
                models_registered.append("protein_generation")
            except Exception as e:
                logger.warning(f"Could not register protein generation model: {e}")

        available_models = inference_engine.list_models()
        logger.info(f"Inference engine initialized with models: {available_models}")

        return True, f"✅ Initialized with models: {', '.join(available_models)}"

    except Exception as e:
        logger.error(f"Failed to initialize inference engine: {e}")
        return False, f"❌ Failed to initialize: {str(e)}"


def parse_and_validate_gfl(content: str, use_grammar: bool = False) -> tuple[bool, str, dict | None]:
    """Parse and validate GFL content."""
    if not content.strip():
        return False, "❌ Empty content", None

    if not HAS_GFL_API:
        raise DependencyMissingError("GFL API is required to parse and validate workflows")

    try:
        start_time = time.time()

        # Parse GFL
        ast = parse(content, use_grammar=use_grammar)
        parse_time = time.time() - start_time

        # Validate
        validation_start = time.time()
        validation_result = validate(ast, enhanced=True)
        validation_time = time.time() - validation_start

        # Process validation results
        if hasattr(validation_result, "is_valid"):
            # Enhanced validation result
            is_valid = validation_result.is_valid
            errors = [str(e) for e in getattr(validation_result, "errors", [])]
            warnings = [str(w) for w in getattr(validation_result, "warnings", [])]
        else:
            # Legacy validation result
            errors = validation_result if isinstance(validation_result, list) else []
            warnings = []
            is_valid = len(errors) == 0

        # Build result message
        status_parts = [f"✅ Parsed in {parse_time * 1000:.1f}ms"]

        if is_valid:
            status_parts.append(f"✅ Validated in {validation_time * 1000:.1f}ms")
        else:
            status_parts.append(f"❌ Validation failed ({len(errors)} errors)")
            for error in errors[:3]:  # Show first 3 errors
                status_parts.append(f"  • {error}")
            if len(errors) > 3:
                status_parts.append(f"  ... and {len(errors) - 3} more errors")

        if warnings:
            status_parts.append(f"⚠️ {len(warnings)} warnings:")
            for warning in warnings[:2]:  # Show first 2 warnings
                status_parts.append(f"  • {warning}")

        return is_valid, "\\n".join(status_parts), ast

    except Exception as e:
        return False, f"❌ Error: {str(e)}", None


def run_inference(content: str, model_name: str, explain: bool = True) -> tuple[str, str]:
    """Run inference on GFL content."""
    if not content.strip():
        return "❌ No content to analyze", ""

    if not inference_engine:
        raise DependencyMissingError("Inference engine not initialized")

    try:
        start_time = time.time()

        # Parse and validate first
        is_valid, validation_msg, ast = parse_and_validate_gfl(content)

        if not is_valid or not ast:
            return f"❌ Cannot run inference: validation failed\\n{validation_msg}", ""

        # Run inference
        result = infer_enhanced(ast, model_name=model_name, explain=explain)
        inference_time = time.time() - start_time

        # Format results
        prediction = result.get("label", result.get("prediction", "Unknown"))
        confidence = result.get("confidence", 0.0)
        explanation = result.get("explanation", "No explanation available")
        model_used = result.get("model_used", model_name)

        result_parts = [
            f"🎯 **Prediction**: {prediction}",
            f"📊 **Confidence**: {confidence:.1%}",
            f"🔧 **Model**: {model_used}",
            f"⏱️ **Time**: {inference_time * 1000:.1f}ms",
            "",
            "📝 **Explanation**:",
            explanation,
        ]

        # Add feature information if available
        features_used = result.get("features_used", {})
        if features_used:
            result_parts.extend(["", "🔍 **Features Analyzed**:", json.dumps(features_used, indent=2)])

        web_stats["analyses_run"] += 1

        return "\\n".join(result_parts), json.dumps(result, indent=2, default=str)

    except Exception as e:
        logger.error(f"Inference error: {e}")
        return f"❌ Inference failed: {str(e)}", ""


def compare_models(content: str, selected_models: list[str]) -> tuple[str, str]:
    """Compare predictions across multiple models."""
    if not content.strip():
        return "❌ No content to analyze", ""

    if not inference_engine:
        raise DependencyMissingError("Inference engine not initialized")

    try:
        start_time = time.time()

        # Parse content
        ast = parse(content)

        # Run comparison
        comparison_results = compare_inference_models(ast, selected_models)
        comparison_time = time.time() - start_time

        # Format results
        comparisons = comparison_results.get("comparisons", {})

        if not comparisons:
            return "❌ No comparison results available", ""

        # Sort by confidence
        sorted_results = sorted(comparisons.items(), key=lambda x: x[1].get("confidence", 0), reverse=True)

        result_parts = [
            f"🔬 **Model Comparison Results** ({len(sorted_results)} models)",
            f"⏱️ **Total Time**: {comparison_time * 1000:.1f}ms",
            "=" * 50,
        ]

        for i, (model_name, result) in enumerate(sorted_results, 1):
            prediction = result.get("prediction", "Unknown")
            confidence = result.get("confidence", 0.0)
            explanation = result.get("explanation", "")[:100] + "..."

            result_parts.extend(
                [
                    "",
                    f"**{i}. {model_name}**",
                    f"   🎯 Prediction: {prediction}",
                    f"   📊 Confidence: {confidence:.1%}",
                    f"   📝 Explanation: {explanation}",
                ]
            )

        # Add summary statistics
        confidences = [r.get("confidence", 0) for r in comparisons.values()]
        avg_confidence = sum(confidences) / len(confidences) if confidences else 0

        result_parts.extend(
            [
                "",
                "📈 **Summary Statistics**:",
                f"   Average Confidence: {avg_confidence:.1%}",
                f"   Confidence Range: {min(confidences):.1%} - {max(confidences):.1%}",
                f"   Models Compared: {len(comparisons)}",
            ]
        )

        return "\\n".join(result_parts), json.dumps(comparison_results, indent=2, default=str)

    except Exception as e:
        logger.error(f"Model comparison error: {e}")
        return f"❌ Comparison failed: {str(e)}", ""


def get_available_models() -> list[str]:
    """Get list of available inference models."""
    if not inference_engine:
        logger.warning("Inference engine unavailable; no models can be listed")
        return []

    try:
        return list(inference_engine.list_models())
    except Exception as e:
        logger.warning(f"Could not list models from inference engine: {e}")
        return []


def get_model_info(model_name: str) -> str:
    """Get detailed information about a model."""
    if not inference_engine or model_name not in inference_engine.list_models():
        return f"❌ Model '{model_name}' not available"

    try:
        info = inference_engine.get_model_info(model_name)

        info_parts = [
            f"🔧 **Model**: {model_name}",
            f"📋 **Type**: {info.get('type', 'Unknown')}",
            f"🔄 **Status**: {'✅ Loaded' if info.get('loaded', False) else '⏳ Not Loaded'}",
        ]

        config = info.get("config", {})
        if config:
            info_parts.extend(
                [
                    "",
                    "⚙️ **Configuration**:",
                    f"   Device: {config.get('device', 'N/A')}",
                    f"   Model Type: {config.get('model_type', 'N/A')}",
                    f"   Security: {'✅ Safe' if not config.get('trust_remote_code', True) else '⚠️ Check Settings'}",
                ]
            )

        return "\\n".join(info_parts)

    except Exception as e:
        return f"❌ Error getting model info: {str(e)}"


def get_system_stats() -> str:
    """Get system statistics and status."""
    uptime = datetime.now() - web_stats["start_time"]

    stats_parts = [
        "📊 **System Statistics**",
        "=" * 30,
        f"🕒 Uptime: {str(uptime).split('.')[0]}",
        f"👥 Sessions: {web_stats['sessions_started']}",
        f"🔬 Analyses: {web_stats['analyses_run']}",
        f"⚙️ Workflows: {web_stats['workflows_executed']}",
        "",
        "🖥️ **System Info**:",
        f"   GFL API: {'✅ Available' if HAS_GFL_API else '❌ Not Available'}",
        f"   PyTorch: {'✅ Available' if HAS_TORCH else '❌ Not Available'}",
        f"   Device: {DEVICE}",
        f"   Models: {len(get_available_models())}",
    ]

    if inference_engine:
        try:
            models = inference_engine.list_models()
            stats_parts.extend(
                [
                    "",
                    f"🤖 **Available Models** ({len(models)}):",
                    *[f"   • {model}" for model in models],
                ]
            )
        except Exception:
            pass

    return "\\n".join(stats_parts)


def _resolve_upload_path(upload) -> str:
    """Resolve a Gradio file upload to a concrete filesystem path."""
    if upload is None:
        raise DependencyMissingError("No file was uploaded")

    # Gradio may hand back a plain path string or a temp-file object
    if isinstance(upload, str):
        path = upload
    else:
        path = getattr(upload, "name", None) or getattr(upload, "path", None)
        if path is None:
            raise DependencyMissingError(f"Unsupported upload object: {type(upload).__name__}")

    if not os.path.isfile(path):
        raise FileNotFoundError(f"Uploaded file not found on disk: {path}")

    return path


def process_batch_files(files, model_name: str) -> tuple[str, str]:
    """Parse, validate and run inference on every uploaded GFL file."""
    if not files:
        return "❌ No files uploaded", ""

    if not HAS_GFL_API:
        raise DependencyMissingError("GFL API is required for batch processing")

    if not inference_engine:
        raise DependencyMissingError("Inference engine not initialized")

    if isinstance(files, (str, bytes)) or not isinstance(files, (list, tuple)):
        files = [files]

    batch_start = time.time()
    records = []
    summary_parts = [
        f"📦 **Batch Processing** ({len(files)} files)",
        f"🔧 **Model**: {model_name}",
        "=" * 50,
    ]

    succeeded = 0
    failed = 0

    for upload in files:
        try:
            path = _resolve_upload_path(upload)
            with open(path, "r", encoding="utf-8", errors="replace") as handle:
                content = handle.read()

            file_name = os.path.basename(path)

            is_valid, validation_msg, ast = parse_and_validate_gfl(content)
            if not is_valid or not ast:
                failed += 1
                records.append(
                    {
                        "file": file_name,
                        "status": "invalid",
                        "validation": validation_msg,
                    }
                )
                summary_parts.extend(
                    [
                        "",
                        f"❌ **{file_name}**: validation failed",
                        f"   {validation_msg}",
                    ]
                )
                continue

            file_start = time.time()
            result = infer_enhanced(ast, model_name=model_name, explain=True)
            file_time = time.time() - file_start

            prediction = result.get("label", result.get("prediction", "Unknown"))
            confidence = result.get("confidence", 0.0)

            succeeded += 1
            records.append(
                {
                    "file": file_name,
                    "status": "ok",
                    "prediction": prediction,
                    "confidence": confidence,
                    "inference_ms": file_time * 1000,
                    "result": result,
                }
            )
            summary_parts.extend(
                [
                    "",
                    f"✅ **{file_name}** ({file_time * 1000:.1f}ms)",
                    f"   🎯 Prediction: {prediction}",
                    f"   📊 Confidence: {confidence:.1%}",
                ]
            )

        except Exception as e:
            failed += 1
            file_name = getattr(upload, "name", None) or str(upload)
            logger.error(f"Batch item failed for {file_name}: {e}")
            records.append({"file": os.path.basename(file_name), "status": "error", "error": str(e)})
            summary_parts.extend(["", f"❌ **{os.path.basename(file_name)}**: {str(e)}"])

    total_time = time.time() - batch_start
    web_stats["analyses_run"] += succeeded
    web_stats["workflows_executed"] += succeeded

    summary_parts.extend(
        [
            "",
            "=" * 50,
            f"📈 **Summary**: {succeeded} succeeded, {failed} failed",
            f"⏱️ **Total Time**: {total_time * 1000:.1f}ms",
        ]
    )

    return "\\n".join(summary_parts), json.dumps(records, indent=2, default=str)


# ---------------------------------------------------------------------------
# Genomic data lookups (Ensembl, ClinVar, gnomAD, UniProt, PDBe, Biopython)
# ---------------------------------------------------------------------------

ENSEMBL_REST_URL = "https://rest.ensembl.org"
NCBI_EUTILS_URL = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"
UNIPROT_REST_URL = "https://rest.uniprot.org/uniprotkb"
PDBE_API_URL = "https://www.ebi.ac.uk/pdbe/api/pdb/entry"
GNOMAD_GRAPHQL_URL = "https://gnomad.broadinstitute.org/api"

_GNOMAD_VARIANT_QUERY = """
query VariantFrequency($variantId: String!, $dataset: DatasetId!) {
  variant(variantId: $variantId, dataset: $dataset) {
    variantId
    selectedTranscriptConsequence {
      transcriptId
      gene {
        symbol
      }
    }
    genome {
      af
    }
  }
}
"""

_DNA_ALPHABET = {"A", "C", "G", "T", "U", "N"}
_CANONICAL_DNA_ALPHABET = {"A", "C", "G", "T", "N"}


def _require_requests(feature: str):
    """Return the requests module or fail closed when it is unavailable."""
    if not HAS_REQUESTS or requests is None:
        raise DependencyMissingError(f"{feature} requires the 'requests' package (pip install requests)")
    return requests


def _http_get_json(url: str, params: dict | None = None, feature: str = "remote API request"):
    """Perform a GET request against a public REST API and decode the JSON payload."""
    session = _require_requests(feature)
    response = session.get(
        url,
        params=params,
        headers={"Content-Type": "application/json", "Accept": "application/json"},
        timeout=30,
    )
    response.raise_for_status()
    return response.json()


def lookup_gene(symbol: str, species: str = "homo_sapiens") -> dict:
    """Resolve a gene symbol through the Ensembl REST lookup endpoint."""
    symbol = (symbol or "").strip()
    if not symbol:
        raise ValueError("A gene symbol is required")

    data = _http_get_json(
        f"{ENSEMBL_REST_URL}/lookup/symbol/{species}/{symbol}",
        feature="Ensembl gene lookup",
    )
    if not data:
        raise RuntimeError(f"Ensembl returned no gene for symbol '{symbol}' in {species}")

    return {
        "symbol": symbol,
        "species": species,
        "ensembl_id": data.get("id"),
        "biotype": data.get("biotype"),
        "description": data.get("description"),
        "chromosome": data.get("seq_region_name"),
        "start": data.get("start"),
        "end": data.get("end"),
        "strand": data.get("strand"),
        "assembly_name": data.get("assembly_name"),
    }


def fetch_gene_sequence(ensembl_id: str, sequence_type: str = "cds") -> dict:
    """Fetch a sequence from Ensembl and summarise it with Biopython."""
    ensembl_id = (ensembl_id or "").strip()
    if not ensembl_id:
        raise ValueError("An Ensembl stable ID is required")
    if not HAS_BIOPYTHON:
        raise DependencyMissingError("Biopython is required to analyse Ensembl sequences (pip install biopython)")

    data = _http_get_json(
        f"{ENSEMBL_REST_URL}/sequence/id/{ensembl_id}",
        params={"type": sequence_type},
        feature="Ensembl sequence retrieval",
    )
    raw = data.get("seq") or ""
    if not raw:
        raise RuntimeError(f"Ensembl returned no sequence for '{ensembl_id}'")

    seq = Seq(raw)
    seq_type = "protein" if sequence_type == "protein" else "DNA"
    analysis = {
        "ensembl_id": ensembl_id,
        "sequence_type": sequence_type,
        "length": len(seq),
        "molecular_weight": float(SeqUtils.molecular_weight(seq, seq_type=seq_type)),
        "sequence": raw,
    }
    if seq_type == "DNA":
        analysis["gc_fraction"] = float(SeqUtils.gc_fraction(seq))
    return analysis


def search_clinvar(query: str, retmax: int = 10) -> list[dict]:
    """Search ClinVar through the NCBI E-utilities esearch/esummary endpoints."""
    query = (query or "").strip()
    if not query:
        raise ValueError("A ClinVar search query is required")

    session = _require_requests("ClinVar lookup")

    search_response = session.get(
        f"{NCBI_EUTILS_URL}/esearch.fcgi",
        params={"db": "clinvar", "term": query, "retmode": "json", "retmax": int(retmax)},
        timeout=30,
    )
    search_response.raise_for_status()
    id_list = search_response.json().get("esearchresult", {}).get("idlist", [])
    if not id_list:
        return []

    summary_response = session.get(
        f"{NCBI_EUTILS_URL}/esummary.fcgi",
        params={"db": "clinvar", "id": ",".join(id_list), "retmode": "json"},
        timeout=30,
    )
    summary_response.raise_for_status()
    result = summary_response.json().get("result", {})

    records = []
    for uid in result.get("uids", id_list):
        entry = result.get(uid, {}) or {}
        variation_set = entry.get("variation_set") or []
        variation_name = variation_set[0].get("variation_name") if variation_set else None
        genes = sorted(
            {
                gene.get("symbol")
                for variation in variation_set
                for gene in (variation.get("genes") or [])
                if gene.get("symbol")
            }
        )
        significance = entry.get("clinical_significance")
        if isinstance(significance, dict):
            significance = significance.get("description")
        records.append(
            {
                "uid": uid,
                "title": entry.get("title"),
                "variation_name": variation_name,
                "genes": genes,
                "clinical_significance": significance,
                "review_status": entry.get("review_status"),
            }
        )
    return records


def fetch_gnomad_variant(variant_id: str, dataset: str = "genome") -> dict:
    """Query the gnomAD GraphQL API for allele-frequency data on a single variant.

    ``variant_id`` uses the gnomAD VCF-style notation, e.g. ``17-43094464-G-A``.
    """
    variant_id = (variant_id or "").strip()
    if not variant_id:
        raise ValueError("A gnomAD variant ID is required (e.g. '17-43094464-G-A')")
    if dataset not in {"genome", "genomes", "exome", "exomes"}:
        raise ValueError("gnomAD dataset must be one of: genome, genomes, exome, exomes")

    session = _require_requests("gnomAD lookup")
    response = session.post(
        GNOMAD_GRAPHQL_URL,
        json={
            "query": _GNOMAD_VARIANT_QUERY,
            "variables": {"variantId": variant_id, "dataset": dataset},
        },
        headers={"Content-Type": "application/json", "Accept": "application/json"},
        timeout=30,
    )
    response.raise_for_status()
    payload = response.json()

    errors = payload.get("errors")
    if errors:
        messages = "; ".join(str(err.get("message", err)) for err in errors if isinstance(err, dict)) or str(errors)
        raise RuntimeError(f"gnomAD API rejected the query for '{variant_id}': {messages}")

    variant = (payload.get("data") or {}).get("variant")
    if not variant:
        raise RuntimeError(f"gnomAD has no record for variant '{variant_id}' in the '{dataset}' dataset")

    genome = variant.get("genome") or {}
    consequence = variant.get("selectedTranscriptConsequence") or {}
    gene = (consequence.get("gene") or {}).get("symbol")

    return {
        "variant_id": variant.get("variantId"),
        "dataset": dataset,
        "transcript_id": consequence.get("transcriptId"),
        "gene_symbol": gene,
        "allele_frequency": genome.get("af"),
    }


def lookup_uniprot(query: str, retmax: int = 10) -> list[dict]:
    """Search the UniProtKB REST API and return a compact record per entry."""
    query = (query or "").strip()
    if not query:
        raise ValueError("A UniProt search query is required")

    data = _http_get_json(
        f"{UNIPROT_REST_URL}/search",
        params={"query": query, "format": "json", "size": int(retmax)},
        feature="UniProt search",
    )
    results = data.get("results") or []
    if not results:
        return []

    records = []
    for entry in results:
        genes = sorted(
            {
                gene.get("geneName", {}).get("value")
                for gene in (entry.get("genes") or [])
                if (gene.get("geneName") or {}).get("value")
            }
        )
        recommended = ((entry.get("proteinDescription") or {}).get("recommendedName") or {}).get("fullName") or {}
        organism = (entry.get("organism") or {}).get("scientificName")
        records.append(
            {
                "accession": entry.get("primaryAccession"),
                "uniprot_id": entry.get("uniProtkbId"),
                "protein_name": recommended.get("value"),
                "gene_symbols": genes,
                "organism": organism,
                "length": (entry.get("sequence") or {}).get("length"),
                "reviewed": entry.get("entryType") == "reviewed",
            }
        )
    return records


def fetch_uniprot_entry(accession: str, include_sequence: bool = True) -> dict:
    """Retrieve a single UniProtKB entry, optionally with its sequence analysis."""
    accession = (accession or "").strip()
    if not accession:
        raise ValueError("A UniProt accession is required")

    data = _http_get_json(
        f"{UNIPROT_REST_URL}/{accession}",
        params={"format": "json"},
        feature="UniProt entry retrieval",
    )
    if not data:
        raise RuntimeError(f"UniProt returned no entry for accession '{accession}'")

    sequence_block = data.get("sequence") or {}
    raw_sequence = sequence_block.get("value") or ""
    recommended = ((data.get("proteinDescription") or {}).get("recommendedName") or {}).get("fullName") or {}

    record = {
        "accession": data.get("primaryAccession"),
        "uniprot_id": data.get("uniProtkbId"),
        "protein_name": recommended.get("value"),
        "length": sequence_block.get("length"),
        "molecular_weight": sequence_block.get("molecularWeight"),
        "reviewed": data.get("entryType") == "reviewed",
        "organism": (data.get("organism") or {}).get("scientificName"),
    }

    if include_sequence and raw_sequence:
        if not HAS_BIOPYTHON:
            raise DependencyMissingError("Biopython is required to analyse UniProt sequences (pip install biopython)")
        seq = Seq(raw_sequence)
        record["sequence"] = raw_sequence
        record["biopython_molecular_weight"] = float(SeqUtils.molecular_weight(seq, seq_type="protein"))
        record["amino_acid_composition"] = {
            residue: raw_sequence.count(residue)
            for residue in sorted(set(raw_sequence))
            if residue.isalpha()
        }

    return record


def fetch_pdb_entry(pdb_id: str) -> dict:
    """Fetch experimental metadata for a PDB entry from the PDBe API."""
    pdb_id = (pdb_id or "").strip().lower()
    if not pdb_id:
        raise ValueError("A PDB ID is required")

    payload = _http_get_json(f"{PDBE_API_URL}/{pdb_id}/summary", feature="PDBe entry summary")
    entries = payload.get(pdb_id) or []
    if not entries:
        raise RuntimeError(f"PDBe returned no summary for PDB entry '{pdb_id}'")

    entry = entries[0] or {}
    return {
        "pdb_id": pdb_id.upper(),
        "title": entry.get("title"),
        "experimental_method": entry.get("experimental_method"),
        "release_date": entry.get("release_date"),
        "number_of_entities": entry.get("number_of_entities"),
        "resolution": entry.get("resolution"),
        "assembly_count": entry.get("number_of_experimental_assemblies"),
    }


def fetch_pdb_entities(pdb_id: str) -> list[dict]:
    """Fetch macromolecule entities (with sequences) for a PDB entry from PDBe."""
    pdb_id = (pdb_id or "").strip().lower()
    if not pdb_id:
        raise ValueError("A PDB ID is required")

    payload = _http_get_json(f"{PDBE_API_URL}/{pdb_id}/molecules", feature="PDBe molecule retrieval")
    entities = payload.get(pdb_id) or []
    if not entities:
        raise RuntimeError(f"PDBe returned no entities for PDB entry '{pdb_id}'")

    records = []
    for entity in entities:
        sequence = entity.get("sequence") or ""
        record = {
            "entity_id": entity.get("entity_id"),
            "entity_name": entity.get("molecule_name"),
            "sequence": sequence,
            "length": len(sequence) if sequence else entity.get("number_of_copies"),
            "chains": [
                chain.get("chain_id")
                for chain in (entity.get("chains") or [])
                if chain.get("chain_id")
            ],
        }
        if sequence and HAS_BIOPYTHON:
            record["molecular_weight"] = float(SeqUtils.molecular_weight(Seq(sequence), seq_type="protein"))
        records.append(record)
    return records


def analyse_sequence(raw_sequence: str, label: str = "sequence") -> dict:
    """Validate a raw nucleotide sequence and summarise it with Biopython."""
    cleaned = "".join((raw_sequence or "").upper().split())
    if not cleaned:
        raise ValueError("A sequence is required")
    if not HAS_BIOPYTHON:
        raise DependencyMissingError("Biopython is required to analyse sequences (pip install biopython)")

    observed = set(cleaned)
    unknown = sorted(observed - _DNA_ALPHABET)
    if unknown:
        raise ValueError(f"{label} contains non-nucleotide characters: {', '.join(unknown)}")

    seq = Seq(cleaned)
    canonical = observed <= _CANONICAL_DNA_ALPHABET
    analysis = {
        "label": label,
        "length": len(seq),
        "is_canonical_dna": canonical,
        "ambiguous_bases": sorted(observed - _CANONICAL_DNA_ALPHABET),
        "molecular_weight": float(SeqUtils.molecular_weight(seq, seq_type="DNA")),
        "gc_fraction": float(SeqUtils.gc_fraction(seq)),
        "base_composition": {base: cleaned.count(base) for base in sorted(observed)},
    }
    if canonical:
        analysis["reverse_complement"] = str(seq.reverse_complement())
        analysis["translated_protein"] = str(seq.translate())
    return analysis


# ---------------------------------------------------------------------------
# Gradio front-end
# ---------------------------------------------------------------------------


def _guard(func, *args, **kwargs):
    """Run a lookup callable, converting failures into (result, error_message)."""
    try:
        return func(*args, **kwargs), None
    except DependencyMissingError as exc:
        return None, f"❌ Missing dependency: {exc}"
    except Exception as exc:  # noqa: BLE001 - surfaced to the UI
        logger.exception(f"{getattr(func, '__name__', 'lookup')} failed")
        return None, f"❌ {exc}"


def _gene_lookup_text(symbol: str, species: str) -> str:
    result, error = _guard(lookup_gene, symbol, species)
    if error:
        return error
    return "\\n".join(
        [
            f"🧬 **{result['symbol']}** ({result['species']})",
            f"   Ensembl ID: {result['ensembl_id']}",
            f"   Biotype: {result['biotype']}",
            f"   Locus: {result['chromosome']}:{result['start']}-{result['end']} (strand {result['strand']})",
            f"   Assembly: {result['assembly_name']}",
            f"   Description: {result['description'] or 'n/a'}",
        ]
    )


def _gene_sequence_text(ensembl_id: str, sequence_type: str) -> str:
    result, error = _guard(fetch_gene_sequence, ensembl_id, sequence_type)
    if error:
        return error
    head = result["sequence"][:200]
    parts = [
        f"📄 **{result['ensembl_id']}** ({result['sequence_type']})",
        f"   Length: {result['length']} nt",
        f"   Molecular weight: {result['molecular_weight']:.1f} Da",
    ]
    if "gc_fraction" in result:
        parts.append(f"   GC fraction: {result['gc_fraction']:.3f}")
    parts.append(f"   Sequence: {head}{'...' if len(result['sequence']) > len(head) else ''}")
    return "\\n".join(parts)


def _clinvar_text(query: str, retmax: int) -> str:
    result, error = _guard(search_clinvar, query, int(retmax))
    if error:
        return error
    if not result:
        return "🔍 No ClinVar records matched that query"
    parts = [f"🏥 **ClinVar** — {len(result)} record(s)", "=" * 40]
    for record in result:
        parts.extend(
            [
                "",
                f"• {record['variation_name'] or record['title'] or record['uid']}",
                f"   Genes: {', '.join(record['genes']) or 'n/a'}",
                f"   Significance: {record['clinical_significance'] or 'n/a'}",
                f"   Review status: {record['review_status'] or 'n/a'}",
            ]
        )
    return "\\n".join(parts)


def _gnomad_text(variant_id: str, dataset: str) -> str:
    result, error = _guard(fetch_gnomad_variant, variant_id, dataset)
    if error:
        return error
    af = result["allele_frequency"]
    return "\\n".join(
        [
            f"🌍 **gnomAD** — {result['variant_id']} ({result['dataset']})",
            f"   Gene: {result['gene_symbol'] or 'n/a'}",
            f"   Transcript: {result['transcript_id'] or 'n/a'}",
            f"   Allele frequency: {'n/a' if af is None else f'{af:.3e}'}",
        ]
    )


def _uniprot_text(query: str, retmax: int) -> str:
    result, error = _guard(lookup_uniprot, query, int(retmax))
    if error:
        return error
    if not result:
        return "🔍 No UniProt entries matched that query"
    parts = [f"🧪 **UniProtKB** — {len(result)} entr(ies)", "=" * 40]
    for record in result:
        parts.extend(
            [
                "",
                f"• {record['uniprot_id'] or record['accession']} — {record['protein_name'] or 'unnamed'}",
                f"   Genes: {', '.join(record['gene_symbols']) or 'n/a'}",
                f"   Organism: {record['organism'] or 'n/a'}",
                f"   Length: {record['length'] or 'n/a'} aa",
                f"   Reviewed: {'yes' if record['reviewed'] else 'no'}",
            ]
        )
    return "\\n".join(parts)


def _pdb_text(pdb_id: str) -> str:
    summary, error = _guard(fetch_pdb_entry, pdb_id)
    if error:
        return error
    entities, entity_error = _guard(fetch_pdb_entities, pdb_id)
    parts = [
        f"🏗️ **PDB {summary['pdb_id']}**",
        f"   Title: {summary['title'] or 'n/a'}",
        f"   Method: {summary['experimental_method'] or 'n/a'}",
        f"   Released: {summary['release_date'] or 'n/a'}",
        f"   Entities: {summary['number_of_entities'] or 'n/a'}",
    ]
    if summary.get("resolution"):
        parts.append(f"   Resolution: {summary['resolution']}")
    if not entity_error:
        parts.append("")
        parts.append("**Entities**:")
        for entity in entities:
            weight = entity.get("molecular_weight")
            parts.append(
                f"   • {entity['entity_id']}: {entity['entity_name'] or 'unnamed'} "
                f"({entity['length'] or 0} residues"
                + (f", {weight:.1f} Da" if weight else "")
                + ")"
            )
    return "\\n".join(parts)


def _sequence_text(raw_sequence: str) -> str:
    result, error = _guard(analyse_sequence, raw_sequence)
    if error:
        return error
    parts = [
        f"🧾 **Sequence analysis** ({result['length']} nt)",
        f"   Canonical DNA: {'yes' if result['is_canonical_dna'] else 'no'}",
        f"   Ambiguous bases: {', '.join(result['ambiguous_bases']) or 'none'}",
        f"   Molecular weight: {result['molecular_weight']:.1f} Da",
        f"   GC fraction: {result['gc_fraction']:.3f}",
        f"   Composition: {json.dumps(result['base_composition'])}",
    ]
    if "reverse_complement" in result:
        parts.append(f"   Reverse complement: {result['reverse_complement'][:120]}")
        parts.append(f"   Translation: {result['translated_protein'][:120]}")
    return "\\n".join(parts)


def _validate_handler(content: str, use_grammar: bool):
    is_valid, message, ast = parse_and_validate_gfl(content, use_grammar=use_grammar)
    return message, ast if is_valid else None


def _inference_handler(content: str, model_name: str, explain: bool):
    summary, payload = run_inference(content, model_name, explain=explain)
    return summary, payload


def _compare_handler(content: str, selected_models: list[str]):
    summary, payload = compare_models(content, selected_models or [])
    return summary, payload


def build_web_interface() -> gr.Blocks:
    """Construct the GeneForgeLang Gradio interface."""
    with gr.Blocks(title="GeneForgeLang Workbench") as demo:
        gr.Markdown("# 🧬 GeneForgeLang Workbench")
        gr.Markdown("Parse, validate and run GFL workflows, and query public genomic databases.")

        with gr.Tabs():
            with gr.Tab("GFL Editor"):
                with gr.Row():
                    with gr.Column(scale=3):
                        sample_picker = gr.Dropdown(
                            label="Load sample workflow",
                            choices=list(SAMPLE_GFL_CONTENT),
                            value="CRISPR Gene Editing",
                        )
                        editor_input = gr.Code(
                            label="GFL workflow",
                            language="yaml",
                            value=SAMPLE_GFL_CONTENT["CRISPR Gene Editing"],
                        )
                        grammar_toggle = gr.Checkbox(label="Use grammar parser", value=False)
                        validate_button = gr.Button("Parse & validate", variant="primary")
                    with gr.Column(scale=2):
                        validation_output = gr.Markdown()
                        ast_output = gr.JSON(label="Parsed AST")

                sample_picker.change(
                    fn=lambda name: SAMPLE_GFL_CONTENT.get(name, ""),
                    inputs=sample_picker,
                    outputs=editor_input,
                )
                validate_button.click(
                    fn=_validate_handler,
                    inputs=[editor_input, grammar_toggle],
                    outputs=[validation_output, ast_output],
                )

            with gr.Tab("Inference"):
                with gr.Row():
                    with gr.Column(scale=3):
                        inference_input = gr.Code(label="GFL workflow", language="yaml")
                        model_dropdown = gr.Dropdown(
                            label="Model",
                            choices=get_available_models(),
                            value=(get_available_models() or [None])[0],
                        )
                        explain_toggle = gr.Checkbox(label="Explain prediction", value=True)
                        with gr.Row():
                            run_button = gr.Button("Run inference", variant="primary")
                            compare_button = gr.Button("Compare models")
                            refresh_models = gr.Button("Refresh model list")
                    with gr.Column(scale=2):
                        inference_output = gr.Markdown()
                        inference_json = gr.JSON(label="Raw result")
                        model_info_output = gr.Markdown()

                refresh_models.click(fn=lambda: gr.update(choices=get_available_models()), outputs=model_dropdown)
                model_dropdown.change(fn=get_model_info, inputs=model_dropdown, outputs=model_info_output)
                run_button.click(
                    fn=_inference_handler,
                    inputs=[inference_input, model_dropdown, explain_toggle],
                    outputs=[inference_output, inference_json],
                )
                compare_button.click(
                    fn=_compare_handler,
                    inputs=[inference_input, model_dropdown],
                    outputs=[inference_output, inference_json],
                )

            with gr.Tab("Batch"):
                batch_files = gr.File(label="GFL files", file_count="multiple")
                batch_model = gr.Dropdown(
                    label="Model",
                    choices=get_available_models(),
                    value=(get_available_models() or [None])[0],
                )
                batch_button = gr.Button("Process batch", variant="primary")
                batch_summary = gr.Markdown()
                batch_json = gr.JSON(label="Batch records")
                batch_button.click(
                    fn=process_batch_files,
                    inputs=[batch_files, batch_model],
                    outputs=[batch_summary, batch_json],
                )

            with gr.Tab("Genomic Lookups"):
                with gr.Row():
                    with gr.Column():
                        gr.Markdown("### Ensembl")
                        gene_symbol = gr.Textbox(label="Gene symbol", value="BRCA1")
                        species = gr.Textbox(label="Species", value="homo_sapiens")
                        gene_button = gr.Button("Look up gene")
                        gene_output = gr.Markdown()
                        ensembl_id = gr.Textbox(label="Ensembl ID", value="ENSG00000012048")
                        sequence_type = gr.Dropdown(
                            label="Sequence type",
                            choices=["cds", "cdna", "genomic", "protein"],
                            value="cds",
                        )
                        sequence_button = gr.Button("Fetch sequence")
                        sequence_output = gr.Markdown()
                    with gr.Column():
                        gr.Markdown("### ClinVar / gnomAD")
                        clinvar_query = gr.Textbox(label="ClinVar query", value="BRCA1[gene]")
                        clinvar_button = gr.Button("Search ClinVar")
                        clinvar_output = gr.Markdown()
                        gnomad_variant = gr.Textbox(label="gnomAD variant", value="17-43094464-G-A")
                        gnomad_dataset = gr.Dropdown(
                            label="Dataset",
                            choices=["genome", "exome"],
                            value="genome",
                        )
                        gnomad_button = gr.Button("Query gnomAD")
                        gnomad_output = gr.Markdown()
                with gr.Row():
                    with gr.Column():
                        gr.Markdown("### UniProt / PDBe")
                        uniprot_query = gr.Textbox(label="UniProt query", value="BRCA1 AND organism_id:9606")
                        uniprot_button = gr.Button("Search UniProt")
                        uniprot_output = gr.Markdown()
                        pdb_id = gr.Textbox(label="PDB ID", value="7nzs")
                        pdb_button = gr.Button("Fetch PDB entry")
                        pdb_output = gr.Markdown()
                    with gr.Column():
                        gr.Markdown("### Sequence analysis")
                        raw_sequence = gr.Textbox(label="Nucleotide sequence", lines=6)
                        analyse_button = gr.Button("Analyse sequence")
                        analyse_output = gr.Markdown()

                gene_button.click(fn=_gene_lookup_text, inputs=[gene_symbol, species], outputs=gene_output)
                sequence_button.click(
                    fn=_gene_sequence_text, inputs=[ensembl_id, sequence_type], outputs=sequence_output
                )
                clinvar_button.click(fn=_clinvar_text, inputs=[clinvar_query], outputs=clinvar_output)
                gnomad_button.click(fn=_gnomad_text, inputs=[gnomad_variant, gnomad_dataset], outputs=gnomad_output)
                uniprot_button.click(fn=_uniprot_text, inputs=[uniprot_query], outputs=uniprot_output)
                pdb_button.click(fn=_pdb_text, inputs=[pdb_id], outputs=pdb_output)
                analyse_button.click(fn=_sequence_text, inputs=[raw_sequence], outputs=analyse_output)

            with gr.Tab("System"):
                stats_output = gr.Markdown()
                refresh_stats = gr.Button("Refresh statistics")
                refresh_stats.click(fn=get_system_stats, outputs=stats_output)
                demo.load(fn=get_system_stats, outputs=stats_output)

        demo.load(fn=lambda: web_stats.__setitem__("sessions_started", web_stats["sessions_started"] + 1))

    return demo


def launch_web_interface(
    share: bool = False,
    server_name: str | None = None,
    server_port: int | None = None,
    **launch_kwargs,
):
    """Build the interface, initialise the inference engine and launch the app."""
    ok, message = initialize_inference_engine()
    logger.info(f"Inference engine initialisation: {message}")

    demo = build_web_interface()
    return demo.launch(
        share=share,
        server_name=server_name,
        server_port=server_port,
        **launch_kwargs,
    )


if __name__ == "__main__":
    launch_web_interface()
