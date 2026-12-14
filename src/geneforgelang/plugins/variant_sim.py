"""Variant simulation plugin for GeneForgeLang.

This plugin performs *real* sequence-level variant work.  No genetic code,
nucleotide alphabet, allele frequency or clinical interpretation is hard-coded
here; every scientific value is taken from a real engine:

* ``Bio.Seq`` / ``Bio.Data.CodonTable`` / ``Bio.Data.IUPACData`` (Biopython)
  provide the codon tables and the IUPAC nucleotide alphabet used for
  translation and mutation validation.
* The Ensembl REST API provides VEP consequence annotation, sequence retrieval
  and gene lookups.
* The NCBI ClinVar E-utilities API provides clinical significance records.
* The gnomAD GraphQL API provides population allele frequencies.

Whenever an engine is unavailable the plugin raises
:class:`DependencyMissingError` (missing package) or
:class:`EngineUnavailableError` (remote engine unreachable / unusable
response).  It never fabricates or "simulates" values.
"""

from __future__ import annotations

import importlib
import importlib.util
import json
import logging
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

logger = logging.getLogger(__name__)

__all__ = [
    "VariantSimulationPlugin",
    "DependencyMissingError",
    "EngineUnavailableError",
]


class DependencyMissingError(RuntimeError):
    """Raised when an optional third-party engine required by an operation is missing."""


class EngineUnavailableError(RuntimeError):
    """Raised when a remote engine cannot be reached or returns unusable data."""


# --------------------------------------------------------------------------- #
# Engine endpoints (configurable through the environment, never hard-coded
# scientific data - only service locations).
# --------------------------------------------------------------------------- #
DEFAULT_ENSEMBL_REST_URL = "https://rest.ensembl.org"
DEFAULT_CLINVAR_EUTILS_URL = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"
DEFAULT_GNOMAD_API_URL = "https://gnomad.broadinstitute.org/api"
DEFAULT_GNOMAD_DATASET = "gnomad_r4"
DEFAULT_HTTP_TIMEOUT = 30.0
USER_AGENT = "geneforgelang/variant-simulation"

_ENSEMBL_ID_RE = re.compile(r"^ENS[A-Z]*\d+$")


def _env_url(name: str, default: str) -> str:
    return os.environ.get(name, default).strip().rstrip("/") or default


def _env_float(name: str, default: float) -> float:
    raw = os.environ.get(name)
    if not raw:
        return default
    try:
        return float(raw)
    except ValueError:
        logger.warning("Ignoring invalid %s=%r; falling back to %s.", name, raw, default)
        return default


def _import_optional(module_name: str, distribution: Optional[str] = None):
    """Import an optional engine or fail closed with an explicit error."""
    try:
        return importlib.import_module(module_name)
    except ImportError as exc:
        hint = distribution or module_name
        raise DependencyMissingError(
            f"The optional dependency '{module_name}' is required for this operation "
            f"but is not installed. Install it with: pip install {hint}"
        ) from exc


