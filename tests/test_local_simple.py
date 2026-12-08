import pytest
from src.geneforgelang.models.simple import SimpleHeuristicModel

def test_predict_significant():
    model = SimpleHeuristicModel()
    features = {"p_value": 0.005}
    result = model.predict(features)
    assert result == {"label": "significant"}

def test_predict_not_significant():
    model = SimpleHeuristicModel()
    features = {"p_value": 0.015}
    result = model.predict(features)
    assert result == {"label": "benign"}

def test_predict_edited_crispr_tool():
    model = SimpleHeuristicModel()
    features = {"experiment_tool": "CRISPR-Cas9"}
    result = model.predict(features)
    assert result == {"label": "edited"}

def test_predict_edited_gene_edit_exp_type():
    model = SimpleHeuristicModel()
    features = {"experiment_type": "Gene Editing"}
    result = model.predict(features)
    assert result == {"label": "edited"}

def test_predict_simulated():
    model = SimpleHeuristicModel()
    features = {"simulate": True}
    result = model.predict(features)
    assert result == {"label": "simulated"}

def test_predict_benign_no_flags():
    model = SimpleHeuristicModel()
    features = {}
    result = model.predict(features)
    assert result == {"label": "benign"}
