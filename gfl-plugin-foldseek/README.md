# gfl-plugin-foldseek

GFL plugin for executing **Foldseek** (`monomer_3di`) and **Foldseek-Multimer** (`multimer_complex`) 3D protein structural homology searches against real `.pdb`, `.cif`, or `.mmcif` coordinate files.

## Backends

1. **Local CLI (`backend: "local"`)**: Invokes `foldseek easy-search` / `foldseek easy-multimersearch` when `foldseek` is installed on `PATH` and `local_db_path` is provided.
2. **Official Foldseek Web API (`backend: "api"`)**: Submits physical 3D structures to `https://search.foldseek.com/api/ticket` and polls for completed alignments.
3. **Dry Run (`dry_run: true`)**: Validates the structure path, search mode, and allowlisted databases without network or subprocess execution.
