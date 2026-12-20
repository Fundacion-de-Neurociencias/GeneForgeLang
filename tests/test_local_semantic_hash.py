#!/usr/bin/env python3
"""Test script for semantic_hash function in geneforgelang.governance.behavioral.semantic_hash."""

import json
import hashlib
from typing import Any
from geneforgelang.governance.behavioral.semantic_hash import serialize_projection, semantic_hash

def test_serialize_projection():
    """Test the serialize_projection function."""
    projection = {"key": "value", "list": [1, 2, 3]}
    expected = '{"key": "value", "list": [1, 2, 3]}'
    assert serialize_projection(projection) == expected

def test_serialize_projection_with_complex_data():
    """Test the serialize_projection function with complex data."""
    projection = {
        "nested": {"a": 1, "b": 2},
        "list": [3, 4, 5],
        "string": "test",
        "number": 123
    }
    expected = '{"list": [3, 4, 5], "nested": {"a": 1, "b": 2}, "number": 123, "string": "test"}'
    assert serialize_projection(projection) == expected

def test_semantic_hash():
    """Test the semantic_hash function."""
    projection = {"key": "value"}
    expected_hash = hashlib.sha256(json.dumps(projection, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")).hexdigest()
    assert semantic_hash(projection) == expected_hash

def test_semantic_hash_with_complex_data():
    """Test the semantic_hash function with complex data."""
    projection = {
        "nested": {"a": 1, "b": 2},
        "list": [3, 4, 5],
        "string": "test",
        "number": 123
    }
    expected_hash = hashlib.sha256(json.dumps(projection, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")).hexdigest()
    assert semantic_hash(projection) == expected_hash

def test_semantic_hash_with_empty_projection():
    """Test the semantic_hash function with an empty projection."""
    projection = {}
    expected_hash = hashlib.sha256(json.dumps(projection, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")).hexdigest()
    assert semantic_hash(projection) == expected_hash
