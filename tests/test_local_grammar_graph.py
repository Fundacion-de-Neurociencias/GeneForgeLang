#!/usr/bin/env python3
"""Unit tests for geneforgelang.core.grammar_graph (static AST grammar auditor)."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

from geneforgelang.core.grammar_graph import (
    BLOCK_TO_CONTRACT_MAP,
    audit_grammar_graph,
    bridge_gfl_files_to_graph,
    load_graph,
    main_audit_cli,
    main_bridge_cli,
)


# --------------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------------- #
def _node(
    nid: str,
    label: str,
    source_file: str,
    file_type: str = "code",
    source_location: str = "1:0",
) -> dict:
    return {
        "id": nid,
        "label": label,
        "source_file": source_file,
        "file_type": file_type,
        "source_location": source_location,
    }


def _link(src: str, tgt: str) -> dict:
    return {"source": src, "target": tgt}


def _write_graph(path: Path, nodes: list, links: list, edges_key: str = "links") -> Path:
    payload = {"nodes": nodes, edges_key: links}
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


GFTYPES = "src/geneforgelang/core/gftypes.py"
VALIDATOR = "src/geneforgelang/core/validator.py"
UNIT_TEST = "tests/unit/test_grammar_graph.py"


# --------------------------------------------------------------------------- #
# BLOCK_TO_CONTRACT_MAP
# --------------------------------------------------------------------------- #
def test_block_to_contract_map_shape():
    assert isinstance(BLOCK_TO_CONTRACT_MAP, dict)
    assert BLOCK_TO_CONTRACT_MAP, "mapping must not be empty"
    for block, contract_id in BLOCK_TO_CONTRACT_MAP.items():
        assert isinstance(block, str) and block
        assert isinstance(contract_id, str)
        assert contract_id.startswith("src_geneforgelang_core_gftypes_")


def test_block_to_contract_map_allows_shared_targets():
    # 'breathing' and 'dna_dynamics' intentionally alias the same contract symbol.
    assert BLOCK_TO_CONTRACT_MAP["breathing"] == BLOCK_TO_CONTRACT_MAP["dna_dynamics"]


def test_block_to_contract_map_covers_core_blocks():
    for block in ("protok", "genomic_llm", "experiment", "analyze", "design", "optimize"):
        assert block in BLOCK_TO_CONTRACT_MAP


# --------------------------------------------------------------------------- #
# load_graph
# --------------------------------------------------------------------------- #
def test_load_graph_missing_file_raises(tmp_path: Path):
    missing = tmp_path / "nope" / "graph.json"
    with pytest.raises(FileNotFoundError):
        load_graph(missing)


def test_load_graph_returns_parsed_json(tmp_path: Path):
    graph_path = _write_graph(tmp_path / "graph.json", [{"id": "a"}], [])
    data = load_graph(graph_path)
    assert isinstance(data, dict)
    assert data["nodes"] == [{"id": "a"}]


def test_load_graph_handles_unicode_payload(tmp_path: Path):
    payload = {"nodes": [{"id": "x", "label": "🧬 Protok"}], "links": []}
    p = tmp_path / "graph.json"
    p.write_text(json.dumps(payload), encoding="utf-8")
    assert load_graph(p)["nodes"][0]["label"] == "🧬 Protok"


# --------------------------------------------------------------------------- #
# audit_grammar_graph — topology basics
# --------------------------------------------------------------------------- #
def test_audit_empty_graph_is_safe():
    report = audit_grammar_graph({"nodes": [], "links": []})
    assert report["total_nodes"] == 0
    assert report["total_edges"] == 0
    assert report["audited_contracts"] == []
    assert report["orphan_contracts"] == []


def test_audit_counts_nodes_and_edges():
    nodes = [_node("a", "A", "a.py"), _node("b", "B", "b.py"), _node("c", "C", "c.py")]
    links = [_link("a", "b"), _link("b", "c")]
    report = audit_grammar_graph({"nodes": nodes, "links": links})
    assert report["total_nodes"] == 3
    assert report["total_edges"] == 2


def test_audit_accepts_edges_key_when_links_absent():
    nodes = [_node("a", "A", "a.py"), _node("b", "B", "b.py")]
    report = audit_grammar_graph({"nodes": nodes, "edges": [_link("a", "b")]})
    assert report["total_edges"] == 1


def test_audit_prefers_links_key_over_edges_key():
    nodes = [_node("a", "A", "a.py"), _node("b", "B", "b.py")]
    report = audit_grammar_graph(
        {"nodes": nodes, "links": [_link("a", "b")], "edges": [_link("b", "a")]}
    )
    assert report["total_edges"] == 1


# --------------------------------------------------------------------------- #
# audit_grammar_graph — contract detection
# --------------------------------------------------------------------------- #
def test_audit_identifies_contracts_in_gftypes():
    nodes = [
        _node("c1", "ProtoKContract", GFTYPES),
        _node("c2", "GenomicLLMContract", GFTYPES),
        _node("v1", "validate_protok", VALIDATOR),
    ]
    report = audit_grammar_graph({"nodes": nodes, "links": []})
    assert [c["label"] for c in report["audited_contracts"]] == [
        "GenomicLLMContract",
        "ProtoKContract",
    ]


def test_non_contract_nodes_are_not_audited():
    nodes = [
        # The only genuine contract symbol.
        _node("real", "RealContract", GFTYPES),
        # Label ends with 'Contract' but lives outside gftypes.py -> not audited.
        _node("fake", "NotAContract", "src/geneforgelang/core/other.py"),
        # Lives in gftypes.py but is not a contract/AST symbol -> not audited.
        _node("helper", "build_helper", GFTYPES),
        # Plain module node.
        _node("plain", "main", "src/geneforgelang/core/cli.py"),
    ]
    report = audit_grammar_graph({"nodes": nodes, "links": []})
    assert [c["label"] for c in report["audited_contracts"]] == ["RealContract"]


def test_ast_suffixed_labels_are_treated_as_contracts():
    nodes = [_node("ast1", "GFLAST", GFTYPES)]
    report = audit_grammar_graph({"nodes": nodes, "links": []})
    assert [c["label"] for c in report["audited_contracts"]] == ["GFLAST"]


def test_contract_like_nodes_outside_gftypes_are_ignored():
    nodes = [
        _node("x", "SomeContract", "src/geneforgelang/core/validator.py"),
        _node("y", "OtherAST", "tests/unit/test_x.py"),
    ]
    report = audit_grammar_graph({"nodes": nodes, "links": []})
    assert report["audited_contracts"] == []


def test_audited_contracts_are_sorted_by_label():
    nodes = [
        _node("c3", "ZetaContract", GFTYPES),
        _node("c1", "AlphaContract", GFTYPES),
        _node("c2", "MidContract", GFTYPES),
    ]
    report = audit_grammar_graph({"nodes": nodes, "links": []})
    assert [c["label"] for c in report["audited_contracts"]] == [
        "AlphaContract",
        "MidContract",
        "ZetaContract",
    ]


# --------------------------------------------------------------------------- #
# audit_grammar_graph — validator / test coverage
# --------------------------------------------------------------------------- #
def test_validator_and_test_links_are_detected():
    nodes = [
        _node("c1", "ProtoKContract", GFTYPES),
        _node("v1", "validate_protok", VALIDATOR),
        _node("t1", "test_protok", UNIT_TEST),
    ]
    links = [_link("c1", "v1"), _link("c1", "t1")]
    report = audit_grammar_graph({"nodes": nodes, "links": links})
    (item,) = report["audited_contracts"]
    assert item["label"] == "ProtoKContract"
    assert item["has_validator_link"] is True
    assert item["has_test_link"] is True
    assert item["degree"] == 2
    assert report["orphan_contracts"] == []


def test_missing_validator_is_flagged():
    nodes = [
        _node("c1", "ProtoKContract", GFTYPES),
        _node("t1", "test_protok", UNIT_TEST),
    ]
    links = [_link("c1", "t1")]
    report = audit_grammar_graph({"nodes": nodes, "links": links})
    (item,) = report["audited_contracts"]
    assert item["has_validator_link"] is False
    assert item["has_test_link"] is True


def test_missing_tests_are_flagged():
    nodes = [
        _node("c1", "ProtoKContract", GFTYPES),
        _node("v1", "validate_protok", VALIDATOR),
    ]
    links = [_link("c1", "v1")]
    report = audit_grammar_graph({"nodes": nodes, "links": links})
    (item,) = report["audited_contracts"]
    assert item["has_validator_link"] is True
    assert item["has_test_link"] is False


def test_isolated_contract_is_orphan():
    nodes = [_node("orphan_c", "OrphanContract", GFTYPES)]
    report = audit_grammar_graph({"nodes": nodes, "links": []})
    assert report["orphan_contracts"], "isolated contract must be reported as orphan"
    assert any(x in ("orphan_c", "OrphanContract") for x in report["orphan_contracts"])


def test_covered_contract_is_not_orphan():
    nodes = [
        _node("c1", "CoveredContract", GFTYPES),
        _node("v1", "validate_covered", VALIDATOR),
        _node("t1", "test_covered", UNIT_TEST),
    ]
    links = [_link("c1", "v1"), _link("c1", "t1")]
    report = audit_grammar_graph({"nodes": nodes, "links": links})
    assert report["orphan_contracts"] == []


def test_two_hop_links_count_towards_coverage():
    nodes = [
        _node("c1", "ProtoKContract", GFTYPES),
        _node("mid", "helper", "src/geneforgelang/core/util.py"),
        _node("v1", "validate_protok", VALIDATOR),
        _node("t1", "test_protok", UNIT_TEST),
    ]
    links = [_link("c1", "mid"), _link("mid", "v1"), _link("mid", "t1")]
    report = audit_grammar_graph({"nodes": nodes, "links": links})
    (item,) = report["audited_contracts"]
    assert item["has_validator_link"] is True
    assert item["has_test_link"] is True


def test_audited_contract_items_expose_expected_fields():
    nodes = [_node("c1", "ProtoKContract", GFTYPES)]
    report = audit_grammar_graph({"nodes": nodes, "links": []})
    (item,) = report["audited_contracts"]
    for key in ("label", "degree", "has_validator_link", "has_test_link", "status"):
        assert key in item
    assert isinstance(item["status"], str) and item["status"]


# --------------------------------------------------------------------------- #
# audit_grammar_graph — god nodes
# --------------------------------------------------------------------------- #
def test_god_nodes_are_bounded_and_sorted_by_degree():
    nodes = [_node(f"n{i}", f"N{i}", f"mod{i}.py") for i in range(15)]
    links = []
    # n0 becomes the hub with degree 12
    for i in range(1, 13):
        links.append(_link("n0", f"n{i}"))
    report = audit_grammar_graph({"nodes": nodes, "links": links})
    gods = report["god_nodes"]
    assert len(gods) <= 10
    degrees = [g["degree"] for g in gods]
    assert degrees == sorted(degrees, reverse=True)
    assert gods[0]["label"] == "N0"
    for g in gods:
        for key in ("label", "degree", "fan_in", "fan_out", "source_file"):
            assert key in g


def test_god_nodes_fan_in_and_fan_out_are_consistent():
    nodes = [_node("a", "A", "a.py"), _node("b", "B", "b.py"), _node("c", "C", "c.py")]
    links = [_link("a", "b"), _link("c", "b")]
    report = audit_grammar_graph({"nodes": nodes, "links": links})
    by_label = {g["label"]: g for g in report["god_nodes"]}
    assert by_label["B"]["fan_in"] == 2
    assert by_label["B"]["fan_out"] == 0
    assert by_label["A"]["fan_out"] == 1
    assert by_label["C"]["fan_out"] == 1


# --------------------------------------------------------------------------- #
# bridge_gfl_files_to_graph
# --------------------------------------------------------------------------- #
def test_bridge_with_no_gfl_files_is_noop(tmp_path: Path):
    repo = tmp_path / "repo"
    repo.mkdir()
    graph = _write_graph(repo / "graph.json", [_node("a", "A", "a.py")], [])

    out = tmp_path / "out" / "graph.json"
    out.parent.mkdir(parents=True)  # bridge does not create parent dirs

    res = bridge_gfl_files_to_graph(repo, graph, out)

    assert res["parsed_files"] == 0
    assert res["added_nodes"] == 0
    assert res["added_links"] == 0
    assert res["total_nodes"] == 1
    assert res["total_edges"] == 0
    assert out.exists()
    assert json.loads(out.read_text(encoding="utf-8")) is not None


def test_bridge_returns_expected_result_keys(tmp_path: Path):
    repo = tmp_path / "repo"
    repo.mkdir()
    graph = _write_graph(repo / "graph.json", [], [])
    out = tmp_path / "graph_out.json"

    res = bridge_gfl_files_to_graph(repo, graph, out)
    for key in ("parsed_files", "added_nodes", "added_links", "total_nodes", "total_edges"):
        assert key in res
    assert out.exists()


def test_bridge_default_out_overwrites_base_graph(tmp_path: Path):
    repo = tmp_path / "repo"
    repo.mkdir()
    graph = _write_graph(repo / "graph.json", [_node("a", "A", "a.py")], [_link("a", "a")])

    res = bridge_gfl_files_to_graph(repo, graph, None)

    assert res["parsed_files"] == 0
    assert graph.exists()
    assert json.loads(graph.read_text(encoding="utf-8")) is not None


def test_bridge_missing_graph_raises(tmp_path: Path):
    repo = tmp_path / "repo"
    repo.mkdir()
    with pytest.raises(FileNotFoundError):
        bridge_gfl_files_to_graph(repo, tmp_path / "missing.json", tmp_path / "out.json")


# --------------------------------------------------------------------------- #
# CLI entry points
# --------------------------------------------------------------------------- #
def test_main_audit_cli_missing_graph_returns_error(tmp_path: Path, monkeypatch, capsys):
    monkeypatch.setattr(
        sys, "argv", ["grammar-audit", "--graph", str(tmp_path / "nope.json")]
    )
    assert main_audit_cli() == 1
    assert "Failed to load graph" in capsys.readouterr().err


def test_main_audit_cli_prints_report_and_returns_zero(tmp_path: Path, monkeypatch, capsys):
    nodes = [
        _node("c1", "ProtoKContract", GFTYPES),
        _node("v1", "validate_protok", VALIDATOR),
        _node("t1", "test_protok", UNIT_TEST),
    ]
    links = [_link("c1", "v1"), _link("c1", "t1")]
    graph = _write_graph(tmp_path / "graph.json", nodes, links)

    monkeypatch.setattr(sys, "argv", ["grammar-audit", "--graph", str(graph)])
    assert main_audit_cli() == 0

    out = capsys.readouterr().out
    assert "GRAMMAR AUDIT REPORT" in out
    assert "ProtoKContract" in out


def test_main_audit_cli_fail_on_orphan_returns_one(tmp_path: Path, monkeypatch, capsys):
    graph = _write_graph(
        tmp_path / "graph.json", [_node("c1", "OrphanContract", GFTYPES)], []
    )
    monkeypatch.setattr(
        sys, "argv", ["grammar-audit", "--graph", str(graph), "--fail-on-orphan"]
    )
    assert main_audit_cli() == 1
    assert "ORPHAN CONTRACTS" in capsys.readouterr().out


def test_main_audit_cli_fail_on_orphan_passes_when_covered(
    tmp_path: Path, monkeypatch, capsys
):
    nodes = [
        _node("c1", "CoveredContract", GFTYPES),
        _node("v1", "validate_covered", VALIDATOR),
        _node("t1", "test_covered", UNIT_TEST),
    ]
    links = [_link("c1", "v1"), _link("c1", "t1")]
    graph = _write_graph(tmp_path / "graph.json", nodes, links)

    monkeypatch.setattr(
        sys, "argv", ["grammar-audit", "--graph", str(graph), "--fail-on-orphan"]
    )
    assert main_audit_cli() == 0
    assert "ORPHAN CONTRACTS" not in capsys.readouterr().out


def test_main_bridge_cli_success(tmp_path: Path, monkeypatch, capsys):
    repo = tmp_path / "repo"
    repo.mkdir()
    graph = _write_graph(repo / "graph.json", [_node("a", "A", "a.py")], [])
    out = tmp_path / "merged.json"

    monkeypatch.setattr(
        sys,
        "argv",
        ["gfl-bridge", "--repo", str(repo), "--graph", str(graph), "--out", str(out)],
    )
    assert main_bridge_cli() == 0
    assert out.exists()
    assert "GFL AST BRIDGE" in capsys.readouterr().out


def test_main_bridge_cli_missing_graph_returns_error(tmp_path: Path, monkeypatch, capsys):
    repo = tmp_path / "repo"
    repo.mkdir()
    monkeypatch.setattr(
        sys,
        "argv",
        ["gfl-bridge", "--repo", str(repo), "--graph", str(tmp_path / "nope.json")],
    )
    assert main_bridge_cli() == 1
    capsys.readouterr()
