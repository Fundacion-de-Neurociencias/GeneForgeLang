/-
  GFLFormal.EpistemicLattice

  Mechanized verification of the GFL Epistemic Product Lattice
  (mirrors `src/geneforgelang/semantic/lattice.py` and
   `src/geneforgelang/semantic/state_space.py`).
-/

namespace GFLFormal

inductive TruthSupport where
  | contradicted
  | unsupported
  | supported
  deriving DecidableEq, Repr

def TruthSupport.rank : TruthSupport → Nat
  | .contradicted => 0
  | .unsupported  => 1
  | .supported    => 2

inductive TemporalStability where
  | invalidated
  | unstable
  | stable
  deriving DecidableEq, Repr

def TemporalStability.rank : TemporalStability → Nat
  | .invalidated => 0
  | .unstable    => 1
  | .stable      => 2

inductive ObservationalResolution where
  | unresolved
  | lowResolution
  | highResolution
  deriving DecidableEq, Repr

def ObservationalResolution.rank : ObservationalResolution → Nat
  | .unresolved     => 0
  | .lowResolution  => 1
  | .highResolution => 2

inductive EcologicalScope where
  | isolated
  | restricted
  | universal
  deriving DecidableEq, Repr

def EcologicalScope.rank : EcologicalScope → Nat
  | .isolated   => 0
  | .restricted => 1
  | .universal  => 2

inductive ContradictionLoad where
  | superseded
  | contested
  | none
  deriving DecidableEq, Repr

def ContradictionLoad.rank : ContradictionLoad → Nat
  | .superseded => 0
  | .contested  => 1
  | .none       => 2

section EnumOrders

def TruthSupport.min : TruthSupport → TruthSupport → TruthSupport
  | .contradicted, _ | _, .contradicted => .contradicted
  | .unsupported, _  | _, .unsupported  => .unsupported
  | .supported, .supported              => .supported

def TruthSupport.max : TruthSupport → TruthSupport → TruthSupport
  | .supported, _   | _, .supported   => .supported
  | .unsupported, _ | _, .unsupported => .unsupported
  | .contradicted, .contradicted      => .contradicted

def TemporalStability.min : TemporalStability → TemporalStability → TemporalStability
  | .invalidated, _ | _, .invalidated => .invalidated
  | .unstable, _    | _, .unstable    => .unstable
  | .stable, .stable                  => .stable

def TemporalStability.max : TemporalStability → TemporalStability → TemporalStability
  | .stable, _      | _, .stable      => .stable
  | .unstable, _    | _, .unstable    => .unstable
  | .invalidated, .invalidated        => .invalidated

def ObservationalResolution.min :
    ObservationalResolution → ObservationalResolution → ObservationalResolution
  | .unresolved, _    | _, .unresolved    => .unresolved
  | .lowResolution, _ | _, .lowResolution => .lowResolution
  | .highResolution, .highResolution      => .highResolution

def ObservationalResolution.max :
    ObservationalResolution → ObservationalResolution → ObservationalResolution
  | .highResolution, _ | _, .highResolution => .highResolution
  | .lowResolution, _  | _, .lowResolution  => .lowResolution
  | .unresolved, .unresolved                => .unresolved

def EcologicalScope.min : EcologicalScope → EcologicalScope → EcologicalScope
  | .isolated, _   | _, .isolated   => .isolated
  | .restricted, _ | _, .restricted => .restricted
  | .universal, .universal          => .universal

def EcologicalScope.max : EcologicalScope → EcologicalScope → EcologicalScope
  | .universal, _  | _, .universal  => .universal
  | .restricted, _ | _, .restricted => .restricted
  | .isolated, .isolated            => .isolated

def ContradictionLoad.min : ContradictionLoad → ContradictionLoad → ContradictionLoad
  | .superseded, _ | _, .superseded => .superseded
  | .contested, _  | _, .contested  => .contested
  | .none, .none                    => .none

def ContradictionLoad.max : ContradictionLoad → ContradictionLoad → ContradictionLoad
  | .none, _      | _, .none      => .none
  | .contested, _ | _, .contested => .contested
  | .superseded, .superseded      => .superseded

end EnumOrders

structure EpistemicState where
  truthSupport : TruthSupport
  temporalStability : TemporalStability
  observationalResolution : ObservationalResolution
  ecologicalScope : EcologicalScope
  contradictionLoad : ContradictionLoad
  deriving DecidableEq, Repr

def EpistemicState.ideal : EpistemicState :=
  { truthSupport := .supported
    temporalStability := .stable
    observationalResolution := .highResolution
    ecologicalScope := .universal
    contradictionLoad := .none }

def EpistemicState.null : EpistemicState :=
  { truthSupport := .contradicted
    temporalStability := .invalidated
    observationalResolution := .unresolved
    ecologicalScope := .isolated
    contradictionLoad := .superseded }

