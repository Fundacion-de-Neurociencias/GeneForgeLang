"""RFdiffusion plugin for de novo protein design (GFL design block)."""

import logging
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from geneforgelang.plugins.interfaces import DesignCandidate, EntityType, GeneratorPlugin

logger = logging.getLogger(__name__)

VALID_DEVICES = ("auto", "cuda", "cpu")
"""Accepted values for the 'device' key of a protein_design block."""

DEFAULT_DEVICE = "auto"

ENV_HOME = "GFL_RFDIFFUSION_HOME"
"""Environment variable holding the path to the RFdiffusion repository."""

ENV_PYTHON = "GFL_RFDIFFUSION_PYTHON"
"""Environment variable holding the interpreter of RFdiffusion's own env."""

ENV_MODELS = "GFL_RFDIFFUSION_MODELS"
"""Optional override for the model weights directory."""

INFERENCE_SCRIPT = ("scripts", "run_inference.py")
"""Location of the inference entry point inside the RFdiffusion repository."""


def _unset_variable_error(variable: str, description: str, example: str) -> ValueError:
    """Build the error raised when a required variable is missing.

    Environment variables are invisible: nothing on screen says they are
    absent. The whole cost of that choice is paid back here, so the message
    names the exact variable and shows a line that can be copied as is.
    """

    return ValueError(
        f"RFdiffusion is not configured: the environment variable {variable} "
        f"is not set. It must point to {description}, for example:\n\n"
        f"    export {variable}={example}\n"
    )


def resolve_rfdiffusion_paths(
    env: dict[str, str] | None = None,
) -> dict[str, Path]:
    """Locate the RFdiffusion installation on this machine.

    Where RFdiffusion lives is a property of the machine, not of the design:
    a GFL file says *what* to design, never *where* the tools are, so that it
    stays shareable. That per-machine fact is read here, and only here, so a
    later move to a configuration file touches this function alone.

    Returns the repository root, the inference script, the interpreter of
    RFdiffusion's own environment, and the weights directory.
    """

    env = os.environ if env is None else env

    # Stripped so that a stray newline or space in a shell profile is not
    # mistaken for a path.
    raw_home = (env.get(ENV_HOME) or "").strip()
    if not raw_home:
        raise _unset_variable_error(
            ENV_HOME,
            "your clone of the RFdiffusion repository",
            "/path/to/RFdiffusion",
        )
    home = Path(raw_home)
    if not home.is_dir():
        raise ValueError(
            f"{ENV_HOME} points to a directory that does not exist: {home}"
        )

    script = home.joinpath(*INFERENCE_SCRIPT)
    if not script.is_file():
        raise ValueError(
            f"{ENV_HOME} does not look like an RFdiffusion repository: "
            f"{script} is missing."
        )

    # No default on purpose: falling back to the interpreter running GFL would
    # launch RFdiffusion in an environment without its dependencies, and the
    # resulting ImportError would point nowhere near the real cause.
    raw_python = (env.get(ENV_PYTHON) or "").strip()
    if not raw_python:
        raise _unset_variable_error(
            ENV_PYTHON,
            "the Python interpreter of the environment where RFdiffusion is "
            "installed (not the one running GFL)",
            "/path/to/envs/rfdiffusion/bin/python",
        )
    python = Path(raw_python)
    if not python.is_file():
        raise ValueError(
            f"{ENV_PYTHON} points to a file that does not exist: {python}"
        )

    # The weights do have a sensible default: the repository's own 'models'
    # directory, which is where RFdiffusion's installation instructions put
    # them. The variable only exists for weights kept on another disk.
    raw_models = (env.get(ENV_MODELS) or "").strip()
    models = Path(raw_models) if raw_models else home / "models"
    if not models.is_dir():
        hint = (
            f"{ENV_MODELS} points to"
            if raw_models
            else f"the default weights directory ({ENV_MODELS} is not set) is"
        )
        raise ValueError(
            f"{hint} a directory that does not exist: {models}"
        )

    return {
        "home": home,
        "inference_script": script,
        "python": python,
        "models": models,
    }


