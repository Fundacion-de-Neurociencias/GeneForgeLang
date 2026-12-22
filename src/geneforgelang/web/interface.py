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


def fetch_gnomad_frequency(variant_id: str, dataset: str = "gnomad_r4") -> dict:
    """Query allele frequency for a variant through the gnomAD GraphQL API."""
    variant_id = (variant_id or "").strip()
    if not variant_id:
        raise ValueError("A gnomAD variant ID (e.g. '17-43045635-A-C') is required")

    session = _require_requests("gnomAD frequency lookup")
    response = session.post(
        GNOMAD_GRAPHQL_URL,
        json={
            "query": _GNOMAD_VARIANT_QUERY,
            "variables": {"variantId": variant_id, "dataset": dataset},
        },
        timeout=30,
    )
    response.raise_for_status()
    payload = response.json()

    errors = payload.get("errors")
    if errors:
        raise RuntimeError(f"gnomAD API error: {errors}")

    variant = (payload.get("data") or {}).get("variant")
    if variant is None:
        raise RuntimeError(f"gnomAD returned no variant for '{variant_id}' in dataset '{dataset}'")

    consequence = variant.get("selectedTranscriptConsequence") or {}
    genome = variant.get("genome") or {}
    return {
        "variant_id": variant.get("variantId"),
        "dataset": dataset,
        "allele_frequency": genome.get("af"),
        "gene_symbol": (consequence.get("gene") or {}).get("symbol"),
        "transcript_id": consequence.get("transcriptId"),
    }


def fetch_uniprot_entry(accession: str) -> dict:
    """Fetch a protein entry from the UniProtKB REST API."""
    accession = (accession or "").strip()
    if not accession:
        raise ValueError("A UniProt accession is required")

    data = _http_get_json(f"{UNIPROT_REST_URL}/{accession}.json", feature="UniProt entry lookup")
    sequence = data.get("sequence") or {}
    recommended = ((data.get("proteinDescription") or {}).get("recommendedName")) or {}

    genes = []
    for gene in data.get("genes", []) or []:
        name = (gene.get("geneName") or {}).get("value")
        if name:
            genes.append(name)

    feature_counts: dict[str, int] = {}
    for feature in data.get("features", []) or []:
        feature_type = feature.get("type", "unknown")
        feature_counts[feature_type] = feature_counts.get(feature_type, 0) + 1

    return {
        "accession": data.get("primaryAccession"),
        "uniprot_id": data.get("uniProtkbId"),
        "protein_name": (recommended.get("fullName") or {}).get("value"),
        "organism": (data.get("organism") or {}).get("scientificName"),
        "length": sequence.get("length"),
        "sequence": sequence.get("value"),
        "genes": genes,
        "feature_counts": feature_counts,
    }


def fetch_pdb_entry(pdb_id: str) -> dict:
    """Fetch structure summary and entity information from the PDBe API."""
    pdb_id = (pdb_id or "").strip().lower()
    if len(pdb_id) != 4:
        raise ValueError("A four-character PDB ID is required")

    summary_payload = _http_get_json(
        f"{PDBE_API_URL}/summary/{pdb_id}", feature="PDBe entry summary"
    )
    molecules_payload = _http_get_json(
        f"{PDBE_API_URL}/molecules/{pdb_id}", feature="PDBe molecule summary"
    )

    entries = summary_payload.get(pdb_id) or []
    if not entries:
        raise RuntimeError(f"PDBe returned no entry for '{pdb_id}'")

    entry = entries[0]
    molecules = molecules_payload.get(pdb_id) or []

    return {
        "pdb_id": pdb_id.upper(),
        "title": entry.get("title"),
        "experimental_method": entry.get("experimental_method"),
        "release_date": entry.get("release_date"),
        "resolution": entry.get("resolution"),
        "entity_count": len(molecules),
        "entities": [
            {
                "entity_id": molecule.get("entity_id"),
                "molecule_type": molecule.get("molecule_type"),
                "molecule_name": molecule.get("molecule_name"),
                "chains": molecule.get("in_chains") or molecule.get("chains"),
                "length": molecule.get("length"),
            }
            for molecule in molecules
        ],
    }


