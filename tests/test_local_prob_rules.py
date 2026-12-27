#!/usr/bin/env python3
"""Unit tests for geneforgelang.utils.prob_rules."""

from __future__ import annotations

import math

import pytest

from geneforgelang.utils.prob_rules import (
    ProbReasoner,
    ProbRule,
    _parse_float_after_colon,
    default_rules,
)


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------
def make_node(node_type: str, val: str | None = None, **extra) -> dict:
    node: dict = {"type": node_type}
    if val is not None:
        node["attrs"] = {"val": val}
    node.update(extra)
    return node


def ast_of(*nodes) -> dict:
    return {"children": list(nodes)}


def rules_by_name() -> dict[str, ProbRule]:
    return {r.name: r for r in default_rules()}


def expected_confidence(prior: float, lrs) -> float:
    """Independent reference implementation of the naive-Bayes update."""
    log_odds = math.log(prior / (1 - prior))
    for lr in lrs:
        log_odds += math.log(lr)
    return round(1 / (1 + math.exp(-log_odds)), 2)


# ---------------------------------------------------------------------------
# ProbRule
# ---------------------------------------------------------------------------
def test_prob_rule_stores_attributes():
    cond = lambda n: True  # noqa: E731
    rule = ProbRule("alpha", 2.5, cond)
    assert rule.name == "alpha"
    assert rule.lr == 2.5
    assert rule.condition is cond


def test_prob_rule_applies_true_and_false():
    rule = ProbRule("is_vector", 2.0, lambda n: n.get("type") == "vector")
    assert rule.applies({"type": "vector"}) is True
    assert rule.applies({"type": "risk"}) is False


def test_prob_rule_applies_coerces_truthy_values_to_bool():
    rule = ProbRule("truthy", 1.0, lambda n: n.get("val"))
    assert rule.applies({"val": "something"}) is True
    assert rule.applies({"val": ""}) is False
    assert rule.applies({}) is False


def test_prob_rule_applies_passes_node_through_unchanged():
    seen = []

    def spy(node):
        seen.append(node)
        return False

    rule = ProbRule("spy", 1.0, spy)
    node = {"type": "vector", "attrs": {"val": "tropism=retina"}}
    assert rule.applies(node) is False
    assert seen == [node]
    assert seen[0] is node


def test_prob_rule_applies_propagates_condition_errors():
    def boom(_node):
        raise RuntimeError("bad node")

    rule = ProbRule("boom", 1.0, boom)
    with pytest.raises(RuntimeError):
        rule.applies({})


# ---------------------------------------------------------------------------
# ProbReasoner - baseline behaviour
# ---------------------------------------------------------------------------
def test_reasoner_stores_rules_and_default_prior():
    reasoner = ProbReasoner([])
    assert reasoner.rules == []
    assert reasoner.prior == 0.5

    rules = [ProbRule("x", 2.0, lambda n: True)]
    assert ProbReasoner(rules, prior=0.25).prior == 0.25


def test_reasoner_no_children_returns_prior_and_none_fired():
    reasoner = ProbReasoner([ProbRule("x", 3.0, lambda n: True)])
    result = reasoner.posterior(ast_of())
    assert result == {"confidence": 0.5, "fired_rules": None}


def test_reasoner_missing_children_key_returns_prior():
    reasoner = ProbReasoner([ProbRule("x", 3.0, lambda n: True)])
    assert reasoner.posterior({}) == {"confidence": 0.5, "fired_rules": None}


def test_reasoner_no_rules_returns_prior():
    reasoner = ProbReasoner([])
    result = reasoner.posterior(ast_of(make_node("vector", "tropism=retina")))
    assert result == {"confidence": 0.5, "fired_rules": None}


def test_reasoner_single_firing_rule_multiplies_odds():
    reasoner = ProbReasoner([ProbRule("x", 3.0, lambda n: True)])
    result = reasoner.posterior(ast_of(make_node("vector")))
    assert result["confidence"] == 0.75
    assert result["fired_rules"] == ["x"]


def test_reasoner_non_matching_rule_does_not_fire():
    reasoner = ProbReasoner([ProbRule("vector_only", 3.0, lambda n: n.get("type") == "vector")])
    result = reasoner.posterior(ast_of(make_node("risk", "0:0.9")))
    assert result == {"confidence": 0.5, "fired_rules": None}


def test_reasoner_multiple_rules_accumulate():
    rules = [
        ProbRule("a", 3.0, lambda n: True),
        ProbRule("b", 4.0, lambda n: True),
    ]
    reasoner = ProbReasoner(rules)
    result = reasoner.posterior(ast_of(make_node("vector")))
    # 12 / 13 = 0.923...
    assert result["confidence"] == 0.92
    assert result["fired_rules"] == ["a", "b"]


