"""OpenMed Connector for GFL IR.

This connector talks to real, public biomedical services and to optional local
engines.  It never fabricates results:

* **Entity knowledge / gene resolution** - Ensembl REST
  (``/lookup/symbol``, ``/lookup/id``, ``/xrefs/symbol``, ``/homology/symbol``).
* **Biomedical embeddings** - a ``sentence-transformers`` backend encoding the
  Ensembl-resolved entity description.  Raises :class:`DependencyMissingError`
  when the optional backend is not installed.
* **Clinical NER** - a spaCy/scispaCy biomedical pipeline.  Raises
  :class:`DependencyMissingError` when spaCy or the model is unavailable.
* **Privacy filter** - Microsoft Presidio when installed; otherwise a
  pattern-based redaction that provides **no** de-identification guarantee.
* **Literature retrieval** - NCBI PubMed E-utilities through Biopython
  ``Entrez``.  Raises :class:`DependencyMissingError` when Biopython is absent.

Network failures raise :class:`RuntimeError`.
"""

from __future__ import annotations

import json
import logging
import os
import re
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ElementTree
from dataclasses import dataclass
from typing import Any

from geneforgelang.provenance import (
    Provenance,
    ProvenancedDict,
    ProvenancedList,
    register_simulated_component,
    warn_first_use,
)

logger = logging.getLogger(__name__)

try:  # pragma: no cover - depends on package layout
    from geneforgelang.errors import DependencyMissingError
except ImportError:  # pragma: no cover

    class DependencyMissingError(RuntimeError):
        """Raised when a required optional engine is not installed."""


def _package_version() -> str:
    try:
        from importlib.metadata import PackageNotFoundError, version
    except ImportError:  # pragma: no cover
        return "unversioned"
    try:
        return version("geneforgelang")
    except PackageNotFoundError:  # pragma: no cover
        return "unversioned"


PROVENANCE = Provenance(
    "external",
    "geneforgelang.ir.external.openmed_connector.OpenMedConnector",
    _package_version(),
)

# ----------------------------------------------------------------------
# Service configuration (endpoints / model names, never scientific values)
# ----------------------------------------------------------------------

DEFAULT_OPENMED_BASE_URL = "https://api.openmed.fdn.org/v1"
ENSEMBL_REST_BASE = "https://rest.ensembl.org"
HUMAN_SPECIES = "homo_sapiens"
USER_AGENT = "geneforgelang/openmed-connector"
HTTP_TIMEOUT_SECONDS = 15.0

EMBEDDING_MODEL_ENV = "GENEFORGELANG_OPENMED_EMBEDDING_MODEL"
DEFAULT_EMBEDDING_MODEL = "sentence-transformers/all-MiniLM-L6-v2"
NER_MODEL_ENV = "GENEFORGELANG_OPENMED_NER_MODEL"
DEFAULT_NER_MODEL = "en_core_sci_sm"
ENTREZ_EMAIL_ENV = "GENEFORGELANG_ENTREZ_EMAIL"
DEFAULT_ENTREZ_EMAIL = "geneforgelang@example.org"
ENTREZ_TOOL = "geneforgelang"

# Pattern redaction is a documented weak fallback, not a de-identification
# method.  It is only used when no real PII engine (Presidio) is installed.
_PRIVACY_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\b[A-Z][a-z]+ [A-Z][a-z]+\b"), "[PATIENT_NAME]"),
    (re.compile(r"\b\d{3}-\d{2}-\d{4}\b"), "[SSN]"),
    (re.compile(r"\b\d{1,2}/\d{1,2}/\d{2,4}\b"), "[DATE]"),
    (
        re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"),
        "[EMAIL]",
    ),
)

