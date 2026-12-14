"""IR instructions for the gene-forging language.

Every instruction is an immutable description of a single edit (or analysis)
that can be applied to a :class:`~geneforgelang.ir.state.BiologicalState`.

Design notes
------------
* ``Instruction.apply`` is a *true* abstract method.  ``abc.ABCMeta`` refuses to
  instantiate any subclass that does not implement it, so there is no silent
  ``NotImplementedError`` escape hatch at runtime.
* ``Instruction.to_dict`` has a real, generic implementation (class name +
  public instance attributes) that subclasses may override.
* Sequence-composition analysis is delegated to :mod:`scipy.stats`.  SciPy is a
  hard requirement for those code paths: when it cannot be imported the
  instruction fails closed with :class:`DependencyMissingError` instead of
  returning an approximation or a fabricated value.
"""

from __future__ import annotations

import math
from abc import ABC, abstractmethod
from dataclasses import fields, is_dataclass
from typing import Any

from geneforgelang.ir.state import BiologicalState, Entity

__all__ = [
    "IUPAC_NUCLEOTIDES",
    "CANONICAL_BASES",
    "InstructionError",
    "EntityNotFoundError",
    "ReferenceMismatchError",
    "InvalidSequenceError",
    "DependencyMissingError",
    "Instruction",
    "Substitute",
    "Insert",
    "Delete",
    "Invert",
    "Analyze",
    "validate_iupac",
    "reverse_complement",
    "sequence_metrics",
]

#: Alphabet accepted by the IR (IUPAC ambiguity code N is allowed).
IUPAC_NUCLEOTIDES = frozenset("ACGTN")

#: The four unambiguous bases used for composition statistics.
CANONICAL_BASES: tuple[str, ...] = ("A", "C", "G", "T")

# Watson-Crick complementation (U pairs with A in RNA, N stays ambiguous).
_COMPLEMENT_TABLE = str.maketrans(
    {"A": "T", "C": "G", "G": "C", "T": "A", "U": "A", "N": "N"}
)


class InstructionError(Exception):
    """Base class for every failure raised while applying an instruction."""


class EntityNotFoundError(InstructionError):
    """The instruction targets an entity that is absent from the state."""


class ReferenceMismatchError(InstructionError):
    """The reference allele / coordinate does not match the stored sequence."""


class InvalidSequenceError(InstructionError):
    """A sequence contains characters outside the accepted alphabet."""


class DependencyMissingError(InstructionError):
    """An optional scientific engine (e.g. SciPy) is required but unavailable."""


def validate_iupac(seq: str) -> None:
    """Raise :class:`InvalidSequenceError` if ``seq`` leaves the IUPAC alphabet."""
    if not isinstance(seq, str):
        raise InvalidSequenceError(f"sequence must be a string, got {type(seq).__name__}")
    invalid = set(seq.upper()) - IUPAC_NUCLEOTIDES
    if invalid:
        raise InvalidSequenceError(f"Invalid IUPAC characters: {sorted(invalid)}")


# Backwards-compatible private alias.
_validate_iupac = validate_iupac


def reverse_complement(segment: str) -> str:
    """Return the reverse complement of ``segment`` (RNA ``U`` pairs with ``A``)."""
    validate_iupac(segment)
    return segment.upper().translate(_COMPLEMENT_TABLE)[::-1]


def _require_scipy():
    """Import :mod:`scipy.stats`, failing closed when SciPy is not installed."""
    try:
        from scipy import stats as scipy_stats
    except ImportError as exc:  # pragma: no cover - depends on environment
        raise DependencyMissingError(
            "SciPy is required for sequence composition analysis; "
            "install it with `pip install scipy`."
        ) from exc
    return scipy_stats


def sequence_metrics(sequence: str) -> dict[str, Any]:
    """Compute grounded composition statistics for a nucleotide sequence.

    Entropy is the Shannon entropy of the canonical base distribution
    (categories with zero count are dropped, which is exact because they
    contribute nothing to the sum); the uniformity test is a chi-square
    goodness-of-fit of the A/C/G/T counts against equal expectations.  Both are
    evaluated with :mod:`scipy.stats`.
    """
    if not isinstance(sequence, str):
        raise InvalidSequenceError(f"sequence must be a string, got {type(sequence).__name__}")
    upper = sequence.upper()
    validate_iupac(upper)
    if not upper:
        raise InvalidSequenceError("cannot analyse an empty sequence")

    stats = _require_scipy()

    counts = {base: upper.count(base) for base in sorted(IUPAC_NUCLEOTIDES)}
    canonical = [counts[base] for base in CANONICAL_BASES]
    canonical_total = sum(canonical)
    if canonical_total == 0:
        raise InvalidSequenceError("sequence contains no canonical A/C/G/T bases")

    gc_count = counts["G"] + counts["C"]

    # Zero-count categories contribute exactly 0 to Shannon entropy, so they can
    # be omitted; this also keeps the call well defined for any SciPy version.
    nonzero = [count for count in canonical if count > 0]
    entropy_nats = float(stats.entropy(nonzero))
    entropy_bits = entropy_nats / math.log(2.0)

    expected = [canonical_total / len(CANONICAL_BASES)] * len(CANONICAL_BASES)
    uniformity = stats.chisquare(canonical, f_exp=expected)

    return {
        "length": len(upper),
        "counts": counts,
        "gc_count": gc_count,
        "gc_fraction": gc_count / len(upper),
        "entropy_nats": entropy_nats,
        "entropy_bits": entropy_bits,
        "uniformity_chi2": float(uniformity.statistic),
        "uniformity_p_value": float(uniformity.pvalue),
    }


