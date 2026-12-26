#!/usr/bin/env python3
"""Unit tests for geneforgelang.governance.behavioral.semantic_hash."""

import hashlib
import json

import pytest

from geneforgelang.governance.behavioral.semantic_hash import (
    semantic_hash,
    serialize_projection,
)


# ---------------------------------------------------------------------------
# serialize_projection
# ---------------------------------------------------------------------------


def test_serialize_empty_dict_is_compact_empty_object():
    assert serialize_projection({}) == "{}"


def test_serialize_uses_compact_separators():
    assert serialize_projection({"a": 1, "b": 2}) == '{"a":1,"b":2}'


def test_serialize_sorts_keys_recursively():
    projection = {"z": {"b": 2, "a": 1}, "a": [3, 2, 1]}
    assert serialize_projection(projection) == '{"a":[3,2,1],"z":{"a":1,"b":2}}'


def test_serialize_is_key_order_independent():
    first = {"x": 1, "y": 2, "nested": {"p": 1, "q": 2}}
    second = {"nested": {"q": 2, "p": 1}, "y": 2, "x": 1}
    assert serialize_projection(first) == serialize_projection(second)


def test_serialize_escapes_non_ascii():
    assert serialize_projection({"name": "café"}) == '{"name":"caf\\u00e9"}'
    assert serialize_projection({"emoji": "\U0001f600"}) == '{"emoji":"\\ud83d\\ude00"}'


def test_serialize_output_is_ascii_only():
    serialized = serialize_projection({"texto": "niños — ñ"})
    assert serialized.isascii()


def test_serialize_output_is_valid_json_roundtrip():
    projection = {
        "id": "gfl-1",
        "genes": ["a", "b"],
        "meta": {"score": 0.5, "ok": True, "missing": None},
    }
    assert json.loads(serialize_projection(projection)) == projection


def test_serialize_preserves_list_order():
    assert serialize_projection([3, 1, 2]) == "[3,1,2]"


def test_serialize_scalars():
    assert serialize_projection(None) == "null"
    assert serialize_projection(True) == "true"
    assert serialize_projection(False) == "false"
    assert serialize_projection(0) == "0"
    assert serialize_projection(-12) == "-12"
    assert serialize_projection(1.5) == "1.5"
    assert serialize_projection("text") == '"text"'


def test_serialize_escapes_special_characters():
    assert serialize_projection({"k": 'a"b\\c\nd\t'}) == '{"k":"a\\"b\\\\c\\nd\\t"}'


def test_serialize_tuple_is_rendered_as_json_array():
    # json normalizes tuples to arrays: same bytes as the list equivalent.
    assert serialize_projection((1, 2)) == serialize_projection([1, 2]) == "[1,2]"


def test_serialize_does_not_mutate_input():
    projection = {"b": 1, "a": {"d": 1, "c": 2}}
    snapshot = json.loads(json.dumps(projection))
    serialize_projection(projection)
    assert projection == snapshot


def test_serialize_deeply_nested_structure():
    projection = {"l1": {"l2": {"l3": {"l4": [1, {"l5": True}]}}}}
    assert json.loads(serialize_projection(projection)) == projection


def test_serialize_rejects_unserializable_types():
    with pytest.raises(TypeError):
        serialize_projection({"bad": {1, 2, 3}})
    with pytest.raises(TypeError):
        serialize_projection({"bad": object()})
    with pytest.raises(TypeError):
        serialize_projection({"bad": 1 + 2j})


def test_serialize_rejects_mixed_key_types():
    with pytest.raises(TypeError):
        serialize_projection({1: "a", "b": "c"})


def test_serialize_detects_circular_references():
    projection = {}
    projection["self"] = projection
    with pytest.raises(ValueError):
        serialize_projection(projection)


def test_serialize_nan_is_emitted_as_bare_nan_token():
    # Documented json module behaviour (allow_nan defaults to True).
    assert serialize_projection({"v": float("nan")}) == '{"v":NaN}'


# ---------------------------------------------------------------------------
# semantic_hash
# ---------------------------------------------------------------------------


def test_semantic_hash_matches_sha256_of_serialization():
    projection = {"a": 1, "b": [1, 2, 3]}
    expected = hashlib.sha256(
        serialize_projection(projection).encode("utf-8")
    ).hexdigest()
    assert semantic_hash(projection) == expected


def test_semantic_hash_known_value_for_empty_dict():
    assert semantic_hash({}) == hashlib.sha256(b"{}").hexdigest()


def test_semantic_hash_is_64_char_lowercase_hex():
    digest = semantic_hash({"anything": "goes"})
    assert isinstance(digest, str)
    assert len(digest) == 64
    assert digest == digest.lower()
    int(digest, 16)  # raises if not valid hex


def test_semantic_hash_is_deterministic_across_calls():
    projection = {"genes": ["x", "y"], "meta": {"n": 7}}
    assert semantic_hash(projection) == semantic_hash(projection)


def test_semantic_hash_ignores_key_insertion_order():
    a = {"top": 1, "nested": {"b": 2, "a": 3}}
    b = {"nested": {"a": 3, "b": 2}, "top": 1}
    assert semantic_hash(a) == semantic_hash(b)


def test_semantic_hash_distinguishes_different_values():
    assert semantic_hash({"a": 1}) != semantic_hash({"a": 2})


def test_semantic_hash_distinguishes_different_keys():
    assert semantic_hash({"a": 1}) != semantic_hash({"b": 1})


def test_semantic_hash_distinguishes_list_order():
    assert semantic_hash([1, 2]) != semantic_hash([2, 1])


def test_semantic_hash_distinguishes_types_with_same_json_text():
    # 1 and True serialize differently ("1" vs "true").
    assert semantic_hash(1) != semantic_hash(True)
    assert semantic_hash("1") != semantic_hash(1)


def test_semantic_hash_of_scalar_inputs():
    assert semantic_hash(None) == hashlib.sha256(b"null").hexdigest()
    assert semantic_hash("") == hashlib.sha256(b'""').hexdigest()


def test_semantic_hash_unicode_is_ascii_normalized():
    assert semantic_hash({"k": "café"}) == semantic_hash({"k": "caf\u00e9"})


def test_semantic_hash_tuple_equals_list():
    assert semantic_hash((1, 2)) == semantic_hash([1, 2])


def test_semantic_hash_rejects_unserializable_projection():
    with pytest.raises(TypeError):
        semantic_hash({"bad": object()})


def test_semantic_hash_large_projection_is_stable():
    projection = {f"key_{i}": {"values": [i, i * 2, i * 3]} for i in range(200)}
    first = semantic_hash(projection)
    second = semantic_hash(dict(reversed(list(projection.items()))))
    assert first == second
    assert len(first) == 64
