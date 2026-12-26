#!/usr/bin/env python3
"""Unit tests for geneforgelang.eig.perturbation."""

from __future__ import annotations

from dataclasses import FrozenInstanceError

import pytest

from geneforgelang.eig import perturbation as perturbation_module
from geneforgelang.eig.ir import BiologicalPerturbation
from geneforgelang.eig.perturbation import (
    SUPPORTED_PERTURBATIONS,
    PerturbationSet,
    cnv,
    enhancer,
    knockout,
    missense,
    overexpression,
    promoter,
    splice,
)

TARGET = "BRCA1"


# ---------------------------------------------------------------------------
# SUPPORTED_PERTURBATIONS
# ---------------------------------------------------------------------------
def test_supported_perturbations_contains_expected_kinds():
    assert set(SUPPORTED_PERTURBATIONS) == {
        "missense",
        "splice",
        "promoter",
        "enhancer",
        "cnv",
        "knockout",
        "overexpression",
    }


# ---------------------------------------------------------------------------
# Individual builders
# ---------------------------------------------------------------------------
def test_missense_builds_expected_fields():
    result = missense(TARGET, "A123V")

    assert isinstance(result, BiologicalPerturbation)
    assert result.target == TARGET
    assert result.perturbation_type == "missense"
    assert result.id == "perturbation:BRCA1:missense:A123V"
    assert result.description == "missense(A123V)"
    assert result.parameters == {"substitution": "A123V"}


def test_splice_builds_expected_fields():
    result = splice(TARGET, "donor_site")

    assert result.id == "perturbation:BRCA1:splice:donor_site"
    assert result.description == "splice(donor_site)"
    assert result.parameters == {"site": "donor_site"}


def test_splice_collapses_spaces_in_id_but_keeps_description_readable():
    result = splice(TARGET, "canonical donor site")

    assert result.id == "perturbation:BRCA1:splice:canonical_donor_site"
    assert result.description == "splice(canonical donor site)"


def test_promoter_builds_expected_fields():
    result = promoter(TARGET, "TATA-box loss")

    assert result.perturbation_type == "promoter"
    assert result.id == "perturbation:BRCA1:promoter:TATA-box_loss"
    assert result.description == "promoter(TATA-box loss)"
    assert result.parameters == {"change": "TATA-box loss"}


def test_enhancer_builds_expected_fields():
    result = enhancer(TARGET, "distal +10kb")

    assert result.perturbation_type == "enhancer"
    assert result.id == "perturbation:BRCA1:enhancer:distal_+10kb"
    assert result.description == "enhancer(distal +10kb)"
    assert result.parameters == {"change": "distal +10kb"}


def test_cnv_stringifies_copy_number_and_stores_int():
    result = cnv(TARGET, 3)

    assert result.perturbation_type == "cnv"
    assert result.id == "perturbation:BRCA1:cnv:3"
    assert result.description == "cnv(3)"
    assert result.parameters == {"copy_number": 3}


def test_cnv_supports_zero_and_negative_copy_numbers():
    assert cnv(TARGET, 0).id == "perturbation:BRCA1:cnv:0"
    assert cnv(TARGET, -2).id == "perturbation:BRCA1:cnv:-2"
    assert cnv(TARGET, -2).parameters == {"copy_number": -2}


def test_knockout_uses_loss_of_function_description():
    result = knockout(TARGET)

    assert result.perturbation_type == "knockout"
    assert result.id == "perturbation:BRCA1:knockout:loss_of_function"
    assert result.description == "knockout(loss of function)"
    assert result.parameters == {}


def test_overexpression_without_fold_change_has_empty_parameters():
    result = overexpression(TARGET)

    assert result.perturbation_type == "overexpression"
    assert result.id == "perturbation:BRCA1:overexpression:increased_expression"
    assert result.description == "overexpression(increased expression)"
    assert result.parameters == {}


def test_overexpression_with_fold_change_records_parameter():
    result = overexpression(TARGET, 4.5)

    assert result.parameters == {"fold_change": 4.5}
    assert result.id == "perturbation:BRCA1:overexpression:increased_expression"


def test_overexpression_with_zero_fold_change_is_preserved():
    result = overexpression(TARGET, 0)

    assert result.parameters == {"fold_change": 0}


