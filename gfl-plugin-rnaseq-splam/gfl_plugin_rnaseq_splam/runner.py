"""Launch the RNA-seq module through its run.sh and collect declared outputs.

Standard library only: this file does not import GeneForgeLang, so the module can
be checked and launched even when GFL is not installed.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

MODULE_DIR_ENV = "RNASEQ_MODULE_DIR"
OUTPUTS_FILE = "gfl_outputs.json"
ACTIONS = ("check", "dry_run", "run", "collect")
TARGETS = (
    "transcriptomics_all",
    "preprocessing",
    "alignment",
    "filtering",
    "quantification",
    "differential_expression",
    "splicing",
    "novel_transcripts",
    "functional",
    "branch_comparison",
)
_HASH_LIMIT_BYTES = 200 * 1024 * 1024
_TAIL_LINES = 40


class RnaseqModuleError(RuntimeError):
    """The module is misconfigured, failed, or did not produce a declared output."""


@dataclass(frozen=True)
class Request:
    """A validated request to the module."""

    action: str
    target: str
    module_dir: Path
    cores: int = 12
    mem_mb: int = 46000
    configfile: str | None = None
    detach_log: str | None = None

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Request:
        """Validate ``data``. ``action`` and ``target`` are mandatory on purpose.

        GFL's ``process_with_plugins`` sends the same data to every plugin, so a
        default action could start a run of several hours by accident.
        """
        known = {"action", "target", "module_dir", "cores", "mem_mb", "configfile", "detach_log"}
        unknown = sorted(set(data) - known)
        if unknown:
            raise RnaseqModuleError(f"Unknown keys: {unknown}. Accepted: {sorted(known)}")
        action, target = data.get("action"), data.get("target")
        if action not in ACTIONS:
            raise RnaseqModuleError(f"'action' must be one of {list(ACTIONS)}; got {action!r}")
        if target not in TARGETS:
            raise RnaseqModuleError(f"'target' must be one of {list(TARGETS)}; got {target!r}")

        raw_dir = data.get("module_dir") or os.environ.get(MODULE_DIR_ENV)
        if not raw_dir:
            raise RnaseqModuleError(f"Missing 'module_dir' (or the {MODULE_DIR_ENV} variable)")
        module_dir = Path(raw_dir).expanduser().resolve()
        if not (module_dir / "run.sh").is_file():
            raise RnaseqModuleError(f"File not found: {module_dir / 'run.sh'}")

        numbers = {}
        for key, default in (("cores", 12), ("mem_mb", 46000)):
            value = data.get(key, default)
            if isinstance(value, bool) or not isinstance(value, int) or value < 1:
                raise RnaseqModuleError(f"'{key}' must be a positive integer; got {value!r}")
            numbers[key] = value

        configfile = data.get("configfile")
        if configfile:
            configfile = str(_inside(module_dir, configfile, "configfile").relative_to(module_dir))
            if not (module_dir / configfile).is_file():
                raise RnaseqModuleError(f"Config file not found: {module_dir / configfile}")
        detach_log = data.get("detach_log")
        if detach_log and action != "run":
            raise RnaseqModuleError("'detach_log' is only accepted with action='run'")
        if detach_log:
            # run.sh joins it to the working directory, so an absolute path would break.
            detach_log = str(_inside(module_dir, detach_log, "detach_log").relative_to(module_dir))
        return cls(action, target, module_dir, configfile=configfile, detach_log=detach_log, **numbers)


def _inside(root: Path, relative: str, label: str) -> Path:
    """Resolve a path and require it to stay in the module: Docker only mounts that."""
    path = (root / relative).resolve()
    if not path.is_relative_to(root):
        raise RnaseqModuleError(f"'{label}' must be inside {root}: {relative}")
    return path


def build_command(request: Request) -> list[str]:
    """Build the run.sh command line."""
    script = request.module_dir / "run.sh"
    command = [str(script)] if os.access(script, os.X_OK) else ["bash", str(script)]
    command += [
        request.target,
        "--rerun-incomplete",
        "--keep-going",
        # Mandatory: without it Snakemake redoes steps whose temporary files are gone.
        "--rerun-triggers",
        "mtime",
        "--cores",
        str(request.cores),
        "--resources",
        f"mem_mb={request.mem_mb}",
    ]
    if request.configfile:
        command += ["--configfile", request.configfile]
    if request.action == "dry_run":
        command.append("--dry-run")
    return command


def module_version(module_dir: Path) -> str:
    """Version from a VERSION file, else from the module's own git repository."""
    version_file = module_dir / "VERSION"
    if version_file.is_file() and (text := version_file.read_text(encoding="utf-8").strip()):
        return text
    try:
        top = _git(module_dir, "rev-parse", "--show-toplevel")
        if top and Path(top).resolve() == module_dir:
            return _git(module_dir, "describe", "--tags", "--always", "--dirty") or "unversioned"
    except (OSError, subprocess.SubprocessError):
        pass
    return "unversioned"