def _detect_accelerators() -> tuple[bool, bool]:
    """Report which accelerators torch can see, as ``(cuda, mps)``.

    torch is an optional dependency here: it is only needed to probe the
    hardware. When it is missing there is nothing to probe, so both answers
    are False and RFdiffusion runs on CPU.
    """

    try:
        import torch
    except ImportError:
        logger.debug("torch is not installed; assuming no CUDA/MPS device.")
        return False, False

    mps_backend = getattr(torch.backends, "mps", None)
    mps = bool(mps_backend is not None and mps_backend.is_available())

    return bool(torch.cuda.is_available()), mps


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

    def _resolve_device(self, requested_device: str) -> dict[str, Any]:
        """Resolve the requested device against the hardware actually available.

        Returns a dict with the resolved device plus the provenance of that
        decision, so it can be stored in each candidate's metadata:

        - ``device``: what RFdiffusion will actually run on ('cuda' or 'cpu')
        - ``requested_device``: what the user asked for
        - ``device_fallback``: True when a GPU was explicitly requested but
          none was available, so the run silently degraded to CPU
        """

        if requested_device not in VALID_DEVICES:
            raise ValueError(
                f"Invalid device for RFdiffusion: {requested_device!r}. "
                f"Expected one of: {', '.join(VALID_DEVICES)}."
            )

        if requested_device == "cpu":
            return {
                "device": "cpu",
                "requested_device": "cpu",
                "device_fallback": False,
            }

        cuda_available, mps_available = _detect_accelerators()

        if cuda_available:
            return {
                "device": "cuda",
                "requested_device": requested_device,
                "device_fallback": False,
            }

        # No CUDA device. On Apple Silicon torch may still report an MPS
        # backend, but RFdiffusion cannot use it, so mention it explicitly
        # to avoid the "I do have a GPU" confusion.
        mps_note = ""
        if mps_available:
            mps_note = (
                " An Apple Metal (MPS) device was detected, but RFdiffusion "
                "does not support it and cannot use it."
            )

        if requested_device == "cuda":
            logger.warning(
                "CUDA was explicitly requested for RFdiffusion, but no CUDA device "
                "is available. Falling back to CPU, which is considerably slower.%s",
                mps_note,
            )
            return {
                "device": "cpu",
                "requested_device": "cuda",
                "device_fallback": True,
            }

        logger.info(
            "No CUDA device available; RFdiffusion will run on CPU.%s", mps_note
        )
        return {
            "device": "cpu",
            "requested_device": "auto",
            "device_fallback": False,
        }

    def _build_subprocess_env(
        self,
        device: str,
        base_env: dict[str, str] | None = None,
        platform: str | None = None,
    ) -> dict[str, str]:
        """Build the environment for the RFdiffusion subprocess.

        Pins the DGL backend so the run does not depend on each user's
        ``~/.dgl/config.json``, hides any CUDA device when running on CPU so
        RFdiffusion cannot pick one up behind our back, and works around the
        duplicate OpenMP runtime that only occurs on macOS.

        ``platform`` defaults to the running platform and exists so the macOS
        branch can be exercised from anywhere.
        """

        env = dict(os.environ if base_env is None else base_env)
        env["DGLBACKEND"] = "pytorch"

        if device == "cpu":
            env["CUDA_VISIBLE_DEVICES"] = ""

        if (platform if platform is not None else sys.platform) == "darwin":
            # On macOS, PyTorch and the TensorFlow that DGL drags in each link
            # their own copy of libomp.dylib, and the second one to load
            # aborts the process. Intel documents this flag as unsafe, so it
            # is set only on the platform where the clash actually happens: on
            # Linux a genuine OpenMP conflict should still surface instead of
            # being silently tolerated. An explicit value set by the user
            # wins, so the workaround can be switched off from outside.
            env.setdefault("KMP_DUPLICATE_LIB_OK", "TRUE")

        return env

    @staticmethod
    def _normalize_length(length: Any) -> tuple[int, int]:
        """Reduce a GFL 'length' to the (min, max) pair a contig needs.

        A fixed size and a range are both accepted in the YAML, but RFdiffusion
        only speaks ranges, so a fixed size becomes a range of one value.
        """

        if isinstance(length, bool) or length is None:
            raise ValueError(f"Invalid length for RFdiffusion: {length!r}")

        if isinstance(length, int):
            if length <= 0:
                raise ValueError(f"Length must be positive, got {length}")
            return length, length

        if isinstance(length, (list, tuple)):
            if len(length) != 2:
                raise ValueError(
                    f"A length range must have exactly two values, got {length!r}"
                )
            low, high = length
            for value in (low, high):
                if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
                    raise ValueError(f"Invalid value in length range: {value!r}")
            if low > high:
                raise ValueError(f"Length range is inverted: {low} > {high}")
            return low, high

        raise ValueError(
            f"Length must be an integer or a two-value range, got {length!r}"
        )

    @staticmethod
    def _infer_target_region(input_pdb: str) -> str:
        """Derive the target's contig notation from its PDB file.

        Used when the design block does not state a 'target_region': the whole
        chain is taken as the target. Only the chain identifier and the first
        and last residue numbers are needed, so the file is read with the
        fixed-column layout the PDB format mandates rather than with a parser.

        A file holding several chains is rejected instead of guessed at: which
        chain is the target is a scientific decision, and picking one silently
        would design a binder against the wrong molecule.
        """

        chains: dict[str, list[int]] = {}

        with open(input_pdb, encoding="utf-8") as handle:
            for line in handle:
                if not line.startswith(("ATOM  ", "HETATM")):
                    continue
                try:
                    chain = line[21]
                    residue = int(line[22:26])
                except (IndexError, ValueError):
                    continue
                chains.setdefault(chain, []).append(residue)

        if not chains:
            raise ValueError(f"No ATOM records found in input_pdb: {input_pdb}")

        if len(chains) > 1:
            found = ", ".join(sorted(chains))
            raise ValueError(
                f"input_pdb contains several chains ({found}); specify which one "
                "is the target with 'target_region', e.g. 'A1-150'."
            )

        chain, residues = next(iter(chains.items()))
        return f"{chain}{min(residues)}-{max(residues)}"

    def _build_contig_map(
        self,
        mode: str,
        length: Any = None,
        motifs: str | None = None,
        target_region: str | None = None,
        input_pdb: str | None = None,
    ) -> str:
        """Translate a protein_design block into RFdiffusion's contig syntax.

        This is where GFL's declarative fields become the one string that
        decides what gets designed, so a mistake here produces a protein that
        is not the one that was asked for, without anything failing.
        """

        if mode == "unconditional":
            low, high = self._normalize_length(length)
            return f"[{low}-{high}]"

        if mode == "scaffolding":
            if not motifs:
                raise ValueError("Mode 'scaffolding' requires 'motifs'")
            return f"[{motifs}]"

        if mode == "binder":
            # 'motifs' stays available as an escape hatch for anyone who needs
            # a contig the high-level fields cannot express.
            if motifs:
                return f"[{motifs}]"
            if not target_region:
                if not input_pdb:
                    raise ValueError(
                        "Mode 'binder' requires 'input_pdb' to infer the target region"
                    )
                target_region = self._infer_target_region(input_pdb)
            low, high = self._normalize_length(length)
            # '/0 ' is RFdiffusion's chain break: target first, new binder after.
            return f"[{target_region}/0 {low}-{high}]"

        raise ValueError(f"Invalid or missing 'mode' for RFdiffusion: {mode!r}")

    @staticmethod
    def _build_hotspot_res(hotspots: Any) -> str | None:
        """Translate the binder's hotspots into RFdiffusion's ppi.hotspot_res."""

        if not hotspots:
            return None

        if isinstance(hotspots, str):
            raise ValueError(
                f"hotspots must be a list of residues, got a string: {hotspots!r}"
            )

        residues = [str(residue).strip() for residue in hotspots]
        if not all(residues):
            raise ValueError(f"hotspots contains an empty residue: {hotspots!r}")

        return "[" + ",".join(residues) + "]"

    @staticmethod
    def _prepare_output_dir(output_dir: Any = None) -> Path:
        """Decide where this run's PDB files are written, and create it.

        The results must outlive the process: a CPU run can take hours, and
        the candidates returned in memory are lost as soon as the workflow
        ends. So nothing is written to a temporary directory that would be
        cleaned up; a run that produced backbones always leaves them on disk.

        Without 'output_dir' each run gets its own timestamped directory, so
        two runs never overwrite each other's results.
        """

        if output_dir:
            target = Path(output_dir).expanduser()
        else:
            stamp = time.strftime("%Y%m%d-%H%M%S")
            target = Path.cwd() / "rfdiffusion_outputs" / stamp

        target.mkdir(parents=True, exist_ok=True)
        return target.resolve()

    @staticmethod
    def _resolve_input_pdb(input_pdb: Any) -> str | None:
        """Turn the design's input PDB into an absolute, existing path.

        Checked here rather than left to RFdiffusion: a typo in the path would
        otherwise only surface minutes into the subprocess, buried in a Hydra
        traceback.
        """

        if not input_pdb:
            return None

        path = Path(str(input_pdb)).expanduser()
        if not path.is_file():
            raise ValueError(f"input_pdb does not exist: {path}")
        return str(path.resolve())

    def _build_command(
        self,
        paths: dict[str, Path],
        output_prefix: Path,
        contig_map: str,
        hotspot_res: str | None = None,
        input_pdb: str | None = None,
        checkpoint: str | None = None,
        extra_args: list[str] | None = None,
    ) -> list[str]:
        """Assemble the argv for one RFdiffusion inference run.

        RFdiffusion is driven by Hydra, so every parameter is a 'key=value'
        argument. The list is passed to subprocess without a shell, so the
        square brackets of a contig need no quoting.

        Exactly one design per invocation: the measured start-up cost is about
        3.5 s against minutes per design, so batching saves roughly 4% while
        making a single failure take down the whole batch.
        """

        command = [
            str(paths["python"]),
            str(paths["inference_script"]),
            f"inference.output_prefix={output_prefix}",
            f"inference.model_directory_path={paths['models']}",
            f"contigmap.contigs={contig_map}",
            "inference.num_designs=1",
        ]

        if input_pdb:
            command.append(f"inference.input_pdb={input_pdb}")
        if hotspot_res:
            command.append(f"ppi.hotspot_res={hotspot_res}")
        if checkpoint:
            command.append(f"inference.ckpt_override_path={checkpoint}")
        if extra_args:
            command.extend(str(argument) for argument in extra_args)

        return command

    def _run_inference(
        self,
        command: list[str],
        cwd: Path,
        env: dict[str, str],
        log_path: Path,
        timeout: float | None = None,
    ) -> None:
        """Run one inference subprocess, or raise with enough to debug it.

        The subprocess output is always written to ``log_path``: on a run that
        takes hours, the Hydra traceback of a failure is the only record of
        what went wrong, and it is far too long to put in an exception.
        """

        try:
            completed = subprocess.run(
                command,
                cwd=str(cwd),
                env=env,
                capture_output=True,
                text=True,
                timeout=timeout,
                check=False,
            )
        except subprocess.TimeoutExpired as error:
            raise RuntimeError(
                f"RFdiffusion exceeded its timeout of {timeout} s. "
                "Raise or remove 'timeout' in the design block: on CPU a "
                "single design can take many minutes."
            ) from error
        except OSError as error:
            raise RuntimeError(
                f"RFdiffusion could not be launched: {error}. "
                f"Command: {' '.join(command)}"
            ) from error

        output = (completed.stdout or "") + (completed.stderr or "")
        log_path.write_text(output, encoding="utf-8")

        if completed.returncode != 0:
            excerpt = "\n".join((completed.stderr or output).splitlines()[-25:])
            raise RuntimeError(
                f"RFdiffusion failed with exit code {completed.returncode}.\n"
                f"Full output: {log_path}\n"
                f"Last lines:\n{excerpt}"
            )

    @staticmethod
    def _locate_output_pdb(output_prefix: Path) -> Path:
        """Find the backbone written for one design.

        With num_designs=1 RFdiffusion appends '_0' to the prefix, but the
        suffix is an implementation detail of its naming, so a wider search
        follows before giving up.
        """

        expected = output_prefix.with_name(f"{output_prefix.name}_0.pdb")
        if expected.is_file():
            return expected

        matches = sorted(output_prefix.parent.glob(f"{output_prefix.name}_*.pdb"))
        if matches:
            return matches[0]

        raise RuntimeError(
            f"RFdiffusion reported success but wrote no PDB for {output_prefix}. "
            f"Check the log next to it."
        )

    def generate(
        self,
        entity: str,
        objective: dict[str, Any],
        constraints: list[str],
        count: int,
        **kwargs,
    ) -> list[DesignCandidate]:
        """Generate protein backbones by running RFdiffusion.

        Each candidate carries the PDB text of a backbone in ``structure`` and
        an empty ``sequence``: RFdiffusion designs a shape, not a sequence.
        Turning that shape into residues is ProteinMPNN's job, and scoring it
        is AlphaFold2's, further down the pipeline.
        """

        if entity != EntityType.PROTEIN_SEQUENCE.value:
            raise ValueError(
                f"RFdiffusionPlugin only supports ProteinSequence, got '{entity}'"
            )

        mode = kwargs.get("mode")
        if mode not in ("unconditional", "scaffolding", "binder"):
            raise ValueError(f"Invalid or missing 'mode' for RFdiffusion: {mode!r}")

        if not isinstance(count, int) or isinstance(count, bool) or count < 1:
            raise ValueError(f"count must be a positive integer, got {count!r}")

        if objective:
            # RFdiffusion samples from a distribution; it does not optimise
            # towards a target property. Saying so beats letting someone
            # believe their objective had any effect on the result.
            logger.warning(
                "RFdiffusion does not optimise objectives: %r is ignored here. "
                "Properties are scored downstream (ProteinMPNN, AlphaFold2).",
                objective,
            )
        if constraints:
            logger.debug(
                "Generic 'constraints' are not passed to RFdiffusion: %r. "
                "Hotspots belong in protein_design.constraints.hotspots.",
                constraints,
            )

        input_pdb = self._resolve_input_pdb(kwargs.get("input_pdb"))
        contig_map = self._build_contig_map(
            mode,
            length=kwargs.get("length"),
            motifs=kwargs.get("motifs"),
            target_region=kwargs.get("target_region"),
            input_pdb=input_pdb,
        )
        hotspot_res = self._build_hotspot_res(kwargs.get("hotspots"))

        device_info = self._resolve_device(kwargs.get("device", DEFAULT_DEVICE))
        device = device_info["device"]

        paths = resolve_rfdiffusion_paths()
        output_dir = self._prepare_output_dir(kwargs.get("output_dir"))
        env = self._build_subprocess_env(device)
        timeout = kwargs.get("timeout")
        checkpoint = kwargs.get("checkpoint")
        extra_args = kwargs.get("extra_args")

        logger.info(
            "RFdiffusion: %d design(s), mode=%s, device=%s, contigs=%s, "
            "hotspots=%s, output=%s",
            count,
            mode,
            device,
            contig_map,
            hotspot_res,
            output_dir,
        )

        candidates: list[DesignCandidate] = []

        for index in range(count):
            output_prefix = output_dir / f"design_{index}"
            command = self._build_command(
                paths,
                output_prefix,
                contig_map,
                hotspot_res=hotspot_res,
                input_pdb=input_pdb,
                checkpoint=checkpoint,
                extra_args=extra_args,
            )

            logger.info("RFdiffusion: design %d/%d starting", index + 1, count)
            started = time.monotonic()
            self._run_inference(
                command,
                cwd=output_dir,
                env=env,
                log_path=output_prefix.with_suffix(".log"),
                timeout=timeout,
            )
            elapsed = time.monotonic() - started

            pdb_path = self._locate_output_pdb(output_prefix)
            logger.info(
                "RFdiffusion: design %d/%d done in %.1f s -> %s",
                index + 1,
                count,
                elapsed,
                pdb_path.name,
            )

            candidates.append(
                DesignCandidate(
                    structure=pdb_path.read_text(encoding="utf-8"),
                    properties={
                        "mode": mode,
                        "device": device,
                        "contig_map": contig_map,
                    },
                    # RFdiffusion writes a B-factor of 0.00 for every atom: it
                    # produces no confidence of its own. A number here would
                    # be invented, so there is none.
                    confidence=None,
                    metadata={
                        "source": "RFdiffusion",
                        "design_index": index,
                        "input_pdb": input_pdb,
                        "motifs": kwargs.get("motifs"),
                        "hotspot_res": hotspot_res,
                        "pdb_path": str(pdb_path),
                        "log_path": str(output_prefix.with_suffix(".log")),
                        "command": command,
                        "elapsed_seconds": round(elapsed, 2),
                        **device_info,
                    },
                )
            )

        return candidates
