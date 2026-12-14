"""AlphaFold structure-prediction plugin for the GeneForgeLang runtime.

Design rules enforced by this module
------------------------------------
* No structural data is ever fabricated.  Predictions are produced by a real
  engine installed on the machine (ColabFold, the reference AlphaFold runner,
  Boltz, or any user supplied command line program) and the coordinates plus
  per-residue confidence are parsed from the files that engine writes.
* Missing optional dependencies raise :class:`DependencyMissingError` (or one
  of its subclasses) instead of returning placeholder values.
* No physical or empirical constants are baked in.  Confidence band
  thresholds, model presets, recycle counts, thread counts and timeouts are
  all supplied by the caller through :class:`AlphaFoldConfig`.
"""

from __future__ import annotations

import argparse
import importlib
import importlib.util
import json
import logging
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

__all__ = [
    "GeneForgeLangError",
    "DependencyMissingError",
    "BackendUnavailableError",
    "SequenceValidationError",
    "PredictionError",
    "AtomRecord",
    "ResidueConfidence",
    "ParsedStructure",
    "StructurePrediction",
    "BackendSpec",
    "AlphaFoldConfig",
    "AlphaFoldPlugin",
    "PLUGIN_NAME",
    "PLUGIN_VERSION",
    "PLUGIN_DESCRIPTION",
    "module_available",
    "require_module",
    "authoritative_alphabet",
    "normalize_sequence",
    "read_fasta",
    "default_backends",
    "find_structures",
    "select_structure",
    "load_structure",
    "parse_plddt_from_pdb",
    "parse_plddt_from_mmcif",
    "confidence_report",
    "superpose_rmsd",
    "plugin_metadata",
    "register",
    "entry_point",
    "create_plugin",
    "main",
]

LOGGER = logging.getLogger("geneforgelang.plugins.alphafold")

PLUGIN_NAME = "alphafold"
PLUGIN_VERSION = "1.0.0"
PLUGIN_DESCRIPTION = (
    "Protein structure prediction through a locally installed AlphaFold engine "
    "(ColabFold, the reference AlphaFold runner, Boltz or a user supplied command)."
)

PARSEABLE_SUFFIXES: Tuple[str, ...] = (".pdb", ".cif")
_PREFERRED_NAME_MARKERS: Tuple[str, ...] = ("ranked_0", "predicted", "ranked", "model", "structure")
_UNSAFE_STEM = re.compile(r"[^A-Za-z0-9_.-]+")
_FASTA_LINE_WIDTH = 60  # conventional FASTA wrapping width, not a physical constant


# --------------------------------------------------------------------------- #
# Errors
# --------------------------------------------------------------------------- #
class GeneForgeLangError(RuntimeError):
    """Base class for every error raised by this plugin."""


class DependencyMissingError(GeneForgeLangError):
    """Raised when an optional dependency required for a code path is absent."""

    def __init__(
        self,
        message: str,
        *,
        package: Optional[str] = None,
        install_hint: Optional[str] = None,
    ) -> None:
        super().__init__(message)
        self.package = package
        self.install_hint = install_hint or (f"pip install {package}" if package else None)

    def __str__(self) -> str:  # pragma: no cover - trivial formatting
        base = super().__str__()
        if self.install_hint:
            return f"{base} [install with: {self.install_hint}]"
        return base


class BackendUnavailableError(DependencyMissingError):
    """Raised when no structure prediction engine could be located."""


class SequenceValidationError(GeneForgeLangError):
    """Raised when the input cannot be interpreted as a protein sequence."""


class PredictionError(GeneForgeLangError):
    """Raised when the external engine fails or produces unusable output."""


# --------------------------------------------------------------------------- #
# Dependency helpers
# --------------------------------------------------------------------------- #
def module_available(name: str) -> bool:
    """Return ``True`` when ``name`` can be located without importing it."""
    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ValueError, AttributeError, TypeError):
        return False


def require_module(name: str, install_hint: Optional[str] = None) -> Any:
    """Import ``name`` or raise :class:`DependencyMissingError`."""
    try:
        return importlib.import_module(name)
    except ImportError as exc:
        raise DependencyMissingError(
            f"Python package {name!r} is required for this operation but is not installed.",
            package=name,
            install_hint=install_hint or f"pip install {name}",
        ) from exc


def authoritative_alphabet() -> Optional[frozenset]:
    """Return the IUPAC one-letter protein alphabet from an installed package.

    ``None`` is returned when no crystallography/bioinformatics package that
    publishes the alphabet is installed; callers then fall back to a plain
    ASCII letter check rather than to a hard coded symbol table.
    """
    try:
        iupac = importlib.import_module("Bio.Data.IUPACData")
        letters = frozenset(getattr(iupac, "protein_letters", ()) or ())
        if letters:
            return letters
    except (ImportError, AttributeError, TypeError):
        pass
    try:
        biotite = importlib.import_module("biotite")
        probe = biotite.sequence.ProteinSequence("ACDEFGHIKLMNPQRSTVWY")
        letters = frozenset(str(probe))
        if letters:
            return letters
    except Exception:  # noqa: BLE001 - any biotite import/usage problem is fine here
        pass
    return None


