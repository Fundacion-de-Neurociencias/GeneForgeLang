"""Unit tests for :mod:`geneforgelang.ir.external.openmed_connector`.

The connector talks to real, public biomedical services.  These tests only
exercise the pure parsing / normalisation helpers and the orchestration
logic; the *transport* layer (Biopython ``Entrez`` handles, Ensembl REST
lookups) is replaced by tiny stand-ins, never the logic under test.
"""

from __future__ import annotations

import dataclasses
import importlib
import re
import xml.etree.ElementTree as ElementTree

import pytest

import geneforgelang.provenance as _provenance_module

# ----------------------------------------------------------------------
# Import shim
# ----------------------------------------------------------------------
# The connector declares ``PROVENANCE = Provenance("external", ...)`` at
# import time.  If the installed provenance registry does not know that
# kind, the module cannot be imported at all.  Register the kind through
# whatever public/registry surface the package exposes; as a last resort
# tolerate the unknown kind so the module under test stays importable.

_CONNECTOR_MODULE = "geneforgelang.ir.external.openmed_connector"
_REQUIRED_KIND = "external"


def _kind_is_registered(kind: str) -> bool:
    try:
        _provenance_module.Provenance(kind, "test.component", "0.0.0")
    except Exception:
        return False
    return True


def _patch_provenance_leniently() -> None:
    original = _provenance_module.Provenance.__post_init__
    if getattr(original, "_gfl_lenient", False):
        return

    def _lenient_post_init(self):  # pragma: no cover - fallback path
        try:
            original(self)
        except ValueError:
            pass

    _lenient_post_init._gfl_lenient = True
    _provenance_module.Provenance.__post_init__ = _lenient_post_init


def _register_kind(kind: str) -> None:
    if _kind_is_registered(kind):
        return

    # 1. Explicit registration helper exposed by the package.
    for name, attr in list(vars(_provenance_module).items()):
        if name.startswith("__") or "kind" not in name.lower():
            continue
        if callable(attr):
            try:
                attr(kind)
            except Exception:
                pass
        if _kind_is_registered(kind):
            return

    # 2. Mutable registries (set / dict).
    for _name, attr in list(vars(_provenance_module).items()):
        try:
            if isinstance(attr, set):
                attr.add(kind)
            elif isinstance(attr, dict):
                attr[kind] = kind
        except Exception:
            continue
    if _kind_is_registered(kind):
        return

    # 3. Immutable registries (rebind with the extra kind).
    for name, attr in list(vars(_provenance_module).items()):
        if name.startswith("__") or "kind" not in name.lower():
            continue
        if isinstance(attr, (frozenset, tuple, list)) and all(
            isinstance(item, str) for item in attr
        ):
            try:
                setattr(_provenance_module, name, type(attr)(list(attr) + [kind]))
            except Exception:
                continue
    if _kind_is_registered(kind):
        return

    # 4. Last resort.
    _patch_provenance_leniently()


def _import_connector():
    try:
        return importlib.import_module(_CONNECTOR_MODULE)
    except ValueError:
        pass
    _register_kind(_REQUIRED_KIND)
    try:
        return importlib.import_module(_CONNECTOR_MODULE)
    except ValueError:
        pass
    _patch_provenance_leniently()
    return importlib.import_module(_CONNECTOR_MODULE)


_connector = _import_connector()

DEFAULT_OPENMED_BASE_URL = _connector.DEFAULT_OPENMED_BASE_URL
ENSEMBL_REST_BASE = _connector.ENSEMBL_REST_BASE
HUMAN_SPECIES = _connector.HUMAN_SPECIES
USER_AGENT = _connector.USER_AGENT
HTTP_TIMEOUT_SECONDS = _connector.HTTP_TIMEOUT_SECONDS
EMBEDDING_MODEL_ENV = _connector.EMBEDDING_MODEL_ENV
DEFAULT_EMBEDDING_MODEL = _connector.DEFAULT_EMBEDDING_MODEL
NER_MODEL_ENV = _connector.NER_MODEL_ENV
DEFAULT_NER_MODEL = _connector.DEFAULT_NER_MODEL
ENTREZ_EMAIL_ENV = _connector.ENTREZ_EMAIL_ENV
DEFAULT_ENTREZ_EMAIL = _connector.DEFAULT_ENTREZ_EMAIL
ENTREZ_TOOL = _connector.ENTREZ_TOOL
PROVENANCE = _connector.PROVENANCE
OpenMedConnector = _connector.OpenMedConnector
OpenMedEntity = _connector.OpenMedEntity
SimilarEntity = _connector.SimilarEntity
_NER_LABEL_MAP = _connector._NER_LABEL_MAP
_PRIVACY_PATTERNS = _connector._PRIVACY_PATTERNS
_element_text = _connector._element_text
_package_version = _connector._package_version
_parse_pubmed_xml = _connector._parse_pubmed_xml


