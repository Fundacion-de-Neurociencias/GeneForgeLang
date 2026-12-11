#!/usr/bin/env python3
"""Test script for perturbation functions and classes."""

import pytest

from geneforgelang.eig.perturbation import (
    PerturbationSet,
    BiologicalPerturbation,
    missense,
    splice,
    promoter,
    enhancer,
    cnv,
    knockout,
    overexpression,
    _coerce_perturbation,
    _parse_call,
    _build,
    _validate_kind,
)

def test_missense():
    perturbation = missense("gene1", "A>T")
    assert isinstance(perturbation, BiologicalPerturbation)
    assert perturbation.perturbation_type == "missense"
    assert perturbation.description == "missense(A>T)"

def test_splice():
    perturbation = splice("gene2", "exon3")
    assert isinstance(perturbation, BiologicalPerturbation)
    assert perturbation.perturbation_type == "splice"
    assert perturbation.description == "splice(exon3)"

def test_promoter():
    perturbation = promoter("gene3", "enhancer")
    assert isinstance(perturbation, BiologicalPerturbation)
    assert perturbation.perturbation_type == "promoter"
    assert perturbation.description == "promoter(enhancer)"

def test_enhancer():
    perturbation = enhancer("gene4", "regulator")
    assert isinstance(perturbation, BiologicalPerturbation)
    assert perturbation.perturbation_type == "enhancer"
    assert perturbation.description == "enhancer(regulator)"

def test_cnv():
    perturbation = cnv("gene5", 3)
    assert isinstance(perturbation, BiologicalPerturbation)
    assert perturbation.perturbation_type == "cnv"
    assert perturbation.description == "cnv(3)"

def test_knockout():
    perturbation = knockout("gene6")
    assert isinstance(perturbation, BiologicalPerturbation)
    assert perturbation.perturbation_type == "knockout"
    assert perturbation.description == "knockout(loss of function)"

def test_overexpression():
    perturbation = overexpression("gene7", 2.5)
    assert isinstance(perturbation, BiologicalPerturbation)
    assert perturbation.perturbation_type == "overexpression"
    assert perturbation.description == "overexpression(increased expression)"
    assert perturbation.parameters["fold_change"] == 2.5

def test_perturbation_set():
    set1 = PerturbationSet.from_specs("gene8", [missense("gene8", "A>T"), splice("gene8", "exon3")])
    assert len(set1.perturbations) == 2
    assert set1.by_type("missense")[0].description == "missense(A>T)"
    assert set1.by_type("splice")[0].description == "splice(exon3)"

def test_coerce_perturbation():
    perturbation = _coerce_perturbation("gene9", {"type": "missense", "value": "A>T"})
    assert isinstance(perturbation, BiologicalPerturbation)
    assert perturbation.description == "missense(A>T)"
    
    perturbation = _coerce_perturbation("gene10", "splice(exon4)")
    assert isinstance(perturbation, BiologicalPerturbation)
    assert perturbation.description == "splice(exon4)"

def test_parse_call():
    kind, value = _parse_call("missense(A>T)")
    assert kind == "missense"
    assert value == "A>T"

def test_build():
    perturbation = _build("gene11", "enhancer", "regulator", {"value": "regulator"})
    assert isinstance(perturbation, BiologicalPerturbation)
    assert perturbation.description == "enhancer(regulator)"

def test_validate_kind():
    with pytest.raises(ValueError):
        _validate_kind("unknown_type")
