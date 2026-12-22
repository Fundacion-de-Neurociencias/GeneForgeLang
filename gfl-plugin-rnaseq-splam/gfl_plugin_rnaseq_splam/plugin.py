"""GFL plugin class. Keeps every GeneForgeLang import in one place (ADR-0003)."""

from __future__ import annotations

from typing import Any

from geneforgelang.plugins.base import BaseGFLPlugin
from geneforgelang.provenance import Provenance, ProvenancedDict

from . import __version__
from .runner import execute


class RnaseqSplamPlugin(BaseGFLPlugin):
    """Launch the Snakemake RNA-seq module and return the paths of its results."""

    def __init__(self) -> None:
        super().__init__()
        self.name = "rnaseq_splam"
        self.version = __version__
        self.description = "Transcript-level RNA-seq from FASTQ: STAR, Splam, StringTie, edgeR-limma, rMATS, GO"

    def process(self, data: dict[str, Any]) -> dict[str, Any]:
        """Run one request; see README.md for the keys of ``data``.

        Only a run that finished in this call, with its declared outputs present,
        is labelled ``computed``. Other results carry no provenance claim.

        Raises:
            RnaseqModuleError: If the request, the module or the run is not valid.
        """
        result = execute(data)
        if result["status"] == "completed" and result["outputs"]:
            return ProvenancedDict(result, Provenance("computed", "rnaseq_splam", result["module_version"]))
        return result
