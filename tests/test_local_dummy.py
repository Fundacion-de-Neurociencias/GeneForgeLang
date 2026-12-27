#!/usr/bin/env python3
"""Unit tests for geneforgelang.models.dummy.DummyGeneModel."""

import pytest

from geneforgelang.models.dummy import DummyGeneModel


@pytest.fixture
def model():
    return DummyGeneModel()


# ---------------------------------------------------------------------------
# Construction / lookup table
# ---------------------------------------------------------------------------


def test_model_instantiates_without_arguments():
    model = DummyGeneModel()
    assert isinstance(model, DummyGeneModel)
    assert hasattr(model, "predict")


def test_gene_patterns_lookup_table_contents(model):
    assert model.gene_patterns == {
        "TP53": "tumor_suppressor",
        "BRCA1": "dna_repair",
        "BRCA2": "dna_repair",
        "MYC": "oncogene",
        "EGFR": "receptor_tyrosine_kinase",
    }


def test_gene_patterns_are_instance_level(model):
    other = DummyGeneModel()
    model.gene_patterns["NEWGENE"] = "custom"
    assert "NEWGENE" not in other.gene_patterns


def test_gene_patterns_mutation_affects_subsequent_predictions(model):
    assert model.predict({"target_gene": "NEWGENE"})["gene_type"] == "unknown"
    model.gene_patterns["NEWGENE"] = "custom"
    assert model.predict({"target_gene": "NEWGENE"})["gene_type"] == "custom"


def test_predict_does_not_mutate_lookup_table(model):
    before = dict(model.gene_patterns)
    model.predict({"target_gene": "TP53", "strategy": "differential"})
    assert model.gene_patterns == before


# ---------------------------------------------------------------------------
# Missing / unusable gene input
# ---------------------------------------------------------------------------


def test_empty_features_returns_unknown(model):
    assert model.predict({}) == {"label": "unknown", "confidence": 0.0}


def test_features_without_gene_keys_returns_unknown(model):
    result = model.predict({"strategy": "differential", "experiment_type": "crispr"})
    assert result == {"label": "unknown", "confidence": 0.0}


def test_none_gene_values_return_unknown(model):
    assert model.predict({"target_gene": None, "target": None}) == {
        "label": "unknown",
        "confidence": 0.0,
    }


def test_unknown_result_has_exactly_two_keys(model):
    result = model.predict({})
    assert set(result) == {"label", "confidence"}


def test_empty_string_gene_falls_back_to_target(model):
    result = model.predict({"target_gene": "", "target": "TP53"})
    assert result["label"] == "targeted"
    assert result["gene_type"] == "tumor_suppressor"


def test_empty_target_gene_and_empty_target_returns_unknown(model):
    assert model.predict({"target_gene": "", "target": ""}) == {
        "label": "unknown",
        "confidence": 0.0,
    }


def test_target_key_used_when_target_gene_absent(model):
    result = model.predict({"target": "BRCA1"})
    assert result == {
        "label": "targeted",
        "gene_type": "dna_repair",
        "confidence": 0.6,
    }


def test_target_gene_takes_precedence_over_target(model):
    result = model.predict({"target_gene": "MYC", "target": "TP53"})
    assert result["gene_type"] == "oncogene"


# ---------------------------------------------------------------------------
# Gene type resolution
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "gene,expected",
    [
        ("TP53", "tumor_suppressor"),
        ("BRCA1", "dna_repair"),
        ("BRCA2", "dna_repair"),
        ("MYC", "oncogene"),
        ("EGFR", "receptor_tyrosine_kinase"),
    ],
)
def test_known_genes_resolve_to_expected_type(model, gene, expected):
    result = model.predict({"target_gene": gene})
    assert result["gene_type"] == expected
    assert result["label"] == "targeted"
    assert result["confidence"] == 0.6


def test_gene_lookup_is_case_insensitive(model):
    assert model.predict({"target_gene": "tp53"})["gene_type"] == "tumor_suppressor"
    assert model.predict({"target_gene": "BrCa1"})["gene_type"] == "dna_repair"


def test_unknown_gene_yields_unknown_gene_type(model):
    result = model.predict({"target_gene": "FOOBAR"})
    assert result == {
        "label": "targeted",
        "gene_type": "unknown",
        "confidence": 0.6,
    }


def test_gene_with_surrounding_whitespace_is_not_stripped(model):
    result = model.predict({"target_gene": " TP53 "})
    assert result["gene_type"] == "unknown"
    assert result["label"] == "targeted"


# ---------------------------------------------------------------------------
# Strategy-driven predictions
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "strategy",
    ["differential", "Differential", "DIFFERENTIAL", "expression", "Expression"],
)
def test_differential_or_expression_strategy_yields_expression_change(
    model, strategy
):
    result = model.predict({"target_gene": "TP53", "strategy": strategy})
    assert result == {
        "label": "expression_change",
        "gene_type": "tumor_suppressor",
        "confidence": 0.7,
    }


def test_strategy_substring_match(model):
    result = model.predict(
        {"target_gene": "MYC", "strategy": "multi-differential-analysis"}
    )
    assert result["label"] == "expression_change"
    assert result["confidence"] == 0.7


