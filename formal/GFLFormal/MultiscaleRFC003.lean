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

end GFLFormal
