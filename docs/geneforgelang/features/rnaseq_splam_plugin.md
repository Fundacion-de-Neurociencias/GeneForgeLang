# RNA-seq Module Plugin (`rnaseq_splam`)

> Research software. Not a medical device and not for clinical use.

`gfl-plugin-rnaseq-splam` lets GFL launch an external Snakemake RNA-seq module and collect its results. It is a satellite package (ADR-001, ADR-0003): nothing in the GFL core imports it, and uninstalling it leaves no trace.

## Why a black box

The module needs eight software environments with pinned versions, packaged in one `linux/amd64` Docker image, and an analysis takes hours. The plugin therefore calls the module's own launcher (`run.sh`) instead of importing its rules. Snakemake keeps full control of the workflow.

```text
GFL -> RnaseqSplamPlugin.process() -> run.sh -> Docker -> Snakemake
                                                             |
GFL <- paths, SHA-256, provenance <- gfl_outputs.json <- results/
```

## What the module computes

| Target | Method |
|---|---|
| `preprocessing` | FastQC, Trimmomatic |
| `alignment` | STAR |
| `filtering` | Splam junction filtering, RegTools metrics |
| `quantification` | StringTie, prepDE.py3 |
| `differential_expression` | edgeR-limma, per transcript |
| `splicing` | rMATS-turbo |
| `novel_transcripts` | CPC2 and BLASTn against mouse |
| `functional` | GO over-representation (clusterProfiler) |
| `branch_comparison` | Results with and without Splam filtering |
| `transcriptomics_all` | All of the above |

The method follows Cheng et al., *J. Mol. Neurosci.* 76:9 (2026), [doi:10.1007/s12031-025-02469-7](https://doi.org/10.1007/s12031-025-02469-7). Deviations are listed in the module's README.

## Usage

```python
from geneforgelang.plugins.plugin_registry import get_plugin

plugin = get_plugin("rnaseq_splam")
result = plugin.process({"action": "dry_run", "target": "differential_expression"})
```

Actions: `check` (module and Docker found), `dry_run` (plan only), `run` and `collect` (read existing results). The full list of keys is in the [plugin README](../../../gfl-plugin-rnaseq-splam/README.md).

## Invariants

1. **Explicit action**: `action` and `target` are mandatory, so `process_with_plugins` cannot start a run by accident.
2. **Declared outputs**: a run fails if a result declared in `gfl_outputs.json` is missing or empty.
3. **Honest provenance**: the `computed` label, with the module version, is attached only to a run that finished in that call and whose declared outputs exist.
4. **Visible failures**: a failed run raises `RnaseqModuleError` with the end of the log. There is no simulated fallback.

## Limits

- `execute()` runs only `design` and `optimize` blocks; an `analyze` block does not launch the plugin.
- The registry can only be imported from a source checkout (F010).
- The module and its Docker image are distributed separately.
