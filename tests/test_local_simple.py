from geneforgelang.models.simple import SimpleHeuristicModel

def test_predict_significant():
    model = SimpleHeuristicModel()
    features = {"p_value": 0.005}
    result = model.predict(features)
    assert result == {"label": "significant"}

def test_predict_edited():
    model = SimpleHeuristicModel()
    features = {"experiment_tool": "CRISPR"}
    result = model.predict(features)
    assert result == {"label": "edited"}

def test_predict_simulated():
    model = SimpleHeuristicModel()
    features = {"simulate": True}
    result = model.predict(features)
    assert result == {"label": "simulated"}

def test_predict_benign():
    model = SimpleHeuristicModel()
    features = {}
    result = model.predict(features)
    assert result == {"label": "benign"}
