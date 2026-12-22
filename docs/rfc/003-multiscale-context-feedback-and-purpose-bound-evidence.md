# GFL RFC 003: Multiscale Context, Unrolled Feedback, and Purpose-Bound Evidence

*   **Proposer**: GFL Core Team (Fundación de Neurociencias)
*   **Status**: DRAFT
*   **Created**: 2026-12-08
*   **GFL Version Target**: v2.3.0 (MINOR, additive)

> **Scope.** This RFC changes the GFL language specification only (`docs/spec/`). It defines what can be *stated* and what is *valid*. It does not define how any runtime (GeneForge or a third party) infers, scores, searches or simulates. See [ARCHITECTURAL_DIRECTIVE.md](../architecture/ARCHITECTURAL_DIRECTIVE.md) §4.

---

## 🎯 Summary

The current specification drafts (`state_space.md`, `causal_semantics.md`, `execution_contract.md`, all v0.1) assume a linear, single-scale view of biology: `DNA → RNA → Protein`, binary causal relations, and evidence that is valid only inside one scale. This RFC adds four minimal constructs so that GFL can represent claims about the "dark genome" (rare variants, variants of uncertain significance, non-coding and lincRNA-mediated effects) without forcing them into that view:

1. **Canonical scale axis** (`ScaleLevel`): one ordered set of biological scales, reconciling the two enums that exist today in code.
2. **Context binding** (`ContextState`): every causal relation and evidence contract may carry an explicit context, including tissue and population scope.
3. **Unrolled feedback and joint causation**: cycles in the biological causal graph are allowed only when indexed by transition step; a single n-ary relation, `JOINTLY_CAUSES`, expresses non-additive (synergistic, epistatic) causation.
4. **Purpose-bound evidence requirements**: optional `purpose` and `evidence_requirements` fields on the existing `hypothesis` block, plus a declarative cross-scale evidence bridge.

---

## 🧬 Scientific Motivation

Population-scale whole-genome sequencing reports billions of variants, most of them rare (seen in a handful of genomes) and most of them without functional annotation. For this part of the genome three properties of the current specification become limits:

| Property of v0.1 | Why it fails for the dark genome |
| :--- | :--- |
| Directionality is stated as `DNA → RNA → Protein` | Regulatory RNAs (lincRNAs, enhancer RNAs) act back on chromatin and transcription. Feedback is the mechanism, not an anomaly. |
| Relations are binary (`REGULATES(A, B)`, `CAUSES(A, B)`) | Effects of rare variants often appear only in combination (epistasis, multi-locus burden, context-dependent penetrance). n binary edges cannot state that an effect requires all causes together. |
| Evidence composition is forbidden across `scale_anchor` (`ContractAlgebra.compose` raises; `EvidenceConflictResolver` returns `ISOLATE`) | The questions that matter are cross-scale: does a sequence-level disruption support a phenotype-level claim, in which tissue, in which population? Today GFL can only keep the two pieces of evidence apart. |
| No population or tissue scope in the state space | Most cohorts are dominated by one ancestry. A claim supported in one population is not supported in another, and GFL must be able to say so ([CONSTITUTION.md](../../CONSTITUTION.md) §1.2, *Population Scope*). |

A second motivation is methodological. When the space of possible interactions is too large to enumerate, a model starts from a **purpose**: the phenomenon to be explained, at a given scale and in a given context. The purpose decides which interactions are relevant and which evidence is required. GFL needs a way to *declare* that purpose and those requirements, so that any runtime can be checked against them. How a runtime then searches for the unseen interactions is outside GFL.

---

## 📜 Semantic Specification

### 1. Canonical scale axis (`ScaleLevel`)

GFL defines one totally ordered set of scales:

```text
SEQUENCE < TRANSCRIPT < PROTEIN < PATHWAY < CELLULAR < TISSUE < PHENOTYPE < POPULATION
```

*   `ATOMIC` and `MOLECULAR` (from the code-level `CausalLevel`) are sub-scales: `ATOMIC` refines `PROTEIN` (and `SEQUENCE` for nucleic-acid structure), `MOLECULAR` denotes the span `{SEQUENCE, TRANSCRIPT, PROTEIN}`. They remain valid annotations but are not separate points on the axis.
*   Layers D, R, P and C of `state_space.md` map to `SEQUENCE`, `TRANSCRIPT`, `PROTEIN` and `CELLULAR`. `TISSUE`, `PHENOTYPE` and `POPULATION` are new layers.
*   Non-coding entities are typed by what they are, not by provider: `TRANSCRIPT` gains the subtype attribute `coding_class ∈ {CODING, LINC, ANTISENSE, ENHANCER_RNA, SMALL_RNA, OTHER_NONCODING}`; `SEQUENCE` regions gain `region_class ∈ {CODING, PROMOTER, ENHANCER, INSULATOR, INTRONIC, INTERGENIC, OTHER}`.

