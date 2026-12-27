#!/usr/bin/env python3
"""Unit tests for geneforgelang.utils.bio_data_access.BioDataAccess.

The tests exercise the real parsing / error-handling logic of ``BioDataAccess``.
Only the external UniProt web-service client is replaced with a lightweight
stub, so all logic under test (result parsing, header normalisation, row
filtering, exception handling) runs for real.
"""

import sys
import types

import pytest

# ---------------------------------------------------------------------------
# Make sure the module under test can be imported even if `bioservices` is not
# installed in the environment.  Only the third-party dependency is stubbed.
# ---------------------------------------------------------------------------
try:  # pragma: no cover - depends on environment
    import bioservices  # noqa: F401
except ImportError:  # pragma: no cover - depends on environment
    _stub = types.ModuleType("bioservices")

    class _StubUniProt:  # minimal placeholder, never used by the tests
        def __init__(self, *args, **kwargs):
            pass

    _stub.UniProt = _StubUniProt
    sys.modules["bioservices"] = _stub

from geneforgelang.utils import bio_data_access as bda  # noqa: E402
from geneforgelang.utils.bio_data_access import BioDataAccess  # noqa: E402


# ---------------------------------------------------------------------------
# Test doubles for the external service only
# ---------------------------------------------------------------------------
class FakeUniProt:
    """Records calls and returns canned payloads (no network involved)."""

    def __init__(
        self,
        retrieve_result="",
        search_result="",
        retrieve_exc=None,
        search_exc=None,
    ):
        self.retrieve_result = retrieve_result
        self.search_result = search_result
        self.retrieve_exc = retrieve_exc
        self.search_exc = search_exc
        self.retrieve_calls = []
        self.search_calls = []

    def retrieve(self, uniprot_id, frmt=None, **kwargs):
        self.retrieve_calls.append(
            {"uniprot_id": uniprot_id, "frmt": frmt, "kwargs": kwargs}
        )
        if self.retrieve_exc is not None:
            raise self.retrieve_exc
        return self.retrieve_result

    def search(self, query, columns=None, limit=None, **kwargs):
        self.search_calls.append(
            {"query": query, "columns": columns, "limit": limit, "kwargs": kwargs}
        )
        if self.search_exc is not None:
            raise self.search_exc
        return self.search_result


@pytest.fixture
def bio(monkeypatch):
    """A BioDataAccess instance wired to a FakeUniProt service."""

    class _NoopUniProt:
        def __init__(self, *args, **kwargs):
            pass

    monkeypatch.setattr(bda, "UniProt", _NoopUniProt)
    instance = BioDataAccess()
    instance.uniprot = FakeUniProt()
    return instance


# ---------------------------------------------------------------------------
# Construction
# ---------------------------------------------------------------------------
def test_biodataaccess_exposes_uniprot_client(monkeypatch):
    class _Marker:
        def __init__(self, *args, **kwargs):
            self.created = True

    monkeypatch.setattr(bda, "UniProt", _Marker)
    instance = BioDataAccess()
    assert isinstance(instance.uniprot, _Marker)
    assert instance.uniprot.created is True


# ---------------------------------------------------------------------------
# get_protein_info
# ---------------------------------------------------------------------------
def test_get_protein_info_success_shape(bio):
    payload = "<html><body>entry</body></html>"
    bio.uniprot = FakeUniProt(retrieve_result=payload)

    result = bio.get_protein_info("P0DP23")

    assert result == {
        "status": "success",
        "uniprot_id": "P0DP23",
        "data_length": len(payload),
    }


def test_get_protein_info_requests_xml_format(bio):
    bio.uniprot = FakeUniProt(retrieve_result="x")

    bio.get_protein_info("P12345")

    assert bio.uniprot.retrieve_calls == [
        {"uniprot_id": "P12345", "frmt": "xml", "kwargs": {}}
    ]


def test_get_protein_info_empty_payload_has_zero_length(bio):
    bio.uniprot = FakeUniProt(retrieve_result="")

    result = bio.get_protein_info("P0DP23")

    assert result["status"] == "success"
    assert result["data_length"] == 0


def test_get_protein_info_returns_error_dict_on_exception(bio):
    bio.uniprot = FakeUniProt(retrieve_exc=RuntimeError("service down"))

    result = bio.get_protein_info("P0DP23")

    assert result == {"status": "error", "message": "service down"}


def test_get_protein_info_handles_non_string_payload(bio):
    # len(None) raises TypeError internally -> must be converted to error dict
    bio.uniprot = FakeUniProt(retrieve_result=None)

    result = bio.get_protein_info("P0DP23")

    assert result["status"] == "error"
    assert "NoneType" in result["message"]