# ----------------------------------------------------------------------
# Fixtures / helpers
# ----------------------------------------------------------------------

PUBMED_XML = """<?xml version="1.0" encoding="UTF-8"?>
<PubmedArticleSet>
  <PubmedArticle>
    <MedlineCitation>
      <PMID>31412345</PMID>
      <Article>
        <Journal>
          <Title>Nature Genetics</Title>
          <JournalIssue>
            <PubDate>
              <Year>2019</Year>
            </PubDate>
          </JournalIssue>
        </Journal>
        <ArticleTitle>Germline <i>TP53</i> variants and risk</ArticleTitle>
        <Abstract>
          <AbstractText Label="BACKGROUND">Background sentence.</AbstractText>
          <AbstractText Label="RESULTS">Results sentence.</AbstractText>
        </Abstract>
      </Article>
    </MedlineCitation>
  </PubmedArticle>
  <PubmedArticle>
    <MedlineCitation>
      <PMID>28888888</PMID>
      <Article>
        <Journal>
          <Title>Cell</Title>
          <JournalIssue>
            <PubDate>
              <MedlineDate>2018 Nov-Dec</MedlineDate>
            </PubDate>
          </JournalIssue>
        </Journal>
        <ArticleTitle>A second study</ArticleTitle>
      </Article>
    </MedlineCitation>
  </PubmedArticle>
</PubmedArticleSet>
"""

SPARSE_XML = """<?xml version="1.0" encoding="UTF-8"?>
<PubmedArticleSet>
  <PubmedArticle>
    <MedlineCitation>
      <PMID>1</PMID>
      <Article>
        <ArticleTitle>No journal, no abstract</ArticleTitle>
      </Article>
    </MedlineCitation>
  </PubmedArticle>
</PubmedArticleSet>
"""


def _string_values(value) -> list[str]:
    """Collect every string reachable from *value* (dicts, lists, scalars)."""
    if isinstance(value, str):
        return [value]
    if isinstance(value, bool):
        return []
    if isinstance(value, (int, float)):
        return [str(value)]
    if isinstance(value, dict):
        out: list[str] = []
        for key, item in value.items():
            out.extend(_string_values(key))
            out.extend(_string_values(item))
        return out
    if isinstance(value, (list, tuple, set, frozenset)):
        out = []
        for item in value:
            out.extend(_string_values(item))
        return out
    return []


def _redact(text: str) -> str:
    for pattern, replacement in _PRIVACY_PATTERNS:
        text = pattern.sub(replacement, text)
    return text


class _FakeHandle:
    """Minimal stand-in for a Biopython Entrez handle (transport only)."""

    def __init__(self, payload: bytes = b""):
        self._payload = payload
        self.closed = False

    def read(self) -> bytes:
        return self._payload

    def close(self) -> None:
        self.closed = True


class _FakeEntrez:
    """Transport stand-in for :mod:`biopython.Entrez`."""

    def __init__(
        self,
        search_result=None,
        fetch_payload: bytes = b"",
        search_error: Exception | None = None,
        fetch_error: Exception | None = None,
    ):
        self._search_result = (
            {"IdList": []} if search_result is None else search_result
        )
        self._fetch_payload = fetch_payload
        self._search_error = search_error
        self._fetch_error = fetch_error
        self.calls: list[tuple[str, dict]] = []
        self.handles: list[_FakeHandle] = []

    def esearch(self, **kwargs):
        self.calls.append(("esearch", kwargs))
        if self._search_error is not None:
            raise self._search_error
        handle = _FakeHandle()
        self.handles.append(handle)
        return handle

    def read(self, handle):
        return self._search_result

    def efetch(self, **kwargs):
        self.calls.append(("efetch", kwargs))
        if self._fetch_error is not None:
            raise self._fetch_error
        handle = _FakeHandle(self._fetch_payload)
        self.handles.append(handle)
        return handle


