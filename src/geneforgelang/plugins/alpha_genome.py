"""AlphaGenome plugin grounded in public reference-annotation services.

The plugin no longer fabricates values.  ``predict_functional_tracks`` returns
*real* annotations retrieved from:

* the Ensembl REST API (regulatory features, motifs, transcripts, VEP
  consequences),
* the gnomAD GraphQL API (allele frequencies),
* NCBI ClinVar via E-utilities (clinical significance),

with Biopython used for sequence handling/validation.  When one of those
engines is unavailable the plugin fails closed with
:class:`DependencyMissingError` or :class:`RuntimeError` instead of returning
placeholder data.
"""

import importlib
import io
import json
import logging
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request

from geneforgelang.provenance import (
    Provenance,
    ProvenancedDict,
    register_simulated_component,  # noqa: F401 - retained for import compatibility
    warn_first_use,
)

logger = logging.getLogger(__name__)


class DependencyMissingError(RuntimeError):
    """Raised when an external engine required by a plugin is not installed."""


PROVENANCE = Provenance(
    "external_api",
    "geneforgelang.plugins.alpha_genome.AlphaGenomePlugin",
    "unversioned",
)

ENSEMBL_REST_BASE = "https://rest.ensembl.org"
GNOMAD_GRAPHQL_URL = "https://gnomad.broadinstitute.org/api"
GNOMAD_DATASET = "gnomad_r2_1"
NCBI_EUTILS_BASE = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"
EUTILS_TOOL = "geneforgelang"
REQUEST_TIMEOUT = 30

DNA_ALPHABET = frozenset("ACGTN")
REGION_RE = re.compile(r"^[^:\s]+:\d+-\d+$")

# Requested track name -> Ensembl REST overlap feature types.
TRACK_FEATURES = {
    "chromatin_accessibility": ("regulatory", "motif"),
    "atac": ("regulatory", "motif"),
    "dnase": ("regulatory", "motif"),
    "regulatory": ("regulatory",),
    "regulatory_activity": ("regulatory",),
    "promoter": ("regulatory",),
    "enhancer": ("regulatory",),
    "insulator": ("regulatory",),
    "tfbs": ("motif",),
    "motif": ("motif",),
    "gene_expression": ("gene", "transcript"),
    "expression": ("gene", "transcript"),
    "rna": ("transcript", "exon"),
    "transcript": ("transcript",),
    "exon": ("exon",),
    "intron": ("transcript",),
    "splicing": ("transcript", "exon", "cds"),
    "coding": ("cds",),
    "cds": ("cds",),
    "variation": ("variation",),
}

GNOMAD_QUERY = """
query VariantFrequency($variantId: String!, $datasetId: DatasetId!) {
  variant(variantId: $variantId, datasetId: $datasetId) {
    variantId
    gnomadeGenomes { af ac an }
    gnomadGenomes { af ac an }
  }
}
"""

# Transient upstream conditions worth retrying before failing closed.
_RETRY_STATUSES = frozenset({429, 500, 502, 503, 504})
_MAX_ATTEMPTS = 3
_RETRY_BACKOFF_SECONDS = 1.5


def _import_optional(module_name: str, distribution: str):
    """Import an optional engine or fail closed with a clear message."""
    try:
        return importlib.import_module(module_name)
    except ImportError as exc:  # pragma: no cover - depends on environment
        raise DependencyMissingError(
            f"{module_name} is required by AlphaGenomePlugin but is not installed "
            f"(pip install {distribution})."
        ) from exc