def test_ids_differ_across_targets_and_types():
    ids = {
        missense("BRCA1", "A1V").id,
        missense("TP53", "A1V").id,
        splice("BRCA1", "A1V").id,
    }
    assert len(ids) == 3


# ---------------------------------------------------------------------------
# PerturbationSet basics
# ---------------------------------------------------------------------------
def test_perturbation_set_defaults_to_empty_tuple():
    assert PerturbationSet().perturbations == ()
    assert PerturbationSet().to_eig() == ()


def test_perturbation_set_is_frozen():
    result = PerturbationSet()
    with pytest.raises(FrozenInstanceError):
        result.perturbations = ()  # type: ignore[misc]


def test_add_returns_new_set_and_validates_kind():
    base = PerturbationSet()
    added = base.add(knockout(TARGET))

    assert base.perturbations == ()
    assert added.perturbations == (knockout(TARGET),)

    with pytest.raises(ValueError, match="unsupported perturbation 'duplication'"):
        base.add(
            BiologicalPerturbation(
                id="perturbation:BRCA1:duplication:x",
                target=TARGET,
                perturbation_type="duplication",
                description="duplication",
                parameters={},
            )
        )


def test_to_eig_returns_perturbations_tuple():
    set_ = PerturbationSet.from_specs(TARGET, [knockout(TARGET), missense(TARGET, "A1V")])

    assert set_.to_eig() == set_.perturbations
    assert len(set_.to_eig()) == 2


def test_by_type_filters_and_validates():
    set_ = PerturbationSet.from_specs(
        TARGET,
        [
            missense(TARGET, "A1V"),
            missense(TARGET, "G2C"),
            knockout(TARGET),
        ],
    )

    assert set_.by_type("missense") == set_.perturbations[:2]
    assert set_.by_type("knockout") == (set_.perturbations[2],)
    assert set_.by_type("splice") == ()
    assert PerturbationSet().by_type("cnv") == ()

    with pytest.raises(ValueError, match="unsupported perturbation 'nope'"):
        set_.by_type("nope")


# ---------------------------------------------------------------------------
# from_specs coercion
# ---------------------------------------------------------------------------
def test_from_specs_accepts_biological_perturbation_instances_verbatim():
    perturbation = missense(TARGET, "A1V")
    set_ = PerturbationSet.from_specs(TARGET, [perturbation])

    assert set_.perturbations[0] is perturbation


def test_from_specs_validates_embedded_perturbation_kind():
    bad = BiologicalPerturbation(
        id="perturbation:BRCA1:duplication:x",
        target=TARGET,
        perturbation_type="duplication",
        description="duplication",
        parameters={},
    )

    with pytest.raises(ValueError, match="unsupported perturbation 'duplication'"):
        PerturbationSet.from_specs(TARGET, [bad])


def test_from_specs_parses_call_style_strings():
    set_ = PerturbationSet.from_specs(TARGET, ["missense(A123V)", "knockout"])

    assert set_.perturbations[0].perturbation_type == "missense"
    assert set_.perturbations[0].id == "perturbation:BRCA1:missense:A123V"
    assert set_.perturbations[0].parameters == {"value": "A123V"}

    assert set_.perturbations[1].perturbation_type == "knockout"
    assert set_.perturbations[1].parameters == {}


def test_from_specs_string_with_empty_parentheses_falls_back_to_kind():
    (result,) = PerturbationSet.from_specs(TARGET, ["missense()"]).perturbations

    assert result.id == "perturbation:BRCA1:missense:missense"
    assert result.description == "missense"
    assert result.parameters == {}


def test_from_specs_string_with_trailing_content_after_paren():
    (result,) = PerturbationSet.from_specs(TARGET, ["splice(donor)extra"]).perturbations

    assert result.perturbation_type == "splice"
    assert result.parameters == {"value": "donor"}


def test_from_specs_string_kind_is_case_sensitive():
    with pytest.raises(ValueError, match="unsupported perturbation 'MISS'"):
        PerturbationSet.from_specs(TARGET, ["MISS(A1V)"])


def test_from_specs_string_unknown_kind_raises():
    with pytest.raises(ValueError, match="unsupported perturbation 'duplication'"):
        PerturbationSet.from_specs(TARGET, ["duplication(3)"])


