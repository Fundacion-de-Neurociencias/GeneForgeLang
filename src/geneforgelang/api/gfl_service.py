#!/usr/bin/env python3
"""
GeneForgeLang (GFL) Service

FastAPI service that exposes GFL core functionality — parsing, validation,
execution and Bio-Skills — to any conformant downstream runtime or client.
"""

import json
import logging
import os
import re
import time
from importlib.metadata import entry_points
from typing import Any, Iterator, Optional

import yaml
from fastapi import FastAPI, HTTPException
from geneforgelang.staging import DataStagingManager
from pydantic import BaseModel

from geneforgelang.core.parser import parse_gfl
from geneforgelang.plugins.plugin_registry import plugin_registry

logger = logging.getLogger(__name__)

app = FastAPI(
    title="GeneForgeLang Service",
    description="API for parsing, validating, and processing GeneForgeLang code",
    version="1.0.0",
)


class DependencyMissingError(RuntimeError):
    """Raised when a workflow step requires an engine/runtime that is not available."""


class ParseRequest(BaseModel):
    code: str
    typed: bool = True


class ParseResponse(BaseModel):
    success: bool
    message: str = ""
    ast: Optional[dict[str, Any]] = None


class ValidateRequest(BaseModel):
    ast: dict[str, Any]
    detailed: bool = True


class ValidateResponse(BaseModel):
    success: bool
    message: str = ""
    validation_result: Optional[dict[str, Any]] = None


class InferRequest(BaseModel):
    ast: dict[str, Any]
    context: dict[str, Any] = {}


class InferResponse(BaseModel):
    success: bool
    message: str = ""
    inference_result: Optional[dict[str, Any]] = None


class ExecuteRequest(BaseModel):
    ast: dict[str, Any]
    context: dict[str, Any] = {}
    data_manifest: dict[str, str] = {}


class ExecuteResponse(BaseModel):
    success: bool
    message: str = ""
    result: Optional[dict[str, Any]] = None


class SkillExecuteRequest(BaseModel):
    """Request to run a local Bio-Skill by name."""

    skill_name: str
    inputs: dict[str, Any] = {}


class SkillExecuteResponse(BaseModel):
    """Response from a local Bio-Skill execution."""

    success: bool
    message: str = ""
    data: Optional[dict[str, Any]] = None
    reproducibility_package: Optional[dict[str, Any]] = None


# ---------------------------------------------------------------------------
# AST inspection helpers (shared by /validate, /infer and /execute)
# ---------------------------------------------------------------------------

_MAX_AST_DEPTH = 64

#: Keys that unambiguously name a plugin or a Bio-Skill inside an AST node.
_REFERENCE_KEYS: tuple[str, ...] = ("plugin", "plugins", "skill", "skills")

#: Keys accepted when collecting executable workflow steps.
_STEP_KEYS: tuple[str, ...] = ("plugin", "plugins", "skill", "skills", "uses", "use")

#: Entry-point methods probed, in order, when invoking a resolved plugin.
_PLUGIN_ENTRYPOINTS: tuple[str, ...] = ("execute", "process", "process_data", "run")

#: File extensions recognised as external data references during inference.
_DATA_EXTENSIONS = frozenset(
    {
        ".fasta", ".fa", ".fna", ".ffn", ".faa", ".fastq", ".fq",
        ".vcf", ".bcf", ".bam", ".cram", ".sam",
        ".bed", ".gff", ".gtf", ".gfa",
        ".csv", ".tsv", ".json", ".jsonl", ".yaml", ".yml", ".xml",
        ".pdb", ".cif", ".mmtf",
        ".h5", ".h5ad", ".rds", ".rda", ".npz", ".npy", ".parquet",
        ".txt", ".gz", ".bgz", ".tbi", ".idx",
    }
)

_TEMPLATE_PATTERN = re.compile(
    r"\$\{([A-Za-z_][A-Za-z0-9_.]*)\}|\{\{\s*([A-Za-z_][A-Za-z0-9_.]*)\s*\}\}"
)