# ---------------------------------------------------------------------------
# search_uniprot - happy paths
# ---------------------------------------------------------------------------
def test_search_uniprot_parses_tab_separated_results(bio):
    bio.uniprot = FakeUniProt(
        search_result="Entry\tGene Names\nP0DP23\tTP53\nQ9Y6K9\tBRCA1\n"
    )

    results = bio.search_uniprot("gene:TP53 human")

    assert results == [
        {"entry": "P0DP23", "gene_names": "TP53"},
        {"entry": "Q9Y6K9", "gene_names": "BRCA1"},
    ]


def test_search_uniprot_normalises_header_names(bio):
    bio.uniprot = FakeUniProt(
        search_result="Entry Name\tProtein Names\tOrganism\nTP53_HUMAN\tCell division control protein 4 homolog\tHomo sapiens\n"
    )

    results = bio.search_uniprot("gene:TP53")

    assert len(results) == 1
    row = results[0]
    assert row["entry_name"] == "TP53_HUMAN"
    assert row["protein_names"] == "Cell division control protein 4 homolog"
    assert row["organism"] == "Homo sapiens"


def test_search_uniprot_skips_rows_with_wrong_column_count(bio):
    bio.uniprot = FakeUniProt(
        search_result="Entry\tGene\nP1\tTP53\nP2\nP3\tBRCA1\textra\nP4\tMDM2\n"
    )

    results = bio.search_uniprot("query")

    assert results == [
        {"entry": "P1", "gene": "TP53"},
        {"entry": "P4", "gene": "MDM2"},
    ]


def test_search_uniprot_header_only_returns_empty_list(bio):
    bio.uniprot = FakeUniProt(search_result="Entry\tGene Names\n")

    assert bio.search_uniprot("query") == []


def test_search_uniprot_empty_string_returns_empty_list(bio):
    bio.uniprot = FakeUniProt(search_result="")

    assert bio.search_uniprot("query") == []


def test_search_uniprot_none_result_returns_empty_list(bio):
    bio.uniprot = FakeUniProt(search_result=None)

    assert bio.search_uniprot("query") == []


def test_search_uniprot_whitespace_only_returns_empty_list(bio):
    bio.uniprot = FakeUniProt(search_result="   \n  \n")

    assert bio.search_uniprot("query") == []


def test_search_uniprot_forwards_query_columns_and_limit(bio):
    bio.uniprot = FakeUniProt(search_result="Entry\n")

    bio.search_uniprot(
        query="gene:TP53 human", columns="id,entry name", limit=5
    )

    assert bio.uniprot.search_calls == [
        {
            "query": "gene:TP53 human",
            "columns": "id,entry name",
            "limit": 5,
            "kwargs": {},
        }
    ]


def test_search_uniprot_default_limit_is_ten(bio):
    bio.uniprot = FakeUniProt(search_result="Entry\n")

    bio.search_uniprot("gene:TP53")

    assert bio.uniprot.search_calls[0]["limit"] == 10
    assert bio.uniprot.search_calls[0]["columns"] is None


def test_search_uniprot_returns_list_of_dicts(bio):
    bio.uniprot = FakeUniProt(search_result="Entry\tGene\nP1\tTP53\n")

    results = bio.search_uniprot("query")

    assert isinstance(results, list)
    assert all(isinstance(row, dict) for row in results)


def test_search_uniprot_handles_crlf_line_endings(bio):
    bio.uniprot = FakeUniProt(search_result="Entry\tGene\r\nP1\tTP53\r\n")

    results = bio.search_uniprot("query")

    assert len(results) == 1
    assert results[0]["entry"] == "P1"
    assert results[0]["gene"].startswith("TP53")


# ---------------------------------------------------------------------------
# search_uniprot - error paths
# ---------------------------------------------------------------------------
def test_search_uniprot_returns_error_dict_on_exception(bio):
    bio.uniprot = FakeUniProt(search_exc=RuntimeError("rate limited"))

    result = bio.search_uniprot("gene:TP53")

    assert result == {"status": "error", "message": "rate limited"}


def test_search_uniprot_error_dict_has_only_status_and_message(bio):
    bio.uniprot = FakeUniProt(search_exc=ValueError("bad query"))

    result = bio.search_uniprot("bad")

    assert set(result.keys()) == {"status", "message"}
    assert result["status"] == "error"


def test_search_uniprot_error_is_not_a_list(bio):
    bio.uniprot = FakeUniProt(search_exc=RuntimeError("boom"))

    result = bio.search_uniprot("query")

    assert not isinstance(result, list)