def normalize_sequence(
    sequence: Any,
    *,
    alphabet: Optional[frozenset] = None,
    strict: bool = False,
) -> str:
    """Validate and clean a protein sequence, returning the canonical string."""
    if not isinstance(sequence, str):
        raise SequenceValidationError(
            f"sequence must be a string, received {type(sequence).__name__}"
        )
    cleaned = "".join(sequence.split()).upper()
    if not cleaned:
        raise SequenceValidationError("sequence is empty after removing whitespace")

    if alphabet is None:
        alphabet = authoritative_alphabet()

    if alphabet is not None:
        unknown = sorted(set(cleaned) - alphabet)
        if unknown:
            message = (
                "sequence contains characters outside the IUPAC protein alphabet: "
                + ", ".join(unknown)
            )
            if strict:
                raise SequenceValidationError(message)
            LOGGER.warning("%s (kept because strict=False)", message)
    else:
        illegal = sorted(ch for ch in cleaned if not ch.isascii() or not ch.isalpha())
        if illegal:
            raise SequenceValidationError(
                "sequence contains non-alphabetic characters: " + ", ".join(illegal)
            )
    return cleaned


def read_fasta(path: Any) -> Tuple[Tuple[str, str], ...]:
    """Parse a FASTA file into ``(header, sequence)`` pairs."""
    target = Path(path).expanduser()
    if not target.is_file():
        raise FileNotFoundError(f"FASTA file {target} not found")
    records: List[Tuple[str, List[str]]] = []
    for raw in target.read_text(encoding="utf-8", errors="replace").splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.startswith(">"):
            records.append((line[1:].strip(), []))
        elif records:
            records[-1][1].append(line)
        else:
            raise SequenceValidationError(f"{target} does not start with a FASTA header")
    return tuple((header, "".join(parts)) for header, parts in records)


# --------------------------------------------------------------------------- #
# Structure parsing
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class AtomRecord:
    """A single ATOM/HETATM record read from a PDB or mmCIF file."""

    serial: int
    name: str
    residue_name: str
    residue_seq: int
    chain: str
    x: float
    y: float
    z: float
    occupancy: float
    b_factor: float


@dataclass(frozen=True)
class ResidueConfidence:
    """Per-residue confidence (AlphaFold pLDDT is stored in the B-factor)."""

    chain: str
    residue_seq: int
    residue_name: str
    plddt: float


@dataclass(frozen=True)
class ParsedStructure:
    """Coordinates and chains extracted from a structure file."""

    path: Path
    format: str
    atoms: Tuple[AtomRecord, ...]
    chains: Tuple[str, ...]

    def atom_names(self) -> Tuple[str, ...]:
        return tuple(dict.fromkeys(atom.name for atom in self.atoms))

    def coordinates(self, atom_name: str = "CA") -> Tuple[Tuple[float, float, float], ...]:
        coords = [(a.x, a.y, a.z) for a in self.atoms if a.name == atom_name]
        if not coords:
            raise PredictionError(f"no {atom_name!r} atoms found in {self.path}")
        return tuple(coords)

    def residue_plddt(self) -> Tuple[ResidueConfidence, ...]:
        grouped: Dict[Tuple[str, int, str], List[float]] = {}
        alpha_carbon: Dict[Tuple[str, int, str], float] = {}
        for atom in self.atoms:
            key = (atom.chain, atom.residue_seq, atom.residue_name)
            grouped.setdefault(key, []).append(atom.b_factor)
            if atom.name == "CA" and key not in alpha_carbon:
                alpha_carbon[key] = atom.b_factor
        residues: List[ResidueConfidence] = []
        for key, values in grouped.items():
            plddt = alpha_carbon.get(key)
            if plddt is None:
                plddt = sum(values) / len(values)
            residues.append(
                ResidueConfidence(
                    chain=key[0],
                    residue_seq=key[1],
                    residue_name=key[2],
                    plddt=float(plddt),
                )
            )
        residues.sort(key=lambda item: (item.chain, item.residue_seq))
        return tuple(residues)


def _parse_int(value: Any, default: int = 0) -> int:
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return default


def _parse_float(value: Any, default: float) -> float:
    try:
        return float(str(value).strip())
    except (TypeError, ValueError):
        return default


