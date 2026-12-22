# GFL Formal Verification (`gfl_formal`)

Lean 4 mechanized verification of GeneForgeLang's legislative semantic invariants. No `mathlib` dependency is required.

## Toolchain

Pinned in [`lean-toolchain`](lean-toolchain) to `leanprover/lean4:v4.36.0`.

## Modules & Verified Theorems

- [`GFLFormal/EpistemicLattice.lean`](GFLFormal/EpistemicLattice.lean) (mirrors `src/geneforgelang/semantic/lattice.py` and `state_space.py`):
  - Bounded lattice laws (`meet_comm`, `join_comm`, `meet_assoc`, `join_assoc`, `meet_idem`, `join_idem`, `meet_absorb_join`, `join_absorb_meet`, `ideal_top`, `null_bottom`).
  - Subspace closure (`meet_preserves_valid`, `join_preserves_valid`): proves that both `meet` and `join` stay inside the pruned valid-state subspace.
- [`GFLFormal/EvidenceDFA.lean`](GFLFormal/EvidenceDFA.lean) (mirrors `ContractStateTransitionMatrix` in `src/geneforgelang/semantic/evidence/contract.py`):
  - `no_self_loops`, `superseded_never_supported`, `no_resurrection_without_new_lineage`.
- [`GFLFormal/MultiscaleRFC003.lean`](GFLFormal/MultiscaleRFC003.lean) (invariants from RFC 003):
  - `ScaleLevel` total order (`le_refl`, `le_trans`, `le_antisymm`, `le_total`).
  - Cross-scale bridge invariants (`bridge_never_contradicted`, `bridge_unsatisfied_is_unsupported`, `bridge_monotone_add`).
  - Interaction trajectory invariants (`static_projection_not_injective`, `trajectory_metadata_no_score_promotion`).

## Running Locally (macOS / Mac Studio / Windows / Linux)

```bash
cd formal
lake build
```