**Syntax** (attribute on any entity, relation or evidence contract):

```yaml
scale: TISSUE
```

**Constraint.** A `scale` value outside the axis is a validation error. Provider names (model or database identifiers) must not appear as scale or region classes ([ADR-0002](../adr/0002-syntactic-minimality.md) §3).

### 2. Context binding (`ContextState`)

`ContextState` is the record already named in [architecture.md](../architecture.md) §2.4, made normative and extended:

```yaml
context:
  species: "NCBITaxon:9606"
  tissue: "UBERON:0000955"          # optional
  cell_type: "CL:0000540"           # optional
  developmental_stage: null         # optional
  population_scope:                 # optional
    ancestry: ["EUR"]
    cohort_ids: ["cohort-A"]
  condition: "baseline"             # optional
```

**Context compatibility.** Context `c1` *covers* context `c2` (`c1 ⊒ c2`) when every field set in `c1` is either unset in `c2`'s favour (unset means "any") or equal to, or an ontology ancestor of, the corresponding field in `c2`. Coverage is a partial order.

**Causal rules.**

*   A relation or evidence contract without `context` is read as "context unspecified", not "valid everywhere".
*   **Boundary Integrity** (`causal_semantics.md` §3) generalises from cell types to all context fields: a claim established in context `c` may be used in context `c'` only if `c ⊒ c'` or a declared bridge links them (§4.2).
*   **Population non-transfer.** Evidence whose `population_scope` does not cover a target population must not raise `TruthSupport` for that population. It may be cited as `RESTRICTED` ecological scope (`EcologicalScope.RESTRICTED`).

### 3. Unrolled feedback and joint causation

#### 3.1 Feedback is indexed by transition step

Causal and physical relations (`REGULATES`, `CAUSES`, `INTERACTS`, and §3.2 `JOINTLY_CAUSES`) may carry an optional step index `at` referring to the `TRANSITION_VECTOR` of `state_space.md` §4:

```yaml
- REGULATES: { source: LINC_X, target: GENE_Y, at: t }
- REGULATES: { source: GENE_Y, target: LINC_X, at: t+1 }
```

**Molecular interaction trajectories (`INTERACTS` at `ATOMIC`/`MOLECULAR`).** At the `ATOMIC` and `MOLECULAR` sub-scales (§1), `INTERACTS(A, B)` MAY likewise be indexed by transition step `at` and scoped by a `ContextState` (§2) to denote ordered engagement trajectories rather than collapsing them to a single static binding edge. GFL intentionally does **not** define a provider-specific trajectory encoding or token vocabulary (for example, MD-derived string representations such as STRIPES); such encodings MUST remain external, metadata-only adapters normalized to provider-neutral IR ([ADR-0002](../adr/0002-syntactic-minimality.md) §3).

**Rule (acyclic unrolling).** Let the *unrolled graph* have one node per pair `(entity, step)` and one edge `(A, t) → (B, t+δ)` per relation, where `δ = 0` for relations without `at` and `δ ≥ 1` for relations that declare a later step for the target. A causal graph is valid if and only if its unrolled graph is acyclic.

*   Consequence: a loop `A → B → A` is valid when at least one edge advances the step; an instantaneous loop (all `δ = 0`) is invalid.
*   This rule concerns the **biological** causal graph only. The **epistemic** graph (evidence contracts and their invalidation dependencies) remains strictly acyclic, and no epistemic state may be raised without exogenous evidence ([state_space.py](../../src/geneforgelang/semantic/state_space.py), `detect_illegal_cycles`).

#### 3.2 Joint causation (`JOINTLY_CAUSES`)

```yaml
- JOINTLY_CAUSES:
    sources: [VAR_1, VAR_2, LINC_X]
    target: PHENO_Z
    context: { tissue: "UBERON:0000955" }
```

**Semantics.** `JOINTLY_CAUSES(S, B)` with `|S| ≥ 2` states that the effect on `B` is asserted only when all members of `S` hold together. It does **not** imply `CAUSES(s, B)` for any single `s ∈ S`, nor for any strict subset.

**Constraints.**

*   `|S| ≥ 2`; `JOINTLY_CAUSES({A}, B)` must be written as `CAUSES(A, B)`.
*   Sources may sit at different scales; the target scale must be greater than or equal to the maximum source scale unless a feedback step index is declared (§3.1).
*   GFL does not define the functional form of the interaction (additive, multiplicative, threshold). That is runtime modelling.

### 4. Purpose-bound evidence requirements

#### 4.1 `purpose` and `evidence_requirements` on `hypothesis`

