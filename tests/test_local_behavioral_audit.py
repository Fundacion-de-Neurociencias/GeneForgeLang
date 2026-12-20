#!/usr/bin/env python3
"""Unit tests for `geneforgelang.governance.behavioral.behavioral_audit`.

These tests exercise the public entry point ``audit_ast`` which projects an
AST-like structure and returns a stable semantic hash for it.
"""

import copy
import os
import sys
from pathlib import Path

import pytest

# Make the module importable whether the package lives at the repo root or
# under ``src/`` (mirrors the import style used elsewhere in this repo).
_ROOT = Path(__file__).resolve().parent
for _candidate in (_ROOT, _ROOT / "src"):
    if _candidate.is_dir() and str(_candidate) not in sys.path:
        sys.path.insert(0, str(_candidate))

from geneforgelang.governance.behavioral.behavioral_audit import audit_ast  # noqa: E402


def _program(*statements):
    """Build a small AST-like program node."""
    return {"kind": "Program", "body": list(statements)}


def _literal(value):
    return {"kind": "Literal", "value": value}


SAMPLE_NODES = [
    {},
    [],
    "",
    0,
    _program(),
    _program(_literal(1)),
    _program(_literal("a"), _literal("b")),
    [{"kind": "Statement"}, {"kind": "Statement"}],
    {"kind": "Function", "name": "alpha", "body": _program(_literal(0))},
]


@pytest.mark.parametrize("node", SAMPLE_NODES, ids=range(len(SAMPLE_NODES)))
def test_audit_ast_returns_non_empty_string(node):
    """``audit_ast`` always yields a non-empty string digest."""
    result = audit_ast(node)
    assert isinstance(result, str)
    assert result != ""


@pytest.mark.parametrize("node", SAMPLE_NODES, ids=range(len(SAMPLE_NODES)))
def test_audit_ast_is_deterministic(node):
    """Auditing the same structure twice produces the same digest."""
    assert audit_ast(node) == audit_ast(node)


def test_audit_ast_equal_structures_hash_identically():
    """Two independently built but equal structures hash the same."""
    a = _program(_literal(42), {"kind": "Return"})
    b = _program(_literal(42), {"kind": "Return"})
    assert a == b
    assert audit_ast(a) == audit_ast(b)


def test_audit_ast_is_stable_across_deep_copies():
    """Deep copies of a structure do not change its audit result."""
    node = {
        "kind": "Program",
        "body": [
            {"kind": "Block", "body": [{"kind": "Block", "body": [{"kind": "Return"}]}]}
        ],
    }
    expected = audit_ast(node)
    assert audit_ast(copy.deepcopy(node)) == expected


def test_audit_ast_does_not_mutate_input():
    """Auditing must be a read-only operation on the supplied node."""
    node = _program(_literal(7), {"kind": "Expression", "nested": [1, 2, 3]})
    snapshot = copy.deepcopy(node)
    audit_ast(node)
    assert node == snapshot


def test_audit_ast_has_no_state_between_calls():
    """Interleaving audits of different nodes does not affect results."""
    first = _program(_literal(1))
    second = _program(_literal(2))

    digest_first = audit_ast(first)
    audit_ast(second)
    audit_ast({"kind": "Unrelated"})

    assert audit_ast(first) == digest_first


def test_audit_ast_distinguishes_different_structures():
    """Distinct structures must not all collapse onto a single digest."""
    nodes = [
        _program(),
        _program(_literal(1)),
        {"kind": "Function", "name": "alpha"},
        {"kind": "Function", "name": "beta"},
        [{"kind": "Statement"}],
        "a string node",
    ]
    digests = {audit_ast(node) for node in nodes}
    assert len(digests) >= 2


def test_audit_ast_handles_deeply_nested_structures():
    """Deep nesting is audited without error and stays deterministic."""
    deep = {"kind": "Program", "body": []}
    cursor = deep["body"]
    for _ in range(25):
        child = {"kind": "Block", "body": []}
        cursor.append(child)
        cursor = child["body"]

    result = audit_ast(deep)
    assert isinstance(result, str)
    assert result == audit_ast(copy.deepcopy(deep))


def test_audit_ast_result_length_is_consistent_for_same_input():
    """The digest representation is stable in size for a given node."""
    node = _program(_literal("x"), _literal("y"))
    first = audit_ast(node)
    for _ in range(3):
        assert len(audit_ast(node)) == len(first)


def test_audit_ast_accepts_non_container_nodes():
    """Scalar nodes are tolerated and still produce a digest."""
    for scalar in (0, 1, "", "text", True, False):
        result = audit_ast(scalar)
        assert isinstance(result, str)
        assert result != ""