# Normalisation of biomedical NER label vocabularies onto GFL entity types.
_NER_LABEL_MAP: dict[str, str] = {
    "GENE": "GENE",
    "PROTEIN": "GENE",
    "RNA": "GENE",
    "DNA": "GENE",
    "TRANSCRIPT": "GENE",
    "DISEASE": "DISEASE",
    "DISEASES": "DISEASE",
    "DISORDER": "DISEASE",
    "PHENOTYPE": "PHENOTYPE",
    "SIGN_OR_SYMPTOM": "PHENOTYPE",
    "SYMPTOM": "PHENOTYPE",
    "CHEMICAL": "CHEMICAL",
    "DRUG": "CHEMICAL",
    "SMALL_MOLECULE": "CHEMICAL",
    "COMPOUND": "CHEMICAL",
    "SPECIES": "SPECIES",
    "CELL_TYPE": "CELL_TYPE",
    "CELL": "CELL_TYPE",
    "VARIANT": "VARIANT",
    "MUTATION": "VARIANT",
}


@dataclass
class OpenMedEntity:
    """A biomedical entity extracted by OpenMed NER."""

    text: str
    entity_type: str  # GENE, DISEASE, PHENOTYPE, etc.
    start: int
    end: int
    confidence: float
    normalized_id: str | None = None  # e.g., "HGNC:11998" for TP53
    provenance: Provenance = PROVENANCE


@dataclass
class SimilarEntity:
    """Entity with similarity score from embeddings."""

    entity_id: str
    entity_type: str
    similarity: float
    metadata: dict[str, Any]
    provenance: Provenance = PROVENANCE


def _element_text(element: ElementTree.Element | None) -> str:
    """Flatten an XML element (including nested inline markup) to text."""
    if element is None:
        return ""
    return "".join(part for part in element.itertext() if part).strip()


def _parse_pubmed_xml(payload: bytes | str) -> list[dict[str, Any]]:
    """Parse PubMed E-utilities XML into flat record dictionaries."""
    root = ElementTree.fromstring(payload)
    records: list[dict[str, Any]] = []
    for article in root.iter("PubmedArticle"):
        pmid_node = article.find(".//PMID")
        title_node = article.find(".//ArticleTitle")
        journal_node = article.find(".//Journal/Title")
        year_node = article.find(".//Journal/JournalIssue/PubDate/Year")
        medline_date_node = article.find(".//Journal/JournalIssue/PubDate/MedlineDate")

        abstract_parts = [
            _element_text(node) for node in article.iter("AbstractText")
        ]
        abstract = " ".join(part for part in abstract_parts if part)

        year_text = _element_text(year_node) or _element_text(medline_date_node)
        year_match = re.search(r"\d{4}", year_text)

        records.append(
            {
                "pmid": _element_text(pmid_node),
                "title": _element_text(title_node),
                "abstract": abstract,
                "journal": _element_text(journal_node),
                "year": int(year_match.group()) if year_match else None,
            }
        )
    return records


