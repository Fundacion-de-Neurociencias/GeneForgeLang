"""RFdiffusion plugin for de novo protein design (GFL design block)."""

from __future__ import annotations

import importlib.util
import logging
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

try:
    import torch
except ImportError:
    torch = None  # type: ignore[assignment]

from geneforgelang.plugins.interfaces import DesignCandidate, EntityType, GeneratorPlugin

logger = logging.getLogger(__name__)

__all__ = ["RFdiffusionPlugin", "DependencyMissingError"]


class DependencyMissingError(RuntimeError):
    """Raised when a required external engine is unavailable."""


# Standard IUPAC three-letter -> one-letter amino-acid correspondence.
# This is a nomenclature lookup table, not a fitted/physical constant.
_RESIDUE_THREE_TO_ONE = {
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
    # Common modified residues map onto their parent amino acid.
    "MSE": "M",
    "SEC": "C",
    "PYL": "K",
    "HYP": "P",
    "SEP": "S",
    "TPO": "T",
}

_ENGINE_KWARG_ALIASES = (
    "engine_path",
    "engine",
    "executable",
    "rfdiffusion_path",
    "rfdiffusion_executable",
    "script",
    "run_script",
)

_ENGINE_ENV_VARS = (
    "RFDIFFUSION_PATH",
    "RFDIFFUSION_HOME",
    "RF_DIFFUSION_PATH",
    "RF_DIFFUSION_HOME",
)

_ENTRYPOINT_NAMES = ("run_inference.py", "inference.py", "main.py", "run.sh", "rfdiffusion")

_MAX_ENTRYPOINT_SCAN = 500


