# Non-Canonical Nucleic Acid Structures Contract (`non_canonical_na`)

The `non_canonical_na` block (alias: `nc_structure`) provides a declarative contract for non-canonical nucleic acid conformations (`g_quadruplex`, `i_motif`, `triplex`, `r_loop`, `z_dna`, `z_rna`, `junction`), inspired by Miranda, Mergny, and Cruz (*Nucleic Acids Research*, 2026).

It enforces four scientific invariants at validation time:

1. **Structural Class & Locus**: `structure_class` must be a valid non-canonical nucleic acid class, paired with non-empty `detection_method` and `locus_or_sequence`.
2. **Therapeutic Duality (`therapeutic_role`)**: Distinguishes `drug_target` from `therapeutic_agent`; `therapeutic_agent` requires a non-empty `delivery_strategy`.
3. **Detection Evidence Hierarchy (`evidence_tier`)**: Distinguishes `in_vivo_direct`, `cell_based`, `biochemical_indirect`, and `in_silico_predicted`.
4. **Translational Maturity Gate (`translational_claim`)**: When `translational_claim: true`, requires `in_vivo_direct` or `cell_based` evidence plus `structural_selectivity_checked: true`, `target_engagement_verified: true`, and `mechanistic_attribution_verified: true`. Optional `artifact_ref` handles are validated via `NumericProvenanceAuditor.is_valid_reference`.

## Implementation

- **AST Types**: `NonCanonicalStructureClass`, `TherapeuticRole`, `DetectionEvidenceTier`, `NonCanonicalNAContract` in `src/geneforgelang/core/gftypes.py`.
- **Auditor**: `NonCanonicalNAAuditor` and `NonCanonicalNAAuditReport` in `src/geneforgelang/core/non_canonical_na.py`.
- **Validator**: `_validate_non_canonical_na_block` in `src/geneforgelang/core/validator.py`.
- **Exemplar**: `examples/features/non_canonical_na_therapeutic.gfl`.