def test_reasoner_same_rule_fires_once_per_node():
    reasoner = ProbReasoner([ProbRule("vec", 3.0, lambda n: n.get("type") == "vector")])
    result = reasoner.posterior(ast_of(make_node("vector"), make_node("vector")))
    # 9 / 10
    assert result["confidence"] == 0.9
    assert result["fired_rules"] == ["vec", "vec"]


def test_reasoner_evidential_rules_lower_confidence():
    reasoner = ProbReasoner([ProbRule("weak", 0.5, lambda n: True)])
    result = reasoner.posterior(ast_of(make_node("vector")))
    assert result["confidence"] == 0.33
    assert result["fired_rules"] == ["weak"]


def test_reasoner_respects_custom_prior():
    reasoner = ProbReasoner([ProbRule("x", 2.0, lambda n: True)], prior=0.25)
    result = reasoner.posterior(ast_of(make_node("vector")))
    # odds 1/3 * 2 = 2/3 -> 0.4
    assert result["confidence"] == 0.4

    strong = ProbReasoner([ProbRule("x", 0.5, lambda n: True)], prior=0.9)
    result = strong.posterior(ast_of(make_node("vector")))
    # odds 9 * 0.5 = 4.5 -> 4.5 / 5.5 = 0.818...
    assert result["confidence"] == 0.82


def test_reasoner_swallows_condition_exceptions():
    def boom(_node):
        raise RuntimeError("malformed node")

    rules = [
        ProbRule("boom", 5.0, boom),
        ProbRule("ok", 3.0, lambda n: n.get("type") == "vector"),
    ]
    reasoner = ProbReasoner(rules)
    result = reasoner.posterior(ast_of(make_node("vector")))
    # only the healthy rule contributes: 3 / 4
    assert result["confidence"] == 0.75
    assert result["fired_rules"] == ["ok"]


def test_reasoner_exception_in_one_node_does_not_stop_others():
    def boom(node):
        if node.get("type") == "broken":
            raise ValueError("nope")
        return node.get("type") == "vector"

    reasoner = ProbReasoner([ProbRule("vec", 3.0, boom)])
    result = reasoner.posterior(
        ast_of(make_node("broken"), make_node("vector"), make_node("vector"))
    )
    assert result["confidence"] == 0.9
    assert result["fired_rules"] == ["vec", "vec"]


def test_reasoner_swallows_non_dict_children():
    reasoner = ProbReasoner([ProbRule("vec", 3.0, lambda n: n.get("type") == "vector")])
    result = reasoner.posterior({"children": ["not-a-node", make_node("vector")]})
    assert result["confidence"] == 0.75
    assert result["fired_rules"] == ["vec"]


def test_reasoner_skips_rules_with_non_positive_likelihood_ratio():
    rules = [
        ProbRule("zero", 0.0, lambda n: True),
        ProbRule("negative", -1.0, lambda n: True),
        ProbRule("good", 3.0, lambda n: True),
    ]
    reasoner = ProbReasoner(rules)
    result = reasoner.posterior(ast_of(make_node("vector")))
    # math.log(0.0) / math.log(-1.0) raise ValueError and are swallowed
    assert result["confidence"] == 0.75
    assert result["fired_rules"] == ["good"]


def test_reasoner_does_not_mutate_input_ast():
    reasoner = ProbReasoner([ProbRule("vec", 3.0, lambda n: n.get("type") == "vector")])
    node = make_node("vector", "tropism=retina")
    tree = ast_of(node)
    snapshot = {"children": [{"type": "vector", "attrs": {"val": "tropism=retina"}}]}
    reasoner.posterior(tree)
    assert tree == snapshot


def test_reasoner_confidence_is_rounded_to_two_decimals():
    reasoner = ProbReasoner([ProbRule("a", 0.4, lambda n: True)])
    result = reasoner.posterior(ast_of(make_node("risk", "0:0.9")))
    assert result["confidence"] == 0.29
    assert isinstance(result["confidence"], float)


@pytest.mark.parametrize(
    "prior,lrs",
    [
        (0.5, [3.0]),
        (0.5, [3.0, 4.0]),
        (0.5, [0.5]),
        (0.5, [0.4, 0.5]),
        (0.25, [2.0]),
        (0.9, [0.5]),
        (0.1, [4.0, 4.0]),
        (0.75, [0.4, 3.0, 0.5]),
    ],
)
def test_sigmoid_reference_values_are_consistent(prior, lrs):
    rules = [ProbRule(f"r{i}", lr, lambda n: True) for i, lr in enumerate(lrs)]
    reasoner = ProbReasoner(rules, prior=prior)
    result = reasoner.posterior(ast_of(make_node("x")))
    assert result["confidence"] == expected_confidence(prior, lrs)


