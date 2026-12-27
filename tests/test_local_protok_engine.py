#!/usr/bin/env python3
"""Focused pytest unit tests for geneforgelang.core.protok_engine."""

import pytest

from geneforgelang.core.protok_engine import (
    AA_TO_SEQ_CODE,
    CANONICAL_AAS,
    CODEBOOK_FUN_SIZE,
    CODEBOOK_SEQ_SIZE,
    CODEBOOK_STR_SIZE,
    CODE_TO_DNA,
    CODE_TO_EPIGENETIC_STATE,
    DNA_MASK_TOKEN,
    DNA_TO_CODE,
    EPIGENETIC_STATE_TO_CODE,
    EPI_MASK_TOKEN,
    FUN_MASK_TOKEN,
    GENTOK_DNA_SIZE,
    GENTOK_EPI_SIZE,
    GENTOK_TOP_SIZE,
    SEQ_CODE_TO_AA,
    SEQ_MASK_TOKEN,
    SEQ_PAD_TOKEN,
    SEQ_UNK_TOKEN,
    STANDARD_GENETIC_CODE,
    STR_MASK_TOKEN,
    TOP_MASK_TOKEN,
    GenTokTokenizer,
    ProTokGeometricQuantizer,
)

GENTOK_SPACE = GENTOK_DNA_SIZE * GENTOK_TOP_SIZE * GENTOK_EPI_SIZE


# ---------------------------------------------------------------------------
# Constants & vocabulary mappings
# ---------------------------------------------------------------------------

def test_canonical_amino_acids_are_sorted_and_complete():
    assert CANONICAL_AAS == sorted(CANONICAL_AAS)
    assert len(CANONICAL_AAS) == 20
    assert set(CANONICAL_AAS) == set("ACDEFGHIKLMNPQRSTVWY")


def test_aa_codebook_round_trip():
    assert len(AA_TO_SEQ_CODE) == 20
    assert len(SEQ_CODE_TO_AA) == 20
    for aa in CANONICAL_AAS:
        code = AA_TO_SEQ_CODE[aa]
        assert 0 <= code < CODEBOOK_SEQ_SIZE
        assert SEQ_CODE_TO_AA[code] == aa


def test_special_sequence_tokens_are_distinct_and_in_range():
    special = {SEQ_MASK_TOKEN, SEQ_PAD_TOKEN, SEQ_UNK_TOKEN}
    assert len(special) == 3
    for tok in special:
        assert 0 <= tok < CODEBOOK_SEQ_SIZE
    # Special tokens must not collide with canonical amino-acid indices.
    canonical_indices = set(AA_TO_SEQ_CODE.values())
    assert len(canonical_indices) == 20
    assert special.isdisjoint(canonical_indices)
    assert (SEQ_MASK_TOKEN, SEQ_PAD_TOKEN, SEQ_UNK_TOKEN) == (20, 21, 22)


def test_codebook_cardinalities():
    assert CODEBOOK_SEQ_SIZE == 24
    assert CODEBOOK_STR_SIZE == 512
    assert CODEBOOK_FUN_SIZE == 256
    assert STR_MASK_TOKEN == CODEBOOK_STR_SIZE - 1
    assert FUN_MASK_TOKEN == CODEBOOK_FUN_SIZE - 1


def test_gentok_vocabulary_space_is_16384():
    assert GENTOK_DNA_SIZE == 8
    assert GENTOK_TOP_SIZE == 64
    assert GENTOK_EPI_SIZE == 32
    assert GENTOK_SPACE == 16384
    assert 0 <= DNA_MASK_TOKEN < GENTOK_DNA_SIZE
    assert 0 <= TOP_MASK_TOKEN < GENTOK_TOP_SIZE
    assert 0 <= EPI_MASK_TOKEN < GENTOK_EPI_SIZE


def test_epigenetic_state_codebook_is_consistent():
    assert isinstance(EPIGENETIC_STATE_TO_CODE, dict)
    assert EPIGENETIC_STATE_TO_CODE
    for state, code in EPIGENETIC_STATE_TO_CODE.items():
        assert isinstance(state, str)
        assert state and state == state.strip()
        assert isinstance(code, int) and not isinstance(code, bool)
        assert 0 <= code < GENTOK_EPI_SIZE
        assert code in CODE_TO_EPIGENETIC_STATE
        assert CODE_TO_EPIGENETIC_STATE[code] == state


