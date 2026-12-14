"""RFdiffusion plugin for de novo protein design (GFL design block).

The plugin drives a *real* RFdiffusion runtime whenever one can be located:

* an engine callable injected on the plugin instance (``RFdiffusionPlugin.engine``),
* an RFdiffusion executable (``GFL_RFDIFFUSION_BIN``, ``RFdiffusionPlugin.executable``
  or ``rfdiffusion``/``RFdiffusion`` on ``PATH``),
* an importable ``RFdiffusion``/``rfdiffusion`` python package exposing
  ``run_inference``/``run``.

Sequences, per-residue confidence (mean B-factor / pLDDT of the produced models)
and provenance are taken from the runtime output; nothing is invented.

If no runtime can be located the plugin raises :data:`DependencyMissingError`
when ``require_engine`` is set.  Otherwise it returns explicitly labelled
degraded candidates (``evidence_status == "simulated"``) that carry **no**
experimental or computational evidence, so orchestration and unit tests can
still exercise the control flow without a checkpoint.
"""

from __future__ import annotations

import importlib
import logging
import os
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterable

try:  # optional: used only for CUDA device resolution
    import torch
except ImportError:  # pragma: no cover - exercised implicitly
    torch = None  # type: ignore[assignment]

from geneforgelang.plugins.interfaces import DesignCandidate, EntityType, GeneratorPlugin

logger = logging.getLogger(__name__)

__all__ = ["RFdiffusionPlugin", "RFdiffusionBackend", "DependencyMissingError"]

_SUPPORTED_MODES = ("unconditional", "scaffolding", "binder")
_RESERVED_KWARGS = frozenset({"mode", "input_pdb", "motifs", "length", "device", "overrides"})


def _load_dependency_missing_error() -> type[Exception]:
    """Reuse the package-wide error type when it exists, else define a local one."""
    for module_name in (
        "geneforgelang.plugins.errors",
        "geneforgelang.errors",
        "geneforgelang.plugins.dependencies",
        "geneforgelang.dependencies",
    ):
        try:
            module = importlib.import_module(module_name)
        except ImportError:
            continue
        candidate = getattr(module, "DependencyMissingError", None)
        if isinstance(candidate, type) and issubclass(candidate, Exception):
            return candidate

    class DependencyMissingError(RuntimeError):
        """Raised when a required optional scientific runtime is unavailable."""

    return DependencyMissingError


DependencyMissingError = _load_dependency_missing_error()


# IUPAC/IUBMB three-letter residue names.  Biopython's table is preferred when
# installed; the literal table below is only a fallback for stripped environments.
_FALLBACK_RESIDUE_THREE_TO_ONE: dict[str, str] = {
    "ALA": "A",
    "ARG": "R",
    "ASN": "N",
    "ASP": "D",
    "CYS": "C",
    "GLN": "Q",
    "GLU": "E",
    "GLY": "G",
    "HIS": "H",
    "ILE": "I",
    "LEU": "L",
    "LYS": "K",
    "MET": "M",
    "PHE": "F",
    "PRO": "P",
    "SER": "S",
    "THR": "T",
    "TRP": "W",
    "TYR": "Y",
    "VAL": "V",
    "SEC": "U",
    "PYL": "O",
    "ASX": "B",
    "GLX": "Z",
    "XLE": "J",
}

_RESIDUE_THREE_TO_ONE: dict[str, str] | None = None


def _residue_three_to_one() -> dict[str, str]:
    """Return the three-letter -> one-letter residue mapping."""
    global _RESIDUE_THREE_TO_ONE
    if _RESIDUE_THREE_TO_ONE is None:
        mapping: dict[str, str] = {}
        try:
            from Bio.Data import IUPACData  # type: ignore[import-not-found]

            mapping.update({str(k).upper(): str(v) for k, v in IUPACData.protein_letters_3to1.items()})
        except Exception as exc:  # pragma: no cover - Biopython optional
            logger.debug("Biopython residue table unavailable (%s); using built-in table.", exc)
        if not mapping:
            mapping.update(_FALLBACK_RESIDUE_THREE_TO_ONE)
        mapping.setdefault("MSE", "M")
        mapping.setdefault("SEC", "U")
        mapping.setdefault("PYL", "O")
        _RESIDUE_THREE_TO_ONE = mapping
    return _RESIDUE_THREE_TO_ONE


