#!/usr/bin/env python3
"""Unit tests for geneforgelang.semantic.evidence.contract."""

import dataclasses
from datetime import datetime, timedelta

import pytest

from geneforgelang.semantic.evidence.contract import (
    CompressibilityProfile,
    ContradictionState,
    ContractStateTransitionMatrix,
    EvidenceContract,
    InvalidationDependency,
    ObservabilityProfile,
    Provenance,
    ScaleAnchor,
    TemporalValidity,
)

PAST = datetime.now() - timedelta(days=365)
FUTURE = datetime.now() + timedelta(days=365)


# ---------------------------------------------------------------------------
# Builders
# ---------------------------------------------------------------------------


def make_observability(
    reachability=0.9,
    visibility=0.9,
    accessibility=0.9,
    identifiability=0.9,
    resolution="residue",
):
    return ObservabilityProfile(
        reachability=reachability,
        visibility=visibility,
        accessibility=accessibility,
        identifiability=identifiability,
        resolution=resolution,
    )


def make_temporal(valid_from=PAST, valid_until=FUTURE, stability=0.5, decay_model="exponential"):
    return TemporalValidity(
        valid_from=valid_from,
        valid_until=valid_until,
        stability_expectation=stability,
        decay_model=decay_model,
    )


def make_provenance():
    return Provenance(
        source_system="pubmed",
        source_id="PMID:12345",
        extraction_timestamp=PAST,
        extraction_assumptions=["single-cell", "no batch correction"],
    )


def make_dependencies():
    return InvalidationDependency(
        upstream_contract_ids=["c-1", "c-2"],
        invalidation_hooks=["on_retraction"],
    )


def make_contract(**overrides):
    kwargs = dict(
        contract_id="c-100",
        claim="BRCA1 variant increases risk",
        scale_anchor=ScaleAnchor.PROTEIN,
        observability=make_observability(),
        compressibility=CompressibilityProfile(
            algorithmic_complexity=0.4, information_gain=0.5, lossless=False
        ),
        temporal_validity=make_temporal(),
        contradiction_state=ContradictionState.SUPPORTED,
        uncertainty=0.2,
        provenance=make_provenance(),
        invalidation_dependencies=make_dependencies(),
    )
    kwargs.update(overrides)
    return EvidenceContract(**kwargs)


# ---------------------------------------------------------------------------
# Enums
# ---------------------------------------------------------------------------


def test_contradiction_state_values():
    assert ContradictionState.SUPPORTED.value == "SUPPORTED"
    assert ContradictionState.CONTESTED.value == "CONTESTED"
    assert ContradictionState.CONDITIONALLY_VALID.value == "CONDITIONALLY_VALID"
    assert ContradictionState.INVALIDATED.value == "INVALIDATED"
    assert ContradictionState.SUPERSEDED.value == "SUPERSEDED"
    assert ContradictionState.RETRACTED.value == "RETRACTED"
    assert len(ContradictionState) == 6


def test_scale_anchor_values():
    assert [s.value for s in ScaleAnchor] == [
        "SEQUENCE",
        "TRANSCRIPT",
        "PROTEIN",
        "PATHWAY",
        "PHENOTYPE",
        "POPULATION",
    ]


# ---------------------------------------------------------------------------
# Transition matrix
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "src,dst,trigger",
    [
        (ContradictionState.SUPPORTED, ContradictionState.CONTESTED, "conflict_detected"),
        (ContradictionState.SUPPORTED, ContradictionState.INVALIDATED, "invalidation_propagation"),
        (ContradictionState.SUPPORTED, ContradictionState.SUPERSEDED, "supersession"),
        (ContradictionState.SUPPORTED, ContradictionState.RETRACTED, "source_mutation"),
        (ContradictionState.CONTESTED, ContradictionState.SUPPORTED, "conflict_resolved"),
        (ContradictionState.CONTESTED, ContradictionState.INVALIDATED, "invalidation_propagation"),
        (ContradictionState.CONTESTED, ContradictionState.RETRACTED, "source_mutation"),
        (ContradictionState.CONDITIONALLY_VALID, ContradictionState.SUPPORTED, "conditions_proven"),
        (ContradictionState.CONDITIONALLY_VALID, ContradictionState.INVALIDATED, "conditions_failed"),
        (ContradictionState.CONDITIONALLY_VALID, ContradictionState.RETRACTED, "source_mutation"),
        (ContradictionState.SUPERSEDED, ContradictionState.RETRACTED, "source_mutation"),
        (ContradictionState.INVALIDATED, ContradictionState.RETRACTED, "source_mutation"),
        (ContradictionState.RETRACTED, ContradictionState.SUPPORTED, "new_provenance_lineage"),
        (ContradictionState.INVALIDATED, ContradictionState.SUPPORTED, "new_provenance_lineage"),
    ],
)
def test_valid_transitions(src, dst, trigger):
    assert ContractStateTransitionMatrix.is_valid_transition(src, dst, trigger) is True