def _parse_pdb_text(text: str) -> List[AtomRecord]:
    atoms: List[AtomRecord] = []
    serial = 0
    for line in text.splitlines():
        record_type = line[0:6].strip().upper()
        if record_type not in ("ATOM", "HETATM"):
            continue
        if len(line) < 54:
            continue
        altloc = line[16:17].strip()
        if altloc and altloc not in ("A", "1"):
            continue
        try:
            x = float(line[30:38])
            y = float(line[38:46])
            z = float(line[46:54])
        except ValueError:
            continue
        serial += 1
        atoms.append(
            AtomRecord(
                serial=serial,
                name=line[12:16].strip(),
                residue_name=line[17:20].strip(),
                residue_seq=_parse_int(line[22:26], 0),
                chain=(line[21:22].strip() or "?") + line[26:27].strip(),
                x=x,
                y=y,
                z=z,
                occupancy=_parse_float(line[54:60], 1.0),
                b_factor=_parse_float(line[60:66], 0.0),
            )
        )
    return atoms


def _parse_mmcif_text(text: str) -> List[AtomRecord]:
    lines = text.splitlines()
    tags: List[str] = []
    header_start = -1
    for position, line in enumerate(lines):
        stripped = line.strip()
        if stripped.startswith("_atom_site."):
            if not tags:
                header_start = position
            tags.append(stripped.split()[0])
        elif tags:
            break
    if header_start < 0:
        raise PredictionError("mmCIF text does not contain an _atom_site loop")

    index = {tag: position for position, tag in enumerate(tags)}
    required = (
        "_atom_site.group_PDB",
        "_atom_site.label_atom_id",
        "_atom_site.label_comp_id",
        "_atom_site.label_seq_id",
        "_atom_site.Cartn_x",
        "_atom_site.Cartn_y",
        "_atom_site.Cartn_z",
        "_atom_site.B_iso_or_equiv",
    )
    missing = [tag for tag in required if tag not in index]
    if missing:
        raise PredictionError(
            "mmCIF _atom_site loop is missing column(s): " + ", ".join(missing)
        )

    column_count = len(tags)
    atoms: List[AtomRecord] = []
    serial = 0
    for line in lines[header_start + column_count:]:
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if stripped.startswith("_") or stripped.startswith("loop_") or stripped.startswith("data_"):
            break
        columns = stripped.split()
        if len(columns) < column_count:
            continue
        try:
            group = columns[index["_atom_site.group_PDB"]]
            if group not in ("ATOM", "HETATM"):
                continue
            altloc_tag = "_atom_site.label_alt_id"
            if altloc_tag in index:
                altloc = columns[index[altloc_tag]]
                if altloc not in (".", "?", "", "A"):
                    continue
            chain = "?"
            for tag in ("_atom_site.auth_asym_id", "_atom_site.label_asym_id"):
                if tag in index and columns[index[tag]] not in (".", "?", ""):
                    chain = columns[index[tag]]
                    break
            x = float(columns[index["_atom_site.Cartn_x"]])
            y = float(columns[index["_atom_site.Cartn_y"]])
            z = float(columns[index["_atom_site.Cartn_z"]])
            occupancy_tag = "_atom_site.occupancy"
            occupancy = (
                _parse_float(columns[index[occupancy_tag]], 1.0)
                if occupancy_tag in index
                else 1.0
            )
        except (KeyError, IndexError, ValueError):
            continue
        serial += 1
        atoms.append(
            AtomRecord(
                serial=serial,
                name=columns[index["_atom_site.label_atom_id"]].strip('"'),
                residue_name=columns[index["_atom_site.label_comp_id"]],
                residue_seq=_parse_int(columns[index["_atom_site.label_seq_id"]], 0),
                chain=chain,
                x=x,
                y=y,
                z=z,
                occupancy=occupancy,
                b_factor=_parse_float(columns[index["_atom_site.B_iso_or_equiv"]], 0.0),
            )
        )
    return atoms


def _looks_like_mmcif(text: str) -> bool:
    for line in text.splitlines()[:200]:
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        return stripped.startswith("data_") or stripped.startswith("_")
    return False


def load_structure(path: Any) -> ParsedStructure:
    """Read a PDB or mmCIF file from disk and return its parsed contents."""
    target = Path(path).expanduser()
    if not target.is_file():
        raise PredictionError(f"structure file {target} does not exist")
    try:
        text = target.read_text(encoding="utf-8", errors="replace")
    except OSError as exc:
        raise PredictionError(f"could not read {target}: {exc}") from exc

    suffix = target.suffix.lower()
    if suffix == ".cif" or (suffix not in PARSEABLE_SUFFIXES and _looks_like_mmcif(text)):
        atoms = _parse_mmcif_text(text)
        fmt = "cif"
    else:
        atoms = _parse_pdb_text(text)
        fmt = "pdb"

    if not atoms:
        raise PredictionError(f"no ATOM/HETATM records found in {target}")
    chains = tuple(dict.fromkeys(atom.chain for atom in atoms))
    return ParsedStructure(path=target, format=fmt, atoms=tuple(atoms), chains=chains)


def parse_plddt_from_pdb(path: Any) -> Tuple[ResidueConfidence, ...]:
    """Per-residue confidence extracted from a PDB file."""
    return load_structure(path).residue_plddt()


