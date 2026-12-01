# Virtual Cell Treatment Response & Zero-Shot Drug Context (`virtual_cell`)

`VirtualCellPerturbationContract` (`virtual_cell`) supports CellGemma-inspired treatment-response modeling extensions while remaining 100% backwards-compatible with legacy perturbation contracts:

1. **Treatment-Specific Delta Tracking**: Setting `delta_tracking_only: true` requires a non-empty `baseline_control_ref` (validated via `NumericProvenanceAuditor.is_valid_reference` when using `${step.output}` handles) and supports `resistance_escape_pathways` to capture drug-resistance programs.
2. **Whole-Gene Vocabulary Mode**: `gene_vocabulary_mode` (default `whole_gene_hgnc`) and `gene_vocabulary_size` (default `20000`, must be `> 0`) declare atomic whole-gene tokenization.
3. **Zero-Shot Novel Compound Context**: Setting `is_novel_compound: true` requires both `compound_smiles` and a non-empty `local_ppi_network` of target-neighborhood proteins.

## Implementation

- **AST Types**: `VirtualCellPerturbationContract` in `src/geneforgelang/core/gftypes.py`.
- **Validator**: `_validate_virtual_cell_block` in `src/geneforgelang/core/validator.py`.
- **Exemplar**: `examples/features/cellgemma_treatment_response.gfl`.
