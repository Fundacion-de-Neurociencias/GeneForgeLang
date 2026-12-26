#!/usr/bin/env python3
"""Unit tests for ``geneforgelang.utils.bio_data`` (``BioDataAccess``).

The tests exercise the *real* parsing / error-handling logic of
``BioDataAccess``.  Only the network-facing ``bioservices.UniProt`` client is
replaced by an offline stub, so the code under test (result normalisation,
row parsing, error wrapping) runs for real.
"""

from __future__ import annotations

import importlib
import importlib.util
import sys
import types
from pathlib import Path

import pytest


# ---------------------------------------------------------------------------
# Import helpers (make the module importable even without network packages)
# ---------------------------------------------------------------------------

def _ensure_bioservices_available() -> None:
    """Ensure ``bioservices`` is importable, installing an offline stub if not."""
    try:
        import bioservices  # noqa: F401
        return
    except Exception:  # pragma: no cover - depends on environment
        pass

    stub = types.ModuleType("bioservices")

    class UniProt:  # pragma: no cover - offline placeholder only
        def __init__(self, *args, **kwargs):
            pass

        def retrieve(self, *args, **kwargs):
            raise RuntimeError("bioservices offline stub")

        def search(self, *args, **kwargs):
            raise RuntimeError("bioservices offline stub")

    stub.UniProt = UniProt
    sys.modules["bioservices"] = stub


def _candidate_paths():
    here = Path(__file__).resolve()
    for parent in [here.parent, *here.parents]:
        for rel in (
            "src/geneforgelang/utils/bio_data.py",
            "geneforgelang/utils/bio_data.py",
        ):
            candidate = parent / rel
            if candidate.is_file():
                yield candidate


def _load_by_path(path: Path):
    spec = importlib.util.spec_from_file_location(
        "geneforgelang.utils.bio_data", str(path)
    )
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _load_bio_data_module():
    _ensure_bioservices_available()

    # 1) normal package import
    try:
        return importlib.import_module("geneforgelang.utils.bio_data")
    except Exception:
        pass

    # 2) src-layout import
    for candidate in _candidate_paths():
        src = candidate.parents[2] if candidate.name == "bio_data.py" else None
        if src is not None and src.is_dir() and str(src) not in sys.path:
            sys.path.insert(0, str(src))
    try:
        return importlib.import_module("geneforgelang.utils.bio_data")
    except Exception:
        pass

    # 3) direct file load
    for candidate in _candidate_paths():
        try:
            return _load_by_path(candidate)
        except Exception:
            continue

    return None


_module = _load_bio_data_module()

if _module is None:  # pragma: no cover - depends on environment
    pytest.skip(
        "geneforgelang.utils.bio_data could not be imported",
        allow_module_level=True,
)

BioDataAccess = _module.BioDataAccess


# ---------------------------------------------------------------------------
# Offline stand-in for bioservices.UniProt
# ---------------------------------------------------------------------------

class FakeUniProt:
    """Records calls and returns canned payloads or raises canned errors."""

    def __init__(
        self,
        retrieve_result="",
        search_result="",
        retrieve_error=None,
        search_error=None,
    ):
        self.retrieve_result = retrieve_result
        self.search_result = search_result
        self.retrieve_error = retrieve_error
        self.search_error = search_error
        self.retrieve_calls = []
        self.search_calls = []

    def retrieve(self, uniprot_id, frmt=None, **kwargs):
        self.retrieve_calls.append(
            {"id": uniprot_id, "frmt": frmt, "kwargs": kwargs}
        )
        if self.retrieve_error is not None:
            raise self.retrieve_error
        return self.retrieve_result

    def search(self, query, columns=None, limit=None, **kwargs):
        self.search_calls.append(
            {"query": query, "columns": columns, "limit": limit, "kwargs": kwargs}
        )
        if self.search_error is not None:
            raise self.search_error
        return self.search_result


@pytest.fixture
def access_factory(monkeypatch):
    """Build a real ``BioDataAccess`` wired to a ``FakeUniProt`` client."""

    def _factory(**kwargs):
        fake = FakeUniProt(**kwargs)
        monkeypatch.setattr(_module, "UniProt", lambda *a, **k: fake)
        instance = BioDataAccess()
        return instance, fake

    return _factory


# ---------------------------------------------------------------------------
# Construction
# ---------------------------------------------------------------------------

def test_constructor_uses_module_level_uniprot(monkeypatch):
    sentinel = object()
    monkeypatch.setattr(_module, "UniProt", lambda *a, **k: sentinel)
    access = BioDataAccess()
    assert access.uniprot is sentinel


# ---------------------------------------------------------------------------
# get_protein_info
# ---------------------------------------------------------------------------

def test_get_protein_info_success_payload(access_factory):
    payload = "<entry><id>P0DP23</id></entry>"
    access, fake = access_factory(retrieve_result=payload)

    result = access.get_protein_info("P0DP23")

    assert result == {
        "status": "success",
        "uniprot_id": "P0DP23",
        "data_length": len(payload),
    }
    assert fake.retrieve_calls == [
        {"id": "P0DP23", "frmt": "xml", "kwargs": {}}
    ]


def test_get_protein_info_empty_payload_is_success(access_factory):
    access, fake = access_factory(retrieve_result="")

    result = access.get_protein_info("P12345")

    assert result == {"status": "success", "uniprot_id": "P12345", "data_length": 0}
    assert len(fake.retrieve_calls) == 1


def test_get_protein_info_data_length_counts_characters(access_factory):
    payload = "é" * 10
    access, _ = access_factory(retrieve_result=payload)

    result = access.get_protein_info("Q1")

    assert result["data_length"] == 10
    assert result["status"] == "success"


