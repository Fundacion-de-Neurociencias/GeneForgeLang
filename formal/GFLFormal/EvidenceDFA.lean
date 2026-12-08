/-
  GFLFormal.EvidenceDFA

  Mechanized verification of the EvidenceContract state transition DFA
  (mirrors `ContractStateTransitionMatrix` in
   `src/geneforgelang/semantic/evidence/contract.py`).
-/

namespace GFLFormal

inductive ContradictionState where
  | supported
  | contested
  | conditionallyValid
  | invalidated
  | superseded
  | retracted
  deriving DecidableEq, Repr

inductive TransitionTrigger where
  | conflictDetected
  | invalidationPropagation
  | supersession
  | sourceMutation
  | conflictResolved
  | conditionsProven
  | conditionsFailed
  | newProvenanceLineage
  deriving DecidableEq, Repr

def isValidTransition :
    ContradictionState → ContradictionState → TransitionTrigger → Bool
  | .supported,          .contested,   .conflictDetected        => true
  | .supported,          .invalidated, .invalidationPropagation => true
  | .supported,          .superseded,  .supersession            => true
  | .supported,          .retracted,   .sourceMutation          => true
  | .contested,          .supported,   .conflictResolved        => true
  | .contested,          .invalidated, .invalidationPropagation => true
  | .contested,          .retracted,   .sourceMutation          => true
  | .conditionallyValid, .supported,   .conditionsProven        => true
  | .conditionallyValid, .invalidated, .conditionsFailed        => true
  | .conditionallyValid, .retracted,   .sourceMutation          => true
  | .superseded,         .retracted,   .sourceMutation          => true
  | .invalidated,        .retracted,   .sourceMutation          => true
  | .retracted,          .supported,   .newProvenanceLineage    => true
  | .invalidated,        .supported,   .newProvenanceLineage    => true
  | _,                   _,            _                        => false

theorem no_self_loops (s : ContradictionState) (t : TransitionTrigger) :
    isValidTransition s s t = false := by
  cases s <;> cases t <;> rfl

theorem superseded_never_supported (t : TransitionTrigger) :
    isValidTransition .superseded .supported t = false := by
  cases t <;> rfl

theorem no_resurrection_without_new_lineage
    (s : ContradictionState) (t : TransitionTrigger)
    (hdead : s = .invalidated ∨ s = .retracted)
    (hvalid : isValidTransition s .supported t = true) :
    t = .newProvenanceLineage := by
  rcases hdead with rfl | rfl <;> cases t <;> simp [isValidTransition] at hvalid <;> rfl

end GFLFormal
