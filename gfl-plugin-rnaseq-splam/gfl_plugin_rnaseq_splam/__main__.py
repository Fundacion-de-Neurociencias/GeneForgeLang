"""Command line: python -m gfl_plugin_rnaseq_splam {registry,check,dry_run,run,collect}."""

from __future__ import annotations

import argparse
import importlib.metadata
import json
import sys

from .runner import ACTIONS, TARGETS, RnaseqModuleError, execute


def _registry() -> int:
    """Load the plugin as GFL does, but showing the error GFL would hide."""
    points = [p for p in importlib.metadata.entry_points(group="gfl.plugins") if p.name == "rnaseq_splam"]
    if not points:
        print("ERROR: entry point not installed; run pip install -e on the plugin folder")
        return 1
    plugin_class = points[0].load()
    print(f"1/2 Import works: {plugin_class.__name__}")
    try:
        from geneforgelang.plugins.plugin_registry import get_plugin
    except ModuleNotFoundError as error:
        if error.name not in ("src", "src.geneforgelang"):
            raise
        print("ERROR: run this command from the root of the GeneForgeLang repository (known issue F010)")
        return 1
    plugin = get_plugin("rnaseq_splam")
    print(f"2/2 GFL loads the plugin: {plugin.name} v{plugin.version}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(prog="gfl_plugin_rnaseq_splam")
    parser.add_argument("action", choices=("registry", *ACTIONS))
    parser.add_argument("target", nargs="?", choices=TARGETS)
    parser.add_argument("--module-dir")
    parser.add_argument("--cores", type=int, default=12)
    parser.add_argument("--mem-mb", type=int, default=46000)
    parser.add_argument("--configfile")
    parser.add_argument("--detach-log")
    args = parser.parse_args()
    if args.action == "registry":
        return _registry()
    if not args.target:
        parser.error("missing target")
    data = {key: value for key, value in vars(args).items() if value is not None}
    try:
        print(json.dumps(execute(data), indent=2, ensure_ascii=False))
    except RnaseqModuleError as error:
        print(f"ERROR: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