def test_invalid_trigger_for_valid_pair():
    assert (
        ContractStateTransitionMatrix.is_valid_transition(
            ContradictionState.SUPPORTED, ContradictionState.CONTESTED, "bogus_trigger"
        )
        is False
    )


def test_self_transitions_are_invalid():
    for state in ContradictionState:
        assert ContractStateTransitionMatrix.is_valid_transition(state, state, "source_mutation") is False


def test_retracted_cannot_be_superseded_or_contested():
    assert (
        ContractStateTransitionMatrix.is_valid_transition(
            ContradictionState.RETRACTED, ContradictionState.CONTESTED, "conflict_detected"
        )
        is False
    )
    assert (
        ContractStateTransitionMatrix.is_valid_transition(
            ContradictionState.RETRACTED, ContradictionState.SUPERSEDED, "supersession"
        )
        is False
    )


def test_superseded_cannot_return_to_supported():
    assert (
        ContractStateTransitionMatrix.is_valid_transition(
            ContradictionState.SUPERSEDED, ContradictionState.SUPPORTED, "new_provenance_lineage"
        )
        is False
    )


# ---------------------------------------------------------------------------
# ObservabilityProfile
# ---------------------------------------------------------------------------


def test_observability_accepts_boundaries():
    profile = make_observability(0.0, 1.0, 0.0, 1.0, resolution="none")
    assert profile.reachability == 0.0
    assert profile.identifiability == 1.0


@pytest.mark.parametrize("attr", ["reachability", "visibility", "accessibility", "identifiability"])
@pytest.mark.parametrize("bad", [-0.01, 1.01, 2.0, -1.0])
def test_observability_rejects_out_of_range(attr, bad):
    kwargs = dict(
        reachability=0.5, visibility=0.5, accessibility=0.5, identifiability=0.5, resolution="x"
    )
    kwargs[attr] = bad
    with pytest.raises(ValueError, match=attr):
        ObservabilityProfile(**kwargs)


def test_observability_is_frozen():
    profile = make_observability()
    with pytest.raises(dataclasses.FrozenInstanceError):
        profile.reachability = 0.1


# ---------------------------------------------------------------------------
# CompressibilityProfile
# ---------------------------------------------------------------------------


def test_compressibility_stores_fields_without_validation():
    profile = CompressibilityProfile(algorithmic_complexity=99.0, information_gain=-5.0, lossless=True)
    assert profile.algorithmic_complexity == 99.0
    assert profile.information_gain == -5.0
    assert profile.lossless is True


# ---------------------------------------------------------------------------
# TemporalValidity
# ---------------------------------------------------------------------------


def test_temporal_validity_open_ended():
    tv = make_temporal(valid_until=None)
    assert tv.valid_until is None


def test_temporal_validity_equal_bounds_allowed():
    now = datetime.now()
    tv = make_temporal(valid_from=now, valid_until=now)
    assert tv.valid_from == tv.valid_until


def test_temporal_validity_inverted_window_rejected():
    with pytest.raises(ValueError, match="logically inverted"):
        make_temporal(valid_from=FUTURE, valid_until=PAST)


@pytest.mark.parametrize("bad", [-0.1, 1.5])
def test_temporal_validity_bad_stability(bad):
    with pytest.raises(ValueError, match="stability_expectation"):
        make_temporal(stability=bad)


def test_temporal_validity_stability_boundaries():
    assert make_temporal(stability=0.0).stability_expectation == 0.0
    assert make_temporal(stability=1.0).stability_expectation == 1.0


# ---------------------------------------------------------------------------
# Provenance / InvalidationDependency
# ---------------------------------------------------------------------------


def test_provenance_fields():
    prov = make_provenance()
    assert prov.source_system == "pubmed"
    assert prov.extraction_assumptions == ["single-cell", "no batch correction"]
    with pytest.raises(dataclasses.FrozenInstanceError):
        prov.source_id = "other"


