import pytest
from src.geneforgelang.governance.behavioral.equivalence_classes import ProjectionPolicy, DEFAULT_POLICY, filter_non_semantic_annotations

def test_projection_policy_dataclass():
    policy = ProjectionPolicy(
        ignored_keys=frozenset({"key1", "key2"}),
        case_insensitive_value_keys=frozenset({"value1", "value2"}),
        unordered_list_keys=frozenset({"list1", "list2"})
    )
    
    assert policy.ignored_keys == frozenset({"key1", "key2"})
    assert policy.case_insensitive_value_keys == frozenset({"value1", "value2"})
    assert policy.unordered_list_keys == frozenset({"list1", "list2"})

def test_default_policy():
    assert DEFAULT_POLICY.ignored_keys == {
        "__file__",
        "__line__",
        "__parser__",
        "__trace__",
        "_meta",
        "metadata",
        "normalization_path",
        "parser_fallback",
        "source_loc",
        "source_location",
        "span",
        "line_number",
        "column",
        "source_file",
        "parse_trace",
        "fallback_origin",
    }
    
    assert DEFAULT_POLICY.case_insensitive_value_keys == {
        "entity",
        "gene",
        "model",
        "target",
        "target_gene",
        "tool",
        "type",
        "protein",
        "protein_identifier",
    }
    
    assert DEFAULT_POLICY.unordered_list_keys == {"annotations", "constraints", "evidence", "params", "tags", "modifiers"}

def test_filter_non_semantic_annotations():
    node = {
        "annotations": [
            {"type": "comment", "content": "This is a comment"},
            {"type": "description", "content": "This is a description"}
        ]
    }
    
    filter_non_semantic_annotations(node)
    
    assert node == {
        "annotations": [
            {"type": "description", "content": "This is a description"}
        ]
    }

def test_filter_non_semantic_annotations_no_comments():
    node = {
        "annotations": [
            {"type": "description", "content": "This is a description"},
            {"type": "example", "content": "Example content"}
        ]
    }
    
    filter_non_semantic_annotations(node)
    
    assert node == {
        "annotations": [
            {"type": "description", "content": "This is a description"},
            {"type": "example", "content": "Example content"}
        ]
    }

def test_filter_non_semantic_annotations_empty_list():
    node = {
        "annotations": []
    }
    
    filter_non_semantic_annotations(node)
    
    assert node == {}

def test_filter_non_semantic_annotations_no_annotations_key():
    node = {}
    
    filter_non_semantic_annotations(node)
    
    assert node == {}
