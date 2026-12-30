"""Execution runner for Foldseek 3Di structural homology search.

Supports:
1. Local `foldseek` binary (`foldseek easy-search` or `foldseek easy-multimersearch`)
2. Official Foldseek web API (`https://search.foldseek.com/api/ticket`)

No results are ever simulated or mocked: if `dry_run=True`, returns the
validated execution plan with `status="dry_run"`; otherwise executes a real
search and returns `status="completed"` with parsed hits.
"""

from __future__ import annotations

import json
import mimetypes
import os
import shutil
import subprocess
import tempfile
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path
from typing import Any

VALID_EXTENSIONS = (".pdb", ".cif", ".mmcif")
ALLOWED_DATABASES = frozenset(
    {
        "afdb50",
        "afdb-swissprot",
        "pdb100",
        "bfvd",
        "mgnify_esm30",
        "cath50",
        "gmgcl_id",
        "bfmd",
        "afdb-proteome",
    }
)
ALLOWED_MODES = frozenset({"monomer_3di", "multimer_complex"})
FOLDSEEK_API_BASE = "https://search.foldseek.com/api"


class FoldseekRunnerError(RuntimeError):
    """Raised when a Foldseek request is invalid or execution fails."""


def _validate_request(data: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(data, dict):
        raise FoldseekRunnerError("Request payload must be a dictionary.")

    query_raw = str(data.get("query_structure", "")).strip()
    if not query_raw or not query_raw.lower().endswith(VALID_EXTENSIONS):
        raise FoldseekRunnerError(
            f"Invalid query_structure '{query_raw}'. Must point to an existing .pdb, .cif, or .mmcif file."
        )

    query_path = Path(query_raw)
    if not query_path.is_file():
        raise FoldseekRunnerError(f"Structure file not found: '{query_path}'.")

    mode = str(data.get("search_mode", "monomer_3di")).strip().lower()
    if mode not in ALLOWED_MODES:
        raise FoldseekRunnerError(f"Unsupported search_mode '{mode}'. Allowed: {sorted(ALLOWED_MODES)}.")

    raw_dbs = data.get("databases", ["afdb50"])
    if not isinstance(raw_dbs, list) or not raw_dbs:
        raise FoldseekRunnerError("databases must be a non-empty list.")
    databases = [str(d).strip().lower() for d in raw_dbs]
    bad_dbs = [d for d in databases if d not in ALLOWED_DATABASES]
    if bad_dbs:
        raise FoldseekRunnerError(f"Unsupported database(s) {bad_dbs}. Allowed: {sorted(ALLOWED_DATABASES)}.")

    return {
        "query_path": query_path,
        "search_mode": mode,
        "databases": databases,
        "min_prob": float(data.get("min_prob", 0.0)),
        "max_evalue": float(data.get("max_evalue", 10.0)),
        "min_tm_score": float(data.get("min_tm_score", 0.0)),
        "min_lddt": float(data.get("min_lddt", 0.0)),
        "backend": str(data.get("backend", "auto")).strip().lower(),
        "local_db_path": str(data.get("local_db_path", "")).strip(),
        "dry_run": bool(data.get("dry_run", False)),
        "timeout_seconds": int(data.get("timeout_seconds", 180)),
    }


def _build_multipart(fields: list[tuple[str, str]], file_field: str, file_path: Path) -> tuple[bytes, str]:
    boundary = f"----GFLFoldseekBoundary{uuid.uuid4().hex}"
    chunks: list[bytes] = []
    for name, value in fields:
        chunks.append(f"--{boundary}\r\n".encode("ascii"))
        chunks.append(f'Content-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode())

    mime_type = mimetypes.guess_type(file_path.name)[0] or "application/octet-stream"
    chunks.append(f"--{boundary}\r\n".encode("ascii"))
    chunks.append(
        f'Content-Disposition: form-data; name="{file_field}"; filename="{file_path.name}"\r\n'
        f"Content-Type: {mime_type}\r\n\r\n".encode()
    )
    chunks.append(file_path.read_bytes())
    chunks.append(f"\r\n--{boundary}--\r\n".encode("ascii"))
    return b"".join(chunks), f"multipart/form-data; boundary={boundary}"


def _run_web_api(cfg: dict[str, Any]) -> dict[str, Any]:
    fields: list[tuple[str, str]] = [("mode", "3diaa" if cfg["search_mode"] == "monomer_3di" else "tmalign")]
    for db in cfg["databases"]:
        fields.append(("database[]", db))

    body, content_type = _build_multipart(fields, "q", cfg["query_path"])
    req = urllib.request.Request(
        f"{FOLDSEEK_API_BASE}/ticket",
        data=body,
        headers={"Content-Type": content_type, "User-Agent": "gfl-plugin-foldseek/0.1.0"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            ticket_data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.URLError as exc:
        raise FoldseekRunnerError(f"Foldseek API submission failed: {exc}") from exc

    ticket_id = ticket_data.get("id")
    if not ticket_id:
        raise FoldseekRunnerError(f"Foldseek API did not return a ticket id: {ticket_data}")

    deadline = time.monotonic() + cfg["timeout_seconds"]
    while time.monotonic() < deadline:
        status_req = urllib.request.Request(f"{FOLDSEEK_API_BASE}/ticket/{ticket_id}")
        with urllib.request.urlopen(status_req, timeout=30) as resp:
            status_payload = json.loads(resp.read().decode("utf-8"))
        status = status_payload.get("status")
        if status == "COMPLETE":
            break
        if status == "ERROR":
            raise FoldseekRunnerError(f"Foldseek API job failed: {status_payload}")
        time.sleep(2.0)
    else:
        raise FoldseekRunnerError(f"Foldseek API timed out after {cfg['timeout_seconds']}s for ticket {ticket_id}")

    result_req = urllib.request.Request(f"{FOLDSEEK_API_BASE}/result/{ticket_id}/0")
    with urllib.request.urlopen(result_req, timeout=30) as resp:
        raw_results = json.loads(resp.read().decode("utf-8"))

    hits: list[dict[str, Any]] = []
    for db_block in raw_results.get("results", []):
        db_name = str(db_block.get("db", cfg["databases"][0])).lower()
        for aln_group in db_block.get("alignments", []):
            for aln in aln_group:
                prob = float(aln.get("prob", 0.0))
                evalue = float(aln.get("eval", aln.get("evalue", 1.0)))
                tm_score = float(aln.get("alntmscore", aln.get("tm_score", 0.0)))
                lddt = float(aln.get("lddt", 0.0))
                if (
                    prob >= cfg["min_prob"]
                    and evalue <= cfg["max_evalue"]
                    and tm_score >= cfg["min_tm_score"]
                    and lddt >= cfg["min_lddt"]
                ):
                    hits.append(
                        {
                            "target_id": str(aln.get("target", "")),
                            "database": db_name,
                            "prob": prob,
                            "evalue": evalue,
                            "tm_score": tm_score,
                            "lddt": lddt,
                        }
                    )

    return {
        "status": "completed",
        "backend": "foldseek_web_api",
        "ticket_id": ticket_id,
        "search_mode": cfg["search_mode"],
        "databases": cfg["databases"],
        "hits": hits,
    }


def _run_local_cli(cfg: dict[str, Any]) -> dict[str, Any]:
    binary = shutil.which("foldseek")
    if not binary:
        raise FoldseekRunnerError("Local 'foldseek' binary not found on PATH.")
    if not cfg["local_db_path"]:
        raise FoldseekRunnerError("local_db_path is required when using local Foldseek CLI.")

    subcmd = "easy-multimersearch" if cfg["search_mode"] == "multimer_complex" else "easy-search"
    with tempfile.TemporaryDirectory() as tmpdir:
        out_tsv = Path(tmpdir) / "foldseek_hits.tsv"
        tmp_work = Path(tmpdir) / "tmp"
        cmd = [
            binary,
            subcmd,
            str(cfg["query_path"]),
            cfg["local_db_path"],
            str(out_tsv),
            str(tmp_work),
            "--format-output",
            "target,prob,evalue,alntmscore,lddt",
        ]
        creationflags = 0x08000000 if os.name == "nt" else 0
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            stdin=subprocess.DEVNULL,
            creationflags=creationflags,
            check=False,
        )
        if proc.returncode != 0:
            raise FoldseekRunnerError(f"foldseek CLI failed (rc={proc.returncode}): {proc.stderr.strip()}")

        hits: list[dict[str, Any]] = []
        if out_tsv.exists():
            for line in out_tsv.read_text(encoding="utf-8").splitlines():
                parts = line.split("\t")
                if len(parts) < 5:
                    continue
                prob, evalue, tm_score, lddt = float(parts[1]), float(parts[2]), float(parts[3]), float(parts[4])
                if (
                    prob >= cfg["min_prob"]
                    and evalue <= cfg["max_evalue"]
                    and tm_score >= cfg["min_tm_score"]
                    and lddt >= cfg["min_lddt"]
                ):
                    hits.append(
                        {
                            "target_id": parts[0],
                            "database": cfg["databases"][0],
                            "prob": prob,
                            "evalue": evalue,
                            "tm_score": tm_score,
                            "lddt": lddt,
                        }
                    )

    return {
        "status": "completed",
        "backend": "foldseek_local_cli",
        "search_mode": cfg["search_mode"],
        "databases": cfg["databases"],
        "hits": hits,
    }


def execute(data: dict[str, Any]) -> dict[str, Any]:
    """Validate and execute a Foldseek 3Di structural search."""
    cfg = _validate_request(data)
    if cfg["dry_run"]:
        return {
            "status": "dry_run",
            "query_structure": str(cfg["query_path"]),
            "search_mode": cfg["search_mode"],
            "databases": cfg["databases"],
            "backend": cfg["backend"],
            "hits": [],
        }

    backend = cfg["backend"]
    if backend == "local":
        return _run_local_cli(cfg)
    if backend == "api":
        return _run_web_api(cfg)
    if backend == "auto":
        if shutil.which("foldseek") and cfg["local_db_path"]:
            return _run_local_cli(cfg)
        return _run_web_api(cfg)
    raise FoldseekRunnerError(f"Unsupported backend '{backend}'. Use 'auto', 'local', or 'api'.")
