import json
from typing import Any

from src.geneforgelang.governance.behavioral.semantic_hash import serialize_projection, semantic_hash


def test_serialize_projection():
    # Test with a simple dictionary
    projection = {"key": "value"}
    expected_output = '{"key":"value"}'
    assert serialize_projection(projection) == expected_output

    # Test with nested dictionaries
    projection = {"a": {"b": 1, "c": 2}, "d": 3}
    expected_output = '{"a":{"b":1,"c":2},"d":3}'
    assert serialize_projection(projection) == expected_output

    # Test with a list
    projection = [1, 2, 3]
    expected_output = '[1,2,3]'
    assert serialize_projection(projection) == expected_output

    # Test with a complex structure
    projection = {
        "name": "John",
        "age": 30,
        "address": {"street": "123 Main St", "city": "Anytown"},
        "hobbies": ["reading", "traveling"]
    }
    expected_output = '{"address":{"city":"Anytown","street":"123 Main St"},"age":30,"hobbies":["reading","traveling"],"name":"John"}'
    assert serialize_projection(projection) == expected_output


def test_semantic_hash():
    # Test with a simple dictionary
    projection = {"key": "value"}
    hash_value = semantic_hash(projection)
    assert isinstance(hash_value, str)
    assert len(hash_value) == 64

    # Test with nested dictionaries
    projection = {"a": {"b": 1, "c": 2}, "d": 3}
    hash_value = semantic_hash(projection)
    assert isinstance(hash_value, str)
    assert len(hash_value) == 64

    # Test with a list
    projection = [1, 2, 3]
    hash_value = semantic_hash(projection)
    assert isinstance(hash_value, str)
    assert len(hash_value) == 64

    # Test with a complex structure
    projection = {
        "name": "John",
        "age": 30,
        "address": {"street": "123 Main St", "city": "Anytown"},
        "hobbies": ["reading", "traveling"]
    }
    hash_value = semantic_hash(projection)
    assert isinstance(hash_value, str)
    assert len(hash_value) == 64

    # Test with the same projection but different order of keys
    projection1 = {"name": "John", "age": 30}
    projection2 = {"age": 30, "name": "John"}
    assert semantic_hash(projection1) == semantic_hash(projection2)

    # Test with different projections that serialize to the same string
    projection1 = {"a": 1, "b": 2}
    projection2 = {"b": 2, "a": 1}
    assert semantic_hash(projection1) == semantic_hash(projection2)