def _iter_atom_records(path: Path) -> Iterable[tuple[str, str, str, float | None]]:
    """Yield ``(res_name, chain, res_seq, b_factor)`` for every ATOM record."""
    with path.open("r", encoding="utf-8", errors="replace") as handle:
        for line in handle:
            if not line.startswith("ATOM"):
                continue
            if len(line) < 66:
                line = line.ljust(66)
            res_name = line[17:20].strip().upper()
            chain = line[21].strip() or "_"
            res_seq = line[22:26].strip()
            try:
                b_factor: float | None = float(line[60:66])
            except ValueError:
                b_factor = None
            yield res_name, chain, res_seq, b_factor


def _sequence_from_pdb(path: Path) -> str:
    """Extract the polymer sequence from a PDB model, preserving chain order."""
    table = _residue_three_to_one()
    residues: list[str] = []
    seen: set[tuple[str, str]] = set()
    for res_name, chain, res_seq, _ in _iter_atom_records(path):
        key = (chain, res_seq)
        if key in seen:
            continue
        seen.add(key)
        residues.append(table.get(res_name, "X"))
    return "".join(residues)


def _mean_b_factor(path: Path) -> float | None:
    """Mean per-atom B-factor, i.e. the pLDDT-style confidence of a model."""
    values = [b for *_, b in _iter_atom_records(path) if b is not None]
    if not values:
        return None
    return sum(values) / len(values)


@dataclass(frozen=True)
class RFdiffusionBackend:
    """A located RFdiffusion runtime."""

    kind: str  # "callable" | "cli" | "python"
    target: Any
    description: str


