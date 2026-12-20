from geneforgelang.eig.perturbation import (
    PerturbationSet,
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

def test_missense_perturbation():
    perturbation = missense("gene1", "A>C")
    assert perturbation.perturbation_type == "missense"
    assert perturbation.description == "missense(A>C)"
    assert perturbation.parameters == {"substitution": "A>C"}

def test_splice_perturbation():
    perturbation = splice("gene2", "exon3")
    assert perturbation.perturbation_type == "splice"
    assert perturbation.description == "splice(exon3)"
    assert perturbation.parameters == {"site": "exon3"}

def test_promoter_perturbation():
    perturbation = promoter("gene3", "enhancement")
    assert perturbation.perturbation_type == "promoter"
    assert perturbation.description == "promoter(enhancement)"
    assert perturbation.parameters == {"change": "enhancement"}

def test_enhancer_perturbation():
    perturbation = enhancer("gene4", "depression")
    assert perturbation.perturbation_type == "enhancer"
    assert perturbation.description == "enhancer(depression)"
    assert perturbation.parameters == {"change": "depression"}

def test_cnv_perturbation():
    perturbation = cnv("gene5", 3)
    assert perturbation.perturbation_type == "cnv"
    assert perturbation.description == "cnv(3)"
    assert perturbation.parameters == {"copy_number": 3}

def test_knockout_perturbation():
    perturbation = knockout("gene6")
    assert perturbation.perturbation_type == "knockout"
    assert perturbation.description == "knockout(loss of function)"
    assert perturbation.parameters == {}

def test_overexpression_perturbation():
    perturbation = overexpression("gene7", 2.5)
    assert perturbation.perturbation_type == "overexpression"
    assert perturbation.description == "overexpression(increased expression)"
    assert perturbation.parameters == {"fold_change": 2.5}

def test_coerce_perturbation_from_dict():
    perturbation = _coerce_perturbation("gene8", {"type": "missense", "parameters": {"substitution": "A>C"}})
    assert perturbation.perturbation_type == "missense"
    assert perturbation.description == "missense(A>C)"
    assert perturbation.parameters == {"substitution": "A>C"}

def test_coerce_perturbation_from_str():
    perturbation = _coerce_perturbation("gene9", "missense(A>C)")
    assert perturbation.perturbation_type == "missense"
    assert perturbation.description == "missense(A>C)"
    assert perturbation.parameters == {"substitution": "A>C"}

def test_parse_call():
    kind, value = _parse_call("missense(A>C)")
    assert kind == "missense"
    assert value == "A>C"

def test_build_perturbation():
    perturbation = _build("gene10", "missense", "A>C", {"substitution": "A>C"})
    assert perturbation.perturbation_type == "missense"
    assert perturbation.description == "missense(A>C)"
    assert perturbation.parameters == {"substitution": "A>C"}

def test_validate_kind():
    _validate_kind("missense")
    try:
        _validate_kind("invalid")
    except ValueError as e:
        assert str(e) == "Invalid perturbation type: invalid. Supported types are: missense, splice, promoter, enhancer, cnv, knockout, overexpression."
