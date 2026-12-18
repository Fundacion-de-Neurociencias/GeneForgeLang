# Non-Canonical Translation & Recoding Contract (`non_canonical_translation`)

The `non_canonical_translation` block (alias: `recoding_profile`) provides a declarative contract for extended-codon decoding (`codon_length_nt` in `3..16`, e.g., 8–16 nt), non-canonical tRNA topologies (`dual_anticodon_loop`, `extended_anticodon_stem`), and extended non-standard amino acid alphabets (`>22` AAs).

It enforces four scientific invariants at validation time:

1. **Codon Length & tRNA Topology**: `codon_length_nt` must be in `[3, 16]` and `trna_architecture` must be valid, with `source_organism_or_virus` required whenever non-canonical decoding is active.
2. **Evidence-Tier Gating**: Distinguishes `in_silico_trna_prediction` from experimental tiers (`ribo_seq_verified`, `ms_proteomics_verified`, `in_vitro_reconstituted`), blocking `confirmed_recoding_claim: true` on computational predictions alone.
3. **Triplet-Watermarking Guard**: Blocks `allow_triplet_watermarking: true` (and `synonymous_codon_hmac` in `validator.py`) when `codon_length_nt != 3` or `non_standard_amino_acids` is non-empty.
4. **By-Reference Grounding**: Optional `artifact_ref` handles are validated via `NumericProvenanceAuditor.is_valid_reference`.

## Implementation

- **AST Types**: `TRNAAnticodonArchitecture`, `TranslationEvidenceTier`, `NonCanonicalTranslationContract` in `src/geneforgelang/core/gftypes.py`.
- **Auditor**: `NonCanonicalTranslationAuditor` and `NonCanonicalTranslationAuditReport` in `src/geneforgelang/core/non_canonical_translation.py`.
- **Validator**: `_validate_non_canonical_translation_block` in `src/geneforgelang/core/validator.py`.
- **Exemplar**: `examples/features/non_canonical_translation_viral_trna.gfl`.