def _iter_ast_nodes(node: Any, path: str = "$", depth: int = 0, ancestors: tuple[int, ...] = ()) -> Iterator[tuple[str, Any]]:
    """Yield ``(path, node)`` pairs for every node of the AST.

    Guards against runaway recursion depth and against cyclic object graphs.
    """
    if depth > _MAX_AST_DEPTH:
        raise ValueError(f"AST nesting exceeds the maximum depth of {_MAX_AST_DEPTH} at {path}")
    yield path, node
    if id(node) in ancestors:
        return
    child_ancestors = ancestors + (id(node),)
    if isinstance(node, dict):
        for key, value in node.items():
            label = key if isinstance(key, str) else f"<{type(key).__name__}>"
            yield from _iter_ast_nodes(value, f"{path}.{label}", depth + 1, child_ancestors)
    elif isinstance(node, (list, tuple)):
        for index, item in enumerate(node):
            yield from _iter_ast_nodes(item, f"{path}[{index}]", depth + 1, child_ancestors)


def _json_safe(value: Any) -> Any:
    """Coerce an arbitrary plugin/skill return value into a JSON-serialisable form."""
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, dict):
        return {str(k): _json_safe(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        return [_json_safe(v) for v in value]
    return str(value)


def _plugin_registry_mapping() -> dict[str, Any]:
    registry = getattr(plugin_registry, "_plugins", None)
    return dict(registry) if isinstance(registry, dict) else {}


def _entry_point_plugins() -> dict[str, Any]:
    """Load plugins advertised through the ``gfl.plugins`` entry-point group."""
    plugins: dict[str, Any] = {}
    try:
        eps = entry_points(group="gfl.plugins")  # type: ignore[call-arg]
    except TypeError:  # pragma: no cover - older importlib.metadata
        try:
            eps = entry_points().get("gfl.plugins", [])  # type: ignore[attr-defined]
        except Exception:
            return plugins
    except Exception as exc:  # pragma: no cover - defensive
        logger.warning("Could not enumerate 'gfl.plugins' entry points: %s", exc)
        return plugins

    for ep in eps:
        try:
            plugins[ep.name] = ep.load()  # type: ignore[attr-defined]
        except Exception as exc:
            logger.warning("Entry-point plugin '%s' could not be loaded: %s", ep.name, exc)
    return plugins


def _known_plugin_names() -> set[str]:
    return set(_plugin_registry_mapping()) | set(_entry_point_plugins())


def _known_skill_names() -> set[str]:
    return {name.lower() for name in _skills_registry}


def _resolve_plugin_class(name: str) -> Any:
    """Resolve a plugin name to a concrete class/instance, or fail closed."""
    candidates = _plugin_registry_mapping()
    if name in candidates:
        return candidates[name]

    getter = getattr(plugin_registry, "get_plugin", None)
    if not callable(getter):
        getter = getattr(plugin_registry, "get", None)
    if callable(getter):
        try:
            plugin = getter(name)
        except Exception as exc:
            plugin = None
            logger.debug("plugin_registry lookup for '%s' raised: %s", name, exc)
        if plugin is not None:
            return plugin

    external = _entry_point_plugins()
    if name in external:
        return external[name]

    raise RuntimeError(
        f"Plugin '{name}' is unavailable: it is neither registered in the GFL plugin "
        "registry nor exposed through the 'gfl.plugins' entry-point group."
    )


def _invoke_plugin(plugin_class: Any, params: dict[str, Any]) -> Any:
    """Instantiate and run a resolved plugin through its documented entry point."""
    instance = plugin_class() if isinstance(plugin_class, type) else plugin_class
    for attr in _PLUGIN_ENTRYPOINTS:
        entry = getattr(instance, attr, None)
        if callable(entry):
            return entry(params)

    image = getattr(plugin_class, "container_image", None) or getattr(instance, "container_image", None)
    plugin_label = getattr(plugin_class, "__name__", str(plugin_class))
    if image:
        raise DependencyMissingError(
            f"Plugin '{plugin_label}' is containerized ({image}) but exposes no in-process "
            "entry point and this service has no container runtime dependency configured."
        )
    raise RuntimeError(
        f"Plugin '{plugin_label}' exposes none of the expected entry points "
        f"{list(_PLUGIN_ENTRYPOINTS)}; it cannot be executed."
    )


def _validate_reference(key: str, value: Any, path: str) -> list[str]:
    """Check that a plugin/skill reference resolves against the live registries."""
    if isinstance(value, str):
        names: list[Any] = [value]
    elif isinstance(value, (list, tuple)):
        names = list(value)
    else:
        return [
            f"{path}.{key}: reference must be a string or a list of strings, "
            f"got {type(value).__name__}"
        ]

    is_skill_key = key.startswith("skill")
    known_skills = _known_skill_names()
    known_plugins = _known_plugin_names()
    errors: list[str] = []

    for name in names:
        if not isinstance(name, str) or not name.strip():
            errors.append(
                f"{path}.{key}: reference must be a non-empty string, got {type(name).__name__}"
            )
            continue
        label = name.strip()
        if is_skill_key:
            if label.lower() not in known_skills:
                errors.append(
                    f"{path}.{key}: Bio-Skill '{label}' is not registered "
                    f"(available: {sorted(known_skills)})"
                )
        elif label not in known_plugins and label.lower() not in known_skills:
            errors.append(
                f"{path}.{key}: plugin '{label}' is not registered "
                f"(available: {sorted(known_plugins)})"
            )
    return errors


def _validate_ast(ast: Any) -> dict[str, Any]:
    """Structurally and semantically validate a GFL AST."""
    if not isinstance(ast, dict):
        return {
            "is_valid": False,
            "errors": [f"AST root must be a mapping, got {type(ast).__name__}"],
            "warnings": [],
            "info": [],
        }

    errors: list[str] = []
    warnings: list[str] = []
    info: list[dict[str, Any]] = []

    try:
        nodes = list(_iter_ast_nodes(ast))
    except ValueError as exc:
        return {"is_valid": False, "errors": [str(exc)], "warnings": [], "info": []}

    for path, node in nodes:
        if isinstance(node, dict):
            info.append({"path": path, "kind": "mapping", "keys": sorted(str(k) for k in node)})
            for key, value in node.items():
                if not isinstance(key, str):
                    errors.append(
                        f"{path}: mapping keys must be strings, got {type(key).__name__}"
                    )
                elif key in _REFERENCE_KEYS:
                    errors.extend(_validate_reference(key, value, path))
                elif key == "params" and not isinstance(value, dict):
                    errors.append(
                        f"{path}.params: 'params' must be a mapping, got {type(value).__name__}"
                    )
        elif isinstance(node, (list, tuple)):
            info.append({"path": path, "kind": "sequence", "length": len(node)})
        elif node is None or isinstance(node, (bool, int, float, str)):
            info.append({"path": path, "kind": "null" if node is None else type(node).__name__})
        else:
            errors.append(f"{path}: unsupported AST value type '{type(node).__name__}'")

    for section in ("experiment", "analyze"):
        if section not in ast:
            continue
        section_node = ast[section]
        if not isinstance(section_node, dict):
            errors.append(
                f"$.{section}: section must be a mapping, got {type(section_node).__name__}"
            )
        elif "params" in section_node and not isinstance(section_node["params"], dict):
            errors.append(f"$.{section}.params: 'params' must be a mapping")
        else:
            info.append(
                {
                    "path": f"$.{section}",
                    "kind": "section",
                    "declares_params": "params" in section_node,
                }
            )

    if not ast:
        warnings.append("AST is empty; there is nothing to validate or execute")

    return {"is_valid": not errors, "errors": errors, "warnings": warnings, "info": info}


def _scan_string_value(
    value: str,
    add_dependency: Any,
    file_references: list[str],
    context_bindings: dict[str, bool],
    context: dict[str, Any],
) -> None:
    stripped = value.strip()
    if stripped:
        extension = os.path.splitext(stripped)[1].lower()
        if extension in _DATA_EXTENSIONS:
            add_dependency("file", stripped)
            file_references.append(stripped)
    for match in _TEMPLATE_PATTERN.finditer(value):
        name = match.group(1) or match.group(2)
        if name:
            context_bindings[name] = name in context


def _infer_ast(ast: Any, context: dict[str, Any]) -> dict[str, Any]:
    """Derive value types, external dependencies and optimisation hints from an AST."""
    inferred_types: dict[str, str] = {}
    dependencies: list[dict[str, Any]] = []
    context_bindings: dict[str, bool] = {}
    file_references: list[str] = []
    seen: set[tuple[str, str]] = set()

    def add_dependency(kind: str, name: str) -> None:
        key = (kind, name)
        if key in seen:
            return
        seen.add(key)
        dependencies.append({"kind": kind, "name": name})

    try:
        nodes = list(_iter_ast_nodes(ast))
    except ValueError as exc:
        return {
            "inferred_types": {},
            "dependencies": [],
            "optimizations": [{"type": "ast_too_deep", "detail": str(exc)}],
        }

    for path, node in nodes:
        if isinstance(node, dict):
            inferred_types[path] = "mapping"
            for key, value in node.items():
                if key in _REFERENCE_KEYS and isinstance(value, str) and value.strip():
                    add_dependency("skill" if key.startswith("skill") else "plugin", value.strip())
        elif isinstance(node, (list, tuple)):
            inferred_types[path] = "sequence"
        elif node is None:
            inferred_types[path] = "null"
        elif isinstance(node, bool):
            inferred_types[path] = "bool"
        elif isinstance(node, (int, float)):
            inferred_types[path] = "number"
        elif isinstance(node, str):
            inferred_types[path] = "string"
            _scan_string_value(node, add_dependency, file_references, context_bindings, context)
        else:
            inferred_types[path] = f"unsupported:{type(node).__name__}"

    optimizations: list[dict[str, Any]] = []
    duplicates = sorted({p for p in file_references if file_references.count(p) > 1})
    if duplicates:
        optimizations.append({"type": "deduplicate_data_references", "paths": duplicates})
    if file_references:
        optimizations.append(
            {"type": "stage_external_files", "paths": sorted(set(file_references))}
        )
    unresolved = sorted(name for name, resolved in context_bindings.items() if not resolved)
    if unresolved:
        optimizations.append({"type": "bind_missing_context_values", "names": unresolved})
    unused = sorted(key for key in context if key not in context_bindings)
    if unused:
        optimizations.append({"type": "prune_unused_context_keys", "keys": unused})

    return {
        "inferred_types": inferred_types,
        "dependencies": dependencies,
        "optimizations": optimizations,
    }


def _collect_execution_steps(ast: Any) -> list[dict[str, Any]]:
    """Collect executable workflow steps (plugin/skill references) in document order."""
    steps: list[dict[str, Any]] = []
    if not isinstance(ast, dict):
        return steps

    known_skills = _known_skill_names()
    for path, node in _iter_ast_nodes(ast):
        if not isinstance(node, dict):
            continue
        for key in _STEP_KEYS:
            if key not in node:
                continue
            value = node[key]
            names = value if isinstance(value, (list, tuple)) else [value]
            for name in names:
                if not isinstance(name, str) or not name.strip():
                    continue
                label = name.strip()
                kind = "skill" if key.startswith("skill") or label.lower() in known_skills else "plugin"
                steps.append({"path": path, "name": label, "kind": kind, "node": node})
    return steps


def _execute_step(step: dict[str, Any], context_params: dict[str, Any]) -> dict[str, Any]:
    """Run a single workflow step against the resolved plugin or Bio-Skill."""
    name = step["name"]
    kind = step["kind"]
    node = step["node"]

    inputs = dict(context_params)
    node_params = node.get("params")
    if isinstance(node_params, dict):
        inputs.update(node_params)

    started = time.perf_counter()
    if kind == "skill":
        skill = _skills_registry.get(name.lower())
        if skill is None:
            raise RuntimeError(
                f"Bio-Skill '{name}' referenced by the workflow is not registered "
                f"(available: {sorted(_skills_registry)})"
            )
        outcome = skill.execute(inputs)
    else:
        outcome = _invoke_plugin(_resolve_plugin_class(name), inputs)
    duration = time.perf_counter() - started

    if isinstance(outcome, dict):
        success = bool(outcome.get("success", True))
        error = outcome.get("error")
        payload = outcome.get("data", outcome)
    else:
        success = True
        error = None
        payload = outcome

    if not success:
        raise RuntimeError(
            f"Workflow step '{name}' ({kind}) reported failure: {error or 'no details provided'}"
        )

    return {
        "step": name,
        "kind": kind,
        "path": step["path"],
        "success": True,
        "duration_seconds": round(duration, 6),
        "result": _json_safe(payload),
    }


@app.get("/health")
async def health_check() -> dict[str, Any]:
    """Health check endpoint"""
    return {"status": "ok"}


@app.post("/api/v2/parse", response_model=ParseResponse)
async def parse_gfl_endpoint(request: ParseRequest) -> ParseResponse:
    """Parse GFL code and return AST"""
    try:
        # Parse the GFL code using YAML parser
        ast = parse_gfl(request.code)

        if ast is None:
            return ParseResponse(success=False, message="Failed to parse GFL code")

        return ParseResponse(success=True, ast=ast)
    except Exception as e:
        return ParseResponse(success=False, message=f"Error parsing GFL code: {str(e)}")


@app.post("/api/v2/validate", response_model=ValidateResponse)
async def validate_ast(request: ValidateRequest) -> ValidateResponse:
    """Validate AST"""
    try:
        validation_result = _validate_ast(request.ast)
        return ValidateResponse(
            success=validation_result["is_valid"],
            message="" if validation_result["is_valid"] else "; ".join(validation_result["errors"]),
            validation_result=validation_result,
        )
    except Exception as e:
        return ValidateResponse(success=False, message=f"Error validating AST: {str(e)}")


@app.post("/api/v2/infer", response_model=InferResponse)
async def infer_ast(request: InferRequest) -> InferResponse:
    """Perform inference on AST"""
    try:
        inference_result: dict[str, Any] = _infer_ast(request.ast, request.context)
        return InferResponse(success=True, inference_result=inference_result)
    except Exception as e:
        return InferResponse(success=False, message=f"Error performing inference: {str(e)}")


@app.post("/api/v2/execute", response_model=ExecuteResponse)
async def execute_ast(request: ExecuteRequest) -> ExecuteResponse:
    """Execute AST with data staging support"""
    data_staging_manager = None
    try:
        # Initialize data staging manager if data manifest is provided
        if request.data_manifest:
            data_staging_manager = DataStagingManager()
            logger.info(f"Data staging enabled with {len(request.data_manifest)} files in manifest")

        # Extract plugin parameters from AST
        plugin_params = {}
        if "experiment" in request.ast and "params" in request.ast["experiment"]:
            plugin_params.update(request.ast["experiment"]["params"])
        if "analyze" in request.ast and "params" in request.ast["analyze"]:
            plugin_params.update(request.ast["analyze"]["params"])

        # Stage files if data staging manager is available
        if data_staging_manager and plugin_params:
            try:
                plugin_params = data_staging_manager.stage_files(plugin_params, request.data_manifest)
                logger.info(f"Staged {len(data_staging_manager.staged_files)} files for execution")
            except Exception as e:
                logger.error(f"Data staging failed: {e}")
                return ExecuteResponse(success=False, message=f"Data staging failed: {str(e)}")

        # Resolve and run every workflow step declared by the AST
        workflow_started = time.perf_counter()
        steps = _collect_execution_steps(request.ast)
        if not steps:
            raise RuntimeError(
                "AST does not declare any executable step: no 'plugin', 'plugins', "
                "'skill', 'skills', 'uses' or 'use' reference was found."
            )

        step_results = [_execute_step(step, plugin_params) for step in steps]
        workflow_duration = time.perf_counter() - workflow_started

        result = {
            "status": "success",
            "output": f"Executed {len(step_results)} workflow step(s)",
            "metrics": {
                "steps_executed": len(step_results),
                "duration_seconds": round(workflow_duration, 6),
            },
            "steps": step_results,
            "staged_files": (list(data_staging_manager.staged_files.keys()) if data_staging_manager else []),
            "plugin_params": _json_safe(plugin_params),
        }

        return ExecuteResponse(success=True, result=result)
    except Exception as e:
        return ExecuteResponse(success=False, message=f"Error executing AST: {str(e)}")
    finally:
        # Clean up staged files
        if data_staging_manager:
            try:
                data_staging_manager.cleanup()
                logger.info("Data staging cleanup completed")
            except Exception as e:
                logger.error(f"Data staging cleanup failed: {e}")


# ---------------------------------------------------------------------------
# Auto-registration of Bio-Skills
# ---------------------------------------------------------------------------
_skills_registry: dict[str, Any] = {}


def _register_bio_skills() -> None:
    """Auto-register all available GFL Bio-Skills."""
    try:
        from geneforgelang.plugins.skills.neuro_geriatric_risk import NeuroGeriatricRiskSkill
        from geneforgelang.plugins.skills.neuro_nutrigx import NeuroNutriGxSkill
        from geneforgelang.plugins.skills.neuro_pharmgx import NeuroPharmGxSkill

        skills = [NeuroPharmGxSkill(), NeuroGeriatricRiskSkill(), NeuroNutriGxSkill()]
        for skill in skills:
            _skills_registry[skill.name] = skill
            logger.info(f"Registered Bio-Skill: {skill.name} v{skill.version}")
    except Exception as e:
        logger.warning(f"Could not register Bio-Skills: {e}")


_register_bio_skills()


# ---------------------------------------------------------------------------
# Bio-Skills endpoints
# ---------------------------------------------------------------------------


@app.post("/api/v2/skills/execute", response_model=SkillExecuteResponse)
async def execute_skill(request: SkillExecuteRequest) -> SkillExecuteResponse:
    """
    Execute a local GFL Bio-Skill by name.
    Data never leaves this machine. Ships a reproducibility package.
    """
    skill_name = request.skill_name.lower()
    if skill_name not in _skills_registry:
        available = list(_skills_registry.keys())
        return SkillExecuteResponse(
            success=False,
            message=f"Skill '{skill_name}' not found. Available: {available}",
        )
    skill = _skills_registry[skill_name]
    try:
        result = skill.execute(request.inputs)
        return SkillExecuteResponse(
            success=result["success"],
            message="" if result["success"] else result.get("error", "Unknown error"),
            data=result.get("data"),
            reproducibility_package=result.get("reproducibility_package"),
        )
    except Exception as e:
        logger.error(f"Skill execution failed for '{skill_name}': {e}")
        return SkillExecuteResponse(
            success=False,
            message=f"Error executing skill '{skill_name}': {str(e)}",
        )


@app.get("/api/v2/skills")
async def list_skills() -> dict[str, Any]:
    """List all registered local Bio-Skills."""
    return {
        "success": True,
        "skills": [
            {
                "name": s.name,
                "version": s.version,
                "author": s.author,
                "description": s.description,
                "skill_type": s.skill_type,
                "local_execution": True,
            }
            for s in _skills_registry.values()
        ],
    }


@app.get("/api/v2/plugins")
async def list_plugins() -> dict[str, Any]:
    """List available plugins"""
    # Discover plugins dynamically using entry points
    discovered_plugins = []

    # Get built-in plugins
    for name, plugin_class in plugin_registry._plugins.items():
        discovered_plugins.append(
            {
                "name": name,
                "version": getattr(plugin_class, "version", "1.0.0"),
                "description": getattr(plugin_class, "description", f"{name} plugin"),
                "capabilities": ["process_data"],
                "status": "active",
            }
        )

    # Get external plugins from entry points
    try:
        eps = entry_points(group="gfl.plugins")  # type: ignore[call-arg]
        for ep in eps:
            try:
                plugin_class = ep.load()  # type: ignore[attr-defined]
                discovered_plugins.append(
                    {
                        "name": ep.name,  # type: ignore[attr-defined]
                        "version": getattr(plugin_class, "version", "1.0.0"),
                        "description": getattr(plugin_class, "description", f"{ep.name} plugin"),
                        "capabilities": ["process_data"],
                        "status": "active",
                    }
                )
            except Exception as e:
                logger.error(f"Failed to load plugin {ep.name}: {e}")
    except Exception as e:
        logger.error(f"Failed to discover entry point plugins: {e}")

    # Add hardcoded plugins for compatibility
    hardcoded_plugins = [
        {
            "name": "crispr_design",
            "version": "1.0.0",
            "description": "CRISPR guide design plugin",
            "capabilities": ["design_crispr_guides", "off_target_analysis"],
            "status": "active",
            "is_containerized": True,
            "container_image": "biocontainers/crispr-designer:v1.0.0_cv1",
            "inputs": [{"name": "input_sequence", "schema_type": "FASTA"}],
            "outputs": [{"name": "guide_rnas", "schema_type": "CSV"}],
        },
        {
            "name": "protein_design",
            "version": "1.0.0",
            "description": "Protein design plugin",
            "capabilities": ["inverse_design", "property_prediction"],
            "status": "active",
            "is_containerized": True,
            "container_image": "biocontainers/protein-designer:v1.0.0_cv1",
            "inputs": [{"name": "target_structure", "schema_type": "PDB"}],
            "outputs": [{"name": "designed_protein", "schema_type": "PDB"}],
        },
        {
            "name": "data_analysis",
            "version": "1.0.0",
            "description": "Data analysis plugin",
            "capabilities": ["statistical_analysis", "visualization"],
            "status": "active",
            "is_containerized": False,
            "inputs": [{"name": "input_data", "schema_type": "CSV"}],
            "outputs": [{"name": "analysis_results", "schema_type": "JSON"}],
        },
        {
            "name": "sequence_alignment",
            "version": "1.0.0",
            "description": "Sequence alignment plugin",
            "capabilities": ["align_sequences", "generate_bam"],
            "status": "active",
            "is_containerized": True,
            "container_image": "biocontainers/sequence-aligner:v1.0.0_cv1",
            "inputs": [{"name": "reference_genome", "schema_type": "FASTA"}, {"name": "reads", "schema_type": "FASTQ"}],
            "outputs": [{"name": "aligned_reads", "schema_type": "BAM"}],
        },
        {
            "name": "variant_calling",
            "version": "1.0.0",
            "description": "Variant calling plugin",
            "capabilities": ["call_variants", "annotate_variants"],
            "status": "active",
            "is_containerized": True,
            "container_image": "biocontainers/variant-caller:v1.0.0_cv1",
            "inputs": [{"name": "aligned_reads", "schema_type": "BAM"}],
            "outputs": [{"name": "variants", "schema_type": "VCF"}],
        },
    ]

    # Combine all plugins
    all_plugins = discovered_plugins + hardcoded_plugins

    return {"success": True, "plugins": all_plugins}


if __name__ == "__main__":
    import uvicorn

    port = int(os.environ.get("PORT", 8000))
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="info")