def parse_plddt_from_mmcif(path: Any) -> Tuple[ResidueConfidence, ...]:
    """Per-residue confidence extracted from an mmCIF file."""
    return load_structure(path).residue_plddt()


def find_structures(directory: Any) -> Tuple[Path, ...]:
    """Return every parseable structure file below ``directory``."""
    root = Path(directory)
    if not root.exists():
        return ()
    found = [
        candidate
        for candidate in sorted(root.rglob("*"))
        if candidate.is_file() and candidate.suffix.lower() in PARSEABLE_SUFFIXES
    ]
    return tuple(found)


def select_structure(paths: Sequence[Path], preference: str = "ranked") -> Path:
    """Pick the structure that should be reported for a prediction job."""
    candidates = list(paths)
    if not candidates:
        raise PredictionError("no candidate structure files were supplied")
    if len(candidates) == 1:
        return candidates[0]
    choice = str(preference).lower()
    if choice == "first":
        return candidates[0]
    if choice == "last":
        return candidates[-1]
    for candidate in candidates:
        if "ranked_0" in candidate.name:
            return candidate
    for marker in _PREFERRED_NAME_MARKERS:
        for candidate in candidates:
            if marker in candidate.name.lower():
                return candidate
    return candidates[0]


def confidence_report(
    values: Sequence[float],
    bands: Sequence[Tuple[str, float]] = (),
) -> Dict[str, Any]:
    """Summarise per-residue confidence values.

    ``bands`` must be supplied by the caller as ``(label, threshold)`` pairs;
    this module deliberately ships with no default thresholds.
    """
    data = [float(value) for value in values]
    report: Dict[str, Any] = {
        "residues": len(data),
        "mean": (sum(data) / len(data)) if data else None,
        "minimum": min(data) if data else None,
        "maximum": max(data) if data else None,
    }
    if bands:
        counts: Dict[str, int] = {str(label): 0 for label, _ in bands}
        for value in data:
            for label, threshold in bands:
                if value >= float(threshold):
                    counts[str(label)] += 1
                    break
        report["bands"] = counts
    return report


def superpose_rmsd(reference: Any, mobile: Any, atom_name: str = "CA") -> float:
    """Kabsch superposition RMSD between two structure files.

    Requires NumPy; raises :class:`DependencyMissingError` when it is absent.
    """
    numpy = require_module("numpy", install_hint="pip install numpy")
    ref_structure = load_structure(reference)
    mob_structure = load_structure(mobile)
    ref_coords = ref_structure.coordinates(atom_name)
    mob_coords = mob_structure.coordinates(atom_name)
    count = min(len(ref_coords), len(mob_coords))
    if count < 3:
        raise PredictionError(
            f"at least 3 matching {atom_name!r} atoms are needed to superpose "
            f"(found {count})"
        )
    reference_matrix = numpy.asarray(ref_coords[:count], dtype=float)
    mobile_matrix = numpy.asarray(mob_coords[:count], dtype=float)
    ref_centered = reference_matrix - reference_matrix.mean(axis=0)
    mob_centered = mobile_matrix - mobile_matrix.mean(axis=0)
    correlation = mob_centered.T @ ref_centered
    u_matrix, _singular, vt_matrix = numpy.linalg.svd(correlation)
    rotation = vt_matrix.T @ u_matrix.T
    if float(numpy.linalg.det(rotation)) < 0.0:
        vt_matrix = vt_matrix.copy()
        vt_matrix[-1, :] = -vt_matrix[-1, :]
        rotation = vt_matrix.T @ u_matrix.T
    transformed = mob_centered @ rotation.T
    squared = ((transformed - ref_centered) ** 2).sum(axis=1)
    return float(numpy.sqrt(squared.mean()))