def analyze_sequence(fasta_text: str) -> dict:
    """Parse FASTA content with Biopython and compute per-record statistics."""
    if not fasta_text or not fasta_text.strip():
        raise ValueError("FASTA content is required")
    if not HAS_BIOPYTHON:
        raise DependencyMissingError("Biopython is required for FASTA analysis (pip install biopython)")

    records = list(SeqIO.parse(io.StringIO(fasta_text), "fasta"))
    if not records:
        raise ValueError("No FASTA records could be parsed from the provided content")

    analyses = []
    for record in records:
        seq = record.seq
        alphabet = set(str(seq).upper())
        is_dna = bool(alphabet) and alphabet <= _DNA_ALPHABET

        analysis = {
            "id": record.id,
            "description": record.description,
            "length": len(seq),
            "alphabet": "dna" if is_dna else "protein",
            "molecular_weight": float(
                SeqUtils.molecular_weight(seq, seq_type="DNA" if is_dna else "protein")
            ),
        }
        if is_dna:
            analysis["gc_fraction"] = float(SeqUtils.gc_fraction(seq))
            if alphabet <= _CANONICAL_DNA_ALPHABET:
                try:
                    analysis["translated_protein"] = str(seq.translate())
                except Exception as exc:  # translation failures are reported, not faked
                    analysis["translation_error"] = str(exc)
        analyses.append(analysis)

    return {"record_count": len(analyses), "records": analyses}


def _run_lookup(func, *args):
    """Execute a lookup, surfacing failures instead of fabricating results."""
    try:
        return func(*args)
    except DependencyMissingError:
        raise
    except Exception as exc:
        logger.error(f"{func.__name__} failed: {exc}")
        return {"error": f"{func.__name__}: {exc}"}