def _fork_with_entity(state: BiologicalState, gene_id: str) -> tuple[BiologicalState, Entity]:
    """Fork ``state`` and resolve the target entity, or raise."""
    new_state = state.fork()
    gene = new_state.get_entity(gene_id)
    if gene is None:
        raise EntityNotFoundError(f"Entity {gene_id} not found in state")
    return new_state, gene


def _entity_sequence(gene: Entity, gene_id: str, attribute: str = "sequence") -> str:
    seq = gene.get_attr(attribute)
    if seq is None:
        raise ReferenceMismatchError(f"Entity {gene_id} has no {attribute!r}")
    return str(seq)


def _commit_edit(
    new_state: BiologicalState,
    gene: Entity,
    gene_id: str,
    original: str,
    new_seq: str,
) -> BiologicalState:
    """Record the edit on the entity and propagate its effects."""
    if gene.get_attr("original_sequence") is None:
        gene.set_attr("original_sequence", original)
    gene.set_attr("sequence", new_seq)
    gene.set_attr("status", "mutated")
    new_state.propagate_mutation_effects(gene_id)
    return new_state


class Instruction(ABC):
    """Base class for every IR instruction."""

    @abstractmethod
    def apply(self, state: BiologicalState) -> BiologicalState:
        """Return a new state with this instruction applied.

        Implementations must not mutate ``state`` in place; they should start
        from ``state.fork()``.  ``ABCMeta`` prevents instantiation of any
        subclass that leaves this unimplemented.
        """

    def _serializable_attributes(self) -> dict[str, Any]:
        """Collect the instruction's public, JSON-friendly fields."""
        if is_dataclass(self):
            names = [field.name for field in fields(self)]
        else:
            names = [name for name in vars(self) if not name.startswith("_")]
        payload: dict[str, Any] = {}
        for name in names:
            value = getattr(self, name)
            if callable(value) or isinstance(value, (BiologicalState, Entity)):
                continue
            payload[name] = value
        return payload

    def to_dict(self) -> dict[str, Any]:
        """Serialise the instruction as ``{"op": <CLASS NAME>, **attributes}``."""
        payload: dict[str, Any] = {"op": type(self).__name__.upper()}
        payload.update(self._serializable_attributes())
        return payload


class Substitute(Instruction):
    """Single-nucleotide substitution with reference checking."""

    def __init__(self, gene_id: str, position: int, ref: str, alt: str):
        if position < 0:
            raise ValueError("position must be non-negative")
        if len(ref) != 1 or len(alt) != 1:
            raise ValueError("ref and alt must be single nucleotides for Substitute")
        validate_iupac(ref)
        validate_iupac(alt)
        self.gene_id = gene_id
        self.position = position
        self.ref = ref.upper()
        self.alt = alt.upper()

    def apply(self, state: BiologicalState) -> BiologicalState:
        new_state, gene = _fork_with_entity(state, self.gene_id)
        seq = _entity_sequence(gene, self.gene_id)

        if self.position >= len(seq):
            raise ReferenceMismatchError(
                f"Position {self.position} out of bounds for sequence of length {len(seq)}"
            )

        actual = seq[self.position].upper()
        if actual != self.ref:
            raise ReferenceMismatchError(
                f"Reference mismatch at {self.position}: expected {self.ref}, found {actual}"
            )

        new_seq = seq[: self.position] + self.alt + seq[self.position + 1 :]
        return _commit_edit(new_state, gene, self.gene_id, seq, new_seq)

    def to_dict(self) -> dict[str, Any]:
        return {
            "op": "SUBSTITUTE",
            "gene_id": self.gene_id,
            "position": self.position,
            "ref": self.ref,
            "alt": self.alt,
        }

    def __repr__(self) -> str:
        return f"Substitute({self.gene_id}, pos={self.position}, {self.ref}->{self.alt})"