# --------------------------------------------------------------------------- #
# Backends
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class BackendSpec:
    """Description of a structure prediction engine."""

    name: str
    kind: str  # "cli" or "custom"
    executable: Optional[str] = None
    module: Optional[str] = None
    install_hint: str = ""
    description: str = ""

    def is_available(self) -> bool:
        if self.kind == "custom":
            return True
        if not self.executable:
            return False
        if shutil.which(self.executable) is not None:
            return True
        return Path(self.executable).expanduser().is_file()

    def resolved_executable(self) -> str:
        if not self.executable:
            raise BackendUnavailableError(
                f"backend {self.name!r} does not declare an executable",
                install_hint=self.install_hint or None,
            )
        located = shutil.which(self.executable)
        if located:
            return located
        direct = Path(self.executable).expanduser()
        if direct.is_file():
            return str(direct)
        raise BackendUnavailableError(
            f"executable {self.executable!r} for backend {self.name!r} was not found",
            install_hint=self.install_hint or None,
        )

    def build_command(
        self,
        config: "AlphaFoldConfig",
        fasta: Path,
        outdir: Path,
        name: str,
    ) -> List[str]:
        """Build the command line that runs this backend."""
        if self.kind == "custom":
            template = tuple(config.command or ())
            if not template:
                raise BackendUnavailableError(
                    "a custom backend requires AlphaFoldConfig.command to be set",
                    install_hint="pass command=('--my-predictor', '{fasta}', '{outdir}')",
                )
            command = [
                part.replace("{fasta}", str(fasta))
                .replace("{outdir}", str(outdir))
                .replace("{name}", name)
                for part in template
            ]
            return command + [str(arg) for arg in config.extra_args]

        executable = self.resolved_executable()
        if self.name == "colabfold":
            command = [executable, str(fasta), str(outdir)]
            if config.model_preset:
                command += ["--model-type", config.model_preset]
            if config.num_recycles is not None:
                command += ["--num-recycle", str(int(config.num_recycles))]
            if config.num_models is not None:
                command += ["--num-models", str(int(config.num_models))]
            if config.num_seeds is not None:
                command += ["--num-seeds", str(int(config.num_seeds))]
            if config.use_amber:
                command.append("--use-amber")
            if config.threads is not None:
                command += ["--threads", str(int(config.threads))]
            return command + [str(arg) for arg in config.extra_args]

        if self.name in ("alphafold", "run_alphafold"):
            command = [
                executable,
                "--fasta_paths",
                str(fasta),
                "--output_dir",
                str(outdir),
            ]
            if config.data_dir:
                command += ["--data_dir", str(Path(config.data_dir).expanduser())]
            if config.model_preset:
                command += ["--model_preset", config.model_preset]
            if config.db_preset:
                command += ["--db_preset", config.db_preset]
            if config.use_gpu:
                command.append("--use_gpu")
            return command + [str(arg) for arg in config.extra_args]

        if self.name == "boltz":
            command = [executable, "predict", str(fasta), "--out_dir", str(outdir)]
            return command + [str(arg) for arg in config.extra_args]

        return [executable, str(fasta), str(outdir)] + [str(arg) for arg in config.extra_args]


def default_backends() -> Tuple[BackendSpec, ...]:
    """Backends probed, in order of preference, when none is requested."""
    return (
        BackendSpec(
            name="colabfold",
            kind="cli",
            executable="colabfold_batch",
            install_hint="pip install colabfold[alphafold]  # or conda install -c conda-forge colabfold",
            description="ColabFold batch runner driving AlphaFold2/AlphaFold3 weights.",
        ),
        BackendSpec(
            name="alphafold",
            kind="cli",
            executable="run_alphafold.py",
            install_hint="clone the AlphaFold repository and place run_alphafold.py on PATH",
            description="Reference AlphaFold prediction script.",
        ),
        BackendSpec(
            name="boltz",
            kind="cli",
            executable="boltz",
            install_hint="pip install boltz",
            description="Boltz structure prediction command line interface.",
        ),
        BackendSpec(
            name="custom",
            kind="custom",
            install_hint="set AlphaFoldConfig.command to your prediction program",
            description="User supplied command line program.",
        ),
    )


# --------------------------------------------------------------------------- #
# Configuration and results
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class AlphaFoldConfig:
    """Runtime configuration for :class:`AlphaFoldPlugin`."""

    backend: Optional[str] = None
    command: Optional[Tuple[str, ...]] = None
    work_dir: Optional[Path] = None
    output_dir: Optional[Path] = None
    model_preset: Optional[str] = None
    db_preset: Optional[str] = None
    data_dir: Optional[Path] = None
    num_recycles: Optional[int] = None
    num_models: Optional[int] = None
    num_seeds: Optional[int] = None
    use_amber: bool = False
    use_gpu: bool = False
    threads: Optional[int] = None
    extra_args: Tuple[str, ...] = ()
    timeout: Optional[float] = None
    env: Mapping[str, str] = field(default_factory=dict)
    keep_workdir: bool = False
    structure_preference: str = "ranked"
    confidence_bands: Tuple[Tuple[str, float], ...] = ()

    def __post_init__(self) -> None:
        if self.command is not None and not isinstance(self.command, tuple):
            object.__setattr__(self, "command", tuple(str(item) for item in self.command))
        if self.extra_args and not isinstance(self.extra_args, tuple):
            object.__setattr__(self, "extra_args", tuple(str(item) for item in self.extra_args))
        if self.confidence_bands and not isinstance(self.confidence_bands, tuple):
            object.__setattr__(
                self,
                "confidence_bands",
                tuple((str(label), float(threshold)) for label, threshold in self.confidence_bands),
            )
        preference = str(self.structure_preference).lower()
        if preference not in ("ranked", "first", "last"):
            raise ValueError("structure_preference must be one of: ranked, first, last")
        object.__setattr__(self, "structure_preference", preference)
        if self.timeout is not None and float(self.timeout) <= 0:
            raise ValueError("timeout must be a positive number of seconds")