# ---------------------------------------------------------------------------
# _parse_float_after_colon
# ---------------------------------------------------------------------------
def test_parse_float_after_colon_valid():
    assert _parse_float_after_colon("0:0.75") == 0.75
    assert _parse_float_after_colon("risk:0.61") == 0.61
    assert _parse_float_after_colon(":0.5") == 0.5


def test_parse_float_after_colon_uses_second_field_only():
    assert _parse_float_after_colon("1:2:3") == 2.0
    assert _parse_float_after_colon("a:0.9:b") == 0.9


def test_parse_float_after_colon_invalid_returns_zero():
    assert _parse_float_after_colon("") == 0.0
    assert _parse_float_after_colon("nocolon") == 0.0
    assert _parse_float_after_colon("risk:") == 0.0
    assert _parse_float_after_colon("risk:abc") == 0.0


# ---------------------------------------------------------------------------
# default_rules
# ---------------------------------------------------------------------------
def test_default_rules_names_and_likelihood_ratios():
    rules = rules_by_name()
    assert set(rules) == {
        "vector_tropism_match",
        "non_equity_governance",
        "high_offtarget",
        "repeat_interruption",
    }
    assert rules["vector_tropism_match"].lr == 3.0
    assert rules["non_equity_governance"].lr == 0.5
    assert rules["high_offtarget"].lr == 0.4
    assert rules["repeat_interruption"].lr == 4.0


def test_default_rules_returns_independent_list_each_call():
    first = default_rules()
    second = default_rules()
    assert first is not second
    first.clear()
    assert len(default_rules()) == 4


def test_vector_tropism_match_condition():
    rule = rules_by_name()["vector_tropism_match"]
    assert rule.applies(make_node("vector", "tropism=retina")) is True
    assert rule.applies(make_node("vector", "tropism=liver")) is False
    assert rule.applies(make_node("vector")) is False
    assert rule.applies(make_node("governance", "tropism=retina")) is False


def test_non_equity_governance_condition():
    rule = rules_by_name()["non_equity_governance"]
    assert rule.applies(make_node("governance", "voting rights")) is True
    assert rule.applies(make_node("governance")) is True
    assert rule.applies(make_node("governance", "equity stake")) is False
    assert rule.applies(make_node("governance", "transparency report")) is False
    assert rule.applies(make_node("governance", "stewardship code")) is False
    assert rule.applies(make_node("risk", "voting rights")) is False


def test_high_offtarget_condition():
    rule = rules_by_name()["high_offtarget"]
    assert rule.applies(make_node("risk", "0:0.75")) is True
    assert rule.applies(make_node("risk", "0:0.61")) is True
    assert rule.applies(make_node("risk", "0:0.5")) is False
    assert rule.applies(make_node("risk", "0:0.6")) is False
    assert rule.applies(make_node("risk")) is False
    assert rule.applies(make_node("risk", "unparseable")) is False
    assert rule.applies(make_node("vector", "0:0.9")) is False


def test_repeat_interruption_condition():
    rule = rules_by_name()["repeat_interruption"]
    assert rule.applies(make_node("repeat_edit")) is True
    assert rule.applies(make_node("vector")) is False


def test_default_rules_end_to_end_confidence():
    reasoner = ProbReasoner(default_rules())
    tree = ast_of(
        make_node("vector", "tropism=retina"),
        make_node("governance", "voting rights"),
        make_node("risk", "0:0.75"),
        make_node("repeat_edit"),
    )
    result = reasoner.posterior(tree)
    # 3.0 * 0.5 * 0.4 * 4.0 = 2.4 -> 2.4 / 3.4 = 0.7058...
    assert result["confidence"] == 0.71
    assert result["fired_rules"] == [
        "vector_tropism_match",
        "non_equity_governance",
        "high_offtarget",
        "repeat_interruption",
    ]


def test_default_rules_end_to_end_matches_reference_formula():
    reasoner = ProbReasoner(default_rules())
    tree = ast_of(
        make_node("vector", "tropism=retina"),
        make_node("risk", "0:0.9"),
    )
    result = reasoner.posterior(tree)
    assert result["confidence"] == expected_confidence(0.5, [3.0, 0.4])
    assert result["fired_rules"] == ["vector_tropism_match", "high_offtarget"]


def test_default_rules_on_empty_ast_returns_prior():
    reasoner = ProbReasoner(default_rules())
    assert reasoner.posterior(ast_of()) == {"confidence": 0.5, "fired_rules": None}


def test_module_exports():
    import geneforgelang.utils.prob_rules as mod

    assert mod.__all__ == ["ProbRule", "ProbReasoner", "default_rules"]