# Create Gradio interface
def create_interface() -> gr.Blocks:
    """Create the main Gradio interface."""

    # Initialize engine on startup
    engine_status = "🔄 Initializing..."
    if HAS_GFL_API:
        success, status_msg = initialize_inference_engine()
        engine_status = status_msg
        web_stats["sessions_started"] += 1

    with gr.Blocks(
        title="GeneForgeLang Web Interface",
        theme=gr.themes.Soft(),
        css="""
        .status-box { background-color: #f0f0f0; padding: 10px; border-radius: 5px; }
        .model-info { background-color: #e8f4f8; padding: 10px; border-radius: 5px; }
        .error-text { color: #d32f2f; }
        .success-text { color: #2e7d32; }
        """,
    ) as interface:
        gr.Markdown(
            """
        # 🧬 GeneForgeLang Web Interface

        **Interactive platform for genomic workflow design, validation, and analysis**

        This interface provides comprehensive tools for working with GeneForgeLang (GFL):
        - 📝 **Editor**: Write and validate GFL workflows with real-time feedback
        - 🤖 **Inference**: Run AI/ML models on your workflows for predictions and insights
        - 🔬 **Analysis**: Compare multiple models and analyze results
        - 📊 **Management**: Monitor models, system status, and performance metrics
        """
        )

        with gr.Row():
            gr.Markdown(f"**System Status**: {engine_status}")

        with gr.Tabs():
            # Tab 1: GFL Editor and Validation
            with gr.Tab("📝 GFL Editor", id="editor"):
                with gr.Row():
                    with gr.Column(scale=3):
                        gr.Markdown("### GFL Workflow Editor")

                        # Sample selection
                        sample_selector = gr.Dropdown(
                            choices=list(SAMPLE_GFL_CONTENT.keys()),
                            label="Load Sample Workflow",
                            value=None,
                        )

                        # GFL content editor
                        gfl_editor = gr.Textbox(
                            label="GFL Content",
                            placeholder="Enter your GFL workflow here...",
                            lines=15,
                            max_lines=25,
                            value=SAMPLE_GFL_CONTENT["CRISPR Gene Editing"],
                        )

                        with gr.Row():
                            parse_btn = gr.Button("🔍 Parse & Validate", variant="primary")
                            use_grammar = gr.Checkbox(label="Use Grammar Parser", value=False)

                    with gr.Column(scale=2):
                        gr.Markdown("### Validation Results")

                        validation_output = gr.Textbox(
                            label="Status",
                            lines=10,
                            interactive=False,
                            elem_classes=["status-box"],
                        )

                        ast_output = gr.JSON(label="AST (Abstract Syntax Tree)", visible=False)

                        show_ast = gr.Checkbox(label="Show AST", value=False)

                # Event handlers for editor tab
                def load_sample(sample_name):
                    if sample_name:
                        return SAMPLE_GFL_CONTENT[sample_name]
                    return ""

                def toggle_ast_visibility(show):
                    return gr.update(visible=show)

                sample_selector.change(load_sample, [sample_selector], [gfl_editor])
                show_ast.change(toggle_ast_visibility, [show_ast], [ast_output])

                parse_btn.click(
                    parse_and_validate_gfl,
                    inputs=[gfl_editor, use_grammar],
                    outputs=[gr.State(), validation_output, ast_output],
                )

            # Tab 2: Inference and Analysis
            with gr.Tab("🤖 AI Inference", id="inference"):
                with gr.Row():
                    with gr.Column(scale=2):
                        gr.Markdown("### Inference Configuration")

                        inf_content = gr.Textbox(
                            label="GFL Content for Inference",
                            lines=8,
                            value=SAMPLE_GFL_CONTENT["CRISPR Gene Editing"],
                        )

                        with gr.Row():
                            model_selector = gr.Dropdown(
                                choices=get_available_models(),
                                value="heuristic",
                                label="Select Model",
                            )
                            refresh_models_btn = gr.Button("🔄", scale=0)

                        include_explanation = gr.Checkbox(label="Include Detailed Explanation", value=True)

                        run_inference_btn = gr.Button("🚀 Run Inference", variant="primary")

                    with gr.Column(scale=3):
                        gr.Markdown("### Inference Results")

                        inference_output = gr.Textbox(label="Results", lines=15, interactive=False)

                        raw_results = gr.JSON(label="Raw Results (JSON)", visible=False)

                        show_raw = gr.Checkbox(label="Show Raw Results", value=False)

                # Event handlers for inference tab
                def refresh_model_list():
                    return gr.update(choices=get_available_models())

                refresh_models_btn.click(refresh_model_list, outputs=[model_selector])
                show_raw.change(lambda show: gr.update(visible=show), [show_raw], [raw_results])

                run_inference_btn.click(
                    run_inference,
                    inputs=[inf_content, model_selector, include_explanation],
                    outputs=[inference_output, raw_results],
                )

            # Tab 3: Model Comparison
            with gr.Tab("🔬 Model Comparison", id="comparison"):
                with gr.Row():
                    with gr.Column(scale=2):
                        gr.Markdown("### Multi-Model Comparison")

                        cmp_content = gr.Textbox(
                            label="GFL Content",
                            lines=8,
                            value=SAMPLE_GFL_CONTENT["Protein Structure Analysis"],
                        )

                        cmp_models = gr.Dropdown(
                            choices=get_available_models(),
                            multiselect=True,
                            label="Models to Compare",
                            value=get_available_models(),
                        )

                        with gr.Row():
                            refresh_cmp_models_btn = gr.Button("🔄 Refresh Models", scale=0)
                            run_comparison_btn = gr.Button("🔬 Compare Models", variant="primary")

                    with gr.Column(scale=3):
                        gr.Markdown("### Comparison Results")

                        comparison_output = gr.Textbox(label="Results", lines=18, interactive=False)

                        comparison_raw = gr.JSON(label="Raw Comparison (JSON)", visible=False)

                        show_comparison_raw = gr.Checkbox(label="Show Raw Results", value=False)

                # Event handlers for comparison tab
                def refresh_comparison_models():
                    models = get_available_models()
                    return gr.update(choices=models, value=models)

                refresh_cmp_models_btn.click(refresh_comparison_models, outputs=[cmp_models])
                show_comparison_raw.change(
                    lambda show: gr.update(visible=show), [show_comparison_raw], [comparison_raw]
                )
                run_comparison_btn.click(
                    compare_models,
                    inputs=[cmp_content, cmp_models],
                    outputs=[comparison_output, comparison_raw],
                )

            # Tab 4: Model Management and System Status
            with gr.Tab("📊 Model Management", id="management"):
                with gr.Row():
                    with gr.Column(scale=2):
                        gr.Markdown("### Model Registry")

                        mgmt_model = gr.Dropdown(
                            choices=get_available_models(),
                            label="Select Model",
                            value=None,
                        )

                        with gr.Row():
                            mgmt_refresh_btn = gr.Button("🔄 Refresh", scale=0)
                            mgmt_info_btn = gr.Button("ℹ️ Model Info")
                            mgmt_stats_btn = gr.Button("📈 System Stats")

                    with gr.Column(scale=3):
                        gr.Markdown("### Details")

                        mgmt_output = gr.Textbox(
                            label="Information",
                            lines=20,
                            interactive=False,
                            elem_classes=["model-info"],
                        )

                # Event handlers for management tab
                def refresh_management_models():
                    models = get_available_models()
                    return gr.update(choices=models, value=models[0] if models else None)

                def show_model_info(model_name):
                    if not model_name:
                        return "❌ No model selected"
                    return get_model_info(model_name)

                mgmt_refresh_btn.click(refresh_management_models, outputs=[mgmt_model])
                mgmt_info_btn.click(show_model_info, inputs=[mgmt_model], outputs=[mgmt_output])
                mgmt_stats_btn.click(get_system_stats, outputs=[mgmt_output])

            # Tab 5: Batch Processing
            with gr.Tab("📦 Batch Processing", id="batch"):
                gr.Markdown(
                    "### Upload GFL workflow files to parse, validate and run inference in bulk"
                )

                with gr.Row():
                    with gr.Column(scale=2):
                        batch_files = gr.Files(
                            label="GFL Files",
                            file_types=[".gfl", ".yaml", ".yml", ".txt"],
                        )

                        with gr.Row():
                            batch_model = gr.Dropdown(
                                choices=get_available_models(),
                                value="heuristic",
                                label="Model",
                            )
                            batch_refresh_btn = gr.Button("🔄", scale=0)

                        run_batch_btn = gr.Button("🚀 Process Batch", variant="primary")

                    with gr.Column(scale=3):
                        batch_output = gr.Textbox(label="Batch Summary", lines=18, interactive=False)

                        batch_raw = gr.JSON(label="Raw Batch Results (JSON)", visible=False)

                        show_batch_raw = gr.Checkbox(label="Show Raw Results", value=False)

                # Event handlers for batch tab
                def refresh_batch_models():
                    models = get_available_models()
                    return gr.update(choices=models)

                batch_refresh_btn.click(refresh_batch_models, outputs=[batch_model])
                show_batch_raw.change(
                    lambda show: gr.update(visible=show), [show_batch_raw], [batch_raw]
                )
                run_batch_btn.click(
                    process_batch_files,
                    inputs=[batch_files, batch_model],
                    outputs=[batch_output, batch_raw],
                )

            # Tab 6: Genomic Data Lookup
            with gr.Tab("🧬 Genomic Lookup", id="lookup"):
                gr.Markdown(
                    "### Query public genomic resources (Ensembl, ClinVar, gnomAD, UniProt, PDBe)"
                )

                with gr.Row():
                    with gr.Column():
                        gr.Markdown("#### Ensembl")
                        lookup_gene_input = gr.Textbox(label="Gene symbol", value="BRCA1")
                        lookup_gene_btn = gr.Button("🔎 Lookup Gene")
                        lookup_gene_output = gr.JSON(label="Gene")

                        seq_id_input = gr.Textbox(label="Ensembl stable ID", value="ENSG00000012048")
                        seq_type_input = gr.Dropdown(
                            choices=["cds", "cdna", "genomic", "protein"],
                            value="cds",
                            label="Sequence type",
                        )
                        lookup_seq_btn = gr.Button("🧬 Fetch Sequence")
                        lookup_seq_output = gr.JSON(label="Sequence summary")

                    with gr.Column():
                        gr.Markdown("#### Variants")
                        clinvar_input = gr.Textbox(label="ClinVar query", value="BRCA1[gene]")
                        clinvar_btn = gr.Button("🩺 ClinVar Search")
                        clinvar_output = gr.JSON(label="ClinVar records")

                        gnomad_input = gr.Textbox(label="gnomAD variant ID", value="17-43045635-A-C")
                        gnomad_dataset = gr.Textbox(label="gnomAD dataset", value="gnomad_r4")
                        gnomad_btn = gr.Button("📊 gnomAD Frequency")
                        gnomad_output = gr.JSON(label="gnomAD result")

                    with gr.Column():
                        gr.Markdown("#### Proteins & Structures")
                        uniprot_input = gr.Textbox(label="UniProt accession", value="P38398")
                        uniprot_btn = gr.Button("🧫 UniProt Entry")
                        uniprot_output = gr.JSON(label="UniProt entry")

                        pdb_input = gr.Textbox(label="PDB ID", value="1UBQ")
                        pdb_btn = gr.Button("🧱 PDBe Structure")
                        pdb_output = gr.JSON(label="PDBe entry")

                gr.Markdown("#### Sequence Analysis (Biopython)")
                fasta_input = gr.Textbox(
                    label="FASTA content",
                    lines=8,
                    placeholder=">example\nATGGCTAGCATGACTGGTGGACAGCAAAGACT...",
                )
                fasta_btn = gr.Button("🧪 Analyze FASTA")
                fasta_output = gr.JSON(label="Sequence analysis")

                lookup_gene_btn.click(
                    lambda symbol: _run_lookup(lookup_gene, symbol),
                    inputs=[lookup_gene_input],
                    outputs=[lookup_gene_output],
                )
                lookup_seq_btn.click(
                    lambda stable_id, seq_type: _run_lookup(fetch_gene_sequence, stable_id, seq_type),
                    inputs=[seq_id_input, seq_type_input],
                    outputs=[lookup_seq_output],
                )
                clinvar_btn.click(
                    lambda query: _run_lookup(search_clinvar, query),
                    inputs=[clinvar_input],
                    outputs=[clinvar_output],
                )
                gnomad_btn.click(
                    lambda variant_id, dataset: _run_lookup(fetch_gnomad_frequency, variant_id, dataset),
                    inputs=[gnomad_input, gnomad_dataset],
                    outputs=[gnomad_output],
                )
                uniprot_btn.click(
                    lambda accession: _run_lookup(fetch_uniprot_entry, accession),
                    inputs=[uniprot_input],
                    outputs=[uniprot_output],
                )
                pdb_btn.click(
                    lambda pdb_id: _run_lookup(fetch_pdb_entry, pdb_id),
                    inputs=[pdb_input],
                    outputs=[pdb_output],
                )
                fasta_btn.click(
                    lambda fasta: _run_lookup(analyze_sequence, fasta),
                    inputs=[fasta_input],
                    outputs=[fasta_output],
                )

    return interface


def launch_interface(**kwargs) -> None:
    """Create the interface and launch the Gradio server."""
    interface = create_interface()
    interface.launch(**kwargs)


if __name__ == "__main__":
    launch_interface()