def EpistemicState.dominates (a b : EpistemicState) : Prop :=
  a.truthSupport.rank ≥ b.truthSupport.rank ∧
  a.temporalStability.rank ≥ b.temporalStability.rank ∧
  a.observationalResolution.rank ≥ b.observationalResolution.rank ∧
  a.ecologicalScope.rank ≥ b.ecologicalScope.rank ∧
  a.contradictionLoad.rank ≥ b.contradictionLoad.rank

def EpistemicState.meet (a b : EpistemicState) : EpistemicState :=
  { truthSupport := TruthSupport.min a.truthSupport b.truthSupport
    temporalStability := TemporalStability.min a.temporalStability b.temporalStability
    observationalResolution :=
      ObservationalResolution.min a.observationalResolution b.observationalResolution
    ecologicalScope := EcologicalScope.min a.ecologicalScope b.ecologicalScope
    contradictionLoad := ContradictionLoad.min a.contradictionLoad b.contradictionLoad }

def EpistemicState.join (a b : EpistemicState) : EpistemicState :=
  { truthSupport := TruthSupport.max a.truthSupport b.truthSupport
    temporalStability := TemporalStability.max a.temporalStability b.temporalStability
    observationalResolution :=
      ObservationalResolution.max a.observationalResolution b.observationalResolution
    ecologicalScope := EcologicalScope.max a.ecologicalScope b.ecologicalScope
    contradictionLoad := ContradictionLoad.max a.contradictionLoad b.contradictionLoad }

/-! ## Lattice Laws -/

theorem EpistemicState.meet_comm (a b : EpistemicState) : a.meet b = b.meet a := by
  cases a with | mk ta sa ra ea ca =>
  cases b with | mk tb sb rb eb cb =>
  simp only [EpistemicState.meet]
  congr 1
  · cases ta <;> cases tb <;> rfl
  · cases sa <;> cases sb <;> rfl
  · cases ra <;> cases rb <;> rfl
  · cases ea <;> cases eb <;> rfl
  · cases ca <;> cases cb <;> rfl

theorem EpistemicState.join_comm (a b : EpistemicState) : a.join b = b.join a := by
  cases a with | mk ta sa ra ea ca =>
  cases b with | mk tb sb rb eb cb =>
  simp only [EpistemicState.join]
  congr 1
  · cases ta <;> cases tb <;> rfl
  · cases sa <;> cases sb <;> rfl
  · cases ra <;> cases rb <;> rfl
  · cases ea <;> cases eb <;> rfl
  · cases ca <;> cases cb <;> rfl

theorem EpistemicState.meet_idem (a : EpistemicState) : a.meet a = a := by
  cases a with | mk ta sa ra ea ca =>
  simp only [EpistemicState.meet]
  congr 1
  · cases ta <;> rfl
  · cases sa <;> rfl
  · cases ra <;> rfl
  · cases ea <;> rfl
  · cases ca <;> rfl

theorem EpistemicState.join_idem (a : EpistemicState) : a.join a = a := by
  cases a with | mk ta sa ra ea ca =>
  simp only [EpistemicState.join]
  congr 1
  · cases ta <;> rfl
  · cases sa <;> rfl
  · cases ra <;> rfl
  · cases ea <;> rfl
  · cases ca <;> rfl

theorem EpistemicState.meet_assoc (a b c : EpistemicState) :
    (a.meet b).meet c = a.meet (b.meet c) := by
  cases a with | mk ta sa ra ea ca =>
  cases b with | mk tb sb rb eb cb =>
  cases c with | mk tc sc rc ec cc =>
  simp only [EpistemicState.meet]
  congr 1
  · cases ta <;> cases tb <;> cases tc <;> rfl
  · cases sa <;> cases sb <;> cases sc <;> rfl
  · cases ra <;> cases rb <;> cases rc <;> rfl
  · cases ea <;> cases eb <;> cases ec <;> rfl
  · cases ca <;> cases cb <;> cases cc <;> rfl

theorem EpistemicState.join_assoc (a b c : EpistemicState) :
    (a.join b).join c = a.join (b.join c) := by
  cases a with | mk ta sa ra ea ca =>
  cases b with | mk tb sb rb eb cb =>
  cases c with | mk tc sc rc ec cc =>
  simp only [EpistemicState.join]
  congr 1
  · cases ta <;> cases tb <;> cases tc <;> rfl
  · cases sa <;> cases sb <;> cases sc <;> rfl
  · cases ra <;> cases rb <;> cases rc <;> rfl
  · cases ea <;> cases eb <;> cases ec <;> rfl
  · cases ca <;> cases cb <;> cases cc <;> rfl