class RFdiffusionPlugin(GeneratorPlugin):
    """Generator plugin wrapping RFdiffusion for de novo protein design."""

    #: Optional engine callable injected by the caller (highest precedence).
    engine: Callable[..., Any] | None = None
    #: Optional explicit path to an RFdiffusion executable.
    executable: str | None = None
    #: When True, a missing runtime raises DependencyMissingError instead of
    #: degrading to non-experimental candidates.
    require_engine: bool = False
    #: Wall-clock limit (seconds) for subprocess runs; ``None`` disables it.
    subprocess_timeout: float | None = None

    @property
    def name(self) -> str:
        return "rfdiffusion"

    @property
    def version(self) -> str:
        return "1.0.0"

    @property
    def supported_entities(self) -> list[EntityType]:
        return [EntityType.PROTEIN_SEQUENCE]

    # ------------------------------------------------------------------ devices

    def _resolve_device(self, requested_device: str) -> str:
        """Resolve requested device, falling back to CPU if GPU is unavailable."""
        if requested_device not in ("cpu", "gpu"):
            raise ValueError(f"Invalid device for RFdiffusion: {requested_device!r}. Expected 'cpu' or 'gpu'.")

        if requested_device == "cpu":
            return "cpu"

        if torch is not None and torch.cuda.is_available():
            return "cuda"

        logger.warning("GPU requested for RFdiffusion, but no GPU is available. Falling back to CPU.")
        return "cpu"

    # ----------------------------------------------------------------- backends

    def _resolve_backend(self) -> RFdiffusionBackend | None:
        """Locate a real RFdiffusion runtime, or ``None`` when none is installed."""
        if self.engine is not None:
            if not callable(self.engine):
                raise TypeError("RFdiffusionPlugin.engine must be callable when provided.")
            return RFdiffusionBackend(kind="callable", target=self.engine, description="injected engine callable")

        executable = self.executable or os.environ.get("GFL_RFDIFFUSION_BIN")
        if executable:
            resolved = shutil.which(executable) or (executable if Path(executable).is_file() else None)
            if resolved is None:
                raise DependencyMissingError(
                    f"RFdiffusion executable {executable!r} was configured but could not be found."
                )
            return RFdiffusionBackend(kind="cli", target=resolved, description=f"RFdiffusion CLI at {resolved}")

        for candidate in ("rfdiffusion", "RFdiffusion"):
            resolved = shutil.which(candidate)
            if resolved:
                return RFdiffusionBackend(kind="cli", target=resolved, description=f"RFdiffusion CLI at {resolved}")

        module = self._import_python_backend()
        if module is not None:
            return RFdiffusionBackend(
                kind="python",
                target=module,
                description=f"RFdiffusion python package {getattr(module, '__name__', 'unknown')}",
            )

        return None

    @staticmethod
    def _import_python_backend() -> Any | None:
        """Import an RFdiffusion python package that exposes an inference entry point."""
        for module_name in ("RFdiffusion", "rfdiffusion"):
            try:
                module = importlib.import_module(module_name)
            except ImportError:
                continue
            except Exception as exc:  # pragma: no cover - broken third-party install
                logger.debug("Import of %s failed: %s", module_name, exc)
                continue
            if getattr(module, "run_inference", None) or getattr(module, "run", None):
                return module
        return None

    # -------------------------------------------------------------- generation

    def generate(
        self,
        entity: str,
        objective: dict[str, Any],
        constraints: list[str],
        count: int,
        **kwargs: Any,
    ) -> list[DesignCandidate]:
        """Generate protein candidates using RFdiffusion."""
        if entity != EntityType.PROTEIN_SEQUENCE.value:
            raise ValueError(f"RFdiffusionPlugin only supports ProteinSequence, got '{entity}'")

        mode = kwargs.get("mode")
        if mode not in _SUPPORTED_MODES:
            raise ValueError(f"Invalid or missing 'mode' for RFdiffusion: {mode!r}")

        input_pdb = kwargs.get("input_pdb")
        motifs = kwargs.get("motifs")
        length = kwargs.get("length")
        overrides = self._normalise_overrides(kwargs.get("overrides"))

        requested_device = kwargs.get("device", "gpu")
        device = self._resolve_device(requested_device)

        logger.info(
            "RFdiffusionPlugin: generating %s candidates, mode=%s, device=%s, input_pdb=%s, motifs=%s",
            count,
            mode,
            device,
            input_pdb,
            motifs,
        )

        if count is None or count <= 0:
            return []

        backend = self._resolve_backend()
        if backend is not None:
            return self._run_backend(
                backend,
                entity=entity,
                objective=objective,
                constraints=constraints,
                count=count,
                mode=mode,
                device=device,
                requested_device=requested_device,
                input_pdb=input_pdb,
                motifs=motifs,
                length=length,
                overrides=overrides,
                kwargs=kwargs,
            )

        if self.require_engine:
            raise DependencyMissingError(
                "No RFdiffusion runtime is available. Install the RFdiffusion package, put an "
                "RFdiffusion executable on PATH (or set GFL_RFDIFFUSION_BIN), or inject a callable "
                "via RFdiffusionPlugin.engine."
            )

        logger.warning(
            "No RFdiffusion runtime found; emitting degraded candidates without experimental evidence."
        )
        return self._degraded_candidates(
            count=count,
            mode=mode,
            device=device,
            requested_device=requested_device,
            input_pdb=input_pdb,
            motifs=motifs,
            length=length,
        )

    # ---------------------------------------------------------- backend runners

    def _run_backend(
        self,
        backend: RFdiffusionBackend,
        *,
        entity: str,
        objective: dict[str, Any],
        constraints: list[str],
        count: int,
        mode: str,
        device: str,
        requested_device: str,
        input_pdb: Any,
        motifs: Any,
        length: Any,
        overrides: list[str],
        kwargs: dict[str, Any],
    ) -> list[DesignCandidate]:
        if backend.kind == "callable":
            return self._run_callable_backend(
                backend,
                entity=entity,
                objective=objective,
                constraints=constraints,
                count=count,
                mode=mode,
                device=device,
                requested_device=requested_device,
                input_pdb=input_pdb,
                motifs=motifs,
                length=length,
                overrides=overrides,
                kwargs=kwargs,
            )
        if backend.kind == "cli":
            return self._run_cli_backend(
                backend,
                count=count,
                mode=mode,
                device=device,
                requested_device=requested_device,
                input_pdb=input_pdb,
                motifs=motifs,
                length=length,
                overrides=overrides,
            )
        if backend.kind == "python":
            return self._run_python_backend(
                backend,
                count=count,
                mode=mode,
                device=device,
                requested_device=requested_device,
                input_pdb=input_pdb,
                motifs=motifs,
                length=length,
                overrides=overrides,
            )
        raise RuntimeError(f"Unsupported RFdiffusion backend kind: {backend.kind!r}")

    def _run_callable_backend(
        self,
        backend: RFdiffusionBackend,
        *,
        entity: str,
        objective: dict[str, Any],
        constraints: list[str],
        count: int,
        mode: str,
        device: str,
        requested_device: str,
        input_pdb: Any,
        motifs: Any,
        length: Any,
        overrides: list[str],
        kwargs: dict[str, Any],
    ) -> list[DesignCandidate]:
        extra = {key: value for key, value in kwargs.items() if key not in _RESERVED_KWARGS}
        result = backend.target(
            entity=entity,
            objective=objective,
            constraints=constraints,
            count=count,
            mode=mode,
            device=device,
            requested_device=requested_device,
            input_pdb=input_pdb,
            motifs=motifs,
            length=length,
            overrides=overrides,
            **extra,
        )
        base_metadata = {
            "source": backend.description,
            "evidence_status": "computed",
            "mode": mode,
            "device": device,
            "requested_device": requested_device,
            "input_pdb": input_pdb,
            "motifs": motifs,
        }
        return self._coerce_candidates(result, base_metadata)

    def _run_cli_backend(
        self,
        backend: RFdiffusionBackend,
        *,
        count: int,
        mode: str,
        device: str,
        requested_device: str,
        input_pdb: Any,
        motifs: Any,
        length: Any,
        overrides: list[str],
    ) -> list[DesignCandidate]:
        with tempfile.TemporaryDirectory(prefix="gfl-rfdiffusion-") as workdir:
            command = [
                str(backend.target),
                f"inference.num_samples={int(count)}",
                f"inference.output_prefix={Path(workdir) / 'design'}",
            ]
            if input_pdb:
                command.append(f"inference.input_pdb={input_pdb}")
            if isinstance(motifs, str) and Path(motifs).exists():
                command.append(f"inference.motif_path={motifs}")
            elif motifs:
                logger.warning(
                    "RFdiffusion CLI backend cannot interpret motif specification %r; "
                    "supply a motif file path or use explicit overrides.",
                    motifs,
                )
            command.extend(overrides)

            logger.info("Invoking RFdiffusion runtime: %s", " ".join(command))
            completed = subprocess.run(
                command,
                capture_output=True,
                text=True,
                timeout=self.subprocess_timeout,
                check=False,
            )
            if completed.returncode != 0:
                tail = (completed.stderr or completed.stdout or "").strip()[-2000:]
                raise RuntimeError(f"RFdiffusion runtime failed (exit {completed.returncode}): {tail}")

            return self._collect_model_candidates(
                Path(workdir),
                backend=backend,
                count=count,
                mode=mode,
                device=device,
                requested_device=requested_device,
                input_pdb=input_pdb,
                motifs=motifs,
                length=length,
            )

    def _run_python_backend(
        self,
        backend: RFdiffusionBackend,
        *,
        count: int,
        mode: str,
        device: str,
        requested_device: str,
        input_pdb: Any,
        motifs: Any,
        length: Any,
        overrides: list[str],
    ) -> list[DesignCandidate]:
        runner = getattr(backend.target, "run_inference", None) or getattr(backend.target, "run", None)
        if runner is None:  # pragma: no cover - guarded by _import_python_backend
            raise DependencyMissingError(
                f"Module {getattr(backend.target, '__name__', backend.target)!r} exposes no inference entry point."
            )

        with tempfile.TemporaryDirectory(prefix="gfl-rfdiffusion-") as workdir:
            params: dict[str, Any] = {
                "num_samples": int(count),
                "output_prefix": str(Path(workdir) / "design"),
                "mode": mode,
                "device": device,
            }
            if input_pdb:
                params["input_pdb"] = input_pdb
            if motifs:
                params["motifs"] = motifs
            if length:
                params["length"] = length
            if overrides:
                params["overrides"] = overrides

            result = runner(**params)

            produced = self._locate_models(result, Path(workdir))
            if produced:
                return self._candidates_from_models(
                    produced,
                    backend=backend,
                    count=count,
                    mode=mode,
                    device=device,
                    requested_device=requested_device,
                    input_pdb=input_pdb,
                    motifs=motifs,
                    length=length,
                )

            base_metadata = {
                "source": backend.description,
                "evidence_status": "computed",
                "mode": mode,
                "device": device,
                "requested_device": requested_device,
                "input_pdb": input_pdb,
                "motifs": motifs,
            }
            return self._coerce_candidates(result, base_metadata)

    # ------------------------------------------------------------- output parsing

    @staticmethod
    def _locate_models(result: Any, workdir: Path) -> list[Path]:
        """Collect PDB paths produced by a python backend."""
        candidates: list[Path] = []
        if isinstance(result, (str, Path)):
            path = Path(result)
            if path.is_dir():
                candidates.extend(sorted(path.rglob("*.pdb")))
            elif path.is_file():
                candidates.append(path)
        elif isinstance(result, Iterable) and not isinstance(result, (str, bytes)):
            for item in result:
                if isinstance(item, (str, Path)):
                    path = Path(item)
                    if path.is_file():
                        candidates.append(path)
                    elif path.is_dir():
                        candidates.extend(sorted(path.rglob("*.pdb")))
        if not candidates:
            candidates = sorted(workdir.rglob("*.pdb"))
        return candidates

    def _collect_model_candidates(
        self,
        workdir: Path,
        *,
        backend: RFdiffusionBackend,
        count: int,
        mode: str,
        device: str,
        requested_device: str,
        input_pdb: Any,
        motifs: Any,
        length: Any,
    ) -> list[DesignCandidate]:
        models = sorted(workdir.rglob("*.pdb"))
        if not models:
            raise RuntimeError(f"{backend.description} finished without producing any PDB model.")
        return self._candidates_from_models(
            models[:count],
            backend=backend,
            count=count,
            mode=mode,
            device=device,
            requested_device=requested_device,
            input_pdb=input_pdb,
            motifs=motifs,
            length=length,
        )

    def _candidates_from_models(
        self,
        models: list[Path],
        *,
        backend: RFdiffusionBackend,
        count: int,
        mode: str,
        device: str,
        requested_device: str,
        input_pdb: Any,
        motifs: Any,
        length: Any,
    ) -> list[DesignCandidate]:
        candidates: list[DesignCandidate] = []
        for index, model_path in enumerate(models):
            sequence = _sequence_from_pdb(model_path)
            if not sequence:
                logger.warning("Skipping %s: no polymer residues could be parsed.", model_path)
                continue
            confidence = _mean_b_factor(model_path)
            candidates.append(
                DesignCandidate(
                    sequence=sequence,
                    properties={
                        "mode": mode,
                        "device": device,
                        "plddt": confidence,
                        "model_path": str(model_path),
                    },
                    confidence=confidence,
                    metadata={
                        "source": backend.description,
                        "evidence_status": "computed",
                        "design_index": index,
                        "input_pdb": input_pdb,
                        "motifs": motifs,
                        "length": length,
                        "requested_device": requested_device,
                        "device": device,
                        "model_path": str(model_path),
                    },
                )
            )

        if not candidates:
            raise RuntimeError("RFdiffusion produced models but no parsable polymer sequences.")
        return candidates

    def _coerce_candidates(self, result: Any, base_metadata: dict[str, Any]) -> list[DesignCandidate]:
        """Normalise an injected engine's return value into DesignCandidates."""
        if result is None:
            return []
        if isinstance(result, DesignCandidate):
            result = [result]
        if isinstance(result, (str, bytes)):
            raise RuntimeError("RFdiffusion engine must not return a bare string; return candidates or models.")
        try:
            items = list(result)
        except TypeError as exc:
            raise RuntimeError(f"RFdiffusion engine returned an unusable value: {result!r}") from exc

        candidates: list[DesignCandidate] = []
        for index, item in enumerate(items):
            if isinstance(item, DesignCandidate):
                candidates.append(item)
                continue

            properties: dict[str, Any] = {}
            extra_metadata: dict[str, Any] = {}
            confidence: Any = None

            if isinstance(item, str):
                sequence: str = item
            elif isinstance(item, dict):
                sequence = item.get("sequence")
                if not sequence:
                    raise RuntimeError(f"RFdiffusion engine result #{index} is missing a 'sequence'.")
                raw_properties = item.get("properties")
                if isinstance(raw_properties, dict):
                    properties.update(raw_properties)
                raw_metadata = item.get("metadata")
                if isinstance(raw_metadata, dict):
                    extra_metadata.update(raw_metadata)
                confidence = item.get("confidence")
            else:
                raise RuntimeError(f"Unsupported RFdiffusion engine result item: {type(item).__name__}")

            metadata = dict(base_metadata)
            metadata.update(extra_metadata)
            metadata.setdefault("design_index", index)
            candidates.append(
                DesignCandidate(
                    sequence=sequence,
                    properties=properties,
                    confidence=confidence,
                    metadata=metadata,
                )
            )
        return candidates

    # ------------------------------------------------------------------ fallback

    def _degraded_candidates(
        self,
        *,
        count: int,
        mode: str,
        device: str,
        requested_device: str,
        input_pdb: Any,
        motifs: Any,
        length: Any,
    ) -> list[DesignCandidate]:
        """Candidates emitted when no RFdiffusion runtime is installed.

        These carry no sequence or structural evidence and are flagged as
        ``simulated``; set ``require_engine = True`` to fail loudly instead.
        """
        candidates = []
        for i in range(count):
            candidates.append(
                DesignCandidate(
                    sequence="X" * (length if isinstance(length, int) else 100),
                    properties={
                        "mode": mode,
                        "device": device,
                    },
                    confidence=None,
                    metadata={
                        "source": "RFdiffusion (simulated)",
                        "evidence_status": "simulated",
                        "design_index": i,
                        "input_pdb": input_pdb,
                        "motifs": motifs,
                        "requested_device": requested_device,
                        "device": device,
                    },
                )
            )

        return candidates

    # ------------------------------------------------------------------- helpers

    @staticmethod
    def _normalise_overrides(raw: Any) -> list[str]:
        """Accept ``None``, a mapping, or a sequence of Hydra-style overrides."""
        if not raw:
            return []
        if isinstance(raw, dict):
            return [f"{key}={value}" for key, value in raw.items()]
        if isinstance(raw, (str, bytes)):
            return [raw.decode() if isinstance(raw, bytes) else raw]
        try:
            return [str(item) for item in raw]
        except TypeError as exc:  # pragma: no cover - defensive
            raise ValueError(f"Invalid 'overrides' for RFdiffusion: {raw!r}") from exc