def _http_json(
    url: str,
    *,
    method: str = "GET",
    payload: Optional[Mapping[str, Any]] = None,
    headers: Optional[Mapping[str, str]] = None,
    timeout: Optional[float] = None,
) -> Any:
    """Perform a real HTTP request and decode the JSON body."""
    request_headers = {
        "Accept": "application/json",
        "User-Agent": USER_AGENT,
    }
    data = None
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        request_headers["Content-Type"] = "application/json"
    if headers:
        request_headers.update(headers)

    request = urllib.request.Request(url, data=data, headers=request_headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            body = response.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as exc:  # HTTP level failure
        detail = ""
        try:
            detail = exc.read().decode("utf-8", errors="replace")[:500]
        except Exception:  # pragma: no cover - best effort
            detail = ""
        raise EngineUnavailableError(
            f"HTTP {exc.code} returned by {url}: {detail or exc.reason}"
        ) from exc
    except urllib.error.URLError as exc:
        raise EngineUnavailableError(f"Network error contacting {url}: {exc.reason}") from exc
    except TimeoutError as exc:  # pragma: no cover - platform dependent
        raise EngineUnavailableError(f"Timeout contacting {url} after {timeout}s.") from exc

    if not body.strip():
        return None
    try:
        return json.loads(body)
    except json.JSONDecodeError as exc:
        raise EngineUnavailableError(
            f"Non-JSON response from {url}: {body[:200]!r}"
        ) from exc


class VariantSimulationPlugin:
    """Simulate, translate and annotate sequence variants with real engines."""

    def __init__(
        self,
        *,
        local_module_path: Optional[str] = None,
        require_local_module: bool = False,
        http_timeout: Optional[float] = None,
    ) -> None:
        self._local_module: Optional[Any] = None
        self._local_module_path = local_module_path or self._default_local_module_path()
        self._local_module_error: Optional[str] = None
        self.http_timeout = float(
            http_timeout
            if http_timeout is not None
            else _env_float("GENEFORGELANG_HTTP_TIMEOUT", DEFAULT_HTTP_TIMEOUT)
        )
        self._codon_table_module: Optional[Any] = None
        self._iupac_letters: Optional[frozenset] = None
        self._load_local_module(required=require_local_module)
        self._dispatch = self._build_dispatch()

    # ------------------------------------------------------------------ #
    # Local engine loading
    # ------------------------------------------------------------------ #
    @staticmethod
    def _default_local_module_path() -> str:
        return os.path.join(
            os.path.dirname(os.path.dirname(os.path.dirname(__file__))),
            "simulate_variant_effect.py",
        )

    def _load_local_module(self, *, required: bool) -> None:
        module: Optional[Any] = None
        path = self._local_module_path

        if path and os.path.exists(path):
            try:
                spec = importlib.util.spec_from_file_location("simulate_variant_effect", path)
                if spec is None or spec.loader is None:
                    raise ImportError(f"no importable spec for {path}")
                module = importlib.util.module_from_spec(spec)
                sys.modules["simulate_variant_effect"] = module
                spec.loader.exec_module(module)
                logger.info("Loaded simulate_variant_effect.py from %s", path)
            except Exception as exc:  # noqa: BLE001 - report and continue
                module = None
                self._local_module_error = f"{type(exc).__name__}: {exc}"
                logger.error("Failed to load %s: %s", path, self._local_module_error)

        if module is None:
            try:
                module = importlib.import_module("simulate_variant_effect")
                logger.info("Imported simulate_variant_effect as an installed module.")
            except ImportError:
                module = None

        if module is None:
            message = (
                "The local 'simulate_variant_effect' engine could not be located "
                f"(searched {path!r} and the import path; last error: {self._local_module_error})."
            )
            if required:
                raise FileNotFoundError(message)
            logger.warning(
                "%s Operations that need it will fail closed.", message
            )
            self._local_module = None
            return

        self._local_module = module

    def _local_engine(self) -> Any:
        if self._local_module is None:
            raise RuntimeError(
                "The local 'simulate_variant_effect' engine is unavailable "
                f"(searched {self._local_module_path!r}; last error: {self._local_module_error}). "
                "Refusing to report variant effects without a real implementation."
            )
        return self._local_module

    @staticmethod
    def _require_callable(engine: Any, name: str) -> Any:
        function = getattr(engine, name, None)
        if not callable(function):
            raise RuntimeError(
                f"The loaded 'simulate_variant_effect' module does not expose a callable '{name}'."
            )
        return function

    # ------------------------------------------------------------------ #
    # Biopython backed reference data (never hard-coded)
    # ------------------------------------------------------------------ #
    def _codon_tables(self) -> Any:
        if self._codon_table_module is None:
            self._codon_table_module = _import_optional("Bio.Data.CodonTable", "biopython")
        return self._codon_table_module

    def _iupac_dna_letters(self) -> frozenset:
        if self._iupac_letters is None:
            iupac = _import_optional("Bio.Data.IUPACData", "biopython")
            letters = set(getattr(iupac, "ambiguous_dna_letters", ()) or ()) | set(
                getattr(iupac, "unambiguous_dna_letters", ()) or ()
            )
            if not letters:
                raise DependencyMissingError(
                    "Biopython's IUPACData module exposes no DNA alphabet definitions; "
                    "cannot validate nucleotide sequences."
                )
            self._iupac_letters = frozenset(letters)
        return self._iupac_letters

    def genetic_code_tables(self) -> List[str]:
        """Return the codon table names available in the installed Biopython."""
        return sorted(self._codon_tables().unambiguous_dna_by_name)

    def _resolve_codon_table(self, codon_tables: Any, table: Any) -> Any:
        if isinstance(table, bool):
            raise ValueError("'table' must be a codon table name or NCBI table id.")
        if isinstance(table, int):
            try:
                return codon_tables.unambiguous_dna_by_id[table]
            except KeyError as exc:
                raise ValueError(
                    f"Unknown codon table id {table}; available ids: "
                    f"{sorted(codon_tables.unambiguous_dna_by_id)}"
                ) from exc
        if isinstance(table, str):
            key = table.strip().lower()
            by_name = codon_tables.unambiguous_dna_by_name
            if key in by_name:
                return by_name[key]
            if key.isdigit() and int(key) in codon_tables.unambiguous_dna_by_id:
                return codon_tables.unambiguous_dna_by_id[int(key)]
            raise ValueError(
                f"Unknown codon table {table!r}; available tables: {sorted(by_name)}"
            )
        raise ValueError("'table' must be a codon table name or NCBI table id.")

    def _normalise_sequence(self, value: Any, *, field: str) -> str:
        if not isinstance(value, str):
            raise ValueError(f"'{field}' must be a string of nucleotides.")
        sequence = "".join(value.split()).upper()
        if not sequence:
            raise ValueError(f"'{field}' must be a non-empty nucleotide sequence.")
        self._validate_dna_alphabet(sequence, field=field)
        return sequence

    def _validate_dna_alphabet(self, sequence: str, *, field: str) -> None:
        allowed = self._iupac_dna_letters()
        invalid = sorted({char for char in sequence if char not in allowed})
        if invalid:
            raise ValueError(
                f"'{field}' contains characters outside the IUPAC nucleotide alphabet: {invalid}"
            )

    # ------------------------------------------------------------------ #
    # Sequence level operations
    # ------------------------------------------------------------------ #
    def translate_dna(
        self,
        dna_sequence: str,
        *,
        table: Any = "standard",
        to_stop: bool = False,
        cds: bool = False,
        gap: str = "-",
    ) -> str:
        """Translate a DNA sequence using a real codon table (Biopython)."""
        sequence = self._normalise_sequence(dna_sequence, field="dna_sequence")
        if to_stop and cds:
            raise ValueError("'to_stop' and 'cds' cannot be combined.")

        try:
            seq_module = _import_optional("Bio.Seq", "biopython")
            codon_tables = self._codon_tables()
        except DependencyMissingError:
            fallback = self._translate_with_local_engine(sequence, table)
            if fallback is not None:
                logger.warning(
                    "Biopython is unavailable; translation delegated to the local "
                    "'simulate_variant_effect' genetic code."
                )
                return fallback
            raise

        resolved = self._resolve_codon_table(codon_tables, table)
        protein = str(
            seq_module.Seq(sequence).translate(
                table=resolved, to_stop=bool(to_stop), cds=bool(cds), gap=gap
            )
        )
        logger.info(
            "Translated %d nt with codon table %r into %d residues.",
            len(sequence),
            table,
            len(protein),
        )
        return protein

    def _translate_with_local_engine(self, sequence: str, table: Any) -> Optional[str]:
        engine = self._local_module
        if engine is None:
            return None
        code_factory = getattr(engine, "define_genetic_code", None)
        translate = getattr(engine, "translate_dna", None)
        if not callable(code_factory) or not callable(translate):
            return None
        try:
            genetic_code = code_factory()
        except TypeError as exc:
            raise RuntimeError(
                "The local 'simulate_variant_effect.define_genetic_code' cannot be called "
                "without arguments, so it cannot substitute for Biopython's codon tables."
            ) from exc
        return str(translate(sequence, genetic_code))

    def introduce_point_mutation(self, dna_sequence: str, position: Any, new_base: Any) -> str:
        """Introduce a validated single-nucleotide substitution (1-based position)."""
        sequence = self._normalise_sequence(dna_sequence, field="dna_sequence")
        allowed = self._iupac_dna_letters()

        base = str(new_base).strip().upper()
        if len(base) != 1 or base not in allowed:
            raise ValueError(
                f"'new_base' must be a single IUPAC nucleotide code, got {new_base!r}."
            )

        try:
            index = int(position)
        except (TypeError, ValueError) as exc:
            raise ValueError(
                f"'position' must be an integer (1-based), got {position!r}."
            ) from exc

        length = len(sequence)
        if index < 1 or index > length:
            raise ValueError(
                f"'position' {index} is out of range for a sequence of {length} nt (1-based)."
            )

        original = sequence[index - 1]
        if original == base:
            logger.warning(
                "Point mutation at position %d is a no-op (%s -> %s).", index, original, base
            )
        mutated = sequence[: index - 1] + base + sequence[index:]
        logger.info(
            "Point mutation %s%d%s applied at position %d.", original, index, base, index
        )
        return mutated

    def simulate_variant_effect(self, *args: Any, **kwargs: Any) -> Any:
        """Delegate to the repository's ``simulate_variant_effect`` implementation."""
        engine = self._local_engine()
        function = self._require_callable(engine, "simulate_variant_effect")
        return function(*args, **kwargs)

    # ------------------------------------------------------------------ #
    # Ensembl REST API
    # ------------------------------------------------------------------ #
    def annotate_variant(
        self,
        *,
        hgvs: Optional[str] = None,
        region: Optional[str] = None,
        allele: Optional[str] = None,
        species: str = "human",
        extra_params: Optional[Mapping[str, Any]] = None,
    ) -> Any:
        """Annotate a variant with the Ensembl VEP REST API."""
        base = _env_url("ENSEMBL_REST_URL", DEFAULT_ENSEMBL_REST_URL)
        if hgvs:
            path = f"/vep/{species}/hgvs/{urllib.parse.quote(str(hgvs), safe='')}"
        elif region and allele:
            path = (
                f"/vep/{species}/region/{urllib.parse.quote(str(region), safe='')}/"
                f"{urllib.parse.quote(str(allele), safe='')}"
            )
        else:
            raise ValueError(
                "Provide either 'hgvs' or both 'region' and 'allele' for annotate_variant."
            )

        query: Dict[str, Any] = {"content-type": "application/json"}
        query.update({str(key): value for key, value in (extra_params or {}).items()})
        url = f"{base}{path}?{urllib.parse.urlencode(query)}"
        results = _http_json(url, timeout=self.http_timeout)

        if results is None:
            raise EngineUnavailableError(f"Ensembl VEP returned an empty body for {url}.")
        if isinstance(results, dict) and results.get("error"):
            raise EngineUnavailableError(f"Ensembl VEP error: {results['error']}")
        return results

    def fetch_sequence(self, region: str, *, species: str = "human") -> Any:
        """Fetch a genomic region sequence from the Ensembl REST API."""
        if not region:
            raise ValueError("'region' is required for fetch_sequence.")
        base = _env_url("ENSEMBL_REST_URL", DEFAULT_ENSEMBL_REST_URL)
        url = (
            f"{base}/sequence/{species}/region/{urllib.parse.quote(str(region), safe='')}"
            "?content-type=application/json"
        )
        payload = _http_json(url, timeout=self.http_timeout)
        if isinstance(payload, dict) and payload.get("error"):
            raise EngineUnavailableError(f"Ensembl error: {payload['error']}")
        if not payload or not payload.get("seq"):
            raise EngineUnavailableError(
                f"Ensembl returned no sequence for region {region!r} in {species}."
            )
        return payload

    def lookup_gene(
        self,
        symbol: str,
        *,
        species: str = "human",
        symbol_table: Optional[Mapping[str, Any]] = None,
    ) -> Dict[str, Any]:
        """Resolve a gene symbol/identifier, preferring the supplied symbol table."""
        if not symbol:
            raise ValueError("'symbol' is required for lookup_gene.")

        if symbol_table:
            for key, value in symbol_table.items():
                if isinstance(key, str) and key.strip().lower() == str(symbol).strip().lower():
                    logger.debug("Resolved gene %r from the supplied symbol table.", symbol)
                    return {"identifier": value, "source": "symbol_table"}

        base = _env_url("ENSEMBL_REST_URL", DEFAULT_ENSEMBL_REST_URL)
        identifier = str(symbol).strip()
        if _ENSEMBL_ID_RE.match(identifier.upper()):
            url = f"{base}/lookup/{species}/id/{urllib.parse.quote(identifier, safe='')}"
            source = "ensembl_lookup"
        else:
            url = (
                f"{base}/xrefs/symbol/{species}/{urllib.parse.quote(identifier, safe='')}"
                "?content-type=application/json"
            )
            source = "ensembl_xrefs"

        payload = _http_json(url, timeout=self.http_timeout)
        if isinstance(payload, dict) and payload.get("error"):
            raise EngineUnavailableError(f"Ensembl error: {payload['error']}")
        if not payload:
            raise EngineUnavailableError(
                f"Ensembl has no record for gene {identifier!r} in {species}."
            )
        return {"identifier": identifier, "source": source, "record": payload}

    # ------------------------------------------------------------------ #
    # ClinVar E-utilities
    # ------------------------------------------------------------------ #
    def query_clinvar(
        self,
        term: str,
        *,
        retmax: int = 20,
        email: Optional[str] = None,
        api_key: Optional[str] = None,
    ) -> List[Dict[str, Any]]:
        """Query ClinVar through the NCBI E-utilities (esearch + esummary)."""
        if not term or not str(term).strip():
            raise ValueError("'term' is required for query_clinvar.")
        try:
            retmax = int(retmax)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"'retmax' must be an integer, got {retmax!r}.") from exc
        if retmax <= 0:
            raise ValueError("'retmax' must be a positive integer.")

        base = _env_url("CLINVAR_EUTILS_URL", DEFAULT_CLINVAR_EUTILS_URL)
        common: Dict[str, Any] = {
            "db": "clinvar",
            "retmode": "json",
            "tool": "geneforgelang",
        }
        contact = email or os.environ.get("NCBI_EMAIL")
        if contact:
            common["email"] = contact
        if api_key:
            common["api_key"] = api_key

        search_params = dict(common)
        search_params.update({"term": str(term), "retmax": retmax})
        search_url = f"{base}/esearch.fcgi?{urllib.parse.urlencode(search_params)}"
        search_result = _http_json(search_url, timeout=self.http_timeout)
        if not isinstance(search_result, dict):
            raise EngineUnavailableError("ClinVar esearch returned an unexpected payload.")

        id_list = (search_result.get("esearchresult") or {}).get("idlist") or []
        if not id_list:
            logger.info("ClinVar returned no records for %r.", term)
            return []

        summary_params = dict(common)
        summary_params["id"] = ",".join(id_list)
        summary_url = f"{base}/esummary.fcgi?{urllib.parse.urlencode(summary_params)}"
        summary = _http_json(summary_url, timeout=self.http_timeout)
        if not isinstance(summary, dict):
            raise EngineUnavailableError("ClinVar esummary returned an unexpected payload.")

        result = summary.get("result") or {}
        uids = result.get("uids") or id_list
        return [
            self._normalise_clinvar_record(uid, result.get(uid) or {})
            for uid in uids
            if result.get(uid)
        ]

    @staticmethod
    def _normalise_clinvar_record(uid: Any, record: Mapping[str, Any]) -> Dict[str, Any]:
        significance = record.get("clinical_significance") or {}
        if isinstance(significance, list):
            significance = significance[0] if significance else {}
        variation = record.get("variation_set") or {}
        if isinstance(variation, list):
            variation = variation[0] if variation else {}
        traits = record.get("trait_set") or record.get("trait_set_name") or []
        if isinstance(traits, str):
            traits = [traits]
        return {
            "uid": str(uid),
            "accession": record.get("accession"),
            "title": record.get("title"),
            "variation_id": variation.get("variation_id") or record.get("variation_set_id"),
            "variation_name": variation.get("variation_name") or record.get("variation_set_name"),
            "clinical_significance": (
                significance.get("description") if isinstance(significance, dict) else significance
            ),
            "review_status": (
                significance.get("review_status") if isinstance(significance, dict) else None
            ),
            "traits": list(traits),
            "genes": record.get("gene") or record.get("genes") or [],
            "molecular_consequence_list": record.get("molecular_consequence_list") or [],
        }

    # ------------------------------------------------------------------ #
    # gnomAD GraphQL API
    # ------------------------------------------------------------------ #
    @staticmethod
    def _gnomad_variant_query(frequency_sets: Sequence[str]) -> str:
        blocks = "".join(f"\n    {name} {{ af ac an }}" for name in frequency_sets)
        return (
            "query VariantFrequency($variantId: String!, $dataset: DatasetId!) {\n"
            "  variant(variantId: $variantId, dataset: $dataset) {\n"
            "    variantId\n"
            "    selectedTranscriptConsequence {\n"
            "      gene { gnomadId symbol }\n"
            "      transcript { gnomadId }\n"
            "      consequenceTerms\n"
            "    }\n"
            f"{blocks}"
            "  }\n"
            "}\n"
        )

    def query_gnomad(
        self,
        variant_id: str,
        *,
        dataset: Optional[str] = None,
        frequency_sets: Sequence[str] = ("genome", "exome"),
    ) -> Optional[Dict[str, Any]]:
        """Fetch population frequencies for a variant from the gnomAD GraphQL API."""
        if not variant_id:
            raise ValueError("'variant_id' is required for query_gnomad.")

        endpoint = _env_url("GNOMAD_API_URL", DEFAULT_GNOMAD_API_URL)
        dataset_id = dataset or os.environ.get("GNOMAD_DATASET", DEFAULT_GNOMAD_DATASET)
        variables = {"variantId": str(variant_id), "dataset": dataset_id}

        response = _http_json(
            endpoint,
            method="POST",
            payload={"query": self._gnomad_variant_query(frequency_sets), "variables": variables},
            timeout=self.http_timeout,
        )
        if not isinstance(response, dict):
            raise EngineUnavailableError("gnomAD GraphQL API returned an unexpected payload.")

        errors = response.get("errors")
        data = response.get("data")
        if errors and not data and frequency_sets:
            logger.warning(
                "gnomAD rejected the requested frequency sets (%s); retrying with the minimal query.",
                list(frequency_sets),
            )
            response = _http_json(
                endpoint,
                method="POST",
                payload={
                    "query": self._gnomad_variant_query(()),
                    "variables": variables,
                },
                timeout=self.http_timeout,
            )
            errors = response.get("errors")
            data = response.get("data")

        if errors and not data:
            raise EngineUnavailableError(f"gnomAD GraphQL errors: {errors}")
        if errors:
            logger.warning("gnomAD returned partial results with errors: %s", errors)

        variant = (data or {}).get("variant")
        if variant is None:
            logger.warning(
                "gnomAD has no record for %s in dataset %s.", variant_id, dataset_id
            )
            return None

        frequencies = {
            name: variant.get(name)
            for name in frequency_sets
            if isinstance(variant.get(name), Mapping)
        }
        return {
            "variant_id": variant.get("variantId", variant_id),
            "dataset": dataset_id,
            "frequencies": frequencies,
            "consequence": variant.get("selectedTranscriptConsequence"),
            "errors": errors or [],
        }

    # ------------------------------------------------------------------ #
    # Aggregated report
    # ------------------------------------------------------------------ #
    def variant_report(
        self,
        *,
        hgvs: Optional[str] = None,
        region: Optional[str] = None,
        allele: Optional[str] = None,
        gene_symbol: Optional[str] = None,
        species: str = "human",
        symbol_table: Optional[Mapping[str, Any]] = None,
        include_clinvar: bool = True,
        include_gnomad: bool = True,
        strict: bool = True,
    ) -> Dict[str, Any]:
        """Aggregate VEP, ClinVar and gnomAD evidence for one variant.

        With ``strict=True`` (default) any engine failure propagates.  With
        ``strict=False`` a failing source is recorded explicitly as an error
        entry - never as invented data.
        """
        report: Dict[str, Any] = {"query": {"hgvs": hgvs, "region": region, "allele": allele}}

        def _collect(name: str, callable_: Any) -> None:
            try:
                report[name] = {"status": "ok", "data": callable_()}
            except (DependencyMissingError, EngineUnavailableError, ValueError) as exc:
                if strict:
                    raise
                logger.warning("Source '%s' failed: %s", name, exc)
                report[name] = {"status": "error", "error": f"{type(exc).__name__}: {exc}"}

        _collect("vep", lambda: self.annotate_variant(
            hgvs=hgvs, region=region, allele=allele, species=species
        ))

        if gene_symbol:
            _collect("gene", lambda: self.lookup_gene(
                gene_symbol, species=species, symbol_table=symbol_table
            ))

        clinvar_term = hgvs or (f"{region}:{allele}" if region and allele else None)
        if include_clinvar and clinvar_term:
            _collect("clinvar", lambda: self.query_clinvar(clinvar_term))

        if include_gnomad and region and allele:
            _collect("gnomad", lambda: self.query_gnomad(f"{region}:{allele}:{allele}"))

        return report

    # ------------------------------------------------------------------ #
    # Introspection
    # ------------------------------------------------------------------ #
    def engine_status(self) -> Dict[str, Any]:
        """Report which engines are actually available in this environment."""

        def _installed(spec_name: str) -> bool:
            try:
                return importlib.util.find_spec(spec_name) is not None
            except (ImportError, ValueError, ModuleNotFoundError):
                return False

        return {
            "biopython": _installed("Bio"),
            "local_simulate_variant_effect": self._local_module is not None,
            "local_module_path": self._local_module_path,
            "local_module_error": self._local_module_error,
            "ensembl_rest_url": _env_url("ENSEMBL_REST_URL", DEFAULT_ENSEMBL_REST_URL),
            "clinvar_eutils_url": _env_url("CLINVAR_EUTILS_URL", DEFAULT_CLINVAR_EUTILS_URL),
            "gnomad_api_url": _env_url("GNOMAD_API_URL", DEFAULT_GNOMAD_API_URL),
            "gnomad_dataset": os.environ.get("GNOMAD_DATASET", DEFAULT_GNOMAD_DATASET),
            "http_timeout": self.http_timeout,
        }

    def supported_methods(self) -> Dict[str, str]:
        """Return the dispatch table exposed through :meth:`execute`."""
        return {
            "translate_dna": "Translate DNA with a Biopython codon table.",
            "introduce_point_mutation": "Apply a validated single-nucleotide substitution.",
            "simulate_variant_effect": "Delegate to the local simulate_variant_effect engine.",
            "annotate_variant": "Ensembl VEP REST consequence annotation.",
            "fetch_sequence": "Ensembl REST sequence retrieval for a region.",
            "lookup_gene": "Resolve a gene symbol/identifier via Ensembl or the symbol table.",
            "query_clinvar": "ClinVar records through NCBI E-utilities.",
            "query_gnomad": "gnomAD allele frequencies through the GraphQL API.",
            "variant_report": "Aggregate VEP/ClinVar/gnomAD evidence for one variant.",
            "genetic_code_tables": "List codon tables available in Biopython.",
            "engine_status": "Report engine availability.",
        }

    def _build_dispatch(self) -> Dict[str, Any]:
        return {
            "translate_dna": self._exec_translate_dna,
            "introduce_point_mutation": self._exec_introduce_point_mutation,
            "simulate_variant_effect": self._exec_simulate_variant_effect,
            "annotate_variant": self._exec_annotate_variant,
            "fetch_sequence": self._exec_fetch_sequence,
            "lookup_gene": self._exec_lookup_gene,
            "query_clinvar": self._exec_query_clinvar,
            "query_gnomad": self._exec_query_gnomad,
            "variant_report": self._exec_variant_report,
            "genetic_code_tables": self._exec_genetic_code_tables,
            "engine_status": self._exec_engine_status,
        }

    # ------------------------------------------------------------------ #
    # execute() handlers
    # ------------------------------------------------------------------ #
    @staticmethod
    def _split(params: Mapping[str, Any], reserved: Sequence[str]) -> Dict[str, Any]:
        return {key: value for key, value in params.items() if key not in reserved}

    def _exec_translate_dna(self, params: Mapping[str, Any], _table: Mapping[str, Any]) -> str:
        dna_sequence = params.get("dna_sequence")
        if not dna_sequence:
            raise ValueError("Parameter 'dna_sequence' is required for translate_dna.")
        options = self._split(params, ("dna_sequence",))
        return self.translate_dna(dna_sequence, **options)

    def _exec_introduce_point_mutation(
        self, params: Mapping[str, Any], _table: Mapping[str, Any]
    ) -> str:
        dna_sequence = params.get("dna_sequence")
        position = params.get("position")
        new_base = params.get("new_base")
        if dna_sequence is None or position is None or new_base is None:
            raise ValueError(
                "Parameters 'dna_sequence', 'position', and 'new_base' are required "
                "for introduce_point_mutation."
            )
        return self.introduce_point_mutation(dna_sequence, position, new_base)

    def _exec_simulate_variant_effect(
        self, params: Mapping[str, Any], _table: Mapping[str, Any]
    ) -> Any:
        return self.simulate_variant_effect(**params)

    def _exec_annotate_variant(self, params: Mapping[str, Any], _table: Mapping[str, Any]) -> Any:
        return self.annotate_variant(
            hgvs=params.get("hgvs"),
            region=params.get("region"),
            allele=params.get("allele"),
            species=params.get("species", "human"),
            extra_params=self._split(
                params, ("hgvs", "region", "allele", "species", "extra_params")
            )
            or params.get("extra_params"),
        )

    def _exec_fetch_sequence(self, params: Mapping[str, Any], _table: Mapping[str, Any]) -> Any:
        return self.fetch_sequence(
            params.get("region"), species=params.get("species", "human")
        )

    def _exec_lookup_gene(
        self, params: Mapping[str, Any], symbol_table: Mapping[str, Any]
    ) -> Dict[str, Any]:
        return self.lookup_gene(
            params.get("symbol") or params.get("gene_symbol"),
            species=params.get("species", "human"),
            symbol_table=symbol_table or None,
        )

    def _exec_query_clinvar(self, params: Mapping[str, Any], _table: Mapping[str, Any]) -> List[Dict[str, Any]]:
        return self.query_clinvar(
            params.get("term"),
            retmax=params.get("retmax", 20),
            email=params.get("email"),
            api_key=params.get("api_key"),
        )

    def _exec_query_gnomad(self, params: Mapping[str, Any], _table: Mapping[str, Any]) -> Any:
        return self.query_gnomad(
            params.get("variant_id"),
            dataset=params.get("dataset"),
            frequency_sets=params.get("frequency_sets", ("genome", "exome")),
        )

    def _exec_variant_report(
        self, params: Mapping[str, Any], symbol_table: Mapping[str, Any]
    ) -> Dict[str, Any]:
        return self.variant_report(
            hgvs=params.get("hgvs"),
            region=params.get("region"),
            allele=params.get("allele"),
            gene_symbol=params.get("gene_symbol"),
            species=params.get("species", "human"),
            symbol_table=symbol_table or None,
            include_clinvar=bool(params.get("include_clinvar", True)),
            include_gnomad=bool(params.get("include_gnomad", True)),
            strict=bool(params.get("strict", True)),
        )

    def _exec_genetic_code_tables(self, _params: Mapping[str, Any], _table: Mapping[str, Any]) -> List[str]:
        return self.genetic_code_tables()

    def _exec_engine_status(self, _params: Mapping[str, Any], _table: Mapping[str, Any]) -> Dict[str, Any]:
        return self.engine_status()

    # ------------------------------------------------------------------ #
    # Public entry point
    # ------------------------------------------------------------------ #
    def execute(
        self,
        method_name: str,
        params: Optional[Mapping[str, Any]] = None,
        symbol_table: Optional[Mapping[str, Any]] = None,
    ) -> Any:
        """Execute a variant-simulation method by name.

        Unknown method names raise a :class:`ValueError` listing the supported
        operations; missing engines raise :class:`DependencyMissingError` or
        :class:`EngineUnavailableError`.  No placeholder results are produced.
        """
        arguments: Dict[str, Any] = dict(params or {})
        table: Mapping[str, Any] = symbol_table or {}
        if table:
            logger.debug(
                "VariantSimulationPlugin: symbol table with %d entries available.", len(table)
            )

        handler = self._dispatch.get(method_name)
        if handler is None:
            raise ValueError(
                f"VariantSimulation method '{method_name}' is not supported. "
                f"Supported methods: {', '.join(sorted(self._dispatch))}."
            )

        logger.info(
            "VariantSimulationPlugin: executing '%s' with params: %s", method_name, arguments
        )
        return handler(arguments, table)
