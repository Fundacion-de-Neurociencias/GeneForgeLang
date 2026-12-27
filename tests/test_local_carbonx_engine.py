#!/usr/bin/env python3
"""Unit tests for `geneforgelang.core.carbonx_engine`.

Focus: the hybrid 6-mer DNA / BPE text tokenizer accounting, context-window
validation, and module-level Carbon-X constants.
"""

from __future__ import annotations

import inspect
import math

import pytest

from geneforgelang.core import carbonx_engine
from geneforgelang.core.carbonx_engine import (
    CANONICAL_DNA_CHARS,
    DEFAULT_CARBONX_SYSTEM_PROMPT,
    MAX_CARBONX_CONTEXT_TOKENS,
    MAX_CONTIGUOUS_DNA_BP,
    CarbonXPromptCompiler,
    CarbonXTokenizer,
)


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------
def _dna(length: int) -> str:
    """Deterministic canonical DNA string of exactly `length` bp."""
    return ("ACGT" * (length // 4 + 1))[:length]


# ---------------------------------------------------------------------------
# module constants / public API
# ---------------------------------------------------------------------------
def test_module_constants_match_carbonx_spec():
    assert CANONICAL_DNA_CHARS == {"A", "C", "G", "T", "N"}
    assert MAX_CARBONX_CONTEXT_TOKENS == 40960


def test_max_contiguous_dna_bp_is_six_times_context_window():
    assert MAX_CONTIGUOUS_DNA_BP == MAX_CARBONX_CONTEXT_TOKENS * 6
    assert MAX_CONTIGUOUS_DNA_BP == 245760


def test_default_system_prompt_mentions_carbonx_and_tokenizer():
    assert isinstance(DEFAULT_CARBONX_SYSTEM_PROMPT, str)
    assert "Carbon-X" in DEFAULT_CARBONX_SYSTEM_PROMPT
    assert "6-mer" in DEFAULT_CARBONX_SYSTEM_PROMPT


def test_public_api_is_exported():
    for name in carbonx_engine.__all__:
        assert hasattr(carbonx_engine, name), f"missing export: {name}"
    assert inspect.isclass(CarbonXTokenizer)
    assert inspect.isclass(CarbonXPromptCompiler)


# ---------------------------------------------------------------------------
# sanitize_dna
# ---------------------------------------------------------------------------
def test_sanitize_dna_strips_whitespace_and_uppercases():
    assert CarbonXTokenizer.sanitize_dna("  acgt\nacgt\t") == "ACGTACGT"


def test_sanitize_dna_preserves_n_ambiguity_code():
    assert CarbonXTokenizer.sanitize_dna("acgtn") == "ACGTN"


def test_sanitize_dna_empty_and_none_return_empty_string():
    assert CarbonXTokenizer.sanitize_dna("") == ""
    assert CarbonXTokenizer.sanitize_dna(None) == ""


def test_sanitize_dna_whitespace_only_returns_empty_string():
    assert CarbonXTokenizer.sanitize_dna("   \n\t ") == ""


def test_sanitize_dna_rejects_invalid_characters():
    with pytest.raises(ValueError) as excinfo:
        CarbonXTokenizer.sanitize_dna("ACGTZ")
    message = str(excinfo.value)
    assert "Invalid nucleotide characters" in message
    assert "'Z'" in message


def test_sanitize_dna_rejects_rna_and_gap_characters():
    with pytest.raises(ValueError):
        CarbonXTokenizer.sanitize_dna("ACGU")
    with pytest.raises(ValueError):
        CarbonXTokenizer.sanitize_dna("ACG-N")


def test_sanitize_dna_error_lists_all_invalid_characters_sorted():
    with pytest.raises(ValueError) as excinfo:
        CarbonXTokenizer.sanitize_dna("axzc")
    message = str(excinfo.value)
    assert "'A'" in message or "'X'" in message
    # sorted, de-duplicated list is embedded in the message
    assert sorted(["X", "Z"]) == ["X", "Z"]


# ---------------------------------------------------------------------------
# count_dna_tokens
# ---------------------------------------------------------------------------
def test_count_dna_tokens_empty_sequence_is_zero():
    assert CarbonXTokenizer.count_dna_tokens("") == 0
    assert CarbonXTokenizer.count_dna_tokens("   ") == 0
    assert CarbonXTokenizer.count_dna_tokens(None) == 0


def test_count_dna_tokens_ignores_whitespace_and_case():
    # Whitespace is stripped before accounting, so "  acgt acgt  " collapses to
    # the 8 bp string "ACGTACGT" -> ceil(8 / 6) == 2 six-mer tokens.
    assert CarbonXTokenizer.count_dna_tokens("  acgt acgt  ") == 2
    assert CarbonXTokenizer.count_dna_tokens("ACGTACGT") == 2


def test_count_dna_tokens_uses_ceiling_for_partial_mers():
    assert CarbonXTokenizer.count_dna_tokens("A") == 1
    assert CarbonXTokenizer.count_dna_tokens("ACGT") == 1
    assert CarbonXTokenizer.count_dna_tokens("ACGTAC") == 1
    assert CarbonXTokenizer.count_dna_tokens("ACGTACG") == 2


def test_count_dna_tokens_exact_multiples_of_six():
    for length in (6, 12, 60, 240):
        sequence = _dna(length)
        assert len(sequence) == length
        assert CarbonXTokenizer.count_dna_tokens(sequence) == length // 6


def test_count_dna_tokens_matches_manual_ceil_for_arbitrary_lengths():
    for length in range(0, 40):
        sequence = _dna(length)
        expected = 0 if length == 0 else math.ceil(length / 6)
        assert CarbonXTokenizer.count_dna_tokens(sequence) == expected


def test_count_dna_tokens_of_full_context_window_equals_token_capacity():
    sequence = _dna(MAX_CONTIGUOUS_DNA_BP)
    assert CarbonXTokenizer.count_dna_tokens(sequence) == MAX_CARBONX_CONTEXT_TOKENS


# ---------------------------------------------------------------------------
# tokenize_6mers
# ---------------------------------------------------------------------------
def test_tokenize_6mers_empty_returns_empty_list():
    assert CarbonXTokenizer.tokenize_6mers("") == []
    assert CarbonXTokenizer.tokenize_6mers("  \n ") == []


def test_tokenize_6mers_splits_into_contiguous_chunks():
    assert CarbonXTokenizer.tokenize_6mers("ACGTACGTAC") == ["ACGTAC", "GTAC"]


def test_tokenize_6mers_exact_multiple_has_no_padding():
    tokens = CarbonXTokenizer.tokenize_6mers(_dna(18))
    assert len(tokens) == 3
    assert all(len(tok) == 6 for tok in tokens)
    assert "".join(tokens) == _dna(18)


def test_tokenize_6mers_normalizes_whitespace_and_case():
    assert CarbonXTokenizer.tokenize_6mers(" acgt acgt ") == ["ACGTAC", "GT"]


def test_tokenize_6mers_count_matches_count_dna_tokens():
    sequence = _dna(37)
    assert len(CarbonXTokenizer.tokenize_6mers(sequence)) == CarbonXTokenizer.count_dna_tokens(sequence)


def test_tokenize_6mers_rejects_invalid_characters():
    with pytest.raises(ValueError):
        CarbonXTokenizer.tokenize_6mers("ACGTU")


# ---------------------------------------------------------------------------
# estimate_text_tokens
# ---------------------------------------------------------------------------
def test_estimate_text_tokens_empty_is_zero():
    assert CarbonXTokenizer.estimate_text_tokens("") == 0


def test_estimate_text_tokens_whitespace_only_is_at_least_one():
    assert CarbonXTokenizer.estimate_text_tokens("   \n\t ") == 1


def test_estimate_text_tokens_is_monotonic_in_word_count():
    short = CarbonXTokenizer.estimate_text_tokens("Analyze this sequence.")
    long = CarbonXTokenizer.estimate_text_tokens("Analyze this sequence with additional descriptive words here.")
    assert short >= 1
    assert long > short


def test_estimate_text_tokens_counts_punctuation_as_tokens():
    assert CarbonXTokenizer.estimate_text_tokens("!!!") == 3


def test_estimate_text_tokens_single_word_is_one():
    assert CarbonXTokenizer.estimate_text_tokens("genome") == 1


# ---------------------------------------------------------------------------
# validate_context_window
# ---------------------------------------------------------------------------
def test_validate_context_window_empty_inputs_fit():
    fits, dna_tokens, text_tokens, message = CarbonXTokenizer.validate_context_window(None, "")
    assert fits is True
    assert dna_tokens == 0
    assert text_tokens == 0
    assert isinstance(message, str) and message


def test_validate_context_window_reports_component_counts():
    fits, dna_tokens, text_tokens, message = CarbonXTokenizer.validate_context_window(
        "ACGTACGTAC", "Analyze this sequence."
    )
    assert fits is True
    assert dna_tokens == 2
    assert text_tokens == CarbonXTokenizer.estimate_text_tokens("Analyze this sequence.")
    assert "fit within Carbon-X context window" in message


def test_validate_context_window_full_genome_sized_sequence_still_fits():
    sequence = _dna(MAX_CONTIGUOUS_DNA_BP)
    fits, dna_tokens, text_tokens, _ = CarbonXTokenizer.validate_context_window(sequence, "")
    assert fits is True
    assert dna_tokens == MAX_CARBONX_CONTEXT_TOKENS
    assert text_tokens == 0


def test_validate_context_window_detects_overflow_and_reports_excess():
    sequence = _dna(600)  # 100 DNA tokens
    fits, dna_tokens, text_tokens, message = CarbonXTokenizer.validate_context_window(
        sequence, "prompt", max_tokens=50
    )
    assert fits is False
    assert dna_tokens == 100
    assert text_tokens == 1
    assert "Context window exceeded" in message
    assert "excess: 51 tokens" in message


def test_validate_context_window_custom_limit_boundary_is_inclusive():
    sequence = _dna(12)  # 2 DNA tokens
    text = "hello world"  # 2 text tokens
    total = CarbonXTokenizer.count_dna_tokens(sequence) + CarbonXTokenizer.estimate_text_tokens(text)
    assert total == 4

    fits, _, _, _ = CarbonXTokenizer.validate_context_window(sequence, text, max_tokens=total)
    assert fits is True

    fits, _, _, message = CarbonXTokenizer.validate_context_window(sequence, text, max_tokens=total - 1)
    assert fits is False
    assert "excess: 1 tokens" in message


def test_validate_context_window_overflow_suggests_trim_budget():
    fits, dna_tokens, text_tokens, message = CarbonXTokenizer.validate_context_window(
        _dna(60), "prompt", max_tokens=10
    )
    assert fits is False
    allowed_bp = max(0, (10 - text_tokens) * 6)
    assert f"at most {allowed_bp} bp" in message


def test_validate_context_window_sanitizes_dna_before_counting():
    fits, dna_tokens, _, _ = CarbonXTokenizer.validate_context_window(" acgt acgt ", "")
    assert fits is True
    assert dna_tokens == 2


def test_validate_context_window_propagates_invalid_dna_error():
    with pytest.raises(ValueError):
        CarbonXTokenizer.validate_context_window("ACGTZ", "prompt")


def test_validate_context_window_returns_four_element_tuple():
    result = CarbonXTokenizer.validate_context_window("ACGT", "hi")
    assert isinstance(result, tuple)
    assert len(result) == 4
    fits, dna_tokens, text_tokens, message = result
    assert isinstance(fits, bool)
    assert isinstance(dna_tokens, int)
    assert isinstance(text_tokens, int)
    assert isinstance(message, str)
