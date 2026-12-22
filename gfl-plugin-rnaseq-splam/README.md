# gfl-plugin-rnaseq-splam

Connects a Snakemake RNA-seq module with GeneForgeLang. The module goes from FASTQ files to
transcript-level results: Trimmomatic, STAR, Splam junction filtering, StringTie, edgeR-limma,
rMATS-turbo, GO enrichment, and CPC2 and BLASTn for novel transcripts.

The plugin **does not contain the module**. It launches the module's `run.sh`, which runs Snakemake
inside a Docker image, and returns the paths of the results. The module and its image are
distributed separately.

## Requirements

- Python 3.10 or later and a source checkout of GeneForgeLang (see *Limits*).
- The RNA-seq module, with its `linux/amd64` image built or loaded, and Docker running. On Apple
  Silicon the image runs through Rosetta 2; the plugin itself runs natively.

## Installation

From the root of the GeneForgeLang repository:

```bash
python -m pip install -e .
python -m pip install -e "./gfl-plugin-rnaseq-splam[test]"
export RNASEQ_MODULE_DIR="/path/to/transcriptomics_module"   # the folder that holds run.sh
```

## Check the setup

```bash
python -m pytest gfl-plugin-rnaseq-splam/tests -c /dev/null --rootdir gfl-plugin-rnaseq-splam
python -m gfl_plugin_rnaseq_splam registry                          # GFL loads the plugin
python -m gfl_plugin_rnaseq_splam check   differential_expression   # module and Docker found
python -m gfl_plugin_rnaseq_splam dry_run differential_expression   # what Snakemake would do
python -m gfl_plugin_rnaseq_splam run     differential_expression
```

Read the `dry_run` log before `run`: a full analysis takes hours.

## Use from Python

`examples/run_from_gfl.py` is a working example. Keys of `process(data)`:

| Key | Required | Value |
|---|---|---|
| `action` | yes | `check`, `dry_run`, `run` or `collect` |
| `target` | yes | Snakemake target, e.g. `differential_expression`, or `transcriptomics_all` |
| `module_dir` | unless `RNASEQ_MODULE_DIR` is set | Folder that holds `run.sh` |
| `cores`, `mem_mb` | no | 12 and 46000 |
| `configfile` | no | Path relative to the module |
| `detach_log` | no | File name relative to the module. Launches in the background and returns `started` |

`action` and `target` have no defaults on purpose: `process_with_plugins` sends the same data to
every plugin, and a default could start a long run by accident.

## Output contract

The module declares its results in `gfl_outputs.json`, at its root: target, result name and path
relative to the module (`*` is accepted). `examples/gfl_outputs.json` matches the module's default
configuration. With the contract, `run` fails if a result is missing or empty. Each result is
returned with its path, size, date and SHA-256 (files up to 200 MB).

Provenance is `computed`, with the module version, only when a `run` finished in that call and its
declared outputs exist. `collect`, background runs and targets without declared outputs carry no
provenance claim. After a background run, repeat `run` without `detach_log`: if nothing is left to
do, it ends quickly and the result is labelled.

## Limits

- `execute()` only runs `design` and `optimize` blocks, so an `analyze` block does not launch this
  plugin. Call `process()`.
- The plugin registry can only be imported from a source checkout (F010).
- Results are per transcript (edgeR-limma). `clawbio_rnaseq_de` starts from a count matrix and uses
  PyDESeq2; the two are not interchangeable.
- The plugin does not check consent or data governance. That stays with whoever provides the data.