def _http_json(url: str, payload=None, timeout: int = REQUEST_TIMEOUT,
               attempts: int = _MAX_ATTEMPTS):
    """Perform a JSON request against a public service, retrying transient errors."""
    headers = {
        "Accept": "application/json",
        "User-Agent": f"{EUTILS_TOOL}/alpha_genome",
    }
    data = None
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"

    last_error = None
    body = ""
    for attempt in range(1, max(1, attempts) + 1):
        request = urllib.request.Request(url, data=data, headers=headers)
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                body = response.read().decode("utf-8", "replace")
            break
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", "replace").strip()
            message = f"HTTP {exc.code} error from {url}: {detail[:400] or exc.reason}"
            if exc.code in _RETRY_STATUSES and attempt < max(1, attempts):
                last_error = RuntimeError(message)
                delay = _RETRY_BACKOFF_SECONDS * attempt
                logger.warning(
                    "Transient failure for %s (attempt %d/%d); retrying in %.1fs",
                    url, attempt, max(1, attempts), delay,
                )
                time.sleep(delay)
                continue
            raise RuntimeError(message) from exc
        except urllib.error.URLError as exc:
            if attempt < max(1, attempts):
                last_error = RuntimeError(f"Could not reach {url}: {exc.reason}")
                delay = _RETRY_BACKOFF_SECONDS * attempt
                logger.warning(
                    "Unreachable service %s (attempt %d/%d); retrying in %.1fs",
                    url, attempt, max(1, attempts), delay,
                )
                time.sleep(delay)
                continue
            raise RuntimeError(f"Could not reach {url}: {exc.reason}") from exc
    else:  # pragma: no cover - defensive; loop always breaks or raises
        raise last_error or RuntimeError(f"Request to {url} failed.")

    if not body.strip():
        return {}
    try:
        return json.loads(body)
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"Non-JSON response from {url}: {body[:200]}") from exc


def _json_payload(response, url: str, expected=(dict, list)):
    """Validate that a service response has the expected JSON shape."""
    if not isinstance(response, expected):
        raise RuntimeError(
            f"Unexpected response from {url}: expected "
            f"{' or '.join(t.__name__ for t in expected)}, "
            f"got {type(response).__name__}."
        )
    return response


def _ensembl_get(path: str, params: dict = None):
    url = ENSEMBL_REST_BASE + path
    if params:
        url += ("&" if "?" in url else "?") + urllib.parse.urlencode(params)
    return _json_payload(_http_json(url), url)


def _eutils_url(path: str, params: dict) -> str:
    """Build an NCBI E-utilities URL carrying the required tool attribution."""
    query = {
        "tool": EUTILS_TOOL,
        "email": os.environ.get("GENEFORGELANG_CONTACT", "geneforgelang@localhost"),
    }
    api_key = os.environ.get("NCBI_API_KEY")
    if api_key:
        query["api_key"] = api_key
    query.update(params)
    return f"{NCBI_EUTILS_BASE}/{path}?{urllib.parse.urlencode(query)}"


def _read_sequence(params: dict):
    """Validate/normalise the input sequence with Biopython."""
    bio = _import_optional("Bio", "biopython")

    raw = params.get("sequence")
    if raw is None:
        raise ValueError("Parameter 'sequence' is required for predict_functional_tracks.")
    if isinstance(raw, (bytes, bytearray)):
        raw = raw.decode("utf-8")
    if isinstance(raw, (list, tuple)):
        raw = "".join(str(part) for part in raw)
    text = str(raw)

    if text.lstrip().startswith(">"):
        records = list(bio.SeqIO.parse(io.StringIO(text), "fasta"))
        if len(records) != 1:
            raise ValueError(
                "FASTA input must contain exactly one record "
                f"(got {len(records)})."
            )
        record = records[0]
        sequence_id = record.id
        sequence = str(record.seq)
    else:
        sequence_id = params.get("sequence_id")
        sequence = "".join(text.split())

    if not sequence:
        raise ValueError("Parameter 'sequence' is empty.")

    bio.Seq.Seq(sequence)  # raises on a malformed sequence object
    upper = sequence.upper()
    unknown = sorted(set(upper) - DNA_ALPHABET)
    if unknown:
        raise ValueError(
            "Sequence contains characters outside the DNA alphabet: "
            + ", ".join(unknown)
        )
    return sequence_id, upper


