"""GFL plugin class for Foldseek 3Di structural homology search."""

from __future__ import annotations

from typing import Any

from geneforgelang.plugins.base import BaseGFLPlugin
from geneforgelang.provenance import Provenance, ProvenancedDict

from . import __version__
from .runner import execute


class FoldseekPlugin(BaseGFLPlugin):
    """Execute 3Di monomer or multimer structural searches via Foldseek."""

    def __init__(self) -> None:
        super().__init__()
        self.name = "foldseek"
        self.version = __version__
        self.description = "3Di protein & multimer structural homology search via Foldseek CLI or web API"

    def process(self, data: dict[str, Any]) -> dict[str, Any]:
        """Validate and run a Foldseek structural search.

        Only a completed real run is labelled ``computed``. Dry runs carry no
        provenance claim.
        """
        result = execute(data)
        if result.get("status") == "completed":
            return ProvenancedDict(result, Provenance("computed", "foldseek", __version__))
        return result