def test_unrelated_strategy_falls_through_to_targeted(model):
    result = model.predict({"target_gene": "MYC", "strategy": "sequencing"})
    assert result == {
        "label": "targeted",
        "gene_type": "oncogene",
        "confidence": 0.6,
    }


def test_none_strategy_and_experiment_type_do_not_crash(model):
    result = model.predict(
        {"target_gene": "EGFR", "strategy": None, "experiment_type": None}
    )
    assert result == {
        "label": "targeted",
        "gene_type": "receptor_tyrosine_kinase",
        "confidence": 0.6,
    }


# ---------------------------------------------------------------------------
# Editing / CRISPR predictions
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "features",
    [
        {"target_gene": "TP53", "experiment_type": "gene_edit"},
        {"target_gene": "BRCA1", "experiment_type": "editing"},
        {"target_gene": "MYC", "experiment_type": "prime_edit"},
        {"target_gene": "BRCA2", "experiment_type": "knockout", "experiment_tool": "CRISPR-Cas9"},
        {"target": "EGFR", "experiment_type": "knockout", "experiment_tool": "crispr"},
    ],
)
def test_editing_experiment_yields_edited_label(model, features):
    result = model.predict(features)
    assert result["label"] == "edited"
    assert result["confidence"] == 0.8
    assert result["gene_type"] in set(model.gene_patterns.values())


def test_experiment_type_editing_is_case_insensitive(model):
    result = model.predict({"target_gene": "TP53", "experiment_type": "GENE_EDIT"})
    assert result["label"] == "edited"
    assert result["confidence"] == 0.8


def test_crispr_tool_substring_triggers_edited(model):
    result = model.predict(
        {"target_gene": "TP53", "experiment_type": "knockout", "experiment_tool": "CRISPR-Cas12"}
    )
    assert result["label"] == "edited"


def test_experiment_type_crispr_alone_does_not_trigger_edited(model):
    # Only ``experiment_tool`` is checked for the "crispr" substring.
    result = model.predict({"target_gene": "TP53", "experiment_type": "CRISPR"})
    assert result == {
        "label": "targeted",
        "gene_type": "tumor_suppressor",
        "confidence": 0.6,
    }


def test_non_crispr_tool_does_not_trigger_edited(model):
    result = model.predict(
        {"target_gene": "TP53", "experiment_type": "sequencing", "experiment_tool": "cas9"}
    )
    assert result["label"] == "targeted"
    assert result["confidence"] == 0.6


def test_none_experiment_tool_does_not_crash(model):
    result = model.predict(
        {"target_gene": "TP53", "experiment_type": "sequencing", "experiment_tool": None}
    )
    assert result["label"] == "targeted"


def test_empty_experiment_tool_and_type_falls_through_to_targeted(model):
    result = model.predict(
        {"target_gene": "TP53", "experiment_type": "", "experiment_tool": ""}
    )
    assert result == {
        "label": "targeted",
        "gene_type": "tumor_suppressor",
        "confidence": 0.6,
    }


def test_expression_strategy_takes_precedence_over_editing(model):
    result = model.predict(
        {
            "target_gene": "TP53",
            "strategy": "expression",
            "experiment_type": "gene_edit",
            "experiment_tool": "crispr",
        }
    )
    assert result == {
        "label": "expression_change",
        "gene_type": "tumor_suppressor",
        "confidence": 0.7,
    }


def test_differential_strategy_takes_precedence_over_crispr_tool(model):
    result = model.predict(
        {
            "target_gene": "MYC",
            "strategy": "differential",
            "experiment_tool": "crispr",
        }
    )
    assert result["label"] == "expression_change"
    assert result["confidence"] == 0.7


# ---------------------------------------------------------------------------
# Result shape / determinism
# ---------------------------------------------------------------------------


def test_targeted_result_has_exactly_three_keys(model):
    result = model.predict({"target_gene": "TP53"})
    assert set(result) == {"label", "gene_type", "confidence"}


def test_predict_is_deterministic(model):
    features = {"target_gene": "BRCA2", "experiment_type": "gene_edit"}
    first = model.predict(features)
    second = model.predict(features)
    assert first == second


def test_predict_returns_a_fresh_dict_each_call(model):
    features = {"target_gene": "TP53"}
    first = model.predict(features)
    second = model.predict(features)
    assert first == second
    assert first is not second


def test_predict_does_not_mutate_input_features(model):
    features = {"target_gene": "TP53", "strategy": "differential"}
    snapshot = dict(features)
    model.predict(features)
    assert features == snapshot


def test_extra_unrelated_keys_are_ignored(model):
    result = model.predict(
        {
            "target_gene": "EGFR",
            "sample_id": "S-001",
            "batch": 3,
            "notes": "ignored",
        }
    )
    assert result == {
        "label": "targeted",
        "gene_type": "receptor_tyrosine_kinase",
        "confidence": 0.6,
    }


def test_module_exports_dummy_gene_model():
    import geneforgelang.models.dummy as dummy_module

    assert dummy_module.__all__ == ["DummyGeneModel"]
    assert dummy_module.DummyGeneModel is DummyGeneModel
