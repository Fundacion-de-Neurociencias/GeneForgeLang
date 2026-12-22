/-
  GFLFormal.MultiscaleRFC003

  Mechanized verification of core invariants proposed in RFC 003:
  - I-SCALE-1: `ScaleLevel` is a total order.
  - I-EV-1: Missing evidence never yields `contradicted`; unsatisfied bridges yield `unsupported`.
  - I-EV-3: Bridge monotonicity under adding a valid evidence contract.
-/

import GFLFormal.EpistemicLattice
import GFLFormal.EvidenceDFA

namespace GFLFormal

inductive ScaleLevel where
  | sequence
  | transcript
  | protein
  | pathway
  | cellular
  | tissue
  | phenotype
  | population
  deriving DecidableEq, Repr

def ScaleLevel.rank : ScaleLevel → Nat
  | .sequence   => 0
  | .transcript => 1
  | .protein    => 2
  | .pathway    => 3
  | .cellular   => 4
  | .tissue     => 5
  | .phenotype  => 6
  | .population => 7

def ScaleLevel.le (a b : ScaleLevel) : Prop := a.rank ≤ b.rank

theorem ScaleLevel.le_refl (a : ScaleLevel) : ScaleLevel.le a a := Nat.le_refl _

theorem ScaleLevel.le_trans {a b c : ScaleLevel}
    (hab : ScaleLevel.le a b) (hbc : ScaleLevel.le b c) : ScaleLevel.le a c :=
  Nat.le_trans hab hbc

theorem ScaleLevel.le_antisymm {a b : ScaleLevel}
    (hab : ScaleLevel.le a b) (hba : ScaleLevel.le b a) : a = b := by
  cases a <;> cases b <;> simp [ScaleLevel.le, ScaleLevel.rank] at hab hba <;> rfl

theorem ScaleLevel.le_total (a b : ScaleLevel) :
    ScaleLevel.le a b ∨ ScaleLevel.le b a :=
  Nat.le_total a.rank b.rank

/-- Minimal abstract evidence contract view for RFC 003 bridge verification. -/
structure ScaleEvidence where
  scale : ScaleLevel
  state : ContradictionState
  minObsMet : Bool
  contextCovered : Bool
  deriving DecidableEq, Repr

structure BridgeRequirement where
  scale : ScaleLevel
  deriving DecidableEq, Repr

def satisfiesReq (r : BridgeRequirement) (e : ScaleEvidence) : Bool :=
  (e.scale == r.scale) &&
  (e.state == .supported) &&
  e.minObsMet &&
  e.contextCovered

def reqListSatisfied (reqs : List BridgeRequirement) (evs : List ScaleEvidence) : Bool :=
  reqs.all (fun r => evs.any (fun e => satisfiesReq r e))

def bridgeTruthSupport (reqs : List BridgeRequirement) (evs : List ScaleEvidence) :
    TruthSupport :=
  if reqListSatisfied reqs evs then .supported else .unsupported

theorem bridge_never_contradicted (reqs : List BridgeRequirement) (evs : List ScaleEvidence) :
    bridgeTruthSupport reqs evs ≠ .contradicted := by
  unfold bridgeTruthSupport
  split <;> simp

theorem bridge_unsatisfied_is_unsupported
    (reqs : List BridgeRequirement) (evs : List ScaleEvidence)
    (h : reqListSatisfied reqs evs = false) :
    bridgeTruthSupport reqs evs = .unsupported := by
  simp [bridgeTruthSupport, h]

theorem bridge_monotone_add
    (reqs : List BridgeRequirement) (evs : List ScaleEvidence) (e : ScaleEvidence)
    (h : reqListSatisfied reqs evs = true) :
    reqListSatisfied reqs (e :: evs) = true := by
  simp only [reqListSatisfied, List.all_eq_true, List.any_eq_true] at h ⊢
  intro r hr
  rcases h r hr with ⟨ev, hev, hsat⟩
  exact ⟨ev, List.mem_cons_of_mem e hev, hsat⟩

/-
  Interaction Trajectory Invariants (RFC 003 Addendum: I-INT-1, I-INT-2)
  - I-INT-1: Static contact projection is not injective on step-indexed
             interaction trajectories (distinct ordered trajectories may
             share the exact same static presence projection).
  - I-INT-2: Metadata-only trajectory annotations (e.g., encoding handles,
             similarity or entropy scores) never change `bridgeTruthSupport`.
-/

/-- Abstract symbolic token representing a single interaction event at a step. -/
abbrev InteractionToken := Nat

/-- Ordered sequence of interaction tokens indexed by transition step `t`. -/
abbrev InteractionTrajectory := List InteractionToken

/-- Static projection erasing temporal order: keeps only whether a token occurred. -/
def staticContains (τ : InteractionTrajectory) (tok : InteractionToken) : Bool :=
  match τ with
  | [] => false
  | h :: t => (h == tok) || staticContains t tok

/-- Two trajectories are statically indistinguishable if they expose the same token set. -/
def staticEquiv (τ₁ τ₂ : InteractionTrajectory) : Prop :=
  ∀ tok : InteractionToken, staticContains τ₁ tok = staticContains τ₂ tok

/-- I-INT-1 witness: distinct step-ordered trajectories can collapse under static projection. -/
theorem static_projection_not_injective :
    ∃ τ₁ τ₂ : InteractionTrajectory, τ₁ ≠ τ₂ ∧ staticEquiv τ₁ τ₂ := by
  refine ⟨[0, 1], [1, 0], ?_, ?_⟩
  · decide
  · intro tok
    simp [staticContains, Bool.or_comm]

/-- Metadata-only attachment pairing a `ScaleEvidence` record with opaque trajectory metadata. -/
structure AnnotatedEvidence (α : Type) where
  evidence : ScaleEvidence
  metadata : α

/-- Forgetful projection into the semantic evidence layer. -/
def stripMetadata {α : Type} (ae : AnnotatedEvidence α) : ScaleEvidence :=
  ae.evidence

/-- I-INT-2: Replacing or adding opaque trajectory metadata leaves `bridgeTruthSupport` invariant. -/
theorem trajectory_metadata_no_score_promotion {α β : Type}
    (reqs : List BridgeRequirement)
    (evs : List ScaleEvidence)
    (m₁ : α) (m₂ : β) :
    bridgeTruthSupport reqs (evs.map (fun e => stripMetadata ⟨e, m₁⟩)) =
    bridgeTruthSupport reqs (evs.map (fun e => stripMetadata ⟨e, m₂⟩)) := by
  simp [stripMetadata]

end GFLFormal