def test_get_protein_info_wraps_service_error(access_factory):
    access, fake = access_factory(retrieve_error=RuntimeError("boom"))

    result = access.get_protein_info("P0DP23")

    assert result == {"status": "error", "message": "boom"}
    assert fake.retrieve_calls == [
        {"id": "P0DP23", "frmt": "xml", "kwargs": {}}
    ]


def test_get_protein_info_error_without_message(access_factory):
    access, _ = access_factory(retrieve_error=ValueError())

    result = access.get_protein_info("P0DP23")

    assert result["status"] == "error"
    assert result["message"] == ""


def test_get_protein_info_catches_non_runtime_errors(access_factory):
    access, _ = access_factory(retrieve_error=TypeError("bad payload"))

    result = access.get_protein_info("P0DP23")

    assert result == {"status": "error", "message": "bad payload"}


# ---------------------------------------------------------------------------
# search_uniprot
# ---------------------------------------------------------------------------

def test_search_uniprot_parses_tab_separated_rows(access_factory):
    results = (
        "ID\tEntry Name\tProtein Names\n"
        "P0DP23\tTP53_HUMAN\tCellular tumor antigen p53\n"
        "Q9Y2U3\tABC_HUMAN\tSomething else"
    )
    access, _ = access_factory(search_result=results)

    parsed = access.search_uniprot("gene:TP53 human")

    assert parsed == [
        {
            "id": "P0DP23",
            "entry_name": "TP53_HUMAN",
            "protein_names": "Cellular tumor antigen p53",
        },
        {
            "id": "Q9Y2U3",
            "entry_name": "ABC_HUMAN",
            "protein_names": "Something else",
        },
    ]
    assert isinstance(parsed, list)


def test_search_uniprot_normalises_header_names(access_factory):
    results = "  ID \tEntry Name\tPROTEIN NAMES\nA1\tX\tY\n"
    access, _ = access_factory(search_result=results)

    parsed = access.search_uniprot("q")

    assert parsed == [{"id": "A1", "entry_name": "X", "protein_names": "Y"}]


def test_search_uniprot_default_arguments(access_factory):
    access, fake = access_factory(search_result="ID\n")

    access.search_uniprot("gene:TP53 human")

    assert fake.search_calls == [
        {"query": "gene:TP53 human", "columns": None, "limit": 10, "kwargs": {}}
    ]


def test_search_uniprot_forwards_columns_and_limit(access_factory):
    access, fake = access_factory(search_result="ID\n")

    access.search_uniprot("gene:TP53", columns="id,entry name", limit=3)

    assert fake.search_calls == [
        {
            "query": "gene:TP53",
            "columns": "id,entry name",
            "limit": 3,
            "kwargs": {},
        }
    ]


def test_search_uniprot_zero_limit_is_forwarded(access_factory):
    access, fake = access_factory(search_result="ID\n")

    access.search_uniprot("q", limit=0)

    assert fake.search_calls[0]["limit"] == 0


def test_search_uniprot_empty_result_returns_empty_list(access_factory):
    access, _ = access_factory(search_result="")

    assert access.search_uniprot("nothing") == []


def test_search_uniprot_whitespace_only_result_returns_empty_list(access_factory):
    access, _ = access_factory(search_result="   \n  \n")

    assert access.search_uniprot("nothing") == []


def test_search_uniprot_header_only_returns_empty_list(access_factory):
    access, _ = access_factory(search_result="ID\tEntry Name\n")

    assert access.search_uniprot("nothing") == []


def test_search_uniprot_skips_rows_with_wrong_column_count(access_factory):
    results = "ID\tEntry Name\nP1\tA\tB\nP2\tB\n"
    access, _ = access_factory(search_result=results)

    parsed = access.search_uniprot("q")

    assert parsed == [{"id": "P2", "entry_name": "B"}]


def test_search_uniprot_preserves_empty_field_values(access_factory):
    results = "ID\tName\n\tX\n"
    access, _ = access_factory(search_result=results)

    parsed = access.search_uniprot("q")

    assert parsed == [{"id": "", "name": "X"}]


def test_search_uniprot_duplicate_header_keeps_last_value(access_factory):
    results = "ID\tID\nA\tB\n"
    access, _ = access_factory(search_result=results)

    parsed = access.search_uniprot("q")

    assert parsed == [{"id": "B"}]


def test_search_uniprot_wraps_service_error(access_factory):
    access, fake = access_factory(search_error=RuntimeError("service down"))

    result = access.search_uniprot("gene:TP53 human")

    assert result == {"status": "error", "message": "service down"}
    assert fake.search_calls == [
        {"query": "gene:TP53 human", "columns": None, "limit": 10, "kwargs": {}}
    ]


def test_search_uniprot_error_without_message(access_factory):
    access, _ = access_factory(search_error=RuntimeError())

    result = access.search_uniprot("q")

    assert result["status"] == "error"
    assert result["message"] == ""


def test_search_uniprot_returns_list_on_success_and_dict_on_error(access_factory):
    ok_access, _ = access_factory(search_result="ID\nA1\n")
    err_access, _ = access_factory(search_error=RuntimeError("boom"))

    assert isinstance(ok_access.search_uniprot("q"), list)
    assert isinstance(err_access.search_uniprot("q"), dict)


def test_get_protein_info_and_search_are_independent(access_factory):
    access, fake = access_factory(
        retrieve_result="abc",
        search_result="ID\nA1\n",
        search_error=RuntimeError("boom"),
    )

    info = access.get_protein_info("P1")
    search = access.search_uniprot("q")

    assert info == {"status": "success", "uniprot_id": "P1", "data_length": 3}
    assert search == {"status": "error", "message": "boom"}
    assert len(fake.retrieve_calls) == 1
    assert len(fake.search_calls) == 1
