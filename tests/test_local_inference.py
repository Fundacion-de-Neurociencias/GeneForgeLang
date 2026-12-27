#!/usr/bin/env python3
"""Unit tests for ``geneforgelang.core.inference``.

The tests exercise the real :class:`InferenceEngine` implementation.  Only the
*legacy ML model* handed to the engine is replaced by a tiny stub, because the
engine expects an external model object; all inference logic under test stays
real.
"""

import copy

import pytest

from geneforgelang.core.inference import HAS_ENHANCED_ENGINE, InferenceEngine


# --------------------------------------------------------------------------- #
# helpers / fixtures
# --------------------------------------------------------------------------- #
class StubModel:
    """Minimal legacy model double (records the features it receives)."""

    def __init__(self, label="upregulated", confidence=0.99):
        self._label = label
        self._confidence = confidence
        self.calls = []

    def predict(self, features):
        self.calls.append(features)
        return {"label": self._label, "confidence": self._confidence}


@pytest.fixture
def legacy_ast():
    """Node-list (legacy) AST shape."""
    return {
        "children": [
            {"type": "target", "attrs": {"val": "TP53"}},
            {"type": "effect", "attrs": {"val": "knockout"}},
            {"type": "vector", "attrs": {"val": "AAV6"}},
        ]
    }


@pytest.fixture
def yaml_ast():
    """YAML-like dict AST shape."""
    return {
        "experiment": {
            "tool": "DESeq2",
            "type": "rnaseq",
            "strategy": "paired",
            "params": {"target_gene": "BRCA1"},
        },
        "analyze": {
            "strategy": "differential",
            "thresholds": {"p_value": 0.05, "log2FoldChange": 1.5},
        },
        "simulate": True,
    }


@pytest.fixture
def engine():
    return InferenceEngine(StubModel())


# --------------------------------------------------------------------------- #
# construction
# --------------------------------------------------------------------------- #
def test_engine_builds_reasoner_and_keeps_model():
    model = StubModel()
    eng = InferenceEngine(model)

    assert eng.model is model
    assert eng.reasoner is not None


def test_engine_accepts_model_without_predict():
    """Registration with the enhanced engine is best-effort only."""
    sentinel = object()
    eng = InferenceEngine(sentinel)

    assert eng.model is sentinel


def test_reasoner_posterior_exposes_confidence_and_rules(engine):
    post = engine.reasoner.posterior({"experiment": {"type": "rnaseq"}})

    assert isinstance(post, dict)
    assert "confidence" in post
    assert "fired_rules" in post


# --------------------------------------------------------------------------- #
# feature extraction
# --------------------------------------------------------------------------- #
def test_extract_features_from_legacy_node_list(engine, legacy_ast):
    assert engine._extract_features(legacy_ast) == {
        "target": "TP53",
        "effect": "knockout",
        "vector": "AAV6",
    }


def test_extract_features_ignores_non_dict_children(engine):
    assert engine._extract_features({"children": ["junk", 3, None]}) == {}


def test_extract_features_target_without_attrs_is_none(engine):
    assert engine._extract_features({"children": [{"type": "target"}]}) == {"target": None}


def test_extract_features_from_yaml_like_ast(engine, yaml_ast):
    feats = engine._extract_features(yaml_ast)

    assert feats["experiment_tool"] == "DESeq2"
    assert feats["experiment_type"] == "rnaseq"
    assert feats["strategy"] == "differential"
    assert feats["target_gene"] == "BRCA1"
    assert feats["p_value"] == 0.05
    assert feats["log2fc"] == 1.5
    assert feats["simulate"] is True


def test_extract_features_strategy_falls_back_to_experiment_block(engine):
    feats = engine._extract_features({"experiment": {"strategy": "paired"}})

    assert feats["strategy"] == "paired"


def test_extract_features_empty_ast_only_reports_simulate(engine):
    assert engine._extract_features({}) == {"simulate": False}


def test_extract_features_tolerates_non_dict_input(engine):
    assert engine._extract_features(None) == {"simulate": False}


# --------------------------------------------------------------------------- #
# predict_effect
# --------------------------------------------------------------------------- #
def test_predict_effect_forwards_extracted_features(legacy_ast):
    model = StubModel()
    eng = InferenceEngine(model)

    eng.predict_effect(legacy_ast, enhanced=False)

    assert model.calls == [{"target": "TP53", "effect": "knockout", "vector": "AAV6"}]


def test_predict_effect_legacy_path_uses_model_label_and_reasoner_confidence(legacy_ast):
    eng = InferenceEngine(StubModel(label="knockout", confidence=0.99))

    res = eng.predict_effect(legacy_ast, enhanced=False)
    expected = eng.reasoner.posterior(dict(legacy_ast))

    assert res["label"] == "knockout"
    assert res["confidence"] == pytest.approx(expected["confidence"])
    assert res["explanation"] == ", ".join(expected["fired_rules"] or ["base_only"])


def test_predict_effect_legacy_path_has_no_enhanced_keys(legacy_ast):
    eng = InferenceEngine(StubModel())

    res = eng.predict_effect(legacy_ast, enhanced=False)

    assert "enhanced_result" not in res
    assert "probabilistic_reasoning" not in res