class OpenMedConnector:
    """Connector to OpenMed biomedical knowledge services.

    Delegates to real engines:

    - Ensembl REST for gene resolution, cross-references and paralogues
    - ``sentence-transformers`` for biomedical embeddings
    - spaCy/scispaCy for clinical named-entity recognition
    - Microsoft Presidio for PII redaction (when installed)
    - NCBI PubMed E-utilities (Biopython ``Entrez``) for literature

    Missing optional engines raise :class:`DependencyMissingError`; network
    failures raise :class:`RuntimeError`.  ``api_key`` is forwarded to NCBI as
    an E-utilities API key when provided, and ``base_url`` may be pointed at an
    Ensembl-compatible REST service (the public Ensembl endpoint is used
    otherwise).
    """

    provenance = PROVENANCE

    def __init__(
        self,
        api_key: str | None = None,
        base_url: str = DEFAULT_OPENMED_BASE_URL,
        enable_privacy_filter: bool = True,
    ):
        self.api_key = api_key
        self.base_url = base_url
        self.enable_privacy_filter = enable_privacy_filter

        self._embedder: Any = None
        self._ner_pipeline: Any = None
        self._presidio: tuple[Any, Any] | None = None

    # ------------------------------------------------------------------
    # Service plumbing
    # ------------------------------------------------------------------

    @property
    def _ensembl_base(self) -> str:
        """Ensembl-compatible REST root (``base_url`` override or public API)."""
        if self.base_url and self.base_url != DEFAULT_OPENMED_BASE_URL:
            return self.base_url.rstrip("/")
        return ENSEMBL_REST_BASE

    def _get_json(self, path: str, params: dict[str, str] | None = None) -> Any:
        """Perform a GET against the Ensembl REST API and decode JSON."""
        query = {"content-type": "application/json"}
        query.update(params or {})
        url = f"{self._ensembl_base}{path}?{urllib.parse.urlencode(query)}"
        request = urllib.request.Request(
            url,
            headers={"Accept": "application/json", "User-Agent": USER_AGENT},
        )
        try:
            with urllib.request.urlopen(
                request, timeout=HTTP_TIMEOUT_SECONDS
            ) as response:
                payload = response.read().decode("utf-8")
        except urllib.error.HTTPError as exc:
            if exc.code in (400, 404):
                return None
            raise RuntimeError(
                f"Ensembl REST request failed ({exc.code}) for {url}"
            ) from exc
        except (urllib.error.URLError, OSError) as exc:
            raise RuntimeError(f"Ensembl REST request failed for {url}: {exc}") from exc

        try:
            return json.loads(payload)
        except json.JSONDecodeError as exc:
            raise RuntimeError(
                f"Ensembl REST returned a non-JSON payload for {url}"
            ) from exc

    def _entrez(self) -> Any:
        """Return a configured Biopython ``Entrez`` module."""
        try:
            from Bio import Entrez
        except ImportError as exc:  # pragma: no cover - depends on environment
            raise DependencyMissingError(
                "PubMed literature retrieval requires Biopython "
                "(pip install biopython)."
            ) from exc

        Entrez.email = os.environ.get(ENTREZ_EMAIL_ENV, DEFAULT_ENTREZ_EMAIL)
        Entrez.tool = ENTREZ_TOOL
        if self.api_key:
            Entrez.api_key = self.api_key
        return Entrez

    def _get_embedder(self) -> Any:
        """Lazily load the sentence-transformers embedding backend."""
        if self._embedder is not None:
            return self._embedder
        try:
            from sentence_transformers import SentenceTransformer
        except ImportError as exc:  # pragma: no cover - depends on environment
            raise DependencyMissingError(
                "Biomedical embeddings require the optional "
                "'sentence-transformers' package (pip install sentence-transformers). "
                f"Set {EMBEDDING_MODEL_ENV} to select a different model."
            ) from exc

        model_name = os.environ.get(EMBEDDING_MODEL_ENV, DEFAULT_EMBEDDING_MODEL)
        self._embedder = SentenceTransformer(model_name)
        return self._embedder

    def _get_ner_pipeline(self) -> Any:
        """Lazily load the spaCy/scispaCy biomedical NER pipeline."""
        if self._ner_pipeline is not None:
            return self._ner_pipeline
        try:
            import spacy
        except ImportError as exc:  # pragma: no cover - depends on environment
            raise DependencyMissingError(
                "Clinical NER requires spaCy with a biomedical pipeline "
                "(pip install spacy scispacy && python -m spacy download en_core_sci_sm). "
                f"Set {NER_MODEL_ENV} to select a different model."
            ) from exc

        model_name = os.environ.get(NER_MODEL_ENV, DEFAULT_NER_MODEL)
        try:
            self._ner_pipeline = spacy.load(model_name)
        except OSError as exc:  # pragma: no cover - depends on environment
            raise DependencyMissingError(
                f"spaCy model '{model_name}' is not installed. Install it with "
                f"'python -m spacy download {model_name}' or set {NER_MODEL_ENV}."
            ) from exc
        return self._ner_pipeline

    def _presidio_engines(self) -> tuple[Any, Any] | None:
        """Return ``(AnalyzerEngine, AnonymizerEngine)`` or ``None``."""
        if self._presidio is not None:
            return self._presidio
        try:
            from presidio_analyzer import AnalyzerEngine
            from presidio_anonymizer import AnonymizerEngine
        except ImportError:
            return None
        self._presidio = (AnalyzerEngine(), AnonymizerEngine())
        return self._presidio

    # ------------------------------------------------------------------
    # Entity resolution (Ensembl REST)
    # ------------------------------------------------------------------

    def _lookup_gene(self, symbol: str) -> dict[str, Any] | None:
        """Resolve a gene symbol through the Ensembl REST lookup endpoint."""
        seen: set[str] = set()
        for candidate in (symbol, symbol.upper()):
            if candidate in seen:
                continue
            seen.add(candidate)
            data = self._get_json(
                f"/lookup/symbol/{HUMAN_SPECIES}/{urllib.parse.quote(candidate)}"
            )
            if isinstance(data, dict) and data.get("id"):
                return data
        return None

    def _lookup_ensembl_id(self, gene_id: str) -> dict[str, Any] | None:
        data = self._get_json(f"/lookup/id/{urllib.parse.quote(gene_id)}")
        if isinstance(data, dict) and data.get("id"):
            return data
        return None

    def _xrefs(self, symbol: str) -> list[dict[str, Any]]:
        data = self._get_json(
            f"/xrefs/symbol/{HUMAN_SPECIES}/{urllib.parse.quote(symbol)}"
        )
        if not isinstance(data, list):
            return []
        return [
            {
                "database": entry.get("dbname"),
                "external_id": entry.get("primary_id"),
                "description": entry.get("description"),
            }
            for entry in data
            if isinstance(entry, dict)
        ]

    def _homology_gene_ids(self, symbol: str) -> list[str]:
        """Human paralogues of ``symbol`` as Ensembl gene IDs."""
        data = self._get_json(
            f"/homology/symbol/{HUMAN_SPECIES}/{urllib.parse.quote(symbol)}",
            {"type": "paralogues", "target_species": "human", "format": "condensed"},
        )
        ids: list[str] = []
        entries = data.get("data") if isinstance(data, dict) else None
        if not isinstance(entries, list):
            return ids
        for entry in entries:
            homologies = entry.get("homologies") if isinstance(entry, dict) else None
            if not isinstance(homologies, list):
                continue
            for homology in homologies:
                target = homology.get("target") if isinstance(homology, dict) else None
                if isinstance(target, dict) and target.get("id"):
                    gene_id = str(target["id"])
                    if gene_id not in ids:
                        ids.append(gene_id)
        return ids

    # ------------------------------------------------------------------
    # Embeddings & Similarity
    # ------------------------------------------------------------------

    def _encode(self, text: str) -> list[float]:
        model = self._get_embedder()
        vector = model.encode(text, normalize_embeddings=True)
        return [float(value) for value in vector]

    def _entity_text(self, entity_id: str) -> str | None:
        """Description used as the embedding input; ``None`` when unresolved."""
        info = self._lookup_gene(entity_id)
        if info is None:
            return None
        symbol = info.get("display_name") or entity_id
        description = info.get("description")
        if description:
            return f"{symbol}: {description}"
        return str(symbol)

    def get_embedding(self, entity_id: str) -> list[float] | None:
        """Retrieve the biomedical embedding for an entity.

        The entity is resolved through Ensembl REST and its description is
        encoded by the configured sentence-transformers backend.  Returns
        ``None`` when the entity cannot be resolved.
        """
        text = self._entity_text(entity_id)
        if text is None:
            return None
        return ProvenancedList(self._encode(text), PROVENANCE)

    def find_similar_entities(
        self, entity_id: str, entity_type: str | None = None, top_k: int = 5
    ) -> list[SimilarEntity]:
        """Find entities with similar embeddings.

        Candidates are the human paralogues reported by the Ensembl homology
        endpoint; ranking uses cosine similarity over the embedding backend.
        """
        query_emb = self.get_embedding(entity_id)
        if query_emb is None:
            return []

        scores: list[SimilarEntity] = []
        for gene_id in self._homology_gene_ids(entity_id):
            info = self._lookup_ensembl_id(gene_id)
            if not info:
                continue
            biotype = str(info.get("biotype") or "unknown")
            if entity_type and biotype.lower() != entity_type.lower():
                continue
            symbol = str(info.get("display_name") or gene_id)
            description = info.get("description")
            text = f"{symbol}: {description}" if description else symbol
            try:
                candidate_emb = self._encode(text)
            except DependencyMissingError:
                raise
            similarity = self._cosine_similarity(list(query_emb), candidate_emb)
            scores.append(
                SimilarEntity(
                    entity_id=symbol,
                    entity_type=biotype,
                    similarity=similarity,
                    metadata={
                        "ensembl_id": info.get("id"),
                        "description": description,
                        "chromosome": info.get("seq_region_name"),
                        "start": info.get("start"),
                        "end": info.get("end"),
                    },
                )
            )

        scores.sort(key=lambda item: item.similarity, reverse=True)
        return ProvenancedList(scores[:top_k], PROVENANCE)

    def _cosine_similarity(self, a: list[float], b: list[float]) -> float:
        """Compute cosine similarity between two vectors."""
        import math

        dot = sum(x * y for x, y in zip(a, b))
        norm_a = math.sqrt(sum(x * x for x in a))
        norm_b = math.sqrt(sum(x * x for x in b))
        if norm_a == 0 or norm_b == 0:
            return 0.0
        # Cosine similarity is bounded by [-1, 1]; clamp to remove floating-point
        # rounding that can push it marginally outside (e.g. 1.0000000000000033).
        # Round to 12 decimals so parallel vectors give exactly 1.0 instead of
        # 0.9999999999999999 (float noise far below any meaningful resolution).
        return max(-1.0, min(1.0, round(dot / (norm_a * norm_b), 12)))

    # ------------------------------------------------------------------
    # Named Entity Recognition (NER)
    # ------------------------------------------------------------------

    @staticmethod
    def _normalize_entity_label(label: str) -> str:
        return _NER_LABEL_MAP.get(label.upper(), label.upper() or "ENTITY")

    @staticmethod
    def _entity_confidence(entity: Any) -> float:
        """Per-entity confidence.

        spaCy entity recognisers do not expose per-entity probabilities; when
        the pipeline provides a custom ``confidence`` attribute it is used,
        otherwise recognised spans are reported with confidence ``1.0``.
        """
        span_extensions = getattr(entity, "_", None)
        value = (
            getattr(span_extensions, "confidence", None)
            if span_extensions is not None
            else None
        )
        if value is None:
            return 1.0
        return float(value)

    def extract_entities(self, text: str) -> list[OpenMedEntity]:
        """Extract biomedical entities from clinical/scientific text.

        Runs the configured spaCy/scispaCy biomedical pipeline.  Knowledge-base
        identifiers (``kb_id_``) are propagated as ``normalized_id``.
        """
        if self.enable_privacy_filter:
            text = self._apply_privacy_filter(text)

        nlp = self._get_ner_pipeline()
        doc = nlp(text)

        entities: list[OpenMedEntity] = []
        for ent in doc.ents:
            start = getattr(ent, "start_char", None)
            end = getattr(ent, "end_char", None)
            if start is None or end is None:
                start = ent.start
                end = ent.end
            kb_id = getattr(ent, "kb_id_", "") or None
            entities.append(
                OpenMedEntity(
                    text=ent.text,
                    entity_type=self._normalize_entity_label(ent.label_),
                    start=int(start),
                    end=int(end),
                    confidence=self._entity_confidence(ent),
                    normalized_id=str(kb_id) if kb_id else None,
                )
            )

        return ProvenancedList(entities, PROVENANCE)

    # ------------------------------------------------------------------
    # Privacy Filter
    # ------------------------------------------------------------------

    def _redact(self, text: str) -> tuple[str, str, bool]:
        """Redact PII.

        Returns ``(text, engine, cleared)``.  ``cleared`` is only ``True`` when
        a real de-identification engine (Presidio) processed the text.
        """
        engines = self._presidio_engines()
        if engines is not None:
            analyzer, anonymizer = engines
            results = analyzer.analyze(text=text, language="en")
            anonymized = anonymizer.anonymize(text=text, analyzer_results=results)
            return anonymized.text, "presidio", True

        filtered = text
        for pattern, replacement in _PRIVACY_PATTERNS:
            filtered = pattern.sub(replacement, filtered)
        return filtered, "pattern-redaction", False

    def _apply_privacy_filter(self, text: str) -> str:
        """Redact identifiable content from ``text``.

        Uses Microsoft Presidio when installed.  Otherwise four regular
        expression patterns (name-like pairs, SSN, dates, emails) are redacted;
        that fallback is **not** de-identification and gives no privacy
        guarantee: it misses most identifiers and redacts non-identifiers.
        """
        return self._redact(text)[0]

    def deidentify_clinical_note(self, note: str) -> dict[str, Any]:
        """Redact a clinical note and extract entities.

        ``privacy_cleared`` is ``True`` only when a real de-identification
        engine (Presidio) ran; with the pattern fallback the text must not be
        treated as de-identified.
        """
        cleaned, engine, cleared = self._redact(note)
        entities = self.extract_entities(cleaned)

        if cleared:
            privacy_note = (
                "Presidio PII redaction applied; this is not a formal "
                "de-identification certification"
            )
        else:
            privacy_note = (
                "pattern redaction only; no privacy guarantee is provided"
            )

        return ProvenancedDict(
            {
                "original_length": len(note),
                "cleaned_text": cleaned,
                "cleaned_length": len(cleaned),
                "entities": [self._entity_to_dict(e) for e in entities],
                "privacy_cleared": cleared,
                "privacy_engine": engine,
                "privacy_note": privacy_note,
            },
            PROVENANCE,
        )

    def _entity_to_dict(self, entity: OpenMedEntity) -> dict[str, Any]:
        return {
            "text": entity.text,
            "type": entity.entity_type,
            "span": [entity.start, entity.end],
            "confidence": entity.confidence,
            "normalized_id": entity.normalized_id,
        }

    # ------------------------------------------------------------------
    # Literature Retrieval (PubMed Integration)
    # ------------------------------------------------------------------

    def search_literature(self, query: str, max_results: int = 10) -> list[dict[str, Any]]:
        """Search PubMed for relevant literature.

        Uses NCBI E-utilities through Biopython ``Entrez`` (esearch + efetch)
        and returns the real PubMed records, ordered by NCBI relevance.
        """
        logger.info("Searching literature: %s", query)
        Entrez = self._entrez()

        try:
            handle = Entrez.esearch(
                db="pubmed", term=query, retmax=int(max_results), sort="relevance"
            )
            try:
                search = Entrez.read(handle)
            finally:
                handle.close()
        except Exception as exc:  # Entrez.HTTPError, URLError, parse errors
            raise RuntimeError(f"PubMed esearch failed for {query!r}: {exc}") from exc

        pmids = [str(pmid) for pmid in (search.get("IdList") or [])]
        if not pmids:
            return ProvenancedList([], PROVENANCE)

        try:
            handle = Entrez.efetch(db="pubmed", id=",".join(pmids), retmode="xml")
            try:
                payload = handle.read()
            finally:
                handle.close()
        except Exception as exc:
            raise RuntimeError(
                f"PubMed efetch failed for PMIDs {pmids}: {exc}"
            ) from exc

        try:
            records = _parse_pubmed_xml(payload)
        except ElementTree.ParseError as exc:
            raise RuntimeError(f"Could not parse PubMed XML response: {exc}") from exc

        return ProvenancedList(
            [
                ProvenancedDict({**record, "rank": rank}, PROVENANCE)
                for rank, record in enumerate(records[:max_results], start=1)
            ],
            PROVENANCE,
        )

    def get_entity_knowledge(self, entity_id: str) -> dict[str, Any]:
        """Retrieve the Ensembl knowledge entry for a biomedical entity."""
        info = self._lookup_gene(entity_id)
        if info is None:
            return ProvenancedDict(
                {
                    "entity_id": entity_id.upper(),
                    "ensembl_id": None,
                    "biotype": None,
                    "description": None,
                    "chromosome": None,
                    "start": None,
                    "end": None,
                    "strand": None,
                    "external_ids": [],
                    "source": "Ensembl REST (no match)",
                },
                PROVENANCE,
            )

        symbol = str(info.get("display_name") or entity_id)
        return ProvenancedDict(
            {
                "entity_id": symbol,
                "ensembl_id": info.get("id"),
                "biotype": info.get("biotype"),
                "description": info.get("description"),
                "chromosome": info.get("seq_region_name"),
                "start": info.get("start"),
                "end": info.get("end"),
                "strand": info.get("strand"),
                "external_ids": self._xrefs(symbol),
                "source": "Ensembl REST",
            },
            PROVENANCE,
        )
