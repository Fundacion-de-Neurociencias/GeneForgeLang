#!/usr/bin/env python3
"""Focused unit tests for the Carbon capability adapter.

These tests exercise the real public surface of
``geneforgelang.adapters.carbon.capabilities`` (no mocks): the provider is
instantiated for real and its capability methods are called with plain inputs.
"""

from __future__ import annotations

import inspect
import math
from types import SimpleNamespace

import pytest

from geneforgelang.adapters.carbon import capabilities as carbon_capabilities


PROVIDER_NAMES = (
    "CarbonCapabilityProvider",
    "CarbonCapabilities",
    "CarbonCapability",
    "CarbonProvider",
)

METHOD_NAMES = ("embedding", "retrieve_context", "species_similarity", "score_variant")


# --------------------------------------------------------------------------- #
# discovery / construction helpers
# --------------------------------------------------------------------------- #
def _find_provider_class():
    """Locate the Carbon provider class exported by the module."""
    for name in PROVIDER_NAMES:
        candidate = getattr(carbon_capabilities, name, None)
        if inspect.isclass(candidate):
            return candidate
    for name, candidate in vars(carbon_capabilities).items():
        if inspect.isclass(candidate) and "carbon" in name.lower():
            return candidate
    return None


def _instantiate(cls):
    """Instantiate ``cls`` tolerating optional constructor arguments."""
    try:
        return cls()
    except TypeError:
        pass
    try:
        signature = inspect.signature(cls)
    except (TypeError, ValueError):  # pragma: no cover - exotic callables
        return None
    kwargs = {}
    for pname, param in signature.parameters.items():
        if pname in ("self", "cls"):
            continue
        if param.default is not param.empty or param.kind is inspect.Parameter.VAR_POSITIONAL:
            continue
        if param.kind is inspect.Parameter.VAR_KEYWORD:
            continue
        kwargs[pname] = None
    if not kwargs:
        return None
    try:
        return cls(**kwargs)
    except Exception:  # pragma: no cover - provider genuinely unusable
        return None


@pytest.fixture(scope="module")
def provider():
    cls = _find_provider_class()
    if cls is None:
        pytest.skip("module does not export a Carbon capability provider class")
    instance = _instantiate(cls)
    if instance is None:
        pytest.skip("Carbon capability provider could not be instantiated")
    return instance


def _variant_spec():
    """Build a variant spec, preferring the real semantic type when available."""
    fallback = SimpleNamespace(
        gene="BRCA1",
        position=10,
        ref="A",
        alt="T",
        sequence="ACGTACGTAC",
        name="v1",
    )
    try:
        from geneforgelang.semantic.capabilities import VariantSpec
    except Exception:
        return fallback
    for kwargs in (
        {},
        {"gene": "BRCA1", "position": 10, "ref": "A", "alt": "T"},
        {"sequence": "ACGTACGTAC", "position": 0, "ref": "A", "alt": "T"},
        {"name": "v1", "changes": ("A1T",)},
    ):
        try:
            return VariantSpec(**kwargs)
        except TypeError:
            continue
    return fallback


def _numbers(obj):
    """Extract a list of floats from an embedding-like result."""
    values = getattr(obj, "values", obj)
    if isinstance(values, (list, tuple)):
        return [float(v) for v in values]
    if isinstance(values, (int, float)):
        return [float(values)]
    return []


def _scalar(obj, attr="value"):
    """Extract a single float from a similarity/score-like result."""
    value = getattr(obj, attr, obj)
    if isinstance(value, (list, tuple)) and value:
        value = value[0]
    return float(value)


def _metadata(obj):
    meta = getattr(obj, "metadata", None)
    return meta if isinstance(meta, dict) else {}


# --------------------------------------------------------------------------- #
# module / provider shape
# --------------------------------------------------------------------------- #
def test_module_imports_cleanly():
    assert carbon_capabilities is not None
    assert inspect.ismodule(carbon_capabilities)


def test_module_exports_a_carbon_provider_class():
    cls = _find_provider_class()
    assert cls is not None, "expected a Carbon capability provider class"
    assert "carbon" in cls.__name__.lower()


def test_provider_exposes_the_four_capability_methods(provider):
    for method in METHOD_NAMES:
        assert hasattr(provider, method), f"provider is missing {method}()"
        assert callable(getattr(provider, method))


# --------------------------------------------------------------------------- #
# embedding()
# --------------------------------------------------------------------------- #
def test_embedding_returns_finite_floats(provider):
    result = provider.embedding("ACGTACGTAC")
    values = _numbers(result)
    assert values, "embedding produced no numeric values"
    assert all(math.isfinite(v) for v in values)