@dataclass(frozen=True)
class StructurePrediction:
    """Result of a successful prediction run."""

    sequence: str
    name: str
    backend: str
    structure_path: Path
    format: str
    atoms: Tuple[AtomRecord, ...]
    residue_confidences: Tuple[ResidueConfidence, ...]
    mean_plddt: Optional[float]
    confidence: Mapping[str, Any] = field(default_factory=dict)
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "plugin": PLUGIN_NAME,
            "name": self.name,
            "backend": self.backend,
            "structure": str(self.structure_path),
            "format": self.format,
            "sequence_length": len(self.sequence),
            "atom_count": len(self.atoms),
            "residue_count": len(self.residue_confidences),
            "mean_plddt": self.mean_plddt,
            "confidence": dict(self.confidence),
            "metadata": dict(self.metadata),
        }


# --------------------------------------------------------------------------- #
# Plugin
# --------------------------------------------------------------------------- #
def _safe_stem(name: Any) -> str:
    stem = _UNSAFE_STEM.sub("_", str(name).strip())
    return (stem or "prediction")[:128]


def _fasta_text(sequence: str, name: str) -> str:
    lines = [f">{name}"]
    for start in range(0, len(sequence), _FASTA_LINE_WIDTH):
        lines.append(sequence[start:start + _FASTA_LINE_WIDTH])
    return "\n".join(lines) + "\n"


def _ranking_metadata(outdir: Path) -> Dict[str, Any]:
    for candidate in sorted(outdir.rglob("ranking_debug.json")):
        try:
            with candidate.open("r", encoding="utf-8") as handle:
                data = json.load(handle)
        except (OSError, ValueError) as exc:
            LOGGER.warning("could not read %s: %s", candidate, exc)
            continue
        if isinstance(data, dict):
            return {"ranking_debug": data, "ranking_debug_path": str(candidate)}
    return {}


