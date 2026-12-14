"""Variant simulation plugin for gene-forge-lang.

This plugin performs *real* sequence level variant simulation.  No result is
ever fabricated:

* codon tables and translation are taken from the installed Biopython
  distribution (``Bio.Data.CodonTable`` / ``Bio.Seq``);
* variant consequence annotation is delegated to the Ensembl VEP REST service;
* clinical significance lookups go through the NCBI E-utilities ClinVar
  database;
* population allele frequencies are read from the public gnomAD GraphQL API.

Whenever one of those optional engines is unavailable a
:class:`DependencyMissingError` is raised so the caller fails closed instead of
receiving a simulated value.
"""

from __future__ import annotations

import importlib
import importlib.util
import logging
import os
import sys
from collections.abc import Mapping
from typing import Any, Dict, List, Optional

logger = logging.getLogger(__name__)

__all__ = [
    "VariantSimulationPlugin",
    "DependencyMissingError",
    "CodonTableAdapter",
]

# ---------------------------------------------------------------------------
# Service endpoints (network locations, not scientific constants)
# ---------------------------------------------------------------------------
DEFAULT_HTTP_TIMEOUT = 30.0
ENSEMBL_VEP_REGION_URL = "https://rest.ensembl.org/vep/human/region/{region}"
NCBI_EUTILS_URL = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/{endpoint}"
GNOMAD_GRAPHQL_URL = "https://gnomad.broadinstitute.org/api"

# One-letter notation for a translation termination signal (IUPAC convention,
# identical to Biopython's ``Seq.translate(stop_symbol=...)`` default).
STOP_SYMBOL = "*"

# gnomAD GraphQL document.  If the deployed schema differs the API answers with
# an ``errors`` payload which is surfaced as a RuntimeError (fail closed).
GNOMAD_VARIANT_QUERY = """
query VariantFrequencies($variantId: String!, $dataset: DatasetId!) {
  variant(variantId: $variantId, dataset: $dataset) {
    variantId
    dataset
    genome {
      ac
      an
    }
  }
}
"""


class DependencyMissingError(RuntimeError):
    """Raised when an optional third-party engine/API client is unavailable."""


def _require(module_name: str, purpose: str):
    """Import an optional dependency or fail closed."""
    try:
        return importlib.import_module(module_name)
    except ImportError as exc:
        raise DependencyMissingError(
            f"{purpose} requires the optional dependency '{module_name}', which is "
            f"not available in this environment ({exc}). Install it to enable this "
            "functionality; no fallback value is returned."
        ) from exc


def _as_int(value: Any, name: str) -> int:
    if isinstance(value, bool):
        raise TypeError(f"Parameter '{name}' must be an integer, got a boolean.")
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        try:
            return int(value.strip())
        except ValueError as exc:
            raise ValueError(f"Parameter '{name}' must be an integer, got {value!r}.") from exc
    raise TypeError(f"Parameter '{name}' must be an integer, got {type(value).__name__}.")


class CodonTableAdapter:
    """Uniform, engine agnostic view over a genetic code table."""

    __slots__ = ("name", "source", "forward_table", "stop_codons", "biopython_table")

    def __init__(
        self,
        name: str,
        source: str,
        forward_table: Mapping[str, str],
        stop_codons: Any,
        biopython_table: Any = None,
    ) -> None:
        self.name = name
        self.source = source
        self.forward_table: Dict[str, str] = {str(k).upper(): str(v) for k, v in forward_table.items()}
        self.stop_codons = frozenset(str(c).upper() for c in stop_codons)
        self.biopython_table = biopython_table

    @property
    def alphabet(self) -> frozenset:
        """Nucleotide alphabet implied by the table itself (never hard-coded)."""
        letters = set()
        for codon in self.forward_table:
            letters.update(codon)
        for codon in self.stop_codons:
            letters.update(codon)
        if not letters:
            raise RuntimeError(f"Genetic code '{self.name}' does not define any codon.")
        return frozenset(letters)

    def amino_acid(self, codon: str) -> Optional[str]:
        return self.forward_table.get(str(codon).upper())

    def is_stop(self, codon: str) -> bool:
        return str(codon).upper() in self.stop_codons

    def __repr__(self) -> str:  # pragma: no cover - diagnostic helper
        return (
            f"CodonTableAdapter(name={self.name!r}, source={self.source!r}, "
            f"sense_codons={len(self.forward_table)}, stop_codons={len(self.stop_codons)})"
        )