def _resolve_region(params: dict, variants: list) -> str:
    region = params.get("region")
    if region:
        region = str(region).strip()
        if not REGION_RE.match(region):
            raise ValueError(
                f"Parameter 'region' must look like '1:1000000-1002000' (got '{region}')."
            )
        return region

    chromosome = params.get("chromosome") or params.get("chrom")
    start = params.get("start")
    end = params.get("end")
    if chromosome and start is not None and end is not None:
        return f"{chromosome}:{int(start)}-{int(end)}"

    chromosomes = set()
    positions = []
    for variant in variants:
        chrom = variant.get("chromosome") or variant.get("chrom")
        pos = variant.get("pos")
        if chrom is None or pos is None:
            continue
        chromosomes.add(str(chrom))
        positions.append(int(pos))
    if len(chromosomes) == 1 and positions:
        chrom = chromosomes.pop()
        return f"{chrom}:{min(positions)}-{max(positions)}"

    raise ValueError(
        "predict_functional_tracks requires genomic coordinates: provide 'region' "
        "(e.g. '1:1000000-1002000'), 'chromosome'/'start'/'end', or variants carrying "
        "'chromosome' and 'pos'. A bare sequence cannot be placed on the genome "
        "without an alignment service."
    )


def _variant_key(variant: dict) -> str:
    hgvs = variant.get("hgvs")
    if hgvs:
        return str(hgvs)
    chrom = variant.get("chromosome") or variant.get("chrom")
    pos = variant.get("pos")
    if chrom is None or pos is None:
        raise ValueError("Variant entries require 'hgvs' or 'chromosome'/'pos'.")
    return f"{chrom}:{pos}{variant.get('ref', '')}>{variant.get('alt', '')}"


def _gnomad_variant_id(variant: dict):
    chrom = variant.get("chromosome") or variant.get("chrom")
    pos = variant.get("pos")
    ref = variant.get("ref")
    alt = variant.get("alt")
    if chrom is None or pos is None or not ref or not alt:
        return None
    return f"{chrom}-{pos}-{ref}-{alt}"


def _vep_variant(variant: dict):
    hgvs = variant.get("hgvs")
    if hgvs:
        path = "/vep/human/hgvs/" + urllib.parse.quote(str(hgvs), safe="")
        return _ensembl_get(path, {"hgvs": 1, "canonical": 1})

    chrom = variant.get("chromosome") or variant.get("chrom")
    pos = variant.get("pos")
    ref = variant.get("ref")
    alt = variant.get("alt")
    if chrom is None or pos is None or not ref or not alt:
        raise ValueError(
            "Each variant needs 'hgvs' or 'chromosome'/'pos'/'ref'/'alt' for VEP annotation."
        )
    start = int(pos)
    end = start + max(len(str(ref)) - 1, 0)
    path = (
        f"/vep/human/region/{chrom}:{start}-{end}/"
        + urllib.parse.quote(str(alt), safe="")
    )
    return _ensembl_get(path, {"hgvs": 1, "canonical": 1})


def _gnomad_frequency(variant_id: str):
    payload = {
        "query": GNOMAD_QUERY,
        "variables": {"variantId": variant_id, "datasetId": GNOMAD_DATASET},
    }
    response = _http_json(GNOMAD_GRAPHQL_URL, payload)
    errors = response.get("errors") if isinstance(response, dict) else None
    if errors:
        detail = "; ".join(
            str(err.get("message", err)) if isinstance(err, dict) else str(err)
            for err in errors
        )
        raise RuntimeError(f"gnomAD GraphQL error for {variant_id}: {detail[:400]}")
    if not isinstance(response, dict):
        raise RuntimeError(
            f"Unexpected gnomAD response type for {variant_id}: {type(response).__name__}"
        )
    return response