class AlphaFoldPlugin:
    """GeneForgeLang plugin that predicts structures with a local engine."""

    name = PLUGIN_NAME
    version = PLUGIN_VERSION

    def __init__(
        self,
        config: Optional[AlphaFoldConfig] = None,
        *,
        backends: Optional[Sequence[BackendSpec]] = None,
    ) -> None:
        self.config = config if config is not None else AlphaFoldConfig()
        self._backends: Tuple[BackendSpec, ...] = (
            tuple(backends) if backends is not None else default_backends()
        )
        self._temporary_dirs: List[Path] = []
        self._logger = LOGGER.getChild("plugin")

    # -- introspection ----------------------------------------------------- #
    def available_backends(self) -> Tuple[BackendSpec, ...]:
        return tuple(spec for spec in self._backends if spec.is_available())

    def backend_report(self) -> List[Dict[str, Any]]:
        return [
            {
                "name": spec.name,
                "kind": spec.kind,
                "executable": spec.executable,
                "module": spec.module,
                "available": spec.is_available(),
                "install_hint": spec.install_hint,
                "description": spec.description,
            }
            for spec in self._backends
        ]

    def resolve_backend(self, name: Optional[str] = None) -> BackendSpec:
        candidates = list(self._backends)
        if name is not None:
            for spec in candidates:
                if spec.name == name:
                    if not spec.is_available():
                        raise BackendUnavailableError(
                            f"structure prediction backend {name!r} is not installed",
                            install_hint=spec.install_hint or None,
                        )
                    return spec
            known = ", ".join(sorted(spec.name for spec in candidates))
            raise BackendUnavailableError(
                f"unknown backend {name!r}; known backends: {known}"
            )
        for spec in candidates:
            if spec.is_available():
                return spec
        hints = "; ".join(
            f"{spec.name}: {spec.install_hint}" for spec in candidates if spec.install_hint
        )
        raise BackendUnavailableError(
            "no AlphaFold structure prediction engine could be located on this machine",
            install_hint=hints or None,
        )

    # -- execution --------------------------------------------------------- #
    def _prepare_workdir(self) -> Path:
        if self.config.work_dir is not None:
            path = Path(self.config.work_dir).expanduser().resolve()
            path.mkdir(parents=True, exist_ok=True)
            return path
        path = Path(tempfile.mkdtemp(prefix="geneforge-alphafold-"))
        self._temporary_dirs.append(path)
        return path

    def _run_command(self, command: Sequence[str], cwd: Path) -> subprocess.CompletedProcess:
        self._logger.debug("running: %s", " ".join(shlex.quote(str(part)) for part in command))
        environment = dict(os.environ)
        environment.update({str(key): str(value) for key, value in self.config.env.items()})
        try:
            return subprocess.run(
                [str(part) for part in command],
                cwd=str(cwd),
                env=environment,
                capture_output=True,
                text=True,
                timeout=self.config.timeout,
                check=False,
            )
        except FileNotFoundError as exc:
            raise BackendUnavailableError(
                f"prediction engine {command[0]!r} could not be executed",
                install_hint=str(command[0]),
            ) from exc
        except subprocess.TimeoutExpired as exc:
            raise PredictionError(
                f"prediction engine timed out after {exc.timeout} seconds"
            ) from exc
        except OSError as exc:
            raise PredictionError(f"could not launch prediction engine: {exc}") from exc

    def _publish(self, source: Path, stem: str) -> Path:
        if self.config.output_dir is None:
            return source
        destination_dir = Path(self.config.output_dir).expanduser()
        destination_dir.mkdir(parents=True, exist_ok=True)
        destination = destination_dir / f"{stem}{source.suffix.lower()}"
        shutil.copy2(source, destination)
        return destination

    def predict(
        self,
        sequence: Any,
        *,
        name: Optional[str] = None,
        backend: Optional[str] = None,
    ) -> StructurePrediction:
        """Run a structure prediction for a single protein sequence."""
        cleaned = normalize_sequence(sequence)
        spec = self.resolve_backend(backend if backend is not None else self.config.backend)
        stem = _safe_stem(name) if name is not None else "prediction"

        workdir = self._prepare_workdir()
        fasta = workdir / f"{stem}.fasta"
        fasta.write_text(_fasta_text(cleaned, stem), encoding="utf-8")
        outdir = workdir / "output"
        outdir.mkdir(parents=True, exist_ok=True)

        command = spec.build_command(self.config, fasta, outdir, stem)
        started = time.monotonic()
        completed = self._run_command(command, workdir)
        elapsed = time.monotonic() - started

        if completed.returncode != 0:
            tail = (completed.stderr or completed.stdout or "").strip().splitlines()[-20:]
            raise PredictionError(
                f"backend {spec.name!r} exited with status {completed.returncode}: "
                + " | ".join(tail)
            )

        candidates = find_structures(outdir)
        if not candidates:
            raise PredictionError(
                f"backend {spec.name!r} finished successfully but wrote no "
                f"PDB/mmCIF file under {outdir}"
            )
        chosen = select_structure(candidates, preference=self.config.structure_preference)
        parsed = load_structure(chosen)
        published = self._publish(chosen, stem)

        confidences = parsed.residue_plddt()
        values = [item.plddt for item in confidences]
        mean_plddt = (sum(values) / len(values)) if values else None
        metadata: Dict[str, Any] = {
            "command": [str(part) for part in command],
            "returncode": completed.returncode,
            "elapsed_seconds": round(elapsed, 6),
            "workdir": str(workdir),
            "candidates": [str(path) for path in candidates],
        }
        metadata.update(_ranking_metadata(outdir))

        return StructurePrediction(
            sequence=cleaned,
            name=stem,
            backend=spec.name,
            structure_path=published,
            format=parsed.format,
            atoms=parsed.atoms,
            residue_confidences=confidences,
            mean_plddt=mean_plddt,
            confidence=confidence_report(values, self.config.confidence_bands),
            metadata=metadata,
        )

    def predict_many(
        self,
        sequences: Any,
        *,
        name: Optional[str] = None,
        backend: Optional[str] = None,
    ) -> Tuple[StructurePrediction, ...]:
        """Run predictions for an iterable of sequences."""
        if isinstance(sequences, str):
            items: Sequence[Any] = (sequences,)
        else:
            items = tuple(sequences)
        results: List[StructurePrediction] = []
        for index, sequence in enumerate(items):
            stem = f"{_safe_stem(name)}_{index}" if name is not None else None
            results.append(self.predict(sequence, name=stem, backend=backend))
        return tuple(results)

    def run(self, request: Mapping[str, Any]) -> Dict[str, Any]:
        """Execute the plugin through the generic GeneForgeLang request protocol."""
        if not isinstance(request, Mapping):
            raise TypeError("request must be a mapping")
        raw = request.get("sequences", request.get("sequence"))
        if raw is None:
            raise ValueError("request is missing a 'sequence' or 'sequences' entry")
        if isinstance(raw, str):
            sequences: Tuple[Any, ...] = (raw,)
        elif isinstance(raw, Mapping):
            sequences = tuple(raw[key] for key in sorted(raw))
        else:
            sequences = tuple(raw)
        if not sequences:
            raise ValueError("request contains no sequences")
        predictions = self.predict_many(
            sequences,
            name=request.get("name"),
            backend=request.get("backend", self.config.backend),
        )
        return {
            "plugin": PLUGIN_NAME,
            "version": PLUGIN_VERSION,
            "backend": predictions[0].backend if predictions else None,
            "predictions": [item.to_dict() for item in predictions],
        }

    # -- lifecycle --------------------------------------------------------- #
    def close(self) -> None:
        if self.config.keep_workdir:
            return
        for path in self._temporary_dirs:
            shutil.rmtree(path, ignore_errors=True)
        self._temporary_dirs.clear()

    def __enter__(self) -> "AlphaFoldPlugin":
        return self

    def __exit__(self, exc_type: Any, exc: Any, traceback: Any) -> bool:
        self.close()
        return False