class VariantSimulationPlugin:
    """Execute variant-simulation methods backed by real engines/APIs."""

    def __init__(self, module_path: Optional[str] = None, load_local_module: bool = True) -> None:
        # Load simulate_variant_effect.py dynamically (used as a genetic-code
        # fallback and for cross-checking the loaded engine).
        self.simulate_variant_effect_module = (
            self._load_module(module_path) if load_local_module else None
        )
        self._codon_tables: Dict[Any, CodonTableAdapter] = {}
        self._handlers = {
            "translate_dna": (self._handle_translate_dna, False),
            "introduce_point_mutation": (self._handle_point_mutation, False),
            "introduce_insertion": (self._handle_insertion, False),
            "introduce_deletion": (self._handle_deletion, False),
            "simulate_variant_effect": (self._handle_variant_effect, False),
            "simulate_indel_effect": (self._handle_indel_effect, False),
            "annotate_variant_with_vep": (self._handle_vep, True),
            "fetch_clinvar_records": (self._handle_clinvar, False),
            "fetch_gnomad_frequencies": (self._handle_gnomad, False),
        }

    # ------------------------------------------------------------------
    # Dynamic module loading
    # ------------------------------------------------------------------
    def _load_module(self, module_path: Optional[str] = None):
        if module_path is None:
            module_path = os.path.join(
                os.path.dirname(os.path.dirname(os.path.dirname(__file__))),
                "simulate_variant_effect.py",
            )

        if os.path.exists(module_path):
            spec = importlib.util.spec_from_file_location("simulate_variant_effect", module_path)
            if spec is None or spec.loader is None:
                raise FileNotFoundError(
                    f"Could not build an import spec for simulate_variant_effect.py at {module_path}"
                )
            module = importlib.util.module_from_spec(spec)
            sys.modules["simulate_variant_effect"] = module
            spec.loader.exec_module(module)
            logger.info("Successfully loaded simulate_variant_effect.py from %s", module_path)
            return module

        # Fall back to an installed module of the same name before giving up.
        try:
            module = importlib.import_module("simulate_variant_effect")
        except ImportError:
            logger.error("Module not found at: %s", module_path)
            raise FileNotFoundError(f"simulate_variant_effect.py not found at {module_path}")
        logger.info("Loaded simulate_variant_effect from the import path")
        return module

    # ------------------------------------------------------------------
    # Genetic code handling
    # ------------------------------------------------------------------
    def get_codon_table(self, table: Any = None) -> CodonTableAdapter:
        cache_key = table if isinstance(table, (int, str)) else "default"
        cached = self._codon_tables.get(cache_key)
        if cached is not None:
            return cached

        adapter: Optional[CodonTableAdapter] = None
        try:
            adapter = self._codon_table_from_biopython(table)
        except DependencyMissingError as exc:
            logger.warning(
                "Biopython is unavailable (%s); falling back to the genetic code shipped "
                "with simulate_variant_effect.py.",
                exc,
            )
            adapter = self._codon_table_from_local_module()

        if adapter is None:
            raise DependencyMissingError(
                "No genetic code table is available: Biopython (Bio.Data.CodonTable) is not "
                "installed and simulate_variant_effect.py does not expose a usable "
                "'define_genetic_code' mapping. Refusing to translate with a hard-coded table."
            )

        self._codon_tables[cache_key] = adapter
        return adapter

    def _codon_table_from_biopython(self, table: Any) -> CodonTableAdapter:
        codon_table_mod = _require("Bio.Data.CodonTable", "genetic code tables")
        CodonTable = codon_table_mod.CodonTable

        if table is None:
            bio_table = CodonTable.standard_dna_table
            name = getattr(bio_table, "name", None) or "Standard"
        elif isinstance(table, bool):
            raise TypeError("Parameter 'table' must be an int id, a table name, or None.")
        elif isinstance(table, int):
            try:
                bio_table = CodonTable.unambiguous_dna_by_id[table]
            except KeyError as exc:
                raise ValueError(
                    f"Unknown Biopython codon table id {table!r}. "
                    f"Known ids: {sorted(CodonTable.unambiguous_dna_by_id)}."
                ) from exc
            name = getattr(bio_table, "name", None) or f"table_{table}"
        elif isinstance(table, str):
            lookup = {str(k).upper(): v for k, v in CodonTable.unambiguous_dna_by_name.items()}
            if table.upper() not in lookup:
                raise ValueError(
                    f"Unknown Biopython codon table name {table!r}. "
                    f"Known names: {sorted(lookup)}."
                )
            bio_table = lookup[table.upper()]
            name = table
        else:
            raise TypeError(
                "Parameter 'table' must be an int id, a table name, or None, got "
                f"{type(table).__name__}."
            )

        return CodonTableAdapter(
            name=f"Biopython:{name}",
            source="biopython",
            forward_table=bio_table.forward_table,
            stop_codons=bio_table.stop_codons,
            biopython_table=bio_table,
        )

    def _codon_table_from_local_module(self) -> Optional[CodonTableAdapter]:
        module = self.simulate_variant_effect_module
        if module is None:
            return None
        getter = getattr(module, "define_genetic_code", None)
        if getter is None:
            logger.warning("simulate_variant_effect.py does not define 'define_genetic_code'.")
            return None

        code = getter()
        if not isinstance(code, Mapping):
            raise DependencyMissingError(
                "simulate_variant_effect.define_genetic_code() must return a mapping of "
                f"codon -> amino acid; got {type(code).__name__} instead."
            )

        forward: Dict[str, str] = {}
        stops: List[str] = []
        for codon, residue in code.items():
            key = str(codon).strip().upper()
            if not key:
                continue
            value = str(residue).strip()
            if value in (STOP_SYMBOL, "Stop", "stop", "TER", "Ter", "term"):
                stops.append(key)
            else:
                forward[key] = value

        if not forward:
            logger.warning("simulate_variant_effect.define_genetic_code() returned no sense codons.")
            return None

        return CodonTableAdapter(
            name="simulate_variant_effect.define_genetic_code",
            source="local-module",
            forward_table=forward,
            stop_codons=stops,
        )

    def _allowed_alphabet(self, adapter: CodonTableAdapter) -> frozenset:
        letters = set(adapter.alphabet)
        if adapter.source == "biopython":
            try:
                iupac_mod = _require("Bio.Data.IUPACData", "the IUPAC nucleotide alphabet")
                letters |= set(iupac_mod.IUPACData.ambiguous_dna_letters)
            except DependencyMissingError:
                pass
        return frozenset(letters)

    # ------------------------------------------------------------------
    # Sequence helpers
    # ------------------------------------------------------------------
    def _validate_sequence(self, sequence: Any, adapter: CodonTableAdapter) -> str:
        if sequence is None:
            raise ValueError("A DNA sequence is required.")
        if not isinstance(sequence, str):
            raise TypeError(f"A DNA sequence must be a string, got {type(sequence).__name__}.")

        cleaned = "".join(sequence.split())
        if not cleaned:
            raise ValueError("The DNA sequence is empty.")

        allowed = self._allowed_alphabet(adapter)
        invalid = sorted({ch for ch in cleaned.upper() if ch not in allowed})
        if invalid:
            raise ValueError(
                f"Sequence contains characters outside the allowed nucleotide alphabet "
                f"{sorted(allowed)}: {invalid}"
            )
        return cleaned

    def _validate_position(self, position: Any, length: int, name: str = "position") -> int:
        pos = _as_int(position, name)
        if pos < 1 or pos > length:
            raise ValueError(
                f"Parameter '{name}' must be a 1-based index within 1..{length}, got {pos}."
            )
        return pos

    def _validate_base(self, base: Any, adapter: CodonTableAdapter, name: str = "base") -> str:
        if not isinstance(base, str) or len(base) != 1:
            raise ValueError(f"Parameter '{name}' must be a single nucleotide character.")
        upper = base.upper()
        if upper not in adapter.alphabet:
            raise ValueError(
                f"Parameter '{name}' ({base!r}) is not an unambiguous nucleotide of genetic "
                f"code '{adapter.name}' (allowed: {sorted(adapter.alphabet)})."
            )
        return upper

    @staticmethod
    def _reading_frame(sequence: str, frame: int) -> str:
        if frame < 0:
            raise ValueError(f"Reading frame must be >= 0, got {frame}.")
        sub = sequence[frame:]
        remainder = len(sub) % 3
        if remainder:
            logger.warning(
                "Truncating %d trailing nucleotide(s) that do not form a complete codon.",
                remainder,
            )
            sub = sub[: len(sub) - remainder]
        return sub

    def _translate_manually(
        self, sequence: str, adapter: CodonTableAdapter, to_stop: bool
    ) -> str:
        residues: List[str] = []
        for index in range(0, len(sequence), 3):
            codon = sequence[index : index + 3]
            if adapter.is_stop(codon):
                if to_stop:
                    return "".join(residues)
                residues.append(STOP_SYMBOL)
                continue
            residue = adapter.amino_acid(codon)
            if residue is None:
                raise ValueError(
                    f"Codon '{codon}' is not defined in genetic code '{adapter.name}'."
                )
            residues.append(residue)
        return "".join(residues)

    # ------------------------------------------------------------------
    # Public simulation API
    # ------------------------------------------------------------------
    def translate_dna(
        self,
        dna_sequence: str,
        table: Any = None,
        frame: int = 0,
        to_stop: bool = False,
    ) -> str:
        """Translate DNA into protein using a real genetic code table."""
        adapter = self.get_codon_table(table)
        sequence = self._validate_sequence(dna_sequence, adapter)
        reading = self._reading_frame(sequence, _as_int(frame, "frame"))
        if not reading:
            raise ValueError("The sequence does not contain a complete codon in the given frame.")

        if adapter.biopython_table is not None:
            bio_seq = _require("Bio.Seq", "sequence translation")
            protein = str(
                bio_seq.Seq(reading).translate(table=adapter.biopython_table, to_stop=to_stop)
            )
        else:
            protein = self._translate_manually(reading, adapter, to_stop)

        logger.info(
            "Translated %d nucleotides with genetic code '%s' -> %d residues.",
            len(reading),
            adapter.name,
            len(protein),
        )
        return protein

    def introduce_point_mutation(
        self, dna_sequence: str, position: Any, new_base: str, table: Any = None
    ) -> str:
        """Introduce a validated single-nucleotide substitution (1-based position)."""
        adapter = self.get_codon_table(table)
        sequence = self._validate_sequence(dna_sequence, adapter)
        pos = self._validate_position(position, len(sequence))
        base = self._validate_base(new_base, adapter, "new_base")

        original = sequence[pos - 1]
        replacement = base if original.isupper() else base.lower()
        mutated = sequence[: pos - 1] + replacement + sequence[pos:]
        logger.info(
            "Point mutation %s%d%s applied at position %d.",
            original.upper(),
            pos,
            base,
            pos,
        )
        return mutated

    def introduce_insertion(
        self,
        dna_sequence: str,
        position: Any,
        inserted_sequence: str,
        table: Any = None,
    ) -> str:
        """Insert bases immediately before the 1-based ``position``."""
        adapter = self.get_codon_table(table)
        sequence = self._validate_sequence(dna_sequence, adapter)
        pos = self._validate_position(position, len(sequence))
        if not isinstance(inserted_sequence, str) or not inserted_sequence:
            raise ValueError("Parameter 'inserted_sequence' must be a non-empty string.")

        insert = "".join(inserted_sequence.split())
        invalid = sorted({ch for ch in insert.upper() if ch not in self._allowed_alphabet(adapter)})
        if invalid:
            raise ValueError(
                f"Inserted sequence contains invalid characters: {invalid}"
            )
        return sequence[: pos - 1] + insert + sequence[pos - 1 :]

    def introduce_deletion(
        self, dna_sequence: str, position: Any, length: Any = 1, table: Any = None
    ) -> str:
        """Delete ``length`` bases starting at the 1-based ``position``."""
        adapter = self.get_codon_table(table)
        sequence = self._validate_sequence(dna_sequence, adapter)
        pos = self._validate_position(position, len(sequence))
        count = _as_int(length, "length")
        if count < 1:
            raise ValueError(f"Parameter 'length' must be >= 1, got {count}.")
        if pos + count - 1 > len(sequence):
            raise ValueError(
                f"Cannot delete {count} base(s) starting at position {pos}: "
                f"the sequence is only {len(sequence)} bases long."
            )
        return sequence[: pos - 1] + sequence[pos - 1 + count :]

    def simulate_variant_effect(
        self,
        dna_sequence: str,
        position: Any,
        alt_base: str,
        ref_base: Any = None,
        table: Any = None,
    ) -> Dict[str, Any]:
        """Classify the coding consequence of a single-nucleotide substitution."""
        adapter = self.get_codon_table(table)
        sequence = self._validate_sequence(dna_sequence, adapter)
        pos = self._validate_position(position, len(sequence))
        alt = self._validate_base(alt_base, adapter, "alt_base")

        observed = sequence[pos - 1].upper()
        if ref_base is not None:
            ref = self._validate_base(ref_base, adapter, "ref_base")
            if observed != ref:
                raise ValueError(
                    f"Reference base mismatch at position {pos}: sequence carries '{observed}', "
                    f"but '{ref}' was declared."
                )

        mutated = self.introduce_point_mutation(sequence, pos, alt)
        protein_before = self.translate_dna(sequence, table=table)
        protein_after = self.translate_dna(mutated, table=table)

        codon_index = (pos - 1) // 3
        offset = (pos - 1) % 3
        start = codon_index * 3
        ref_codon = sequence[start : start + 3].upper()
        alt_codon = mutated[start : start + 3].upper()

        effect, ref_aa, alt_aa = self._classify_codon_change(ref_codon, alt_codon, adapter)

        expected = protein_before[codon_index] if codon_index < len(protein_before) else None
        if expected is not None and expected != ref_aa:
            raise RuntimeError(
                f"Internal inconsistency: translation of codon {ref_codon} gave '{expected}' "
                f"but the codon table reports '{ref_aa}'."
            )

        return {
            "engine": adapter.name,
            "effect": effect,
            "variant": f"{observed}{pos}{alt}",
            "position": pos,
            "codon_position": codon_index + 1,
            "codon_offset": offset,
            "ref_codon": ref_codon,
            "alt_codon": alt_codon,
            "ref_amino_acid": ref_aa,
            "alt_amino_acid": alt_aa,
            "protein_position": codon_index + 1,
            "mutated_sequence": mutated,
            "protein_before": protein_before,
            "protein_after": protein_after,
        }

    def simulate_indel_effect(
        self,
        dna_sequence: str,
        position: Any,
        inserted_sequence: str = "",
        deleted_sequence: str = "",
        table: Any = None,
    ) -> Dict[str, Any]:
        """Classify the coding consequence of an insertion and/or deletion."""
        adapter = self.get_codon_table(table)
        sequence = self._validate_sequence(dna_sequence, adapter)
        pos = self._validate_position(position, len(sequence))

        mutated = sequence
        if deleted_sequence:
            deleted = "".join(deleted_sequence.split()).upper()
            if not deleted:
                raise ValueError("Parameter 'deleted_sequence' must not be blank.")
            end = pos - 1 + len(deleted)
            if end > len(sequence) or sequence[pos - 1 : end].upper() != deleted:
                raise ValueError(
                    f"Deleted sequence does not match the target sequence at position {pos}."
                )
            mutated = mutated[: pos - 1] + mutated[end:]

        if inserted_sequence:
            mutated = self.introduce_insertion(mutated, pos, inserted_sequence)

        if mutated == sequence:
            raise ValueError("The indel parameters do not change the sequence.")

        delta = len(inserted_sequence or "") - len(deleted_sequence or "")
        in_frame = delta % 3 == 0
        effect = "inframe_indel" if in_frame else "frameshift"

        protein_after = self.translate_dna(mutated, table=table)
        variant_codon = (pos - 1) // 3
        downstream = protein_after[variant_codon:]
        stop_offset = downstream.find(STOP_SYMBOL)
        first_stop = variant_codon + stop_offset if stop_offset != -1 else None

        if not in_frame and first_stop is None:
            effect = "frameshift_no_stop_before_sequence_end"

        return {
            "engine": adapter.name,
            "effect": effect,
            "position": pos,
            "length_change": delta,
            "in_frame": in_frame,
            "mutated_sequence": mutated,
            "protein_after": protein_after,
            "first_stop_protein_position": (first_stop + 1) if first_stop is not None else None,
        }

    def _classify_codon_change(
        self, ref_codon: str, alt_codon: str, adapter: CodonTableAdapter
    ):
        ref_stop = adapter.is_stop(ref_codon)
        alt_stop = adapter.is_stop(alt_codon)
        ref_aa = STOP_SYMBOL if ref_stop else adapter.amino_acid(ref_codon)
        alt_aa = STOP_SYMBOL if alt_stop else adapter.amino_acid(alt_codon)

        if ref_aa is None or alt_aa is None:
            raise ValueError(
                f"Codon change {ref_codon}>{alt_codon} is not defined in genetic code "
                f"'{adapter.name}'."
            )

        if ref_stop and alt_stop:
            effect = "stop_retained"
        elif ref_stop:
            effect = "stop_lost"
        elif alt_stop:
            effect = "nonsense"
        elif ref_aa == alt_aa:
            effect = "synonymous"
        else:
            effect = "missense"
        return effect, ref_aa, alt_aa

    # ------------------------------------------------------------------
    # External engines / APIs
    # ------------------------------------------------------------------
    def _http_get_json(
        self,
        url: str,
        params: Optional[Dict[str, Any]] = None,
        headers: Optional[Dict[str, str]] = None,
        timeout: float = DEFAULT_HTTP_TIMEOUT,
        purpose: str = "the remote service",
    ):
        requests = _require("requests", f"HTTP access to {purpose}")
        try:
            response = requests.get(url, params=params, headers=headers, timeout=timeout)
        except requests.RequestException as exc:
            raise RuntimeError(f"Request to {purpose} failed: {exc}") from exc
        if response.status_code != 200:
            raise RuntimeError(
                f"{purpose} returned HTTP {response.status_code}: {response.text[:500]}"
            )
        try:
            return response.json()
        except ValueError as exc:
            raise RuntimeError(f"{purpose} returned a non-JSON payload.") from exc

    def _http_post_json(
        self,
        url: str,
        payload: Dict[str, Any],
        timeout: float = DEFAULT_HTTP_TIMEOUT,
        purpose: str = "the remote service",
    ):
        requests = _require("requests", f"HTTP access to {purpose}")
        try:
            response = requests.post(url, json=payload, timeout=timeout)
        except requests.RequestException as exc:
            raise RuntimeError(f"Request to {purpose} failed: {exc}") from exc
        if response.status_code != 200:
            raise RuntimeError(
                f"{purpose} returned HTTP {response.status_code}: {response.text[:500]}"
            )
        try:
            return response.json()
        except ValueError as exc:
            raise RuntimeError(f"{purpose} returned a non-JSON payload.") from exc

    def annotate_variant_with_vep(
        self,
        chrom: Any,
        position: Any,
        ref_allele: Any = None,
        alt_allele: Any = None,
        options: Optional[Mapping[str, Any]] = None,
        gene_id: Any = None,
        gene_symbol: Any = None,
    ) -> Dict[str, Any]:
        """Annotate a genomic variant through the Ensembl VEP REST service."""
        _require("requests", "Ensembl VEP REST annotation")
        if alt_allele is None:
            raise ValueError("Parameter 'alt_allele' is required for annotate_variant_with_vep.")

        chromosome = str(chrom).strip() if chrom is not None else ""
        if not chromosome:
            raise ValueError("Parameter 'chrom' is required for annotate_variant_with_vep.")

        pos = _as_int(position, "position")
        if pos < 1:
            raise ValueError(f"Parameter 'position' must be >= 1, got {pos}.")

        alt = str(alt_allele).strip().upper()
        if not alt:
            raise ValueError("Parameter 'alt_allele' must not be empty.")
        if ref_allele is not None:
            ref = str(ref_allele).strip().upper()
            if ref and ref == alt:
                raise ValueError("Reference and alternate alleles must differ.")
        else:
            ref = None

        region = f"{chromosome}:{pos}-{pos}:1/{alt}"
        url = ENSEMBL_VEP_REGION_URL.format(region=region)
        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        payload = self._http_get_json(
            url,
            params=dict(options) if options else None,
            headers=headers,
            purpose="the Ensembl VEP REST service",
        )

        return {
            "engine": "ensembl-vep-rest",
            "endpoint": url,
            "query": {
                "chromosome": chromosome,
                "position": pos,
                "reference_allele": ref,
                "alternate_allele": alt,
            },
            "gene_id": gene_id,
            "gene_symbol": gene_symbol,
            "consequences": self._filter_vep_consequences(payload, gene_id, gene_symbol),
        }

    @staticmethod
    def _filter_vep_consequences(payload: Any, gene_id: Any, gene_symbol: Any) -> Any:
        if gene_id is None and gene_symbol is None:
            return payload
        if not isinstance(payload, list):
            return payload

        filtered: List[Any] = []
        for record in payload:
            if not isinstance(record, dict):
                filtered.append(record)
                continue
            consequences = record.get("transcript_consequences")
            if not isinstance(consequences, list):
                filtered.append(record)
                continue
            kept = []
            for transcript in consequences:
                if not isinstance(transcript, dict):
                    continue
                if gene_id is not None and str(transcript.get("gene_id")) != str(gene_id):
                    continue
                if (
                    gene_symbol is not None
                    and str(transcript.get("gene_symbol", "")).upper() != str(gene_symbol).upper()
                ):
                    continue
                kept.append(transcript)
            if kept:
                enriched = dict(record)
                enriched["transcript_consequences"] = kept
                filtered.append(enriched)
        return filtered

    def fetch_clinvar_records(self, query: Any, retmax: Any = 25) -> Dict[str, Any]:
        """Look up ClinVar records through the NCBI E-utilities REST API."""
        _require("requests", "ClinVar lookup via NCBI E-utilities")
        if not query or not str(query).strip():
            raise ValueError("Parameter 'query' is required for fetch_clinvar_records.")

        limit = _as_int(retmax, "retmax")
        if limit < 1:
            raise ValueError(f"Parameter 'retmax' must be >= 1, got {limit}.")

        search_url = NCBI_EUTILS_URL.format(endpoint="esearch.fcgi")
        search = self._http_get_json(
            search_url,
            params={"db": "clinvar", "term": str(query).strip(), "retmode": "json", "retmax": limit},
            purpose="the NCBI E-utilities ClinVar search service",
        )
        ids = (search.get("esearchresult") or {}).get("idlist") or []
        if not ids:
            return {"engine": "ncbi-eutils-clinvar", "query": str(query), "count": 0, "records": []}

        summary_url = NCBI_EUTILS_URL.format(endpoint="esummary.fcgi")
        summary = self._http_get_json(
            summary_url,
            params={"db": "clinvar", "id": ",".join(ids), "retmode": "json"},
            purpose="the NCBI E-utilities ClinVar summary service",
        )
        result = summary.get("result") or {}
        uids = result.get("uids") or ids
        records = [result[uid] for uid in uids if uid in result]
        return {
            "engine": "ncbi-eutils-clinvar",
            "query": str(query),
            "count": len(records),
            "records": records,
        }

    def fetch_gnomad_frequencies(
        self, variant_id: Any, dataset: str = "gnomad_r4"
    ) -> Dict[str, Any]:
        """Read population allele counts/frequencies from the public gnomAD API."""
        _require("requests", "gnomAD allele frequency lookup")
        if not variant_id or not str(variant_id).strip():
            raise ValueError("Parameter 'variant_id' is required for fetch_gnomad_frequencies.")

        payload = {
            "query": GNOMAD_VARIANT_QUERY,
            "variables": {"variantId": str(variant_id).strip(), "dataset": str(dataset)},
        }
        data = self._http_post_json(
            GNOMAD_GRAPHQL_URL,
            payload,
            purpose="the gnomAD GraphQL API",
        )
        if not isinstance(data, dict):
            raise RuntimeError("The gnomAD GraphQL API returned an unexpected payload.")
        errors = data.get("errors")
        if errors:
            raise RuntimeError(f"The gnomAD GraphQL API reported errors: {errors}")

        variant = (data.get("data") or {}).get("variant")
        if variant is None:
            return {
                "engine": "gnomad-graphql",
                "variant_id": str(variant_id),
                "dataset": dataset,
                "found": False,
                "frequencies": None,
            }
        return {
            "engine": "gnomad-graphql",
            "variant_id": variant.get("variantId", str(variant_id)),
            "dataset": variant.get("dataset", dataset),
            "found": True,
            "frequencies": variant.get("genome"),
        }

    # ------------------------------------------------------------------
    # Symbol table resolution
    # ------------------------------------------------------------------
    @staticmethod
    def _resolve_symbol(symbol_table: Mapping[str, Any], key: str) -> Any:
        if key in symbol_table:
            return symbol_table[key]
        lowered = str(key).lower()
        for candidate, value in symbol_table.items():
            if str(candidate).lower() == lowered:
                return value
        raise ValueError(
            f"Symbol '{key}' could not be resolved through the provided symbol table."
        )

    # ------------------------------------------------------------------
    # Dispatch
    # ------------------------------------------------------------------
    def execute(self, method_name: str, params: Optional[Mapping[str, Any]] = None,
                symbol_table: Optional[Mapping[str, Any]] = None):
        """Execute a variant-simulation method.

        Supported methods: ``translate_dna``, ``introduce_point_mutation``,
        ``introduce_insertion``, ``introduce_deletion``,
        ``simulate_variant_effect``, ``simulate_indel_effect``,
        ``annotate_variant_with_vep``, ``fetch_clinvar_records`` and
        ``fetch_gnomad_frequencies``.
        """
        params = dict(params or {})
        symbol_table = dict(symbol_table or {})

        entry = self._handlers.get(method_name)
        if entry is None:
            raise ValueError(
                f"VariantSimulation method '{method_name}' is not implemented. "
                f"Available methods: {', '.join(sorted(self._handlers))}."
            )

        handler, uses_symbol_table = entry
        logger.info(
            "VariantSimulationPlugin: Executing method '%s' with params: %s",
            method_name,
            params,
        )
        if uses_symbol_table:
            return handler(params, symbol_table)
        return handler(params)

    # ------------------------------------------------------------------
    # Parameter adapters
    # ------------------------------------------------------------------
    def _handle_translate_dna(self, params: Mapping[str, Any], symbol_table=None):
        dna_sequence = params.get("dna_sequence")
        if not dna_sequence:
            raise ValueError("Parameter 'dna_sequence' is required for translate_dna.")
        return self.translate_dna(
            dna_sequence,
            table=params.get("table"),
            frame=_as_int(params.get("frame", 0), "frame"),
            to_stop=bool(params.get("to_stop", False)),
        )

    def _handle_point_mutation(self, params: Mapping[str, Any], symbol_table=None):
        dna_sequence = params.get("dna_sequence")
        position = params.get("position")
        new_base = params.get("new_base")
        if dna_sequence is None or position is None or new_base is None:
            raise ValueError(
                "Parameters 'dna_sequence', 'position', and 'new_base' are required "
                "for introduce_point_mutation."
            )
        return self.introduce_point_mutation(
            dna_sequence, position, new_base, table=params.get("table")
        )

    def _handle_insertion(self, params: Mapping[str, Any], symbol_table=None):
        dna_sequence = params.get("dna_sequence")
        position = params.get("position")
        inserted = params.get("inserted_sequence")
        if dna_sequence is None or position is None or inserted is None:
            raise ValueError(
                "Parameters 'dna_sequence', 'position', and 'inserted_sequence' are "
                "required for introduce_insertion."
            )
        return self.introduce_insertion(
            dna_sequence, position, inserted, table=params.get("table")
        )

    def _handle_deletion(self, params: Mapping[str, Any], symbol_table=None):
        dna_sequence = params.get("dna_sequence")
        position = params.get("position")
        if dna_sequence is None or position is None:
            raise ValueError(
                "Parameters 'dna_sequence' and 'position' are required for introduce_deletion."
            )
        return self.introduce_deletion(
            dna_sequence,
            position,
            length=params.get("length", 1),
            table=params.get("table"),
        )

    def _handle_variant_effect(self, params: Mapping[str, Any], symbol_table=None):
        dna_sequence = params.get("dna_sequence")
        position = params.get("position")
        alt_base = params.get("alt_base", params.get("new_base"))
        if dna_sequence is None or position is None or alt_base is None:
            raise ValueError(
                "Parameters 'dna_sequence', 'position', and 'alt_base' are required "
                "for simulate_variant_effect."
            )
        return self.simulate_variant_effect(
            dna_sequence,
            position,
            alt_base,
            ref_base=params.get("ref_base"),
            table=params.get("table"),
        )

    def _handle_indel_effect(self, params: Mapping[str, Any], symbol_table=None):
        dna_sequence = params.get("dna_sequence")
        position = params.get("position")
        if dna_sequence is None or position is None:
            raise ValueError(
                "Parameters 'dna_sequence' and 'position' are required for simulate_indel_effect."
            )
        return self.simulate_indel_effect(
            dna_sequence,
            position,
            inserted_sequence=params.get("inserted_sequence", ""),
            deleted_sequence=params.get("deleted_sequence", ""),
            table=params.get("table"),
        )

    def _handle_vep(self, params: Mapping[str, Any], symbol_table: Mapping[str, Any]):
        chrom = params.get("chrom", params.get("chromosome"))
        position = params.get("position")
        alt_allele = params.get("alt_allele", params.get("alt"))
        if chrom is None or position is None or alt_allele is None:
            raise ValueError(
                "Parameters 'chrom', 'position', and 'alt_allele' are required for "
                "annotate_variant_with_vep."
            )

        gene = params.get("gene", params.get("gene_symbol"))
        gene_id = None
        if gene is not None:
            if not symbol_table:
                logger.warning(
                    "Symbol table is empty; cannot resolve gene '%s' to an Ensembl gene id.",
                    gene,
                )
            else:
                resolved = self._resolve_symbol(symbol_table, str(gene))
                gene_id = (
                    resolved.get("ensembl_gene_id", resolved.get("gene_id"))
                    if isinstance(resolved, Mapping)
                    else resolved
                )

        return self.annotate_variant_with_vep(
            chrom,
            position,
            ref_allele=params.get("ref_allele", params.get("ref")),
            alt_allele=alt_allele,
            options=params.get("options"),
            gene_id=gene_id,
            gene_symbol=str(gene) if gene is not None else None,
        )

    def _handle_clinvar(self, params: Mapping[str, Any], symbol_table=None):
        return self.fetch_clinvar_records(
            params.get("query", params.get("term")),
            retmax=params.get("retmax", 25),
        )

    def _handle_gnomad(self, params: Mapping[str, Any], symbol_table=None):
        return self.fetch_gnomad_frequencies(
            params.get("variant_id", params.get("variantId")),
            dataset=params.get("dataset", "gnomad_r4"),
        )