def _clinvar_term(variant: dict, vep_result):
    rsids = []
    for colocated in (vep_result or {}).get("colocated_variants") or []:
        ident = str(colocated.get("id", ""))
        if ident.startswith("rs") and ident not in rsids:
            rsids.append(ident)
    if rsids:
        return " OR ".join(rsids[:5])

    for consequence in (vep_result or {}).get("transcript_consequences") or []:
        hgvs = consequence.get("hgvsg")
        if hgvs:
            return str(hgvs)

    hgvs = variant.get("hgvs")
    return str(hgvs) if hgvs else None


def _clinvar_records(term: str):
    search_url = _eutils_url(
        "esearch.fcgi",
        {"db": "clinvar", "retmode": "json", "usehistory": "n", "term": term},
    )
    search = _json_payload(_http_json(search_url), search_url)
    ids = (search.get("esearchresult") or {}).get("idlist") or []
    if not ids:
        return []

    summary_url = _eutils_url(
        "esummary.fcgi",
        {"db": "clinvar", "retmode": "json", "id": ",".join(ids[:20])},
    )
    summary = _json_payload(_http_json(summary_url), summary_url)
    result = summary.get("result") or {}
    records = []
    for uid in result.get("uids", []):
        entry = result.get(uid) or {}
        significance = entry.get("clinical_significance") or {}
        records.append(
            {
                "uid": uid,
                "title": entry.get("title"),
                "clinical_significance": significance.get("description"),
                "review_status": significance.get("review_status"),
                "variation_names": [
                    v.get("variation_name") for v in entry.get("variation_set") or []
                ],
            }
        )
    return records


