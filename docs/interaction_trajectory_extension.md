# Interaction Trajectory Evidence Extension

The `interaction_evidence` extension adds provider-neutral, metadata-only
interoperability for spatio-temporal molecular interaction trajectories (for
example, MD-derived engagement strings such as STRIPES). It is deliberately
isolated from GeneForgeLang's core parser, semantic ontology, epistemic lattice,
contradiction resolution, causal primitives, and compiler logic.

## Design Discipline

This extension follows [ARCHITECTURAL_DIRECTIVE.md](architecture/ARCHITECTURAL_DIRECTIVE.md),
[ADR-0002](adr/0002-syntactic-minimality.md), and the interaction addendum to
[RFC 003](rfc/003-multiscale-context-feedback-and-purpose-bound-evidence.md)
(`I-INT-1`, `I-INT-2`):

- **No provider keywords in core:** encodings such as `stripes_v1` appear only
  as opaque metadata strings, never as grammar primitives or semantic classes.
- **No score promotion:** static similarity, trajectory similarity, entropy
  statistics, and generative scores never raise `TruthSupport`,
  `EpistemicStatus`, or experimental validation state.
- **No execution logic in GFL:** MD simulation, tokenization, trajectory
  alignment, activity-cliff ranking, and molecule generation belong strictly to
  downstream runtimes (such as GeneForge or third-party clients).
- **Amputable outer layer:** removing
  `src/geneforgelang/extensions/interaction_evidence/` leaves core GFL intact.

## Canonical Metadata Nodes

`geneforgelang.extensions.interaction_evidence.bridge.import_interaction_evidence`
normalizes payloads into four metadata-only AST nodes (`semantic_role: metadata_only`):

- `InteractionEntityNode` — participant identifier and role (`target`, `ligand`,
  or custom role metadata)
- `InteractionTrajectoryRefNode` — provider-neutral handle to a trajectory
  (`source`, `reference`, `encoding`, `frame_count`, `time_step_ps`, `conditions`)
- `InteractionPerturbationNode` — declarative metadata for a single-token
  counterfactual edit (`target_index >= 0`, `from_token != to_token`)
- `InteractionScoreNode` — bounded `[0.0, 1.0]` finite non-causal metric
  (`static_similarity`, `dynamic_similarity`, `trajectory_score`, `entropy_score`)

## Separation From Semantics

Allowed operations:

- `trajectory_metadata_attachment`
- `perturbation_annotation`
- `external_reference_linking`

Rejected operations (validated and rejected with `InteractionEvidenceValidationError`):

- `inferred_causal_claims`
- `semantic_completion`
- `rule_synthesis_from_trajectories`
- `score_promotion_to_truth_support`
- `generative_proposal_as_validation`

Consumers must opt in by importing
`geneforgelang.extensions.interaction_evidence.bridge`.

## Adapter Contract

`bridge.py` exposes:

- `validate_interaction_payload(payload)`
- `import_interaction_evidence(payload)`
- `export_interaction_adapter_contract(provider=None)`

The output is a serializable extension AST marked with
`semantic_role: metadata_only`, preserving the invariant:

```text
Semantic ontology unchanged.
```

## Implications for GeneForge and Other GFL Clients

Because GFL maintains a strictly one-directional boundary (*GFL defines
biological truth space; runtimes explore it*), spatio-temporal interaction
languages have their primary impact in **runtimes and clients**, not in GFL's
core grammar:

- **GeneForge (runtime):** may add trajectory-conditioned generation and
  search backends, compare static (e.g., ECFP) vs. dynamic interaction similarity
  to flag candidate activity cliffs, and drive interpretable optimization loops
  via single-token perturbations — while emitting proposals with non-validated
  provenance until exogenous assay evidence arrives.
- **Other clients (MD, docking, wet-lab, auditors):** can exchange
  trajectory references, physical conditions, and perturbation annotations
  through the same provider-neutral contract without coupling to one encoding
  or vendor, and without falsely collapsing distinct dynamic regimes into one
  static equivalence class.