def test_invalidation_dependency_fields():
    dep = make_dependencies()
    assert dep.upstream_contract_ids == ["c-1", "c-2"]
    assert dep.invalidation_hooks == ["on_retraction"]


# ---------------------------------------------------------------------------
# EvidenceContract: happy path
# ---------------------------------------------------------------------------


def test_valid_contract_construction():
    contract = make_contract()
    assert contract.contract_id == "c-100"
    assert contract.contradiction_state is ContradictionState.SUPPORTED
    assert contract.scale_anchor is ScaleAnchor.PROTEIN
    assert contract.uncertainty == 0.2


def test_contract_is_frozen():
    contract = make_contract()
    with pytest.raises(dataclasses.FrozenInstanceError):
        contract.uncertainty = 0.9


@pytest.mark.parametrize("uncertainty", [0.0, 0.5, 1.0])
def test_uncertainty_boundaries_allowed(uncertainty):
    assert make_contract(uncertainty=uncertainty).uncertainty == uncertainty


@pytest.mark.parametrize("uncertainty", [-0.01, 1.01, 5.0])
def test_uncertainty_out_of_range_rejected(uncertainty):
    with pytest.raises(ValueError, match="uncertainty"):
        make_contract(uncertainty=uncertainty)


# ---------------------------------------------------------------------------
# EvidenceContract: temporal coherence
# ---------------------------------------------------------------------------


def test_supported_with_expired_window_rejected():
    with pytest.raises(ValueError, match="expired"):
        make_contract(
            contradiction_state=ContradictionState.SUPPORTED,
            temporal_validity=make_temporal(valid_until=datetime.now() - timedelta(days=1)),
        )


def test_supported_with_open_window_allowed():
    contract = make_contract(
        contradiction_state=ContradictionState.SUPPORTED,
        temporal_validity=make_temporal(valid_until=datetime.now() + timedelta(hours=1)),
    )
    assert contract.contradiction_state is ContradictionState.SUPPORTED


def test_supported_without_end_date_allowed():
    contract = make_contract(temporal_validity=make_temporal(valid_until=None))
    assert contract.temporal_validity.valid_until is None


@pytest.mark.parametrize(
    "state", [ContradictionState.INVALIDATED, ContradictionState.RETRACTED]
)
def test_invalidated_states_require_closed_window(state):
    with pytest.raises(ValueError, match="temporal validity window remains open"):
        make_contract(
            contradiction_state=state,
            temporal_validity=make_temporal(valid_until=datetime.now() + timedelta(days=1)),
        )


@pytest.mark.parametrize(
    "state", [ContradictionState.INVALIDATED, ContradictionState.RETRACTED]
)
def test_invalidated_states_reject_missing_end_date(state):
    with pytest.raises(ValueError, match="temporal validity window remains open"):
        make_contract(
            contradiction_state=state,
            temporal_validity=make_temporal(valid_until=None),
        )


@pytest.mark.parametrize(
    "state", [ContradictionState.INVALIDATED, ContradictionState.RETRACTED]
)
def test_invalidated_states_with_closed_window_allowed(state):
    contract = make_contract(
        contradiction_state=state,
        temporal_validity=make_temporal(valid_until=datetime.now() - timedelta(days=1)),
    )
    assert contract.contradiction_state is state


@pytest.mark.parametrize(
    "state",
    [
        ContradictionState.CONTESTED,
        ContradictionState.CONDITIONALLY_VALID,
        ContradictionState.SUPERSEDED,
    ],
)
def test_other_states_not_temporally_constrained(state):
    contract = make_contract(
        contradiction_state=state,
        temporal_validity=make_temporal(valid_until=datetime.now() + timedelta(days=1)),
    )
    assert contract.contradiction_state is state


# ---------------------------------------------------------------------------
# EvidenceContract: cross-semantic coherence
# ---------------------------------------------------------------------------


def test_lossless_requires_identifiability():
    with pytest.raises(ValueError, match="identifiability"):
        make_contract(
            compressibility=CompressibilityProfile(
                algorithmic_complexity=0.1, information_gain=0.5, lossless=True
            ),
            observability=make_observability(identifiability=0.05),
        )