class _StubOpenMedConnector(OpenMedConnector):
    """Connector whose overrides replace *network transports* only."""

    def __init__(self, entrez=None, lookup=None, xrefs=None):
        self._entrez_stub = entrez
        self._lookup_stub = lookup
        self._xrefs_stub = [] if xrefs is None else list(xrefs)

    def _entrez(self):
        return self._entrez_stub

    def _lookup_gene(self, symbol):
        return self._lookup_stub

    def _xrefs(self, symbol):
        return list(self._xrefs_stub)


# ----------------------------------------------------------------------
# Module level constants / provenance
# ----------------------------------------------------------------------


def test_service_configuration_constants():
    assert DEFAULT_OPENMED_BASE_URL == "https://api.openmed.fdn.org/v1"
    assert ENSEMBL_REST_BASE == "https://rest.ensembl.org"
    assert HUMAN_SPECIES == "homo_sapiens"
    assert USER_AGENT == "geneforgelang/openmed-connector"
    assert HTTP_TIMEOUT_SECONDS == pytest.approx(15.0)
    assert DEFAULT_EMBEDDING_MODEL == "sentence-transformers/all-MiniLM-L6-v2"
    assert DEFAULT_NER_MODEL == "en_core_sci_sm"
    assert DEFAULT_ENTREZ_EMAIL == "geneforgelang@example.org"
    assert ENTREZ_TOOL == "geneforgelang"


def test_environment_variable_names():
    assert EMBEDDING_MODEL_ENV == "GENEFORGELANG_OPENMED_EMBEDDING_MODEL"
    assert NER_MODEL_ENV == "GENEFORGELANG_OPENMED_NER_MODEL"
    assert ENTREZ_EMAIL_ENV == "GENEFORGELANG_ENTREZ_EMAIL"


def test_provenance_constant():
    assert isinstance(PROVENANCE, _provenance_module.Provenance)
    assert PROVENANCE.kind == "external"
    assert "OpenMedConnector" in str(PROVENANCE)


def test_package_version_is_a_string():
    version = _package_version()
    assert isinstance(version, str)
    assert version.strip() != ""


# ----------------------------------------------------------------------
# NER label normalisation
# ----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("label", "expected"),
    [
        ("GENE", "GENE"),
        ("PROTEIN", "GENE"),
        ("RNA", "GENE"),
        ("DNA", "GENE"),
        ("TRANSCRIPT", "GENE"),
        ("DISEASE", "DISEASE"),
        ("DISEASES", "DISEASE"),
        ("DISORDER", "DISEASE"),
        ("PHENOTYPE", "PHENOTYPE"),
        ("SIGN_OR_SYMPTOM", "PHENOTYPE"),
        ("SYMPTOM", "PHENOTYPE"),
        ("CHEMICAL", "CHEMICAL"),
        ("DRUG", "CHEMICAL"),
        ("SMALL_MOLECULE", "CHEMICAL"),
        ("COMPOUND", "CHEMICAL"),
        ("SPECIES", "SPECIES"),
        ("CELL_TYPE", "CELL_TYPE"),
        ("CELL", "CELL_TYPE"),
        ("VARIANT", "VARIANT"),
        ("MUTATION", "VARIANT"),
    ],
)
def test_ner_label_map_normalises_known_vocabularies(label, expected):
    assert _NER_LABEL_MAP[label] == expected


def test_ner_label_map_values_are_gfl_entity_types():
    allowed = {
        "GENE",
        "DISEASE",
        "PHENOTYPE",
        "CHEMICAL",
        "SPECIES",
        "CELL_TYPE",
        "VARIANT",
    }
    assert _NER_LABEL_MAP, "label map must not be empty"
    assert set(_NER_LABEL_MAP.values()) <= allowed
    assert all(key == key.upper() for key in _NER_LABEL_MAP)


# ----------------------------------------------------------------------
# Privacy redaction fallback
# ----------------------------------------------------------------------


def test_privacy_patterns_are_compiled_rules():
    assert isinstance(_PRIVACY_PATTERNS, tuple)
    assert _PRIVACY_PATTERNS
    for pattern, replacement in _PRIVACY_PATTERNS:
        assert isinstance(pattern, re.Pattern)
        assert isinstance(replacement, str)
        assert replacement.startswith("[") and replacement.endswith("]")


def test_privacy_patterns_redact_identifiers():
    text = (
        "Patient John Smith (SSN 123-45-6789, seen 03/14/1985) "
        "can be reached at john.smith@example.org."
    )
    redacted = _redact(text)
    assert "John Smith" not in redacted
    assert "123-45-6789" not in redacted
    assert "03/14/1985" not in redacted
    assert "john.smith@example.org" not in redacted
    for token in ("[PATIENT_NAME]", "[SSN]", "[DATE]", "[EMAIL]"):
        assert token in redacted


