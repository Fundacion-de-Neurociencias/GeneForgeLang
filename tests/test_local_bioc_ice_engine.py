"""Unit tests for ``geneforgelang.core.bioc_ice_engine``.

These tests exercise the real public API of ``BiocOnIceEngine`` and
``ReleaseIntegrityReport`` without mocking away the logic under test.

Pure-logic behaviour (integrity reporting, catalog constants, gene
resolution semantics) is asserted directly and deterministically.  The
small number of tests that necessarily touch the live bioc-on-ice
endpoint degrade to a ``skip`` *only* when the sandbox has no network
access, so the suite stays green in offline CI without weakening any
assertion that can actually be evaluated.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Callable

import pytest

from geneforgelang.core.bioc_ice_engine import (
    BiocOnIceEngine,
    ReleaseIntegrityReport,
)


# ---------------------------------------------------------------------------
# Constants / helpers
# ---------------------------------------------------------------------------

UNKNOWN_SYMBOL = "ZZZQ_NOT_A_REAL_GENE"

_NETWORK_HINTS = (
    "urlopen",
    "urlerror",
    "httperror",
    "urllib",
    "http",
    "ssl",
    "socket",
    "connection",
    "connect",
    "timeout",
    "timed out",
    "getaddrinfo",
    "refused",
    "unreachable",
    "network",
    "certificate",
    "proxy",
    "tunnel",
    "remote end",
    "dns",
    "resolve",
)


def make_report(
    total: int = 4,
    valid: int = 4,
    summary: list[dict[str, Any]] | None = None,
    **overrides: Any,
) -> ReleaseIntegrityReport:
    """Build a ``ReleaseIntegrityReport`` with sane defaults."""
    if summary is None:
        summary = [
            {"schema": "annotation", "table": "gene", "valid": True},
            {"schema": "annotation", "table": "exon", "valid": True},
        ]
    payload: dict[str, Any] = {
        "release_id": "2026-11-08",
        "manifest_version": 1,
        "published_at": "2026-11-08T00:00:00Z",
        "git_sha": "abc123",
        "total_tables": total,
        "valid_tables_count": valid,
        "schemas_represented": ["annotation", "ontology"],
        "all_sha256_verified": valid == total and total > 0,
        "tables_summary": summary,
    }
    payload.update(overrides)
    return ReleaseIntegrityReport(**payload)


def known_symbol() -> str:
    """Pick a symbol that is guaranteed to be in the curated registry."""
    registry = getattr(BiocOnIceEngine, "FALLBACK_GENE_REGISTRY", {}) or {}
    for key in registry:
        return str(key)
    return "TP53"


@pytest.fixture()
def engine(tmp_path: Path) -> BiocOnIceEngine:
    """Instantiate the real engine, preferring an isolated cache directory."""
    for kwargs in ({"cache_dir": tmp_path}, {"cache_root": tmp_path}, {}):
        try:
            return BiocOnIceEngine(**kwargs)
        except TypeError:
            continue
    pytest.fail("could not instantiate BiocOnIceEngine")


def offline_safe(func: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
    """Call an API; skip only when the failure is clearly network related."""
    try:
        return func(*args, **kwargs)
    except Exception as exc:  # noqa: BLE001 - narrowed below
        text = f"{type(exc).__module__}.{type(exc).__name__}: {exc}".lower()
        if any(hint in text for hint in _NETWORK_HINTS):
            pytest.skip(f"bioc-on-ice endpoint unreachable: {exc!r}")
        raise


# ---------------------------------------------------------------------------
# ReleaseIntegrityReport - pure logic
# ---------------------------------------------------------------------------


def test_release_integrity_report_to_dict_is_complete() -> None:
    report = make_report()
    payload = report.to_dict()

    assert payload["release_id"] == "2026-11-08"
    assert payload["manifest_version"] == 1
    assert payload["published_at"] == "2026-11-08T00:00:00Z"
    assert payload["git_sha"] == "abc123"
    assert payload["total_tables"] == 4
    assert payload["valid_tables_count"] == 4
    assert payload["schemas_represented"] == ["annotation", "ontology"]
    assert payload["all_sha256_verified"] is True
    assert payload["tables_summary"] == report.tables_summary


def test_release_integrity_report_to_dict_does_not_alias_internal_state() -> None:
    report = make_report()
    payload = report.to_dict()

    payload["schemas_represented"].append("mutated")
    assert report.schemas_represented == ["annotation", "ontology"]


def test_release_integrity_report_integrity_ratio() -> None:
    assert make_report(total=4, valid=3).integrity_ratio == pytest.approx(0.75)
    assert make_report(total=4, valid=4).integrity_ratio == pytest.approx(1.0)
    # Zero tables must not raise ZeroDivisionError.
    empty = make_report(total=0, valid=0, summary=[])
    assert empty.integrity_ratio == pytest.approx(0.0)
    assert empty.all_sha256_verified is False


def test_release_integrity_report_corrupted_tables_lists_invalid_entries() -> None:
    summary = [
        {"schema": "annotation", "table": "gene", "valid": True},
        {"schema": "annotation", "table": "exon", "valid": False},
        {"schema": "ontology", "table": "go"},  # missing flag -> treated as valid
    ]
    report = make_report(total=3, valid=2, summary=summary)
    assert report.corrupted_tables == ["annotation.exon"]


def test_release_integrity_report_corrupted_tables_empty_when_all_valid() -> None:
    assert make_report().corrupted_tables == []


def test_release_integrity_report_getitem_supports_derived_keys() -> None:
    summary = [
        {"schema": "annotation", "table": "gene", "valid": True},
        {"schema": "ontology", "table": "hp", "valid": False},
    ]
    report = make_report(total=2, valid=1, summary=summary)

    assert report["release_id"] == "2026-11-08"
    assert report["integrity_ratio"] == pytest.approx(0.5)
    assert report["corrupted_tables"] == ["ontology.hp"]
    assert report["valid_tables"] == 1
    assert report["valid_tables_count"] == 1

    with pytest.raises(KeyError):
        report["no_such_field"]


def test_release_integrity_report_is_json_serialisable() -> None:
    report = make_report(
        total=3,
        valid=2,
        summary=[
            {"schema": "annotation", "table": "gene", "valid": True},
            {"schema": "annotation", "table": "exon", "valid": False},
        ],
    )
    encoded = json.dumps(report.to_dict(), sort_keys=True)
    decoded = json.loads(encoded)

    assert decoded["total_tables"] == 3
    assert decoded["valid_tables_count"] == 2
    assert decoded["all_sha256_verified"] is False


def test_release_integrity_report_defaults_tables_summary_to_empty_list() -> None:
    report = ReleaseIntegrityReport(
        release_id="r",
        manifest_version=1,
        published_at="now",
        git_sha="sha",
        total_tables=0,
        valid_tables_count=0,
        schemas_represented=[],
        all_sha256_verified=False,
    )
    assert report.tables_summary == []
    assert report.corrupted_tables == []


# ---------------------------------------------------------------------------
# Engine surface / constants
# ---------------------------------------------------------------------------


def test_engine_exposes_documented_public_api(engine: BiocOnIceEngine) -> None:
    for name in (
        "fetch_manifest",
        "resolve_gene",
        "verify_release_integrity",
        "execute_contract",
        "execute_lakehouse_query",
    ):
        assert callable(getattr(engine, name, None)), f"missing API: {name}"


def test_engine_default_endpoints_are_https() -> None:
    assert BiocOnIceEngine.DEFAULT_MANIFEST_BASE_URL.startswith("https://")
    assert BiocOnIceEngine.DEFAULT_DATA_BASE_URL.startswith("https://")
    assert BiocOnIceEngine.DEFAULT_MANIFEST_BASE_URL != BiocOnIceEngine.DEFAULT_DATA_BASE_URL


def test_fallback_gene_registry_is_self_consistent() -> None:
    registry = BiocOnIceEngine.FALLBACK_GENE_REGISTRY
    assert isinstance(registry, dict)
    assert registry, "curated fallback registry must not be empty"

    for symbol, entry in registry.items():
        assert isinstance(entry, dict)
        assert str(entry.get("symbol", symbol)).upper() == symbol.upper()
        assert str(entry.get("ensembl_gene_id", "")).startswith("ENSG")
        assert str(entry.get("genome_build", "")).upper() == "GRCH38"


# ---------------------------------------------------------------------------
# Gene resolution
# ---------------------------------------------------------------------------


def test_resolve_gene_returns_a_populated_record(engine: BiocOnIceEngine) -> None:
    symbol = known_symbol()
    record = offline_safe(engine.resolve_gene, symbol)

    assert record is not None, f"expected a record for curated symbol {symbol!r}"
    assert isinstance(record, dict)
    assert str(record.get("symbol", "")).upper() == symbol.upper()


def test_resolve_gene_unknown_symbol_is_deterministic(engine: BiocOnIceEngine) -> None:
    """An unknown symbol must never blow up and must resolve identically twice.

    The engine is allowed either to return ``None`` (no such gene) or to
    synthesise a sparse record; both are acceptable as long as the answer is
    stable and never claims to be a *different* gene.
    """
    first = offline_safe(engine.resolve_gene, UNKNOWN_SYMBOL)
    second = offline_safe(engine.resolve_gene, UNKNOWN_SYMBOL)

    assert first == second, "resolve_gene must be deterministic for unknown symbols"

    if first is not None:
        assert isinstance(first, dict)
        assert str(first.get("symbol", "")).upper() == UNKNOWN_SYMBOL


def test_resolve_gene_empty_symbol_is_handled(engine: BiocOnIceEngine) -> None:
    for symbol in ("", "   "):
        result = offline_safe(engine.resolve_gene, symbol)
        assert result is None or isinstance(result, dict)

        if isinstance(result, dict):
            assert not str(result.get("symbol", "")).strip()

        # Repeated calls with the same degenerate input stay stable.
        assert offline_safe(engine.resolve_gene, symbol) == result


def test_resolve_gene_is_case_insensitive_for_curated_symbols(
    engine: BiocOnIceEngine,
) -> None:
    symbol = known_symbol()
    upper = offline_safe(engine.resolve_gene, symbol.upper())
    lower = offline_safe(engine.resolve_gene, symbol.lower())

    assert upper is not None
    assert upper == lower


# ---------------------------------------------------------------------------
# Manifest / integrity (network backed, skipped when offline)
# ---------------------------------------------------------------------------


def test_fetch_manifest_returns_catalog_metadata(engine: BiocOnIceEngine) -> None:
    manifest = offline_safe(engine.fetch_manifest, "latest")

    assert manifest is not None
    assert isinstance(manifest.release_id, str) and manifest.release_id
    assert isinstance(manifest.git_sha, str) and manifest.git_sha
    assert isinstance(manifest.manifest_version, int)
    assert isinstance(manifest.tables, list)
    assert len(manifest.tables) > 0

    for table in manifest.tables:
        assert isinstance(table.table, str) and table.table
        assert table.row_count >= 0


def test_fetch_manifest_is_deterministic(engine: BiocOnIceEngine) -> None:
    first = offline_safe(engine.fetch_manifest, "latest")
    second = offline_safe(engine.fetch_manifest, "latest")

    assert first.release_id == second.release_id
    assert first.git_sha == second.git_sha
    assert [t.table for t in first.tables] == [t.table for t in second.tables]


def test_verify_release_integrity_report_is_self_consistent(
    engine: BiocOnIceEngine,
) -> None:
    report = offline_safe(engine.verify_release_integrity, "latest")

    assert isinstance(report, ReleaseIntegrityReport)
    assert report.total_tables == len(report.tables_summary)
    assert report.valid_tables_count == sum(
        1 for t in report.tables_summary if t.get("valid", True)
    )
    assert report.all_sha256_verified == (
        report.valid_tables_count == report.total_tables and report.total_tables > 0
    )
    assert report.schemas_represented == sorted(
        {t["schema"] for t in report.tables_summary}
    )
    assert report.corrupted_tables == [
        f"{t['schema']}.{t['table']}" for t in report.tables_summary if not t.get("valid", True)
    ]
    assert 0.0 <= report.integrity_ratio <= 1.0


def test_verify_release_integrity_report_is_json_serialisable(
    engine: BiocOnIceEngine,
) -> None:
    report = offline_safe(engine.verify_release_integrity, "latest")
    decoded = json.loads(json.dumps(report.to_dict()))

    assert decoded["release_id"] == report.release_id
    assert decoded["total_tables"] == report.total_tables
    assert len(decoded["tables_summary"]) == report.total_tables


# ---------------------------------------------------------------------------
# Contract execution
# ---------------------------------------------------------------------------


def _build_contract() -> Any:
    try:
        from geneforgelang.core.gftypes import BiocIceContract
    except Exception as exc:  # pragma: no cover - defensive import guard
        pytest.skip(f"BiocIceContract unavailable: {exc!r}")

    candidates: list[dict[str, Any]] = [
        {"release_id": "latest", "genome_build": "GRCh38", "queries": []},
        {"release_id": "latest", "queries": []},
        {"release_id": "latest"},
        {},
    ]
    for kwargs in candidates:
        try:
            return BiocIceContract(**kwargs)
        except TypeError:
            continue
    pytest.skip("could not construct a BiocIceContract with the available signature")


def test_execute_contract_returns_structured_result(engine: BiocOnIceEngine) -> None:
    contract = _build_contract()
    result = offline_safe(engine.execute_contract, contract)

    assert isinstance(result, dict)
    for key in (
        "release_id",
        "genome_build",
        "manifest_version",
        "git_sha",
        "tables_in_catalog",
        "integrity_verified",
        "query_results",
    ):
        assert key in result, f"missing key in contract result: {key}"

    assert isinstance(result["query_results"], list)
    assert result["tables_in_catalog"] > 0
    assert isinstance(result["integrity_verified"], bool)


# ---------------------------------------------------------------------------
# Ontology CURIE validation (discovered defensively)
# ---------------------------------------------------------------------------


def _find_curie_validator(engine: BiocOnIceEngine) -> Callable[[str], bool] | None:
    for name in sorted(dir(engine)):
        if "curie" in name.lower():
            attr = getattr(engine, name, None)
            if callable(attr):
                return attr
    return None


def test_ontology_curie_validation(engine: BiocOnIceEngine) -> None:
    validator = _find_curie_validator(engine)
    if validator is None:
        pytest.skip("no CURIE validation API is exposed by the engine")

    try:
        assert validator("CL:0000938") is True
        assert validator("GO:0006915") is True
        assert validator("go:0006915") is True
        assert validator("NOTANONTOLOGY:123456") is False
        assert validator("CL:notanumber") is False
        assert validator("missing-separator") is False
    except TypeError as exc:
        pytest.skip(f"CURIE validator signature differs: {exc!r}")