def test_predict_effect_missing_label_defaults_to_unknown():
    class NoLabelModel:
        def predict(self, features):
            return {"score": 1}

    eng = InferenceEngine(NoLabelModel())

    res = eng.predict_effect({}, enhanced=False)

    assert res["label"] == "unknown"
    assert res["explanation"]


def test_predict_effect_result_shape_is_stable(legacy_ast):
    eng = InferenceEngine(StubModel())

    res = eng.predict_effect(legacy_ast)

    assert {"label", "confidence", "explanation"} <= set(res)
    assert isinstance(res["label"], str)
    assert 0.0 <= res["confidence"] <= 1.0
    assert isinstance(res["explanation"], str) and res["explanation"]


def test_predict_effect_enhanced_payload_is_consistent(legacy_ast):
    eng = InferenceEngine(StubModel())

    res = eng.predict_effect(legacy_ast, enhanced=True)

    if "enhanced_result" in res:
        assert isinstance(res["enhanced_result"], dict)
        assert "probabilistic_reasoning" in res
        assert "confidence" in res["probabilistic_reasoning"]
        assert "Rules applied" in res["explanation"] or res["explanation"]


def test_predict_effect_unknown_model_name_does_not_raise(legacy_ast):
    eng = InferenceEngine(StubModel(label="x"))

    res = eng.predict_effect(legacy_ast, enhanced=True, model_name="does_not_exist")

    assert isinstance(res["label"], str)
    assert res["explanation"]


def test_predict_effect_does_not_mutate_input_ast(legacy_ast):
    before = copy.deepcopy(legacy_ast)
    eng = InferenceEngine(StubModel())

    eng.predict_effect(legacy_ast, enhanced=False)

    assert legacy_ast == before


# --------------------------------------------------------------------------- #
# generate_protein
# --------------------------------------------------------------------------- #
def test_generate_protein_returns_sequence_metadata(legacy_ast):
    eng = InferenceEngine(StubModel())

    res = eng.generate_protein(legacy_ast)

    assert {"sequence", "confidence", "explanation"} <= set(res)
    assert isinstance(res["sequence"], str) and res["sequence"]
    assert 0.0 <= res["confidence"] <= 1.0


def test_generate_protein_heuristic_plain_target():
    eng = InferenceEngine(StubModel())
    eng.enhanced_engine = None  # force the deterministic heuristic path

    res = eng.generate_protein({"children": [{"type": "target", "attrs": {"val": "TP53"}}]})

    assert res["sequence"] == "MACDEFGHIKLMNPQRSTVWY"
    assert res["confidence"] == 0.3
    assert res["explanation"] == "Simple heuristic protein generation"


def test_generate_protein_heuristic_marks_kinase_and_nuclear():
    eng = InferenceEngine(StubModel())
    eng.enhanced_engine = None  # force the deterministic heuristic path

    res = eng.generate_protein(
        {
            "children": [
                {"type": "target", "attrs": {"val": "MAP2K1"}},
                {"type": "effect", "attrs": {"val": "kinase nuclear localization"}},
            ]
        }
    )

    assert res["sequence"].startswith("MKKKRRR")
    assert res["sequence"].endswith("ACDEFGHIKLMNPQRSTVWY")


# --------------------------------------------------------------------------- #
# compare_models
# --------------------------------------------------------------------------- #
def test_compare_models_returns_dict(engine, legacy_ast):
    res = engine.compare_models(legacy_ast)

    assert isinstance(res, dict)
    if "error" in res:
        assert isinstance(res["error"], str) and res["error"]
    else:
        assert isinstance(res["comparisons"], dict)
        assert isinstance(res["available_models"], list)


@pytest.mark.skipif(HAS_ENHANCED_ENGINE, reason="enhanced engine is available")
def test_compare_models_without_enhanced_engine(legacy_ast):
    eng = InferenceEngine(StubModel())

    assert eng.compare_models(legacy_ast) == {"error": "Enhanced inference engine not available"}


# --------------------------------------------------------------------------- #
# retro / off-target helpers
# --------------------------------------------------------------------------- #
def test_retroinfer_cause_is_deterministic(engine):
    assert engine.retroinfer_cause("tumor growth") == {
        "variant": "rs0",
        "confidence": 0.4,
        "method": "heuristic",
    }


def test_evaluate_off_target_default_risk(engine):
    res = engine.evaluate_off_target(
        {"children": [{"type": "effect", "attrs": {"val": "knockdown"}}]}
    )

    assert res == {"off_target_hits": [], "risk_score": 0.1}


def test_evaluate_off_target_crispr_gets_recommendations():
    eng = InferenceEngine(StubModel())

    res = eng.evaluate_off_target(
        {"children": [{"type": "effect", "attrs": {"val": "CRISPR-Cas9 knockout"}}]}
    )

    assert res["off_target_hits"] == []
    assert res["risk_score"] == 0.2
    assert res["evaluation_method"] == "enhanced_heuristic"
    assert isinstance(res["recommendations"], list) and res["recommendations"]