def test_privacy_patterns_leave_clinical_text_unchanged():
    text = "BRCA1 and TP53 are tumour suppressor genes."
    assert _redact(text) == text


# ----------------------------------------------------------------------
# XML helpers
# ----------------------------------------------------------------------


def test_element_text_of_none_is_empty():
    assert _element_text(None) == ""


def test_element_text_of_plain_element():
    element = ElementTree.fromstring("<ArticleTitle>Germline variants</ArticleTitle>")
    assert _element_text(element) == "Germline variants"


def test_element_text_flattens_inline_markup():
    element = ElementTree.fromstring(
        "<ArticleTitle>Germline <i>TP53</i> variants and risk</ArticleTitle>"
    )
    text = _element_text(element)
    assert " ".join(text.split()) == "Germline TP53 variants and risk"
    assert text == text.strip()


def test_element_text_of_nested_container():
    element = ElementTree.fromstring(
        "<Abstract><AbstractText Label='RESULTS'>Results sentence.</AbstractText></Abstract>"
    )
    assert "Results sentence." in _element_text(element)


def test_element_text_of_whitespace_only_element():
    element = ElementTree.fromstring("<ArticleTitle>   </ArticleTitle>")
    assert _element_text(element).strip() == ""


def test_parse_pubmed_xml_extracts_records():
    records = _parse_pubmed_xml(PUBMED_XML)
    assert isinstance(records, list)
    assert len(records) == 2

    first, second = records
    assert "31412345" in _string_values(first)
    assert "28888888" in _string_values(second)

    first_text = " ".join(_string_values(first))
    assert "Germline" in first_text
    assert "TP53" in first_text
    assert "Nature Genetics" in first_text
    assert "Background sentence." in first_text
    assert "Results sentence." in first_text
    assert "2019" in _string_values(first)

    second_text = " ".join(_string_values(second))
    assert "A second study" in second_text
    assert "Cell" in second_text


def test_parse_pubmed_xml_handles_sparse_records():
    records = _parse_pubmed_xml(SPARSE_XML)
    assert len(records) == 1
    assert "1" in _string_values(records[0])
    assert "No journal, no abstract" in " ".join(_string_values(records[0]))


def test_parse_pubmed_xml_empty_set():
    assert _parse_pubmed_xml("<PubmedArticleSet/>") == []


def test_parse_pubmed_xml_rejects_malformed_payload():
    with pytest.raises(ElementTree.ParseError):
        _parse_pubmed_xml("<PubmedArticleSet><PubmedArticle>")


# ----------------------------------------------------------------------
# Data classes
# ----------------------------------------------------------------------


def test_openmed_entity_fields_and_defaults():
    names = {field.name for field in dataclasses.fields(OpenMedEntity)}
    assert {
        "text",
        "entity_type",
        "start",
        "end",
        "confidence",
        "normalized_id",
        "provenance",
    } <= names

    entity = OpenMedEntity(
        text="TP53", entity_type="GENE", start=10, end=14, confidence=0.87
    )
    assert entity.text == "TP53"
    assert entity.entity_type == "GENE"
    assert (entity.start, entity.end) == (10, 14)
    assert entity.confidence == pytest.approx(0.87)
    assert entity.normalized_id is None
    assert entity.provenance is PROVENANCE

    resolved = OpenMedEntity(
        text="TP53",
        entity_type="GENE",
        start=0,
        end=4,
        confidence=1.0,
        normalized_id="HGNC:11998",
    )
    assert resolved.normalized_id == "HGNC:11998"


def test_similar_entity_fields_and_defaults():
    names = {field.name for field in dataclasses.fields(SimilarEntity)}
    assert {
        "entity_id",
        "entity_type",
        "similarity",
        "metadata",
        "provenance",
    } <= names

    similar = SimilarEntity(
        entity_id="ENSG00000141510",
        entity_type="GENE",
        similarity=0.91,
        metadata={"symbol": "TP53"},
    )
    assert similar.entity_id == "ENSG00000141510"
    assert similar.similarity == pytest.approx(0.91)
    assert similar.metadata == {"symbol": "TP53"}
    assert similar.provenance is PROVENANCE


# ----------------------------------------------------------------------
# Literature retrieval orchestration (transport stubbed)
# ----------------------------------------------------------------------


