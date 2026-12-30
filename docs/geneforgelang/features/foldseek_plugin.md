# Foldseek 3Di Structural Search Plugin (`gfl-plugin-foldseek`)

`gfl-plugin-foldseek` executes the `structural_search` (`foldseek_query`) contract against real `.pdb`, `.cif`, or `.mmcif` coordinate files using either:

- **Local Foldseek CLI**: `foldseek easy-search` / `foldseek easy-multimersearch`
- **Official Foldseek Web API**: `https://search.foldseek.com/api/ticket`

Completed real executions are wrapped with `Provenance("computed", "foldseek", version)`. Dry runs (`dry_run: true`) validate all inputs and database allowlists without network or subprocess calls and carry no provenance claim.

See [gfl-plugin-foldseek/README.md](../../../gfl-plugin-foldseek/README.md) for installation and usage.
