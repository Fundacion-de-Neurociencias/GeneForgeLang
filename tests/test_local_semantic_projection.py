#!/usr/bin/env python3
"""Unit tests for geneforgelang.governance.behavioral.semantic_projection."""

import pytest

from geneforgelang.governance.behavioral.semantic_projection import (
    SemanticProjection,
    project,
)


class _Policy:
    """Minimal duck-typed policy used to exercise projection rules explicitly.

    NOTE: the implementation matches the *normalized* (stripped + lowercased)
    dict key against these sets, so every entry must already be lowercase.
    """

    def __init__(
        self,
        ignored_keys=(),
        case_insensitive_value_keys=(),
        unordered_list_keys=(),
    ):
        self.ignored_keys = set(ignored_keys)
        self.case_insensitive_value_keys = set(case_insensitive_value_keys)
        self.unordered_list_keys = set(unordered_list_keys)


@pytest.fixture
def projection():
    return SemanticProjection()


# ---------------------------------------------------------------------------
# Scalar handling
# ---------------------------------------------------------------------------


def test_project_passes_through_none_and_numbers(projection):
    assert projection.project(None) is None
    assert projection.project(0) == 0
    assert projection.project(-42) == -42
    assert projection.project(3.5) == 3.5


def test_project_preserves_booleans_as_booleans(projection):
    assert projection.project(True) is True
    assert projection.project(False) is False
    assert projection.project({"flag": True}) == {"flag": True}


def test_project_normalizes_whitespace_in_strings(projection):
    assert projection.project("  hello   world \n ") == "hello world"
    assert projection.project("a\tb\n\nc") == "a b c"


def test_project_whitespace_only_string_becomes_empty(projection):
    assert projection.project("   \t\n ") == ""


def test_project_falls_back_to_str_for_other_types(projection):
    class _Custom:
        def __str__(self):
            return "custom-value"

    assert projection.project(_Custom()) == "custom-value"
    assert projection.project(complex(1, 2)) == "(1+2j)"
    assert projection.project(b"bytes") == "b'bytes'"


# ---------------------------------------------------------------------------
# Key normalization / filtering / ordering
# ---------------------------------------------------------------------------


def test_project_lowercases_and_strips_keys(projection):
    result = projection.project({"  Alpha ": 1, "BETA": 2})
    assert result == {"alpha": 1, "beta": 2}


def test_project_returns_keys_in_sorted_order(projection):
    result = projection.project({"zulu": 1, "alpha": 2, "mike": 3})
    assert list(result.keys()) == ["alpha", "mike", "zulu"]


def test_project_returns_new_dict_not_the_original(projection):
    source = {" Zulu ": 1, "Alpha": 2}
    result = projection.project(source)
    assert result == {"alpha": 2, "zulu": 1}
    assert result is not source
    assert source == {" Zulu ": 1, "Alpha": 2}


def test_project_handles_empty_containers(projection):
    assert projection.project({}) == {}
    assert projection.project([]) == []
    assert projection.project(()) == []


def test_project_recurses_into_nested_structures(projection):
    assert projection.project([{"B": 1}]) == [{"b": 1}]
    assert projection.project({"outer": {" Inner ": "  x  y "}}) == {
        "outer": {"inner": "x y"}
    }


def test_project_converts_tuples_to_lists(projection):
    assert projection.project((1, 2)) == [1, 2]
    assert projection.project((1, (2, 3))) == [1, [2, 3]]
    assert projection.project({"pair": ("a", "b")}) == {"pair": ["a", "b"]}


# ---------------------------------------------------------------------------
# Policy: ignored keys
# ---------------------------------------------------------------------------


def test_policy_ignored_keys_are_dropped():
    proj = SemanticProjection(policy=_Policy(ignored_keys=["zzz_internal"]))
    result = proj.project({"label": "keep", "zzz_internal": "drop", "count": 3})
    assert result == {"count": 3, "label": "keep"}


def test_policy_ignored_keys_match_normalized_keys():
    proj = SemanticProjection(policy=_Policy(ignored_keys=["zzz_internal"]))
    result = proj.project({" ZZZ_Internal ": "drop", "label": "keep"})
    assert result == {"label": "keep"}


def test_policy_ignored_keys_do_not_affect_values():
    proj = SemanticProjection(policy=_Policy(ignored_keys=["zzz_internal"]))
    assert proj.project({"note": "zzz_internal"}) == {"note": "zzz_internal"}


