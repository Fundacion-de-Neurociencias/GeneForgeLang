# 3Di Structural Homology Search Contract (`structural_search`)

The `structural_search` block (alias: `foldseek_query`) provides a declarative contract for **Foldseek** (`monomer_3di`) and **Foldseek-Multimer** (`multimer_complex`) 3D structural homology searches.

It enforces four scientific invariants at validation time:

1. **Physical 3D Coordinate Input**: `query_structure` must be a `.pdb`, `.cif`, or `.mmcif` path or a `${step.output}` handle (validated via `NumericProvenanceAuditor.is_valid_reference`), rejecting bare gene names or amino-acid strings.
2. **Allowlisted Foldseek Databases**: `databases` must be drawn from `afdb50`, `afdb-swissprot`, `pdb100`, `bfvd`, `mgnify_esm30`, `cath50`, `gmgcl_id`, `bfmd`, and `afdb-proteome`.
3. **Structural Quality Thresholds**: Enforces `min_prob` in `[0.0, 1.0]`, `max_evalue > 0.0`, `min_tm_score` in `[0.0, 1.0]`, and `min_lddt` in `[0.0, 1.0]`.
4. **Hit Reconciliation**: Reconciled `hits` (`StructuralSearchHit`) must meet all declared thresholds, reference a declared database, and pass `NumericProvenanceAuditor.is_valid_reference` on optional `artifact_ref` handles.

## Implementation

- **AST Types**: `StructuralSearchMode`, `FoldseekDatabase`, `StructuralSearchHit`, `StructuralSearchContract` in `src/geneforgelang/core/gftypes.py`.
- **Auditor**: `StructuralSearchAuditor` and `StructuralSearchAuditReport` in `src/geneforgelang/core/structural_search.py`.
- **Validator**: `_validate_structural_search_block` in `src/geneforgelang/core/validator.py`.
- **Exemplar**: `examples/features/foldseek_structural_search.gfl`.