def test_dna_codebook_keys_are_valid_indices():
    """DNA codebook keys are nucleotide symbols; sentinel keys (e.g. '<PAD>')
    are allowed alongside the single-letter canonical bases."""
    assert isinstance(DNA_TO_CODE, dict)
    assert DNA_TO_CODE
    for base, code in DNA_TO_CODE.items():
        assert isinstance(base, str)
        assert base and base == base.strip()
        assert isinstance(code, int) and not isinstance(code, bool)
        assert 0 <= code < GENTOK_DNA_SIZE
        # Any single-character key must be an uppercase symbol.
        if len(base) == 1:
            assert base.isupper()
    # The four canonical nucleotides must be present as single-letter keys.
    for base in "ACGT":
        assert base in DNA_TO_CODE
        assert isinstance(DNA_TO_CODE[base], int)
        assert 0 <= DNA_TO_CODE[base] < GENTOK_DNA_SIZE


def test_dna_decode_codebook_keys_are_in_range():
    assert isinstance(CODE_TO_DNA, dict)
    assert CODE_TO_DNA
    for code, base in CODE_TO_DNA.items():
        assert isinstance(code, int) and not isinstance(code, bool)
        assert 0 <= code < GENTOK_DNA_SIZE
        assert isinstance(base, str) and base


def test_standard_genetic_code_covers_canonical_codons():
    codon_space = {a + b + c for a in "ACGT" for b in "ACGT" for c in "ACGT"}
    assert len(codon_space) == 64
    assert set(STANDARD_GENETIC_CODE) <= codon_space
    aa_symbols = set(CANONICAL_AAS) | {"*"}
    for codon, aa in STANDARD_GENETIC_CODE.items():
        assert len(codon) == 3
        assert aa in aa_symbols
    assert len(STANDARD_GENETIC_CODE) >= 61
    for stop in ("TAA", "TAG", "TGA"):
        assert STANDARD_GENETIC_CODE[stop] == "*"
    assert STANDARD_GENETIC_CODE["ATG"] == "M"


# ---------------------------------------------------------------------------
# Structural (geometric) quantizer
# ---------------------------------------------------------------------------

def test_geometric_quantizer_masks_missing_dihedrals():
    assert ProTokGeometricQuantizer.quantize_dihedrals(None, None) == STR_MASK_TOKEN
    assert ProTokGeometricQuantizer.quantize_dihedrals(None, -45.0) == STR_MASK_TOKEN
    assert ProTokGeometricQuantizer.quantize_dihedrals(-60.0, None) == STR_MASK_TOKEN


def test_geometric_quantizer_codes_stay_in_codebook():
    for phi in range(-175, 176, 5):
        for psi in range(-175, 176, 5):
            code = ProTokGeometricQuantizer.quantize_dihedrals(float(phi), float(psi))
            assert isinstance(code, int) and not isinstance(code, bool)
            assert 0 <= code < CODEBOOK_STR_SIZE
            assert code != STR_MASK_TOKEN


def test_geometric_quantizer_is_deterministic():
    first = ProTokGeometricQuantizer.quantize_dihedrals(-60.0, -45.0)
    second = ProTokGeometricQuantizer.quantize_dihedrals(-60.0, -45.0)
    assert first == second


def test_geometric_quantizer_round_trip_is_approximate():
    # Each bin centre reconstructs within half of its bin width
    # (360/22 ~ 16.4 deg for phi, 360/23 ~ 15.7 deg for psi).
    for phi in range(-175, 176, 10):
        for psi in range(-175, 176, 10):
            code = ProTokGeometricQuantizer.quantize_dihedrals(float(phi), float(psi))
            rec_phi, rec_psi = ProTokGeometricQuantizer.dequantize_dihedrals(code)
            assert rec_phi is not None and rec_psi is not None
            assert abs(rec_phi - phi) <= 9.0
            assert abs(rec_psi - psi) <= 9.0