class Insert(Instruction):
    """Insertion of a nucleotide string at an offset."""

    def __init__(self, gene_id: str, position: int, sequence: str):
        if position < 0:
            raise ValueError("position must be non-negative")
        validate_iupac(sequence)
        self.gene_id = gene_id
        self.position = position
        self.sequence = sequence.upper()

    def apply(self, state: BiologicalState) -> BiologicalState:
        new_state, gene = _fork_with_entity(state, self.gene_id)
        seq = _entity_sequence(gene, self.gene_id)

        if self.position > len(seq):
            raise ReferenceMismatchError(
                f"Position {self.position} out of bounds for sequence of length {len(seq)}"
            )

        new_seq = seq[: self.position] + self.sequence + seq[self.position :]
        return _commit_edit(new_state, gene, self.gene_id, seq, new_seq)

    def to_dict(self) -> dict[str, Any]:
        return {
            "op": "INSERT",
            "gene_id": self.gene_id,
            "position": self.position,
            "sequence": self.sequence,
        }

    def __repr__(self) -> str:
        return f"Insert({self.gene_id}, pos={self.position}, len={len(self.sequence)})"


class Delete(Instruction):
    """Deletion of the half-open interval ``[start, end)``."""

    def __init__(self, gene_id: str, start: int, end: int):
        if start < 0 or end < 0 or start >= end:
            raise ValueError("start must be non-negative and less than end")
        self.gene_id = gene_id
        self.start = start
        self.end = end

    def apply(self, state: BiologicalState) -> BiologicalState:
        new_state, gene = _fork_with_entity(state, self.gene_id)
        seq = _entity_sequence(gene, self.gene_id)

        if self.end > len(seq):
            raise ReferenceMismatchError(
                f"End {self.end} out of bounds for sequence of length {len(seq)}"
            )

        new_seq = seq[: self.start] + seq[self.end :]
        return _commit_edit(new_state, gene, self.gene_id, seq, new_seq)

    def to_dict(self) -> dict[str, Any]:
        return {
            "op": "DELETE",
            "gene_id": self.gene_id,
            "start": self.start,
            "end": self.end,
        }

    def __repr__(self) -> str:
        return f"Delete({self.gene_id}, {self.start}:{self.end})"


class Invert(Instruction):
    """Reverse-complement inversion of the half-open interval ``[start, end)``."""

    def __init__(self, gene_id: str, start: int, end: int):
        if start < 0 or end < 0 or start >= end:
            raise ValueError("start must be non-negative and less than end")
        self.gene_id = gene_id
        self.start = start
        self.end = end

    def apply(self, state: BiologicalState) -> BiologicalState:
        new_state, gene = _fork_with_entity(state, self.gene_id)
        seq = _entity_sequence(gene, self.gene_id)

        if self.end > len(seq):
            raise ReferenceMismatchError(
                f"End {self.end} out of bounds for sequence of length {len(seq)}"
            )

        segment = seq[self.start : self.end]
        inverted = reverse_complement(segment)
        new_seq = seq[: self.start] + inverted + seq[self.end :]
        return _commit_edit(new_state, gene, self.gene_id, seq, new_seq)

    def to_dict(self) -> dict[str, Any]:
        return {
            "op": "INVERT",
            "gene_id": self.gene_id,
            "start": self.start,
            "end": self.end,
        }

    def __repr__(self) -> str:
        return f"Invert({self.gene_id}, {self.start}:{self.end})"


class Analyze(Instruction):
    """Measure composition statistics of a gene's sequence.

    The statistics (GC fraction, Shannon entropy in nats/bits and a chi-square
    uniformity test over A/C/G/T) are computed with :mod:`scipy.stats`.  If
    SciPy is unavailable this instruction raises :class:`DependencyMissingError`
    rather than reporting an unverified number.
    """

    def __init__(self, gene_id: str, attribute: str = "sequence") -> None:
        self.gene_id = gene_id
        self.attribute = attribute

    def apply(self, state: BiologicalState) -> BiologicalState:
        new_state, gene = _fork_with_entity(state, self.gene_id)
        seq = _entity_sequence(gene, self.gene_id, self.attribute)

        metrics = sequence_metrics(seq)
        gene.set_attr("metrics", metrics)
        gene.set_attr("last_analysis", "ANALYZE")
        return new_state

    def to_dict(self) -> dict[str, Any]:
        return {
            "op": "ANALYZE",
            "gene_id": self.gene_id,
            "attribute": self.attribute,
        }

    def __repr__(self) -> str:
        return f"Analyze({self.gene_id}, attr={self.attribute!r})"