theorem EpistemicState.meet_absorb_join (a b : EpistemicState) :
    a.meet (a.join b) = a := by
  cases a with | mk ta sa ra ea ca =>
  cases b with | mk tb sb rb eb cb =>
  simp only [EpistemicState.meet, EpistemicState.join]
  congr 1
  · cases ta <;> cases tb <;> rfl
  · cases sa <;> cases sb <;> rfl
  · cases ra <;> cases rb <;> rfl
  · cases ea <;> cases eb <;> rfl
  · cases ca <;> cases cb <;> rfl

theorem EpistemicState.join_absorb_meet (a b : EpistemicState) :
    a.join (a.meet b) = a := by
  cases a with | mk ta sa ra ea ca =>
  cases b with | mk tb sb rb eb cb =>
  simp only [EpistemicState.join, EpistemicState.meet]
  congr 1
  · cases ta <;> cases tb <;> rfl
  · cases sa <;> cases sb <;> rfl
  · cases ra <;> cases rb <;> rfl
  · cases ea <;> cases eb <;> rfl
  · cases ca <;> cases cb <;> rfl

theorem EpistemicState.ideal_top (a : EpistemicState) :
    EpistemicState.ideal.dominates a := by
  cases a with | mk t s r e c =>
  refine ⟨?_, ?_, ?_, ?_, ?_⟩
  · cases t <;> simp [EpistemicState.ideal, TruthSupport.rank]
  · cases s <;> simp [EpistemicState.ideal, TemporalStability.rank]
  · cases r <;> simp [EpistemicState.ideal, ObservationalResolution.rank]
  · cases e <;> simp [EpistemicState.ideal, EcologicalScope.rank]
  · cases c <;> simp [EpistemicState.ideal, ContradictionLoad.rank]

theorem EpistemicState.null_bottom (a : EpistemicState) :
    a.dominates EpistemicState.null := by
  cases a with | mk t s r e c =>
  refine ⟨?_, ?_, ?_, ?_, ?_⟩
  · cases t <;> simp [EpistemicState.null, TruthSupport.rank]
  · cases s <;> simp [EpistemicState.null, TemporalStability.rank]
  · cases r <;> simp [EpistemicState.null, ObservationalResolution.rank]
  · cases e <;> simp [EpistemicState.null, EcologicalScope.rank]
  · cases c <;> simp [EpistemicState.null, ContradictionLoad.rank]

/-! ## Valid-State Subspace Closure

Mirrors `SemanticStateSpaceAudit._identify_illegal_states` in
`src/geneforgelang/semantic/state_space.py`:
1. `truthSupport = contradicted → contradictionLoad ≠ none`
2. `temporalStability = invalidated → truthSupport ≠ supported`
3. `contradictionLoad = superseded → truthSupport ≠ supported`
-/

def EpistemicState.isValid (s : EpistemicState) : Prop :=
  (s.truthSupport = .contradicted → s.contradictionLoad ≠ .none) ∧
  (s.temporalStability = .invalidated → s.truthSupport ≠ .supported) ∧
  (s.contradictionLoad = .superseded → s.truthSupport ≠ .supported)

theorem EpistemicState.meet_preserves_valid (a b : EpistemicState)
    (ha : a.isValid) (hb : b.isValid) : (a.meet b).isValid := by
  rcases ha with ⟨ha1, ha2, ha3⟩
  rcases hb with ⟨hb1, hb2, hb3⟩
  cases a with | mk ta sa ra ea ca =>
  cases b with | mk tb sb rb eb cb =>
  refine ⟨?_, ?_, ?_⟩
  · intro h
    cases ta <;> cases tb <;> cases ca <;> cases cb <;>
      simp_all [EpistemicState.meet, TruthSupport.min, ContradictionLoad.min]
  · intro h
    cases sa <;> cases sb <;> cases ta <;> cases tb <;>
      simp_all [EpistemicState.meet, TemporalStability.min, TruthSupport.min]
  · intro h
    cases ca <;> cases cb <;> cases ta <;> cases tb <;>
      simp_all [EpistemicState.meet, ContradictionLoad.min, TruthSupport.min]

theorem EpistemicState.join_preserves_valid (a b : EpistemicState)
    (ha : a.isValid) (hb : b.isValid) : (a.join b).isValid := by
  rcases ha with ⟨ha1, ha2, ha3⟩
  rcases hb with ⟨hb1, hb2, hb3⟩
  cases a with | mk ta sa ra ea ca =>
  cases b with | mk tb sb rb eb cb =>
  refine ⟨?_, ?_, ?_⟩
  · intro h
    cases ta <;> cases tb <;> cases ca <;> cases cb <;>
      simp_all [EpistemicState.join, TruthSupport.max, ContradictionLoad.max]
  · intro h
    cases sa <;> cases sb <;> cases ta <;> cases tb <;>
      simp_all [EpistemicState.join, TemporalStability.max, TruthSupport.max]
  · intro h
    cases ca <;> cases cb <;> cases ta <;> cases tb <;>
      simp_all [EpistemicState.join, ContradictionLoad.max, TruthSupport.max]

end GFLFormal
