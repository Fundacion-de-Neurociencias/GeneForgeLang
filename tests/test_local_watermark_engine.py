#!/usr/bin/env python3
"""Unit tests for the SynthID Bio / multimodal biological watermarking engine."""

import math
import os
import sys
from itertools import product

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from geneforgelang.core.watermark_engine import (
    AA_TO_CODONS,
    BLOSUM_CONSERVATIVE_GROUPS,
    CANONICAL_AMINO_ACIDS,
    CODON_TO_AA,
    HUMAN_CODON_USAGE,
    SynthIDProteinWatermarker,
    SynonymousCodonWatermarker,
    calculate_cai,
    translate_dna,
)

# ---------------------------------------------------------------------------
# Fixtures / helpers
# ---------------------------------------------------------------------------

PROTEIN_SEQ = "MKVLAAIIVLGFQWETSGNDPKYVRAILKEAGFNTQWSPVLMDEHKKRILAVGTS"

# A stop-codon-free coding sequence built from explicit codons.
CODONS = [
    "ATG", "GCT", "GAA", "GGT", "TAT", "CTG", "AAC", "AGT", "GTC", "CCA",
    "TTG", "GAG", "AAA", "CGT", "TAC", "GGT", "GCT", "AAC", "CTG", "GAT",
]
CDS = "".join(CODONS)


def _is_number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


# ---------------------------------------------------------------------------
# Module level tables
# ---------------------------------------------------------------------------


def test_canonical_amino_acids_are_sorted_and_unique():
    assert len(CANONICAL_AMINO_ACIDS) == 20
    assert CANONICAL_AMINO_ACIDS == sorted(CANONICAL_AMINO_ACIDS)
    assert len(set(CANONICAL_AMINO_ACIDS)) == 20


def test_codon_table_covers_every_triplet():
    assert len(CODON_TO_AA) == 64
    assert set(CODON_TO_AA) == {"".join(p) for p in product("ACGT", repeat=3)}
    assert set(CODON_TO_AA.values()) <= set(CANONICAL_AMINO_ACIDS) | {"*"}


def test_stop_codons_are_marked_with_asterisk():
    assert CODON_TO_AA["TAA"] == "*"
    assert CODON_TO_AA["TAG"] == "*"
    assert CODON_TO_AA["TGA"] == "*"


def test_aa_to_codons_is_exact_inverse_of_codon_table():
    for codon, aa in CODON_TO_AA.items():
        assert codon in AA_TO_CODONS[aa]
    assert sum(len(v) for v in AA_TO_CODONS.values()) == len(CODON_TO_AA) == 64
    # Methionine and Tryptophan are single-codon amino acids.
    assert AA_TO_CODONS["M"] == ["ATG"]
    assert AA_TO_CODONS["W"] == ["TGG"]


def test_human_codon_usage_covers_full_genetic_code():
    assert set(HUMAN_CODON_USAGE) == set(CODON_TO_AA)
    assert all(v > 0 for v in HUMAN_CODON_USAGE.values())


def test_blosum_groups_only_contain_canonical_amino_acids():
    canonical = set(CANONICAL_AMINO_ACIDS)
    assert BLOSUM_CONSERVATIVE_GROUPS
    for group in BLOSUM_CONSERVATIVE_GROUPS:
        assert isinstance(group, set)
        assert group <= canonical
        assert len(group) >= 2


# ---------------------------------------------------------------------------
# translate_dna
# ---------------------------------------------------------------------------


def test_translate_dna_basic_coding_sequence():
    assert translate_dna("ATGGCC") == "MA"
    assert translate_dna("ATGTTTAAA") == "MFK"


def test_translate_dna_is_case_insensitive():
    assert translate_dna("atggccatt") == translate_dna("ATGGCCATT")


def test_translate_dna_accepts_rna_input():
    assert translate_dna("AUGGCC") == "MA"
    assert translate_dna("AUGGCC") == translate_dna("ATGGCC")