The existing `hypothesis` block (`id`, `description`, `if`, `then`) gains two optional fields:

```yaml
hypothesis:
  id: H_LINC_OBESITY_1
  description: "A lincRNA locus modulates adipose energy balance."
  purpose:
    phenomenon: "adiposity variation not explained by coding variants"
    target_scale: PHENOTYPE
    context:
      species: "NCBITaxon:9606"
      tissue: "UBERON:0001013"        # adipose tissue
      population_scope: { ancestry: ["EUR", "AFR", "EAS"] }
    relevant_scales: [SEQUENCE, TRANSCRIPT, CELLULAR, TISSUE, PHENOTYPE]
  if: "LINC_X disrupted"
  then: "PHENO_ADIPOSITY altered"
  evidence_requirements:
    - scale: SEQUENCE
      min_observability: { identifiability: 0.6, resolution: "base" }
    - scale: TRANSCRIPT
      min_observability: { visibility: 0.5 }
      context: { tissue: "UBERON:0001013" }
    - scale: PHENOTYPE
      min_observability: { reachability: 0.5 }
      population_coverage: ["EUR", "AFR", "EAS"]
  bridge_path: [SEQUENCE, TRANSCRIPT, TISSUE, PHENOTYPE]
```

**Semantics.**

*   `purpose` declares the inquiry scope: the phenomenon, its target scale and context, and the scales considered relevant. Entities and relations outside `relevant_scales` or outside the purpose context may still exist in the state, but they are not counted towards this hypothesis.
*   `evidence_requirements` is a list of requirements. Each names a scale, optional per-dimension lower bounds on the `ObservabilityProfile`, an optional context and an optional `population_coverage`.
*   `bridge_path` is an ordered list of scales from the lowest required scale to `target_scale`. It declares through which scales evidence is allowed to propagate.

#### 4.2 Cross-scale evidence bridge

**Satisfaction.** A requirement `r` is *satisfied* by evidence contract `e` when:

1. `e.scale = r.scale`;
2. `e.contradiction_state = SUPPORTED`;
3. every bound in `r.min_observability` is met by `e.observability`;
4. `e.context ⊒ r.context` (when `r.context` is set);
5. the populations in `e.context.population_scope` cover `r.population_coverage` (when set).

**Bridge rule.** A claim at `target_scale` may reach `TruthSupport = SUPPORTED` through cross-scale evidence only when:

1. every requirement in `evidence_requirements` is satisfied by at least one contract;
2. consecutive scales in `bridge_path` are connected by declared causal relations (direct, `JOINTLY_CAUSES`, or unrolled feedback) whose contexts are compatible with the purpose context.

If either condition fails, the claim's `TruthSupport` is `UNSUPPORTED`. It is never set to `CONTRADICTED` by missing evidence; only contradicting evidence can do that.

**Relation to the current algebra.** `ContractAlgebra.compose` and `EvidenceConflictResolver` keep their behaviour for direct composition across scales (error and `ISOLATE`). The bridge is a separate, declared relation between contracts at different scales; it never merges them into one contract.

#### 4.3 Dark claims

A hypothesis whose `evidence_requirements` are declared but not satisfied is a *dark claim*. It is valid GFL: it records the purpose, the context and the evidence that would be needed. Its causal links may name `UNKNOWN` as cause (Causal Closure, `causal_semantics.md` §4). This gives variants of uncertain significance a first-class, non-promoted representation.

---

## 🔒 Invariants (proposed for mechanised verification)

These invariants follow from §1–§4. They are stated so that they can be proved in Lean 4 (see the companion formal package proposal) and checked by the conformance suite.

| ID | Invariant |
| :--- | :--- |
| I-SCALE-1 | `ScaleLevel` is a total order; `≤` is reflexive, antisymmetric, transitive and total. |
| I-CTX-1 | Context coverage `⊒` is a partial order. |
| I-CTX-2 | Population non-transfer: evidence with population scope `P` never raises `TruthSupport` for a population outside `P`. |
| I-FB-1 | A causal graph is valid iff its step-unrolled graph is acyclic; any loop with all `δ = 0` is rejected. |
| I-FB-2 | The epistemic dependency graph is acyclic regardless of biological feedback. |
| I-JC-1 | `JOINTLY_CAUSES(S, B)` does not entail `CAUSES(s, B)` for any `s ∈ S`. |
| I-EV-1 | Missing evidence never yields `CONTRADICTED`; an unsatisfied bridge yields `UNSUPPORTED`. |
| I-EV-2 | No score promotion: no model score enters the satisfaction test except through declared `ObservabilityProfile` bounds, and no score sets `TruthSupport` directly ([ADR-0002](../adr/0002-syntactic-minimality.md) §5). |
| I-EV-3 | Bridge monotonicity: adding a satisfying contract never lowers the `TruthSupport` a bridge yields; removing or invalidating one never raises it. |
| I-INT-1 | Non-collapsing dynamic equivalence: two interaction trajectories distinct under step-indexed engagement ordering may share the same static `INTERACTS(A, B)` projection; static projection is not injective and does not imply functional equivalence. |
| I-INT-2 | Non-promotion of trajectory metadata: trajectory encodings, similarity scores, entropy statistics, and generative ligand proposals remain `metadata_only` and never alter `TruthSupport`, `EpistemicStatus`, or experimental validation without exogenous evidence ([ADR-0002](../adr/0002-syntactic-minimality.md) §5). |