def test_geometric_dequantize_handles_mask_and_out_of_range():
    assert ProTokGeometricQuantizer.dequantize_dihedrals(STR_MASK_TOKEN) == (None, None)
    assert ProTokGeometricQuantizer.dequantize_dihedrals(CODEBOOK_STR_SIZE) == (None, None)
    assert ProTokGeometricQuantizer.dequantize_dihedrals(-1) == (None, None)
    assert ProTokGeometricQuantizer.dequantize_dihedrals(506) == (-60.0, -45.0)
    assert ProTokGeometricQuantizer.dequantize_dihedrals(507) == (-120.0, 135.0)
    assert ProTokGeometricQuantizer.dequantize_dihedrals(508) == (60.0, 45.0)


# ---------------------------------------------------------------------------
# Trimodal GenTok tokenizer
# ---------------------------------------------------------------------------

def test_gentok_encode_all_masked_uses_composite_formula():
    expected = (
        DNA_MASK_TOKEN * GENTOK_TOP_SIZE * GENTOK_EPI_SIZE
        + TOP_MASK_TOKEN * GENTOK_EPI_SIZE
        + EPI_MASK_TOKEN
    )
    assert GenTokTokenizer.encode_genomic_locus() == expected
    assert 0 <= expected < GENTOK_SPACE


def test_gentok_encode_normalizes_input():
    assert GenTokTokenizer.encode_genomic_locus(nucleotide="a") == \
        GenTokTokenizer.encode_genomic_locus(nucleotide=" A ")
    assert GenTokTokenizer.encode_genomic_locus(nucleotide="") == \
        GenTokTokenizer.encode_genomic_locus(nucleotide=None)


def test_gentok_encode_composes_three_codebooks():
    token = GenTokTokenizer.encode_genomic_locus(nucleotide="A")
    assert 0 <= token < GENTOK_SPACE
    parts = GenTokTokenizer.decode_genomic_token(token)
    assert parts["dna_code"] == DNA_TO_CODE["A"]
    assert parts["topology_code"] == TOP_MASK_TOKEN
    assert parts["epigenetic_code"] == EPI_MASK_TOKEN


def test_gentok_encode_unknown_nucleotide_uses_fallback_slot():
    token = GenTokTokenizer.encode_genomic_locus(nucleotide="Z")
    assert 0 <= token < GENTOK_SPACE
    parts = GenTokTokenizer.decode_genomic_token(token)
    assert parts["dna_code"] == 5
    assert parts["dna_code"] < GENTOK_DNA_SIZE


def test_gentok_decode_round_trip_for_canonical_bases():
    for base in "ACGT":
        token = GenTokTokenizer.encode_genomic_locus(nucleotide=base)
        parts = GenTokTokenizer.decode_genomic_token(token)
        assert parts["nucleotide"] == base
        assert parts["dna_code"] == DNA_TO_CODE[base]


def test_gentok_decode_covers_entire_vocabulary_space():
    seen = set()
    for token_id in range(GENTOK_SPACE):
        parts = GenTokTokenizer.decode_genomic_token(token_id)
        assert set(parts) >= {
            "dna_code",
            "nucleotide",
            "topology_code",
            "chromatin_topology",
            "epigenetic_code",
            "epigenetic_state",
        }
        assert 0 <= parts["dna_code"] < GENTOK_DNA_SIZE
        assert 0 <= parts["topology_code"] < GENTOK_TOP_SIZE
        assert 0 <= parts["epigenetic_code"] < GENTOK_EPI_SIZE
        assert isinstance(parts["nucleotide"], str) and parts["nucleotide"]
        assert isinstance(parts["chromatin_topology"], str) and parts["chromatin_topology"]
        assert isinstance(parts["epigenetic_state"], str) and parts["epigenetic_state"]
        seen.add((parts["dna_code"], parts["topology_code"], parts["epigenetic_code"]))
    assert len(seen) == GENTOK_SPACE


def test_gentok_decode_rejects_out_of_range_tokens():
    with pytest.raises(ValueError):
        GenTokTokenizer.decode_genomic_token(-1)
    with pytest.raises(ValueError):
        GenTokTokenizer.decode_genomic_token(GENTOK_SPACE)
    with pytest.raises(ValueError):
        GenTokTokenizer.decode_genomic_token(GENTOK_SPACE + 1)