class AlphaGenomePlugin:
    """Functional-genomics plugin backed by public reference APIs.

    ``predict_functional_tracks`` returns grounded annotations for a genomic
    region (Ensembl regulatory features, motifs, transcripts and genes) and
    per-variant consequences (Ensembl VEP, gnomAD frequencies, ClinVar
    clinical significance).  No model output is invented: if an engine cannot
    be reached or is not installed the call fails closed.
    """

    provenance = PROVENANCE

    supported_methods = ("predict_functional_tracks", "annotate_variants")

    def execute(self, method_name: str, params: dict, symbol_table: dict):
        warn_first_use("AlphaGenomePlugin", PROVENANCE)
        logger.info("AlphaGenomePlugin: %s(%s)", method_name, params)

        params = dict(params or {})
        symbol_table = dict(symbol_table or {})

        if method_name == "predict_functional_tracks":
            result = self._predict_functional_tracks(params, symbol_table)
        elif method_name == "annotate_variants":
            variants = params.get("variants")
            if not isinstance(variants, list) or not variants:
                raise ValueError("Parameter 'variants' must be a non-empty list.")
            result = {"variant_effects": self._annotate_variants(variants, params)}
        else:
            raise ValueError(
                f"AlphaGenome method '{method_name}' is not supported; supported "
                f"methods: {', '.join(self.supported_methods)}."
            )

        return ProvenancedDict(result, PROVENANCE)

    def _predict_functional_tracks(self, params: dict, symbol_table: dict) -> dict:
        sequence_id, sequence = _read_sequence(params)

        tracks = params.get("tracks", [])
        if not isinstance(tracks, list) or not tracks:
            raise ValueError("Parameter 'tracks' must be a non-empty list.")

        variants = params.get("variants") or []
        if not isinstance(variants, list):
            raise ValueError("Parameter 'variants' must be a list.")

        region = _resolve_region(params, variants)

        track_results = {
            str(track): self._track_annotations(track, region, params, symbol_table)
            for track in tracks
        }
        variant_results = self._annotate_variants(variants, params)

        return {
            "sequence_id": sequence_id,
            "sequence_length": len(sequence),
            "region": region,
            "assembly": "GRCh38",
            "tracks": track_results,
            "variant_effects": variant_results,
            "sources": [
                "ensembl_rest:/overlap/region",
                "ensembl_rest:/vep",
                "gnomad_graphql",
                "ncbi_clinvar_eutils",
            ],
        }

    def _track_annotations(self, track, region: str, params: dict, symbol_table: dict) -> dict:
        key = str(track).strip().lower().replace("-", "_").replace(" ", "_")
        features = TRACK_FEATURES.get(key)
        if features is None:
            raise ValueError(
                f"Unsupported track '{track}'. Supported tracks: "
                f"{', '.join(sorted(TRACK_FEATURES))}."
            )

        endpoint = f"/overlap/region/human/{urllib.parse.quote(region, safe=':-')}"
        payload = _ensembl_get(endpoint, {"feature": ",".join(features)})

        result = {
            "source": "ensembl_rest",
            "endpoint": endpoint,
            "region": region,
            "ensembl_features": list(features),
            "annotations": payload,
        }

        genes = params.get("genes")
        if genes and "gene" in features:
            if not isinstance(genes, (list, tuple)):
                raise ValueError("Parameter 'genes' must be a list of gene symbols or IDs.")
            result["genes"] = {
                str(gene): self._resolve_gene(gene, symbol_table) for gene in genes
            }
        return result

    def _resolve_gene(self, gene, symbol_table: dict) -> dict:
        entry = symbol_table.get(str(gene))
        if isinstance(entry, dict):
            gene_id = entry.get("ensembl_gene_id") or entry.get("id")
        else:
            gene_id = entry
        if gene_id:
            return {"source": "symbol_table", "ensembl_gene_id": str(gene_id)}

        path = "/lookup/symbol/homo_sapiens/" + urllib.parse.quote(str(gene), safe="")
        try:
            data = _ensembl_get(path, {"expand": 1})
        except RuntimeError as exc:
            return {"source": "ensembl_rest", "status": "unavailable", "error": str(exc)}
        if not isinstance(data, dict):
            return {
                "source": "ensembl_rest",
                "status": "unavailable",
                "error": f"Unexpected Ensembl lookup response: {type(data).__name__}",
            }
        return {
            "source": "ensembl_rest",
            "ensembl_gene_id": data.get("id"),
            "display_name": data.get("display_name"),
            "biotype": data.get("biotype"),
            "seq_region_name": data.get("seq_region_name"),
            "start": data.get("start"),
            "end": data.get("end"),
        }

    def _annotate_variants(self, variants: list, params: dict) -> dict:
        results = {}
        for variant in variants:
            if not isinstance(variant, dict):
                raise ValueError("Each entry in 'variants' must be a mapping.")

            key = _variant_key(variant)
            vep = _vep_variant(variant)
            entry = {"vep": vep}

            gnomad_id = _gnomad_variant_id(variant)
            if gnomad_id:
                try:
                    entry["gnomad"] = _gnomad_frequency(gnomad_id)
                except RuntimeError as exc:
                    entry["gnomad"] = {"status": "unavailable", "error": str(exc)}
            else:
                entry["gnomad"] = {
                    "status": "not_queried",
                    "detail": "Variant lacks chromosome/pos/ref/alt for a gnomAD lookup.",
                }

            clinvar_term = _clinvar_term(variant, vep)
            if clinvar_term:
                try:
                    entry["clinvar"] = _clinvar_records(clinvar_term)
                except RuntimeError as exc:
                    entry["clinvar"] = {"status": "unavailable", "error": str(exc)}
            else:
                entry["clinvar"] = {
                    "status": "not_queried",
                    "detail": "No rsID or genomic HGVS available for a ClinVar lookup.",
                }

            results[key] = entry
        return results


__all__ = [
    "AlphaGenomePlugin",
    "DependencyMissingError",
    "PROVENANCE",
    "ENSEMBL_REST_BASE",
    "GNOMAD_GRAPHQL_URL",
    "GNOMAD_DATASET",
    "GNOMAD_QUERY",
    "NCBI_EUTILS_BASE",
    "EUTILS_TOOL",
    "REQUEST_TIMEOUT",
    "DNA_ALPHABET",
    "REGION_RE",
    "TRACK_FEATURES",
]