---

## 📏 Semantic Minimality Audit (ADR-0002)

| Construct | Reducible to an existing primitive? | Decision |
| :--- | :--- | :--- |
| `ScaleLevel` | No. Two incompatible enums exist (`ScaleAnchor`, `CausalLevel`); neither covers tissue or population. Unifying them *removes* a construct. | Add (replaces two). |
| `ContextState` | Already named in `architecture.md` §2.4; this RFC makes it normative. | Promote, no new node. |
| Step index `at` | No. Without it, feedback is indistinguishable from an illegal instantaneous loop. Implemented as an optional attribute on existing relations, not a new relation. | Add attribute. |
| `JOINTLY_CAUSES` | No. A set of binary `CAUSES` edges states that each source suffices; the conjunction is lost. This is formal loss. | Add (one relation). |
| `purpose`, `evidence_requirements`, `bridge_path` | Partially. They extend the existing `hypothesis` block instead of adding a block. | Add optional fields. |
| Step-indexed `INTERACTS` (molecular engagement) | No new primitive. Reuses existing `INTERACTS`, `at` and `ContextState`; provider-specific trajectory strings live in the isolated `interaction_evidence` metadata extension. | Reuse existing; isolate encodings. |

No provider-specific syntax is introduced. No construct carries causal inference rules, scoring functions or search strategies.

---

## 🧱 Backward Compatibility

**MINOR.** Every addition is optional.

*   Scripts without `scale`, `context`, `at`, `JOINTLY_CAUSES`, `purpose` or `evidence_requirements` parse and validate as before.
*   Existing `ScaleAnchor` and `CausalLevel` values map onto `ScaleLevel` (§1). Code keeps both enums until a deprecation window defined in the implementing PR ([deprecation.py](../../src/geneforgelang/governance/deprecation.py)).
*   Golden AST hashes ([ADR-0005](../adr/0005-semantic-behavioral-contract.md)) must not change for existing fixtures. New fixtures are added for the new constructs.

---

## ⚙️ Implementation Impact (Optional)

For the GFL validator (this repository):

*   Add `ScaleLevel`, `ContextState` and coverage to the semantic layer; map `ScaleAnchor` and `CausalLevel`.
*   Validate step-unrolled acyclicity and `JOINTLY_CAUSES` arity.
*   Validate `purpose` / `evidence_requirements` structure and compute bridge satisfaction as a pure function over declared contracts.
*   Add conformance cases for each invariant in §🔒.

For runtimes (GeneForge or others), informative only:

*   A runtime may use `purpose` to restrict its search space and `evidence_requirements` to decide which evidence to acquire. GFL does not prescribe either.
*   A runtime must not report a claim as `SUPPORTED` when the GFL bridge rule yields `UNSUPPORTED`.

---

## 🚫 Alternatives Considered

*   **Allow direct `compose` across scales.** Rejected: it would collapse scales into one contract and lose which scale supports what.
*   **Allow arbitrary cycles in the causal graph.** Rejected: indistinguishable from circular reasoning; the step index keeps the dynamics and removes the ambiguity.
*   **Encode synergy as a numeric interaction term.** Rejected: that is a model choice. GFL states only that the effect requires the conjunction.
*   **A new top-level `inquiry` block.** Rejected under ADR-0002: the existing `hypothesis` block carries the same identity and can be extended.

---

## ⚠️ Unresolved Questions

1.  Should `POPULATION` sit above `PHENOTYPE` on the axis, or be an orthogonal context dimension only? This RFC places it on the axis for population-level claims (prevalence, penetrance) and also in `ContextState` for scoping.
2.  Should `bridge_path` be inferable from declared relations when omitted, or always explicit? Explicit is safer and is the default in this draft.
3.  Which ontology versions (UBERON, CL, HANCESTRO) are normative for coverage, and how are ontology updates versioned?
4.  Should a dark claim carry an explicit marker (`status: DARK`) or is it derived (requirements declared, not satisfied)? Derived in this draft, to avoid a new state.