def test_from_specs_dict_uses_value_field():
    (result,) = PerturbationSet.from_specs(
        TARGET, [{"type": "missense", "value": "A123V"}]
    ).perturbations

    assert result.perturbation_type == "missense"
    assert result.id == "perturbation:BRCA1:missense:A123V"
    assert result.description == "missense(A123V)"
    assert result.parameters == {}


def test_from_specs_dict_falls_back_to_parameters_value():
    (result,) = PerturbationSet.from_specs(
        TARGET, [{"type": "splice", "parameters": {"value": "donor", "site": "donor"}}]
    ).perturbations

    assert result.id == "perturbation:BRCA1:splice:donor"
    assert result.parameters == {"value": "donor", "site": "donor"}


def test_from_specs_dict_without_value_uses_kind_as_description():
    (result,) = PerturbationSet.from_specs(
        TARGET, [{"type": "missense", "parameters": {"substitution": "A1V"}}]
    ).perturbations

    assert result.id == "perturbation:BRCA1:missense:missense"
    assert result.description == "missense(missense)"
    assert result.parameters == {"substitution": "A1V"}


def test_from_specs_dict_copies_parameters():
    parameters = {"substitution": "A1V"}
    spec = {"type": "missense", "parameters": parameters}

    (result,) = PerturbationSet.from_specs(TARGET, [spec]).perturbations
    parameters["substitution"] = "MUTATED"

    assert result.parameters == {"substitution": "A1V"}


def test_from_specs_dict_requires_supported_type():
    with pytest.raises(ValueError, match="unsupported perturbation 'duplication'"):
        PerturbationSet.from_specs(TARGET, [{"type": "duplication", "value": 3}])


def test_from_specs_dict_missing_type_raises():
    with pytest.raises(ValueError, match="unsupported perturbation ''"):
        PerturbationSet.from_specs(TARGET, [{"value": 3}])


def test_from_specs_dict_non_string_type_is_stringified_before_validation():
    with pytest.raises(ValueError, match="unsupported perturbation '5'"):
        PerturbationSet.from_specs(TARGET, [{"type": 5}])


def test_from_specs_preserves_order_and_mixes_spec_kinds():
    explicit = splice(TARGET, "acceptor")
    set_ = PerturbationSet.from_specs(
        TARGET,
        [
            explicit,
            "missense(A1V)",
            {"type": "cnv", "value": 2},
            knockout(TARGET),
        ],
    )

    assert [p.perturbation_type for p in set_.perturbations] == [
        "splice",
        "missense",
        "cnv",
        "knockout",
    ]
    assert set_.perturbations[0] is explicit


def test_from_specs_accepts_any_iterable():
    set_ = PerturbationSet.from_specs(TARGET, (knockout(TARGET) for _ in range(2)))

    assert len(set_.perturbations) == 2


def test_from_specs_with_empty_iterable():
    assert PerturbationSet.from_specs(TARGET, []).perturbations == ()


# ---------------------------------------------------------------------------
# Error messages
# ---------------------------------------------------------------------------
def test_unsupported_kind_error_lists_supported_kinds():
    with pytest.raises(ValueError) as excinfo:
        missense(TARGET, "A1V") if False else perturbation_module._validate_kind("duplication")

    message = str(excinfo.value)
    assert "unsupported perturbation 'duplication'" in message
    for kind in SUPPORTED_PERTURBATIONS:
        assert kind in message


def test_every_supported_kind_can_be_built_via_string_spec():
    specs = {
        "missense": "missense(A1V)",
        "splice": "splice(donor)",
        "promoter": "promoter(weak)",
        "enhancer": "enhancer(distal)",
        "cnv": "cnv(2)",
        "knockout": "knockout",
        "overexpression": "overexpression",
    }
    assert set(specs) == set(SUPPORTED_PERTURBATIONS)

    set_ = PerturbationSet.from_specs(TARGET, list(specs.values()))
    assert {p.perturbation_type for p in set_.perturbations} == set(SUPPORTED_PERTURBATIONS)
    assert len(set_.perturbations) == len(SUPPORTED_PERTURBATIONS)