class RFdiffusionPlugin(GeneratorPlugin):
    """Generator plugin wrapping RFdiffusion for de novo protein design."""

    @property
    def name(self) -> str:
        return "rfdiffusion"

    @property
    def version(self) -> str:
        return "1.0.0"

    @property
    def supported_entities(self) -> list[EntityType]:
        return [EntityType.PROTEIN_SEQUENCE]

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

    # ------------------------------------------------------------------
    # Engine discovery
    # ------------------------------------------------------------------
    @staticmethod
    def _locate_entrypoint(path: Path) -> Path | None:
        """Return a runnable RFdiffusion entry point for ``path`` (file or checkout)."""
        try:
            if path.is_file():
                return path
            if not path.is_dir():
                return None
            for name in _ENTRYPOINT_NAMES:
                candidate = path / name
                if candidate.is_file():
                    return candidate
            scanned = 0
            for candidate in sorted(path.rglob("*")):
                if not candidate.is_file():
                    continue
                scanned += 1
                if scanned > _MAX_ENTRYPOINT_SCAN:
                    break
                if candidate.name in _ENTRYPOINT_NAMES:
                    return candidate
        except OSError:
            return None
        return None

    @staticmethod
    def _locate_installed_package() -> Path | None:
        """Locate an installed RFdiffusion python package, if any."""
        for module_name in ("RFdiffusion", "rfdiffusion"):
            try:
                spec = importlib.util.find_spec(module_name)
            except (ImportError, ValueError):
                spec = None
            if spec is None or not spec.submodule_search_locations:
                continue
            for location in spec.submodule_search_locations:
                resolved = RFdiffusionPlugin._locate_entrypoint(Path(location))
                if resolved is not None:
                    return resolved
        return None

    def _resolve_engine(self, kwargs: dict[str, Any]) -> Path | None:
        """Find a usable RFdiffusion engine from kwargs, environment, PATH or site-packages."""
        candidates: list[tuple[str, Path]] = []

        for alias in _ENGINE_KWARG_ALIASES:
            value = kwargs.get(alias)
            if value:
                candidates.append((f"kwarg '{alias}'", Path(str(value)).expanduser()))

        for var in _ENGINE_ENV_VARS:
            value = os.environ.get(var)
            if value:
                candidates.append((f"env '{var}'", Path(value).expanduser()))

        for origin, path in candidates:
            resolved = self._locate_entrypoint(path)
            if resolved is not None:
                logger.debug("Resolved RFdiffusion engine from %s: %s", origin, resolved)
                return resolved
            logger.debug("RFdiffusion engine candidate from %s (%s) is not usable", origin, path)

        installed = self._locate_installed_package()
        if installed is not None:
            logger.debug("Resolved RFdiffusion engine from installed package: %s", installed)
            return installed

        on_path = shutil.which("rfdiffusion")
        if on_path:
            return Path(on_path)

        return None

    # ------------------------------------------------------------------
    # Engine execution
    # ------------------------------------------------------------------
    def _build_command(
        self,
        engine: Path,
        *,
        mode: str,
        count: int,
        length: int | None,
        input_pdb: str | None,
        motifs: Any,
        output_prefix: Path,
        extra_args: list[str],
    ) -> list[str]:
        """Build the RFdiffusion command line (hydra-style overrides)."""
        if engine.suffix == ".py":
            cmd = [sys.executable, str(engine)]
        elif engine.suffix in (".sh", ".bash"):
            cmd = ["bash", str(engine)]
        else:
            cmd = [str(engine)]

        overrides = [
            f"inference.num_samples={int(count)}",
            f"inference.output_prefix={output_prefix}",
        ]

        if input_pdb:
            overrides.append(f"inference.input_pdb={input_pdb}")

        if mode == "scaffolding":
            overrides.append("+inference.scaffolding=True")
        elif mode == "binder":
            overrides.append("+inference.binder_design=True")

        if motifs:
            overrides.append(f"inference.motif_contig={motifs}")

        if mode == "unconditional" and isinstance(length, int) and length > 0:
            overrides.append(f"inference.contig=A{length}")

        cmd.extend(overrides)
        cmd.extend(str(arg) for arg in extra_args)
        return cmd

    @staticmethod
    def _parse_pdb(path: Path) -> tuple[str, float | None]:
        """Extract the polymer sequence and mean pLDDT (B-factor) from an RFdiffusion PDB."""
        residues: dict[tuple[str, int, str], str] = {}
        atom_bfactors: dict[tuple[str, int, str], list[float]] = {}

        with path.open("r", encoding="utf-8", errors="replace") as handle:
            for line in handle:
                record = line[:6].strip()
                if record not in ("ATOM", "HETATM"):
                    continue

                atom_name = line[12:16].strip()
                res_name = line[17:20].strip().upper()
                one_letter = _RESIDUE_THREE_TO_ONE.get(res_name)
                if one_letter is None:
                    continue

                try:
                    res_seq = int(line[22:26])
                except ValueError:
                    continue

                chain = line[21:22].strip() or "A"
                icode = line[26:27].strip()
                key = (chain, res_seq, icode)
                residues[key] = one_letter

                try:
                    b_factor = float(line[60:66])
                except ValueError:
                    continue
                atom_bfactors.setdefault(key, []).append(b_factor)
                if atom_name == "CA":
                    atom_bfactors.setdefault(("__CA__", res_seq, icode), []).append(b_factor)

        if not residues:
            return "", None

        sequence = "".join(residues[key] for key in sorted(residues))

        ca_values = [b for key, values in atom_bfactors.items() if key[0] == "__CA__" for b in values]
        if ca_values:
            return sequence, sum(ca_values) / len(ca_values)

        all_values = [b for key, values in atom_bfactors.items() if key[0] != "__CA__" for b in values]
        if all_values:
            return sequence, sum(all_values) / len(all_values)

        return sequence, None

    def _collect_candidates(
        self,
        workdir: Path,
        *,
        mode: str,
        device: str,
        requested_device: str,
        input_pdb: str | None,
        motifs: Any,
    ) -> list[DesignCandidate]:
        """Parse every structure produced by the engine into design candidates."""
        structures = sorted(p for p in workdir.rglob("*.pdb") if p.is_file())
        if not structures:
            raise RuntimeError(f"RFdiffusion finished but no PDB structures were found under {workdir}")

        candidates: list[DesignCandidate] = []
        for index, structure in enumerate(structures):
            sequence, confidence = self._parse_pdb(structure)
            if not sequence:
                logger.warning("Skipping %s: no polymer residues could be parsed", structure)
                continue
            candidates.append(
                DesignCandidate(
                    sequence=sequence,
                    properties={
                        "mode": mode,
                        "device": device,
                        "engine": str(structure),
                    },
                    confidence=confidence,
                    metadata={
                        "source": "RFdiffusion",
                        "evidence_status": "computed",
                        "design_index": index,
                        "input_pdb": input_pdb,
                        "motifs": motifs,
                        "requested_device": requested_device,
                        "device": device,
                        "output_pdb": str(structure),
                    },
                )
            )

        if not candidates:
            raise RuntimeError(f"RFdiffusion produced no parsable protein structures under {workdir}")

        return candidates

    def _generate_with_engine(
        self,
        engine: Path,
        *,
        mode: str,
        count: int,
        length: int | None,
        input_pdb: str | None,
        motifs: Any,
        device: str,
        requested_device: str,
        kwargs: dict[str, Any],
    ) -> list[DesignCandidate]:
        """Run the RFdiffusion engine and convert its output into design candidates."""
        extra_args = kwargs.get("engine_args") or []
        if isinstance(extra_args, str):
            extra_args = [extra_args]

        with tempfile.TemporaryDirectory(prefix="rfdiffusion_") as tmpdir:
            workdir = Path(tmpdir)
            output_prefix = workdir / "outputs" / "design"
            cmd = self._build_command(
                engine,
                mode=mode,
                count=count,
                length=length,
                input_pdb=input_pdb,
                motifs=motifs,
                output_prefix=output_prefix,
                extra_args=list(extra_args),
            )

            env = os.environ.copy()
            if device == "cuda":
                env.setdefault("CUDA_VISIBLE_DEVICES", str(kwargs.get("cuda_device", "0")))

            logger.info("Executing RFdiffusion engine: %s", " ".join(cmd))
            try:
                completed = subprocess.run(
                    cmd,
                    cwd=str(workdir),
                    env=env,
                    capture_output=True,
                    text=True,
                    check=False,
                )
            except OSError as exc:  # engine path vanished / not executable
                raise RuntimeError(f"Failed to launch RFdiffusion engine at {engine}: {exc}") from exc

            if completed.returncode != 0:
                stderr = (completed.stderr or "").strip()
                raise RuntimeError(
                    f"RFdiffusion engine exited with code {completed.returncode}: "
                    f"{stderr[-2000:] or '<no stderr captured>'}"
                )

            return self._collect_candidates(
                workdir,
                mode=mode,
                device=device,
                requested_device=requested_device,
                input_pdb=input_pdb,
                motifs=motifs,
            )

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------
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
        if mode not in ("unconditional", "scaffolding", "binder"):
            raise ValueError(f"Invalid or missing 'mode' for RFdiffusion: {mode!r}")

        input_pdb = kwargs.get("input_pdb")
        motifs = kwargs.get("motifs")
        length = kwargs.get("length")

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

        engine = self._resolve_engine(kwargs)
        if engine is not None:
            return self._generate_with_engine(
                engine,
                mode=mode,
                count=count,
                length=length,
                input_pdb=input_pdb,
                motifs=motifs,
                device=device,
                requested_device=requested_device,
                kwargs=kwargs,
            )

        if bool(kwargs.get("require_engine", False)):
            raise DependencyMissingError(
                "RFdiffusion engine not found. Provide the 'engine_path' kwarg (file or RFdiffusion "
                "checkout), set one of "
                + ", ".join(_ENGINE_ENV_VARS)
                + ", install the 'rfdiffusion' executable on PATH, or install the RFdiffusion python package."
            )

        logger.warning(
            "No RFdiffusion engine could be located; returning unevaluated candidates "
            "(pass require_engine=True to raise DependencyMissingError instead)."
        )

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
