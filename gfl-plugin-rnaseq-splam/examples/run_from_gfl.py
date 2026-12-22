"""Launch the module from GFL. Run from the root of the GeneForgeLang repository."""

from geneforgelang.plugins.plugin_registry import get_plugin

plugin = get_plugin("rnaseq_splam")
# Change "dry_run" to "run" once the simulated plan is what you expect.
result = plugin.process({"action": "dry_run", "target": "differential_expression"})
print(result["status"], result["log"])
