"""RFdiffusion plugin for de novo protein design (GFL design block)."""

import logging
import os
from typing import Any

from geneforgelang.plugins.interfaces import DesignCandidate, EntityType, GeneratorPlugin

logger = logging.getLogger(__name__)

VALID_DEVICES = ("auto", "cuda", "cpu")
"""Accepted values for the 'device' key of a protein_design block."""

DEFAULT_DEVICE = "auto"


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
        self, device: str, base_env: dict[str, str] | None = None
    ) -> dict[str, str]:
        """Build the environment for the RFdiffusion subprocess.

        Pins the DGL backend so the run does not depend on each user's
        ``~/.dgl/config.json``, and hides any CUDA device when running on CPU
        so RFdiffusion cannot pick one up behind our back.
        """

        env = dict(os.environ if base_env is None else base_env)
        env["DGLBACKEND"] = "pytorch"

        if device == "cpu":
            env["CUDA_VISIBLE_DEVICES"] = ""

        return env

    def generate(
        self,
        entity: str,
        objective: dict[str, Any],
        constraints: list[str],
        count: int,
        **kwargs,
    ) -> list[DesignCandidate]:
        """Generate protein candidates using RFdiffusion."""

        if entity != EntityType.PROTEIN_SEQUENCE.value:
            raise ValueError(
                f"RFdiffusionPlugin only supports ProteinSequence, got '{entity}'"
            )

        mode = kwargs.get("mode")
        if mode not in ("unconditional", "scaffolding", "binder"):
            raise ValueError(f"Invalid or missing 'mode' for RFdiffusion: {mode!r}")

        input_pdb = kwargs.get("input_pdb")
        motifs = kwargs.get("motifs")
        length = kwargs.get("length")

        device_info = self._resolve_device(kwargs.get("device", DEFAULT_DEVICE))
        device = device_info["device"]

        logger.info(
            f"RFdiffusionPlugin: generating {count} candidates, "
            f"mode={mode}, device={device}, "
            f"input_pdb={input_pdb}, motifs={motifs}"
        )

        # TODO: sustituir este bloque por la llamada real al binario/script
        # de RFdiffusion, pasando mode, input_pdb, motifs, length,
        # constraints y device según corresponda. El entorno del subproceso
        # se construye con _build_subprocess_env(device).

        candidates = []

        for i in range(count):
            candidates.append(
                DesignCandidate(
                    sequence="X" * (
                        length if isinstance(length, int) else 100
                    ),
                    properties={
                        "mode": mode,
                        "device": device,
                    },
                    confidence=None,
                    metadata={
                        "source": "RFdiffusion (simulated)",
                        "design_index": i,
                        "input_pdb": input_pdb,
                        "motifs": motifs,
                        **device_info,
                    },
                )
            )

        return candidates
