"""Compatibility alias: this module used to hold a copy of ``alpha_genome``.

The copy was a second, diverging implementation of the same stub under a name
that suggests AlphaFold. It now re-exports the single implementation so that
the provenance label and the warning exist in one place.
"""

try:
    from geneforgelang.plugins.alpha_genome import AlphaGenomePlugin
except ImportError as exc:  # pragma: no cover - fail closed, never fake a plugin
    raise RuntimeError(
        "geneforgelang.plugins.alphafold is a compatibility alias for the "
        "single AlphaGenome implementation in "
        "geneforgelang.plugins.alpha_genome, which could not be imported: "
        "{}".format(exc)
    ) from exc

if not isinstance(AlphaGenomePlugin, type):  # pragma: no cover - defensive
    raise RuntimeError(
        "geneforgelang.plugins.alphafold expected "
        "geneforgelang.plugins.alpha_genome.AlphaGenomePlugin to be a plugin "
        "class, got {!r}.".format(AlphaGenomePlugin)
    )

__all__ = ["AlphaGenomePlugin"]