def test_lossless_identifiability_boundary_allowed():
    contract = make_contract(
        compressibility=CompressibilityProfile(
            algorithmic_complexity=0.1, information_gain=0.5, lossless=True
        ),
        observability=make_observability(identifiability=0.1),
    )
    assert contract.compressibility.lossless is True


def test_lossless_requires_non_null_resolution():
    with pytest.raises(ValueError, match="resolution"):
        make_contract(
            compressibility=CompressibilityProfile(
                algorithmic_complexity=0.1, information_gain=0.5, lossless=True
            ),
            observability=make_observability(resolution="none"),
        )


def test_low_observability_cannot_have_massive_information_gain():
    with pytest.raises(ValueError, match="information gain"):
        make_contract(
            observability=make_observability(
                reachability=0.1, visibility=0.1, accessibility=0.1, identifiability=0.9
            ),
            compressibility=CompressibilityProfile(
                algorithmic_complexity=0.2, information_gain=0.9, lossless=False
            ),
        )


def test_information_gain_boundary_allowed():
    contract = make_contract(
        observability=make_observability(
            reachability=0.1, visibility=0.1, accessibility=0.1, identifiability=0.9
        ),
        compressibility=CompressibilityProfile(
            algorithmic_complexity=0.2, information_gain=0.8, lossless=False
        ),
    )
    assert contract.compressibility.information_gain == 0.8


def test_observability_sum_boundary_allowed():
    # sum == 0.5 exactly -> not "extremely low"
    contract = make_contract(
        observability=make_observability(
            reachability=0.2, visibility=0.2, accessibility=0.1, identifiability=0.9
        ),
        compressibility=CompressibilityProfile(
            algorithmic_complexity=0.2, information_gain=1.0, lossless=False
        ),
    )
    assert contract.compressibility.information_gain == 1.0


def test_high_observability_allows_high_information_gain():
    contract = make_contract(
        compressibility=CompressibilityProfile(
            algorithmic_complexity=0.2, information_gain=1.0, lossless=False
        ),
    )
    assert contract.compressibility.information_gain == 1.0


# ---------------------------------------------------------------------------
# EvidenceContract: scale coherence
# ---------------------------------------------------------------------------


def test_sequence_anchor_with_phenotype_claim_rejected():
    with pytest.raises(ValueError, match="Scale inconsistency"):
        make_contract(
            scale_anchor=ScaleAnchor.SEQUENCE,
            claim="the phenotype is observed in carriers",
        )


def test_sequence_anchor_phenotype_check_is_case_insensitive():
    with pytest.raises(ValueError, match="Scale inconsistency"):
        make_contract(
            scale_anchor=ScaleAnchor.SEQUENCE,
            claim="PHENOTYPE-level effect",
        )


def test_sequence_anchor_with_non_phenotype_claim_allowed():
    contract = make_contract(scale_anchor=ScaleAnchor.SEQUENCE, claim="rs1234 C>T substitution")
    assert contract.scale_anchor is ScaleAnchor.SEQUENCE


def test_phenotype_anchor_with_phenotype_claim_allowed():
    contract = make_contract(scale_anchor=ScaleAnchor.PHENOTYPE, claim="the phenotype is observed")
    assert contract.scale_anchor is ScaleAnchor.PHENOTYPE


def test_non_string_claim_with_sequence_anchor_allowed():
    contract = make_contract(scale_anchor=ScaleAnchor.SEQUENCE, claim={"variant": "rs1"})
    assert contract.claim == {"variant": "rs1"}


# ---------------------------------------------------------------------------
# EvidenceContract: full lifecycle sanity
# ---------------------------------------------------------------------------


def test_contract_lifecycle_transitions_are_all_permitted():
    supported = make_contract(contradiction_state=ContradictionState.SUPPORTED)
    assert ContractStateTransitionMatrix.is_valid_transition(
        supported.contradiction_state, ContradictionState.CONTESTED, "conflict_detected"
    )
    retracted = make_contract(
        contradiction_state=ContradictionState.RETRACTED,
        temporal_validity=make_temporal(valid_until=datetime.now() - timedelta(days=1)),
    )
    assert ContractStateTransitionMatrix.is_valid_transition(
        retracted.contradiction_state, ContradictionState.SUPPORTED, "new_provenance_lineage"
    )
    restored = make_contract(contradiction_state=ContradictionState.SUPPORTED)
    assert restored.contradiction_state is ContradictionState.SUPPORTED