# ---------------------------------------------------------------------------
# Policy: case-insensitive value keys
# ---------------------------------------------------------------------------


def test_policy_case_insensitive_value_keys_lowercase_values():
    proj = SemanticProjection(
        policy=_Policy(case_insensitive_value_keys=["label"])
    )
    result = proj.project({"LABEL": "  ACME  Corp ", "status": "ACTIVE"})
    assert result == {"label": "acme corp", "status": "ACTIVE"}


def test_policy_case_insensitive_applies_inside_lists_under_that_key():
    proj = SemanticProjection(
        policy=_Policy(case_insensitive_value_keys=["tags"])
    )
    assert proj.project({"tags": ["ACME", "Beta"]}) == {"tags": ["acme", "beta"]}


def test_policy_case_insensitive_context_is_scoped_per_key():
    proj = SemanticProjection(
        policy=_Policy(case_insensitive_value_keys=["tags"])
    )
    assert proj.project({"tags": [{"name": "ACME"}]}) == {"tags": [{"name": "ACME"}]}


def test_policy_without_case_insensitive_keys_preserves_case():
    proj = SemanticProjection(policy=_Policy())
    assert proj.project({"label": "ACME"}) == {"label": "ACME"}


# ---------------------------------------------------------------------------
# Policy: unordered list keys
# ---------------------------------------------------------------------------


def test_policy_unordered_list_keys_sorts_scalars():
    proj = SemanticProjection(policy=_Policy(unordered_list_keys=["items"]))
    result = proj.project({"items": ["beta", "alpha", "gamma"], "other": ["z", "a"]})
    assert result == {"items": ["alpha", "beta", "gamma"], "other": ["z", "a"]}


def test_policy_unordered_list_sorts_dicts_and_tuples():
    proj = SemanticProjection(policy=_Policy(unordered_list_keys=["items"]))
    result = proj.project({"items": [("b", 2), ("a", 1)]})
    assert result == {"items": [["a", 1], ["b", 2]]}

    result = proj.project({"items": [{"b": 2}, {"a": 1}]})
    assert result == {"items": [{"a": 1}, {"b": 2}]}


def test_policy_unordered_list_sorting_is_order_independent():
    proj = SemanticProjection(policy=_Policy(unordered_list_keys=["items"]))
    first = proj.project({"items": ["beta", "alpha", "alpha"]})
    second = proj.project({"items": ["alpha", "alpha", "beta"]})
    assert first == second == {"items": ["alpha", "alpha", "beta"]}


def test_policy_unordered_list_converts_tuples_before_sorting():
    proj = SemanticProjection(policy=_Policy(unordered_list_keys=["items"]))
    assert proj.project({"items": ("b", "a")}) == {"items": ["a", "b"]}


def test_unordered_key_context_propagates_into_nested_lists():
    proj = SemanticProjection(policy=_Policy(unordered_list_keys=["items"]))
    result = proj.project({"items": [[3, 1, 2], [6, 4, 5]]})
    assert result == {"items": [[1, 2, 3], [4, 5, 6]]}


def test_key_context_is_scoped_to_each_dict_key():
    proj = SemanticProjection(policy=_Policy(unordered_list_keys=["items"]))
    result = proj.project({"items": [{"other": [3, 1, 2]}]})
    assert result == {"items": [{"other": [3, 1, 2]}]}


def test_lists_without_unordered_key_keep_their_order():
    proj = SemanticProjection(policy=_Policy())
    assert proj.project({"data": [3, 1, 2]}) == {"data": [3, 1, 2]}
    assert proj.project([3, 1, 2]) == [3, 1, 2]


# ---------------------------------------------------------------------------
# Module-level convenience function
# ---------------------------------------------------------------------------


def test_module_level_project_normalizes_and_sorts_keys():
    assert project({"Zulu": 1, "Alpha": 2}) == {"alpha": 2, "zulu": 1}


def test_module_level_project_handles_scalars():
    assert project(None) is None
    assert project("  a   b ") == "a b"
    assert project(7) == 7


def test_module_level_project_uses_default_policy_instance():
    assert isinstance(project({"a": 1}), dict)
    assert SemanticProjection().project({"a": 1}) == {"a": 1}
