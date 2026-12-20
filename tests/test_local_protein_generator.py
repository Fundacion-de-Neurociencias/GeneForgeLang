import random
from typing import Any, Dict

import pytest
from geneforgelang.plugins.builtin.protein_generator import SimpleProteinGenerator
from geneforgelang.provenance import ProvenancedDict

@pytest.fixture
def protein_generator():
    return SimpleProteinGenerator()

def test_protein_generator_init(protein_generator):
    assert protein_generator.name == "SimpleProteinGenerator"
    assert protein_generator.description == "Basic protein sequence generator"

def test_generate_default_params(protein_generator):
    result = protein_generator.generate({})
    assert isinstance(result, ProvenancedDict)
    assert len(result["sequences"]) == 10
    for seq in result["sequences"]:
        assert len(seq["sequence"]) == 100

def test_generate_custom_count(protein_generator):
    params = {"count": 5}
    result = protein_generator.generate(params)
    assert isinstance(result, ProvenancedDict)
    assert len(result["sequences"]) == 5
    for seq in result["sequences"]:
        assert len(seq["sequence"]) == 100

def test_generate_custom_length(protein_generator):
    params = {"length": 200}
    result = protein_generator.generate(params)
    assert isinstance(result, ProvenancedDict)
    assert len(result["sequences"]) == 10
    for seq in result["sequences"]:
        assert len(seq["sequence"]) == 200

def test_generate_custom_count_and_length(protein_generator):
    params = {"count": 3, "length": 50}
    result = protein_generator.generate(params)
    assert isinstance(result, ProvenancedDict)
    assert len(result["sequences"]) == 3
    for seq in result["sequences"]:
        assert len(seq["sequence"]) == 50

def test_generate_with_provenance(protein_generator):
    params = {"count": 2, "length": 150}
    result = protein_generator.generate(params)
    assert isinstance(result, ProvenancedDict)
    assert result.provenance == SimpleProteinGenerator.provenance
