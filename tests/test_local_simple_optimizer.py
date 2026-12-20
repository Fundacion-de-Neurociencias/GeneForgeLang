import random
from typing import Any, Dict

import pytest
from geneforgelang.plugins.builtin.simple_optimizer import SimpleOptimizer
from geneforgelang.provenance import ProvenancedDict

@pytest.fixture
def simple_optimizer():
    return SimpleOptimizer()

def test_optimize_with_valid_params(simple_optimizer):
    params = {
        "search_space": {
            "param1": {"range": [0, 1]},
            "param2": [2, 3, 4],
        },
        "max_iterations": 5,
        "objective": {"maximize": True},
    }
    result = simple_optimizer.optimize(params)
    
    assert isinstance(result, ProvenancedDict)
    assert result.provenance == SimpleOptimizer.provenance
    assert len(result["all_results"]) == params["max_iterations"]
    assert result["iterations"] == params["max_iterations"]
    assert "best_parameters" in result and "best_score" in result

def test_optimize_with_minimize_objective(simple_optimizer):
    params = {
        "search_space": {
            "param1": {"range": [0, 1]},
            "param2": [2, 3, 4],
        },
        "max_iterations": 5,
        "objective": {"minimize": True},
    }
    result = simple_optimizer.optimize(params)
    
    assert isinstance(result, ProvenancedDict)
    assert result.provenance == SimpleOptimizer.provenance
    assert len(result["all_results"]) == params["max_iterations"]
    assert result["iterations"] == params["max_iterations"]
    assert "best_parameters" in result and "best_score" in result

def test_optimize_with_no_objective(simple_optimizer):
    params = {
        "search_space": {
            "param1": {"range": [0, 1]},
            "param2": [2, 3, 4],
        },
        "max_iterations": 5,
    }
    result = simple_optimizer.optimize(params)
    
    assert isinstance(result, ProvenancedDict)
    assert result.provenance == SimpleOptimizer.provenance
    assert len(result["all_results"]) == params["max_iterations"]
    assert result["iterations"] == params["max_iterations"]
    assert "best_parameters" in result and "best_score" in result

def test_optimize_with_empty_search_space(simple_optimizer):
    params = {
        "search_space": {},
        "max_iterations": 5,
        "objective": {"maximize": True},
    }
    with pytest.raises(ValueError) as excinfo:
        simple_optimizer.optimize(params)
    
    assert str(excinfo.value) == "Search space cannot be empty"

def test_optimize_with_invalid_search_space(simple_optimizer):
    params = {
        "search_space": {
            "param1": "invalid_range",
            "param2": [2, 3, 4],
        },
        "max_iterations": 5,
        "objective": {"maximize": True},
    }
    with pytest.raises(ValueError) as excinfo:
        simple_optimizer.optimize(params)
    
    assert str(excinfo.value) == "Invalid search space for param1: 'invalid_range'"