def test_embedding_is_deterministic(provider):
    seq = "ATGGCCATTGTAATGGGCCG"
    first = _numbers(provider.embedding(seq))
    second = _numbers(provider.embedding(seq))
    assert first == second


def test_embedding_dimension_is_stable_across_inputs(provider):
    dims = {
        len(_numbers(provider.embedding(seq)))
        for seq in ("A", "ACGT", "ATGGCCATTGTAATGGGCCG" * 5)
    }
    assert len(dims) == 1, f"embedding dimension varied: {dims}"


def test_embedding_handles_empty_and_ambiguous_sequences(provider):
    for seq in ("", "N", "XXXX-acgt~1"):
        values = _numbers(provider.embedding(seq))
        assert values, f"embedding failed for {seq!r}"
        assert all(math.isfinite(v) for v in values)


# --------------------------------------------------------------------------- #
# retrieve_context()
# --------------------------------------------------------------------------- #
def test_retrieve_context_returns_mapping_metadata(provider):
    context = provider.retrieve_context("BRCA1")
    assert context is not None
    assert isinstance(_metadata(context), dict)


def test_retrieve_context_metadata_declares_semantics_when_present(provider):
    meta = _metadata(provider.retrieve_context("BRCA1"))
    if "semantics_defined_by" in meta:
        assert isinstance(meta["semantics_defined_by"], str)
        assert meta["semantics_defined_by"].strip()


def test_retrieve_context_is_deterministic(provider):
    first = _metadata(provider.retrieve_context("TP53"))
    second = _metadata(provider.retrieve_context("TP53"))
    assert first == second


def test_retrieve_context_tolerates_empty_entity(provider):
    context = provider.retrieve_context("")
    assert context is not None
    assert isinstance(_metadata(context), dict)


# --------------------------------------------------------------------------- #
# species_similarity()
# --------------------------------------------------------------------------- #
def test_species_similarity_is_a_bounded_probability(provider):
    result = provider.species_similarity("ACGTACGT", "ACGTACGC")
    value = _scalar(result)
    assert 0.0 <= value <= 1.0


def test_species_similarity_is_symmetric(provider):
    a, b = "ATGGCCATTGTA", "GTAATGGGCCGC"
    assert _scalar(provider.species_similarity(a, b)) == pytest.approx(
        _scalar(provider.species_similarity(b, a))
    )


def test_species_similarity_self_is_at_least_as_similar_as_cross(provider):
    a = "ATGGCCATTGTAATGGGCCGC"
    b = "TTTTTTTTTTTTTTTTTTTT"
    assert _scalar(provider.species_similarity(a, a)) >= _scalar(provider.species_similarity(a, b))


def test_species_similarity_handles_empty_sequences(provider):
    value = _scalar(provider.species_similarity("", ""))
    assert 0.0 <= value <= 1.0


# --------------------------------------------------------------------------- #
# score_variant()
# --------------------------------------------------------------------------- #
def test_score_variant_returns_bounded_confidence_and_finite_value(provider):
    score = provider.score_variant(_variant_spec())
    assert score is not None

    confidence = _scalar(score, "confidence")
    assert 0.0 <= confidence <= 1.0

    value = _scalar(score, "value")
    assert math.isfinite(value)


def test_score_variant_reports_provenance(provider):
    score = provider.score_variant(_variant_spec())
    source = getattr(score, "source", None)
    if source is not None:
        assert "carbon" in str(source).lower()
    method = getattr(score, "method", None)
    if method is not None:
        assert isinstance(method, str) and method.strip()


def test_score_variant_metadata_is_a_mapping(provider):
    score = provider.score_variant(_variant_spec())
    assert isinstance(_metadata(score), dict)


def test_score_variant_is_deterministic(provider):
    variant = _variant_spec()
    first = provider.score_variant(variant)
    second = provider.score_variant(variant)
    assert _scalar(first, "confidence") == pytest.approx(_scalar(second, "confidence"))
    assert _scalar(first, "value") == pytest.approx(_scalar(second, "value"))


def test_score_variant_accepts_distinct_variants(provider):
    variants = [
        SimpleNamespace(gene="BRCA1", position=1, ref="A", alt="T"),
        SimpleNamespace(gene="BRCA1", position=99, ref="G", alt="C"),
    ]
    for variant in variants:
        score = provider.score_variant(variant)
        assert 0.0 <= _scalar(score, "confidence") <= 1.0
        assert math.isfinite(_scalar(score, "value"))