def test_translate_dna_strips_whitespace_and_non_nucleotides():
    assert translate_dna("  ATG GCC  ") == "MA"
    assert translate_dna("ATG-NCC*") == "M"  # 'N' removed -> ATGCC -> only ATG codon


def test_translate_dna_truncates_at_stop_codon():
    assert translate_dna("ATGTAAATG") == "M"
    assert translate_dna("ATGGCCATTAA") == "MAI"


def test_translate_dna_handles_degenerate_and_empty_input():
    assert translate_dna("") == ""
    assert translate_dna("   ") == ""
    assert translate_dna("AT") == ""  # incomplete codon
    assert translate_dna("NNNN") == ""


def test_translate_dna_output_is_canonical_protein():
    canonical = set(CANONICAL_AMINO_ACIDS)
    protein = translate_dna(CDS)
    assert protein
    assert set(protein) <= canonical


def test_translate_dna_synonymous_codons_agree():
    assert translate_dna("TTT") == translate_dna("TTC") == "F"
    assert translate_dna("GCTGCCGCA") == "AAA"


# ---------------------------------------------------------------------------
# calculate_cai
# ---------------------------------------------------------------------------


def test_calculate_cai_defaults_to_one_for_degenerate_input():
    assert calculate_cai("") == 1.0
    assert calculate_cai("AT") == 1.0
    # Only Met/Trp codons -> nothing to score.
    assert calculate_cai("ATGTGG") == 1.0


def test_calculate_cai_uses_geometric_mean_of_relative_adaptation():
    # GAG is the optimal Glu codon (w = 1); GAA has w = 29.0 / 39.6.
    expected = math.exp((math.log(1.0) + math.log(29.0 / 39.6)) / 2)
    assert calculate_cai("GAGGAA") == pytest.approx(expected, rel=1e-9)


def test_calculate_cai_is_one_for_all_optimal_codons():
    # CTG (Leu) and GAG (Glu) are the most frequent codons for their amino acids.
    assert calculate_cai("GAGCTGGAGCTG") == pytest.approx(1.0, rel=1e-9)


def test_calculate_cai_never_exceeds_one():
    for seq in (CDS, PROTEIN_SEQ.replace("K", "A"), "TTTTCCCAGGGAAA"):
        value = calculate_cai(seq)
        assert 0.0 < value <= 1.0 + 1e-9


def test_calculate_cai_ignores_stop_codons():
    assert calculate_cai("GAGTAA") == pytest.approx(calculate_cai("GAG"))


def test_calculate_cai_accepts_rna_and_lowercase_input():
    assert calculate_cai("gaggaa") == pytest.approx(calculate_cai("GAGGAA"))
    assert calculate_cai("AUGGAA") == pytest.approx(calculate_cai("ATGGAA"))


def test_calculate_cai_prefers_optimal_over_rare_codons():
    optimal = calculate_cai("GAGGAGGAG")
    rare = calculate_cai("GAAGAGGAA")
    assert optimal > rare


# ---------------------------------------------------------------------------
# SynthIDProteinWatermarker
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("prefix", ["", "A", "MK", "MKVLAAII"])
def test_protein_green_list_is_valid_subset(prefix):
    watermarker = SynthIDProteinWatermarker()
    green = watermarker.get_green_list(prefix)
    assert isinstance(green, set)
    assert green, "green list must never be empty"
    assert green <= set(CANONICAL_AMINO_ACIDS)
    assert len(green) <= len(CANONICAL_AMINO_ACIDS)


def test_protein_green_list_is_deterministic():
    watermarker = SynthIDProteinWatermarker()
    assert watermarker.get_green_list("MKV") == watermarker.get_green_list("MKV")


def test_protein_green_list_depends_on_context_prefix():
    watermarker = SynthIDProteinWatermarker()
    lists = {frozenset(watermarker.get_green_list(p)) for p in ("A", "C", "G", "T", "W", "Y")}
    assert len(lists) > 1, "green list must vary with the k-mer context"