# --------------------------------------------------------------------------- #
# Registration helpers
# --------------------------------------------------------------------------- #
def plugin_metadata() -> Dict[str, Any]:
    """Static description of this plugin for the GeneForgeLang runtime."""
    return {
        "name": PLUGIN_NAME,
        "version": PLUGIN_VERSION,
        "description": PLUGIN_DESCRIPTION,
        "capabilities": ("structure-prediction", "plddt-parsing", "superposition"),
        "backends": [],
        "optional_dependencies": {
            "numpy": "required by superpose_rmsd()",
            "biotite": "used to obtain the IUPAC protein alphabet",
            "biopython": "used to obtain the IUPAC protein alphabet",
        },
    }


def register(registry: Any) -> Any:
    """Register the plugin with a GeneForgeLang plugin registry."""
    if registry is None:
        raise ValueError("registry must not be None")
    hook = getattr(registry, "register", None) or getattr(registry, "add_plugin", None)
    if not callable(hook):
        raise TypeError(
            f"{type(registry).__name__} does not expose a register()/add_plugin() hook"
        )
    try:
        return hook(PLUGIN_NAME, AlphaFoldPlugin, metadata=plugin_metadata())
    except TypeError:
        pass
    try:
        return hook(AlphaFoldPlugin)
    except TypeError as exc:
        raise TypeError(
            "registry hook could not accept (name, plugin_class, metadata=...) "
            "or (plugin_class)"
        ) from exc


def entry_point() -> Any:
    """Setuptools style entry point returning the plugin class."""
    return AlphaFoldPlugin


def create_plugin(**options: Any) -> AlphaFoldPlugin:
    """Build a plugin from keyword arguments accepted by :class:`AlphaFoldConfig`."""
    allowed = {item.name for item in fields(AlphaFoldConfig)}
    unknown = sorted(set(options) - allowed - {"backends"})
    if unknown:
        raise TypeError(f"unknown option(s) for AlphaFoldPlugin: {', '.join(unknown)}")
    backends = options.pop("backends", None)
    return AlphaFoldPlugin(AlphaFoldConfig(**options), backends=backends)


# --------------------------------------------------------------------------- #
# Command line interface
# --------------------------------------------------------------------------- #
def _command_info(_args: argparse.Namespace) -> int:
    plugin = AlphaFoldPlugin()
    payload = plugin_metadata()
    payload["backends"] = plugin.backend_report()
    print(json.dumps(payload, indent=2))
    return 0


def _command_predict(args: argparse.Namespace) -> int:
    records = read_fasta(Path(args.fasta))
    if not records:
        print(f"error: no sequences found in {args.fasta}", file=sys.stderr)
        return 2
    header, sequence = records[0]
    config = AlphaFoldConfig(
        backend=args.backend,
        output_dir=Path(args.output_dir) if args.output_dir else None,
        keep_workdir=args.keep_workdir,
        timeout=args.timeout,
    )
    with AlphaFoldPlugin(config) as plugin:
        prediction = plugin.predict(sequence, name=args.name or header or "prediction")
        print(json.dumps(prediction.to_dict(), indent=2))
    return 0


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="geneforge-alphafold",
        description=PLUGIN_DESCRIPTION,
    )
    parser.add_argument("--log-level", default="INFO", help="logging level (default: INFO)")
    subparsers = parser.add_subparsers(dest="command", metavar="command")
    subparsers.required = True

    info_parser = subparsers.add_parser("info", help="report installed prediction backends")
    info_parser.set_defaults(handler=_command_info)

    predict_parser = subparsers.add_parser("predict", help="predict a structure from FASTA")
    predict_parser.add_argument("fasta", help="path to a FASTA file with the query sequence")
    predict_parser.add_argument("--name", default=None, help="base name for the job")
    predict_parser.add_argument("--backend", default=None, help="backend name (see 'info')")
    predict_parser.add_argument("--output-dir", default=None, help="directory for the result")
    predict_parser.add_argument(
        "--keep-workdir",
        action="store_true",
        help="do not delete the temporary working directory",
    )
    predict_parser.add_argument(
        "--timeout",
        type=float,
        default=None,
        help="seconds before the prediction engine is terminated",
    )
    predict_parser.set_defaults(handler=_command_predict)
    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Command line entry point; returns a process exit status."""
    parser = _build_parser()
    args = parser.parse_args(list(argv) if argv is not None else None)
    level = getattr(logging, str(getattr(args, "log_level", "INFO")).upper(), logging.INFO)
    logging.basicConfig(level=level, format="%(levelname)s %(name)s: %(message)s")
    handler = getattr(args, "handler", None)
    if handler is None:  # pragma: no cover - argparse enforces a subcommand
        parser.print_help()
        return 2
    try:
        return int(handler(args))
    except (GeneForgeLangError, FileNotFoundError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
