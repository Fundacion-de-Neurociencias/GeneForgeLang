#!/usr/bin/env python3
"""Unit tests for the built-in SimpleProteinGenerator plugin."""

import os
import random
import sys
from collections import Counter
from pathlib import Path

import pytest

# Make the package importable whether tests run from the repo root or from src/.
_HERE = Path(__file__).resolve().parent
for _candidate in (_HERE, _HERE.parent, _HERE.parent / "src"):
    if (_candidate / "geneforgelang").is_dir():
        sys.path.insert(0, str(_candidate))

from geneforgelang.plugins.builtin.protein_generator import (  # noqa: E402
    PROVENANCE,
    SimpleProteinGenerator,
)

STANDARD_AMINO_ACIDS = set("ACDEFGHIKLMNPQRSTVWY")


def _provenance_of(result):
    """Best-effort extraction of the provenance attached to a generated result."""
    prov = getattr(result, "provenance", None)
    if prov is None and isinstance(result, dict):
        prov = result.get("provenance")
    return prov


def _provenance_kind(prov):
    if prov is None:
        return None
    for attr in ("kind", "type", "source", "category"):
        value = getattr(prov, attr, None)
        if isinstance(value, str):
            return value
    if isinstance(prov, dict):
        for key in ("kind", "type", "source", "category"):
            value = prov.get(key)
            if isinstance(value, str):
                return value
    return None


@pytest.fixture()
def generator():
    return SimpleProteinGenerator()


def test_plugin_identity(generator):
    assert generator.name == "SimpleProteinGenerator"
    assert generator.description == "Basic protein sequence generator"
    assert generator.provenance is PROVENANCE


def test_amino_acid_frequencies_are_plausible(generator):
    assert set(generator.aa_frequencies) == STANDARD_AMINO_ACIDS
    assert len(generator.aa_frequencies) == 20
    assert sum(generator.aa_frequencies.values()) == pytest.approx(1.0, abs=0.01)
    assert all(freq > 0 for freq in generator.aa_frequencies.values())


def test_default_generation(generator):
    result = generator.generate({})

    assert result["count"] == 10
    assert len(result["sequences"]) == 10
    assert result["method"] == "SimpleProteinGenerator"
    assert result["parameters_used"] == {}

    for index, record in enumerate(result["sequences"], start=1):
        assert record["id"] == f"generated_{index}"
        assert record["length"] == 100
        assert len(record["sequence"]) == 100
        assert record["method"] == "frequency_based_sampling"


def test_custom_count_and_length(generator):
    result = generator.generate({"count": 3, "length": 25})

    assert result["count"] == 3
    assert [rec["id"] for rec in result["sequences"]] == [
        "generated_1",
        "generated_2",
        "generated_3",
    ]
    assert all(len(rec["sequence"]) == 25 for rec in result["sequences"])
    assert all(rec["length"] == 25 for rec in result["sequences"])


def test_sequences_only_contain_known_amino_acids(generator):
    result = generator.generate({"count": 5, "length": 200})
    for record in result["sequences"]:
        assert set(record["sequence"]) <= STANDARD_AMINO_ACIDS


def test_parameters_used_echoes_input_without_mutation(generator):
    params = {"count": 2, "length": 7, "extra_option": "kept"}
    snapshot = dict(params)

    result = generator.generate(params)

    assert params == snapshot, "generate() must not mutate the caller's params"
    assert result["parameters_used"] == snapshot


def test_zero_count_yields_no_sequences(generator):
    result = generator.generate({"count": 0, "length": 50})

    assert result["sequences"] == []
    assert result["count"] == 0


def test_negative_count_yields_no_sequences(generator):
    result = generator.generate({"count": -4, "length": 50})

    assert result["sequences"] == []
    assert result["count"] == 0


def test_zero_length_yields_empty_strings(generator):
    result = generator.generate({"count": 2, "length": 0})

    assert result["count"] == 2
    assert [rec["sequence"] for rec in result["sequences"]] == ["", ""]
    assert all(rec["length"] == 0 for rec in result["sequences"])


def test_invalid_count_type_raises(generator):
    with pytest.raises(TypeError):
        generator.generate({"count": "5", "length": 10})


def test_generation_is_reproducible_with_a_seed(generator):
    random.seed(1234)
    first = generator.generate({"count": 4, "length": 40})

    random.seed(1234)
    second = generator.generate({"count": 4, "length": 40})

    assert [rec["sequence"] for rec in first["sequences"]] == [
        rec["sequence"] for rec in second["sequences"]
    ]


def test_different_seeds_produce_different_sequences(generator):
    random.seed(1)
    first = generator.generate({"count": 1, "length": 60})["sequences"][0]["sequence"]

    random.seed(99999)
    second = generator.generate({"count": 1, "length": 60})["sequences"][0]["sequence"]

    assert first != second


def test_sampling_follows_declared_frequencies(generator):
    random.seed(7)
    sequence = generator.generate({"count": 1, "length": 20000})["sequences"][0][
        "sequence"
    ]
    counts = Counter(sequence)

    # Most abundant residues should be the high-frequency ones.
    assert counts["S"] > counts["W"]
    assert counts["L"] > counts["M"]
    # Observed frequencies should track the declared ones closely.
    for aa, freq in generator.aa_frequencies.items():
        observed = counts[aa] / len(sequence)
        assert observed == pytest.approx(freq, abs=0.01)


def test_result_is_dict_like_and_carries_simulated_provenance(generator):
    result = generator.generate({"count": 1, "length": 5})

    assert isinstance(result, dict)
    assert set(result) >= {"sequences", "count", "method", "parameters_used"}

    prov = _provenance_of(result)
    assert prov is not None
    kind = _provenance_kind(prov)
    if kind is not None:
        assert kind == "simulated"
    else:
        assert "simulated" in str(prov)


def test_repeated_calls_return_independent_results(generator):
    first = generator.generate({"count": 2, "length": 10})
    second = generator.generate({"count": 2, "length": 10})

    assert first["sequences"] is not second["sequences"]
    for a, b in zip(first["sequences"], second["sequences"]):
        assert a["id"] == b["id"]
        assert a is not b


def test_generate_is_repeatable_on_the_same_instance(generator):
    for _ in range(3):
        result = generator.generate({"count": 2, "length": 8})
        assert result["count"] == 2
        assert all(len(rec["sequence"]) == 8 for rec in result["sequences"])
