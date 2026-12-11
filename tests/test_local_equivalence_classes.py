import sys
from pathlib import Path

# Add the current directory to the path so we can import gfl
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from geneforgelang.governance.behavioral.equivalence_classes import (
    DEFAULT_POLICY,
    filter_non_semantic_annotations,
)

def test_default_policy():
    """Test the default projection policy."""
    assert isinstance(DEFAULT_POLICY.ignored_keys, frozenset)
    assert isinstance(DEFAULT_POLICY.case_insensitive_value_keys, frozenset)
    assert isinstance(DEFAULT_POLICY.unordered_list_keys, frozenset)
    assert "__file__" in DEFAULT_POLICY.ignored_keys
    assert "entity" in DEFAULT_POLICY.case_insensitive_value_keys
    assert "annotations" in DEFAULT_POLICY.unordered_list_keys

def test_filter_non_semantic_annotations():
    """Test the filter_non_semantic_annotations function."""
    node = {
        "annotations": [
            {"type": "comment", "content": "This is a comment"},
            {"type": "description", "content": "This is a description"},
        ]
    }
    filter_non_semantic_annotations(node)
    assert node["annotations"] == [{"type": "description", "content": "This is a description"}]

    node_no_annotations = {}
    filter_non_semantic_annotations(node_no_annotations)
    assert "annotations" not in node_no_annotations

    node_empty_annotations = {"annotations": []}
    filter_non_semantic_annotations(node_empty_annotations)
    assert "annotations" not in node_empty_annotations