def _git(cwd: Path, *args: str) -> str:
    done = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, timeout=20)
    return done.stdout.strip() if done.returncode == 0 else ""


def load_declared_outputs(module_dir: Path, target: str) -> dict[str, str] | None:
    """Return ``{name: relative glob}`` for a target, or None if not declared."""
    path = module_dir / OUTPUTS_FILE
    if not path.is_file():
        return None
    try:
        declared = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as error:
        raise RnaseqModuleError(f"{path} is not valid JSON: {error}") from error
    entry = declared.get(target) if isinstance(declared, dict) else None
    if not entry:
        return None
    if not isinstance(entry, dict) or not all(isinstance(v, str) and v for v in entry.values()):
        raise RnaseqModuleError(f"{path}: '{target}' must be an object mapping names to paths")
    for name, pattern in entry.items():
        if Path(pattern).is_absolute() or ".." in Path(pattern).parts:
            raise RnaseqModuleError(f"{path}: '{target}.{name}' must be relative to the module")
    return entry


def collect_outputs(module_dir: Path, target: str) -> dict[str, list[dict[str, Any]]] | None:
    """List declared outputs. Raises if a declared output is missing or empty."""
    declared = load_declared_outputs(module_dir, target)
    if declared is None:
        return None
    found: dict[str, list[dict[str, Any]]] = {}
    problems = []
    for name, pattern in declared.items():
        files = sorted(p for p in module_dir.glob(pattern) if p.is_file())
        empty = [str(p) for p in files if p.stat().st_size == 0]
        if not files:
            problems.append(f"{name}: no files match {pattern}")
        elif empty:
            problems.append(f"{name}: empty files {empty}")
        found[name] = [_describe(p) for p in files]
    if problems:
        raise RnaseqModuleError("Declared outputs are incomplete: " + "; ".join(problems))
    return found


def _describe(path: Path) -> dict[str, Any]:
    stat = path.stat()
    digest = None
    if stat.st_size <= _HASH_LIMIT_BYTES:
        hasher = hashlib.sha256()
        with path.open("rb") as handle:
            for block in iter(lambda: handle.read(1 << 20), b""):
                hasher.update(block)
        digest = hasher.hexdigest()
    modified = datetime.fromtimestamp(stat.st_mtime, timezone.utc).isoformat(timespec="seconds")
    return {"path": str(path), "bytes": stat.st_size, "modified": modified, "sha256": digest}


def _docker_problem() -> str | None:
    if shutil.which("docker") is None:
        return "The docker command was not found"
    try:
        done = subprocess.run(["docker", "info"], capture_output=True, text=True, timeout=30)
    except subprocess.TimeoutExpired:
        return "Docker does not respond"
    return None if done.returncode == 0 else "Docker does not respond; start it (for example, Colima or Docker Desktop)"


def execute(data: dict[str, Any]) -> dict[str, Any]:
    """Run one request and return a JSON-serialisable result."""
    request = Request.from_dict(data)
    command = build_command(request)
    result: dict[str, Any] = {
        "action": request.action,
        "target": request.target,
        "module_dir": str(request.module_dir),
        "module_version": module_version(request.module_dir),
        "command": command,
        "log": None,
        "outputs": None,
    }

    if request.action == "collect":
        result["outputs"] = collect_outputs(request.module_dir, request.target)
        if result["outputs"] is None:
            raise RnaseqModuleError(f"{OUTPUTS_FILE} declares no outputs for '{request.target}'")
        return {**result, "status": "collected"}

    # Read it now: a bad output contract must not surface after hours of computing.
    declared = load_declared_outputs(request.module_dir, request.target)
    if problem := _docker_problem():
        raise RnaseqModuleError(problem)
    if request.action == "check":
        return {**result, "status": "ready", "outputs_declared": declared is not None}

    env = os.environ.copy()
    env.pop("TX_DETACH", None)  # Inherited, it would make run.sh return before finishing.
    if request.detach_log:
        env["TX_DETACH"] = request.detach_log

    log_dir = request.module_dir / "logs" / "gfl_plugin"
    log_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    log = log_dir / f"{stamp}_{request.target}_{request.action}.log"
    with log.open("w", encoding="utf-8") as handle:
        done = subprocess.run(command, cwd=request.module_dir, env=env, stdout=handle, stderr=subprocess.STDOUT)
    result["log"] = str(log)
    if done.returncode != 0:
        tail = "\n".join(log.read_text(encoding="utf-8", errors="replace").splitlines()[-_TAIL_LINES:])
        raise RnaseqModuleError(f"run.sh exited with code {done.returncode}. Log: {log}\n{tail}")

    if request.action == "dry_run":
        return {**result, "status": "dry_run_ok"}
    if request.detach_log:
        return {**result, "status": "started"}
    result["outputs"] = collect_outputs(request.module_dir, request.target)
    return {**result, "status": "completed"}