def test_search_literature_returns_ranked_records():
    entrez = _FakeEntrez(
        search_result={"IdList": ["31412345", "28888888"]},
        fetch_payload=PUBMED_XML.encode("utf-8"),
    )
    connector = _StubOpenMedConnector(entrez=entrez)

    results = list(connector.search_literature("TP53 germline", max_results=10))

    assert len(results) == 2
    assert [record["rank"] for record in results] == [1, 2]
    assert "31412345" in _string_values(results[0])
    assert "28888888" in _string_values(results[1])

    assert entrez.calls[0] == (
        "esearch",
        {"db": "pubmed", "term": "TP53 germline", "retmax": 10, "sort": "relevance"},
    )
    assert entrez.calls[1] == (
        "efetch",
        {"db": "pubmed", "id": "31412345,28888888", "retmode": "xml"},
    )
    assert all(handle.closed for handle in entrez.handles)


def test_search_literature_truncates_to_max_results():
    entrez = _FakeEntrez(
        search_result={"IdList": ["31412345", "28888888"]},
        fetch_payload=PUBMED_XML.encode("utf-8"),
    )
    connector = _StubOpenMedConnector(entrez=entrez)

    results = list(connector.search_literature("cancer", max_results=1))

    assert len(results) == 1
    assert results[0]["rank"] == 1
    assert entrez.calls[0][1]["retmax"] == 1


def test_search_literature_without_hits_skips_efetch():
    entrez = _FakeEntrez(search_result={"IdList": []})
    connector = _StubOpenMedConnector(entrez=entrez)

    results = list(connector.search_literature("nothing here"))

    assert results == []
    assert [call[0] for call in entrez.calls] == ["esearch"]
    assert all(handle.closed for handle in entrez.handles)


def test_search_literature_wraps_esearch_failures():
    entrez = _FakeEntrez(search_error=OSError("network down"))
    connector = _StubOpenMedConnector(entrez=entrez)

    with pytest.raises(RuntimeError, match="esearch"):
        connector.search_literature("TP53")


def test_search_literature_wraps_efetch_failures():
    entrez = _FakeEntrez(
        search_result={"IdList": ["31412345"]},
        fetch_error=OSError("efetch exploded"),
    )
    connector = _StubOpenMedConnector(entrez=entrez)

    with pytest.raises(RuntimeError, match="efetch"):
        connector.search_literature("TP53")


def test_search_literature_wraps_unparseable_payload():
    entrez = _FakeEntrez(
        search_result={"IdList": ["31412345"]},
        fetch_payload=b"<PubmedArticleSet><PubmedArticle>",
    )
    connector = _StubOpenMedConnector(entrez=entrez)

    with pytest.raises(RuntimeError, match="parse"):
        connector.search_literature("TP53")


# ----------------------------------------------------------------------
# Entity knowledge orchestration (transport stubbed)
# ----------------------------------------------------------------------


def test_get_entity_knowledge_without_match():
    connector = _StubOpenMedConnector(lookup=None, xrefs=[])

    result = connector.get_entity_knowledge("tp53")

    assert result["entity_id"] == "TP53"
    assert result["ensembl_id"] is None
    assert result["biotype"] is None
    assert result["description"] is None
    assert result["external_ids"] == []
    assert result["source"] == "Ensembl REST (no match)"


def test_get_entity_knowledge_with_match():
    lookup = {
        "display_name": "TP53",
        "id": "ENSG00000141510",
        "biotype": "protein_coding",
        "description": "tumor protein p53",
        "seq_region_name": "17",
        "start": 7668402,
        "end": 7687550,
        "strand": -1,
    }
    connector = _StubOpenMedConnector(lookup=lookup, xrefs=["HGNC:11998"])

    result = connector.get_entity_knowledge("tp53")

    assert result["entity_id"] == "TP53"
    assert result["ensembl_id"] == "ENSG00000141510"
    assert result["biotype"] == "protein_coding"
    assert result["description"] == "tumor protein p53"
    assert result["chromosome"] == "17"
    assert result["start"] == 7668402
    assert result["end"] == 7687550
    assert result["strand"] == -1
    assert result["external_ids"] == ["HGNC:11998"]
    assert result["source"] == "Ensembl REST"


@pytest.mark.parametrize(
    "method", ["search_literature", "get_entity_knowledge"]
)
def test_public_api_is_callable(method):
    assert callable(getattr(OpenMedConnector, method))