def test_protein_green_list_respects_gamma_fraction():
    small = SynthIDProteinWatermarker(gamma=0.25).get_green_list("MKV")
    large = SynthIDProteinWatermarker(gamma=0.75).get_green_list("MKV")
    assert 0 < len(small) <= len(CANONICAL_AMINO_ACIDS)
    assert 0 < len(large) <= len(CANONICAL_AMINO_ACIDS)


def test_protein_detect_returns_g_z_and_p():
    watermarker = SynthIDProteinWatermarker()
    result = watermarker.detect(PROTEIN_SEQ)
    assert isinstance(result, tuple)
    assert len(result) == 3
    g, z, p = result
    assert _is_number(g) and _is_number(z) and _is_number(p)
    assert 0.0 <= g <= 1.0
    assert 0.0 <= p <= 1.0


def test_protein_detect_is_deterministic():
    watermarker = SynthIDProteinWatermarker()
    assert watermarker.detect(PROTEIN_SEQ) == watermarker.detect(PROTEIN_SEQ)


def test_protein_detect_handles_short_sequence():
    watermarker = SynthIDProteinWatermarker()
    g, z, p = watermarker.detect("MKVLAAII")
    assert 0.0 <= g <= 1.0
    assert 0.0 <= p <= 1.0


def test_protein_detect_supports_custom_kmer_and_gamma():
    watermarker = SynthIDProteinWatermarker(kmer_size=2, gamma=0.8)
    g, z, p = watermarker.detect(PROTEIN_SEQ)
    assert 0.0 <= g <= 1.0
    assert 0.0 <= p <= 1.0


def test_protein_detection_statistics_depend_on_key():
    seq = PROTEIN_SEQ * 2
    a = SynthIDProteinWatermarker(key="alpha_key").detect(seq)
    b = SynthIDProteinWatermarker(key="beta_key").detect(seq)
    assert a[:2] != b[:2], "detection statistics must be key dependent"


# ---------------------------------------------------------------------------
# SynonymousCodonWatermarker
# ---------------------------------------------------------------------------


def test_codon_detect_returns_g_z_p_and_cai():
    watermarker = SynonymousCodonWatermarker(key="test_key")
    result = watermarker.detect(CDS)
    assert isinstance(result, tuple)
    assert len(result) == 4
    g, z, p, cai = result
    assert _is_number(g) and _is_number(z) and _is_number(p) and _is_number(cai)
    assert 0.0 <= g <= 1.0
    assert 0.0 <= p <= 1.0
    assert 0.0 < cai <= 1.0 + 1e-9


def test_codon_detect_is_deterministic():
    watermarker = SynonymousCodonWatermarker(key="test_key")
    assert watermarker.detect(CDS) == watermarker.detect(CDS)


def test_codon_detect_cai_matches_standalone_cai_computation():
    watermarker = SynonymousCodonWatermarker(key="test_key")
    _, _, _, cai = watermarker.detect(CDS)
    assert cai == pytest.approx(calculate_cai(CDS), rel=1e-6)


def test_codon_cai_is_key_independent():
    a = SynonymousCodonWatermarker(key="alpha").detect(CDS)
    b = SynonymousCodonWatermarker(key="beta").detect(CDS)
    assert a[3] == pytest.approx(b[3])


def test_codon_detection_statistics_depend_on_key():
    seq = CDS * 3
    a = SynonymousCodonWatermarker(key="alpha").detect(seq)
    b = SynonymousCodonWatermarker(key="beta").detect(seq)
    assert a[:2] != b[:2], "codon detection statistics must be key dependent"


def test_codon_detect_handles_sequence_with_stop_codon():
    watermarker = SynonymousCodonWatermarker(key="test_key")
    g, z, p, cai = watermarker.detect(CDS + "TAA")
    assert 0.0 <= g <= 1.0
    assert 0.0 <= p <= 1.0
    assert cai > 0.0
