"""Unit tests for geneforgelang.semantic.evidence.algebra.ContractAlgebra."""

import dataclasses
import typing
from copy import deepcopy
from datetime import datetime

import pytest

from geneforgelang.semantic.evidence.algebra import ContractAlgebra
from geneforgelang.semantic.evidence.contract import (
    ContradictionState,
    EvidenceContract,
    ObservabilityProfile,
    TemporalValidity,
)


# ---------------------------------------------------------------------------
# Fixture helpers (construct real contract objects; no mocking)
# ---------------------------------------------------------------------------

# TemporalValidity.compose() compares ``valid_from`` with ``max(...)`` and
# ``valid_until`` with ``min(...)``, so these fields must be real datetimes
# whenever they are used.  ``None`` is only used for the *open-ended* end.
VALID_FROM_A = datetime(2020, 1, 1)
VALID_FROM_B = datetime(2021, 6, 1)
VALID_UNTIL_A = datetime(2030, 1, 1)
VALID_UNTIL_B = datetime(2028, 1, 1)


def _scalar_default(annotation):
    name = str(annotation)
    if "None" in name:
        return None
    if "bool" in name:
        return False
    if "float" in name:
        return 0.5
    if "int" in name:
        return 1
    if "str" in name:
        return "x"
    if name.startswith("list") or "List" in name:
        return []
    if name.startswith("dict") or "Dict" in name:
        return {}
    return None


def _build(cls, **overrides):
    """Instantiate a dataclass, auto-filling any required fields not overridden."""
    try:
        hints = typing.get_type_hints(cls)
    except Exception:
        hints = {}
    kwargs = {}
    for f in dataclasses.fields(cls):
        if f.name in overrides:
            kwargs[f.name] = overrides[f.name]
            continue
        if f.default is not dataclasses.MISSING or f.default_factory is not dataclasses.MISSING:
            continue
        ann = hints.get(f.name, f.type)
        if dataclasses.is_dataclass(ann):
            kwargs[f.name] = _build(ann)
        else:
            kwargs[f.name] = _scalar_default(ann)
    return cls(**kwargs)


def make_contract(
    contract_id="c1",
    claim="claim",
    scale_anchor="anchor",
    uncertainty=0.5,
    reachability=0.5,
    visibility=0.5,
    accessibility=0.5,
    identifiability=0.5,
    resolution="high",
    valid_from=VALID_FROM_A,
    valid_until=VALID_UNTIL_A,
    stability=1.0,
    decay_model="linear",
    state=ContradictionState.SUPPORTED,
):
    """Build a real EvidenceContract with fully-populated temporal bounds."""
    observability = _build(
        ObservabilityProfile,
        reachability=reachability,
        visibility=visibility,
        accessibility=accessibility,
        identifiability=identifiability,
        resolution=resolution,
    )
    temporal_validity = _build(
        TemporalValidity,
        valid_from=valid_from,
        valid_until=valid_until,
        stability_expectation=stability,
        decay_model=decay_model,
    )
    return _build(
        EvidenceContract,
        contract_id=contract_id,
        claim=claim,
        scale_anchor=scale_anchor,
        observability=observability,
        temporal_validity=temporal_validity,
        contradiction_state=state,
        uncertainty=uncertainty,
    )


def _snapshot(contract):
    """Structural snapshot of a contract (deep, order-independent)."""
    return deepcopy(dataclasses.asdict(contract))


# ---------------------------------------------------------------------------
# compose (⊕)
# ---------------------------------------------------------------------------


class TestCompose:
    def test_compose_same_claim_reduces_uncertainty(self):
        a = make_contract(contract_id="a", claim="same", uncertainty=0.5)
        b = make_contract(contract_id="b", claim="same", uncertainty=0.4)

        composed = ContractAlgebra.compose(a, b)

        assert composed.contradiction_state == ContradictionState.SUPPORTED
        assert composed.uncertainty == pytest.approx(0.2)
        assert composed.uncertainty < a.uncertainty
        assert composed.uncertainty < b.uncertainty

    def test_compose_different_claims_is_contested(self):
        a = make_contract(contract_id="a", claim="alpha", uncertainty=0.1)
        b = make_contract(contract_id="b", claim="beta", uncertainty=0.2)

        composed = ContractAlgebra.compose(a, b)

        assert composed.contradiction_state == ContradictionState.CONTESTED
        assert composed.claim == "CONTESTED: alpha vs beta"
        assert composed.uncertainty == pytest.approx(min(1.0, 0.1 + 0.2 + 0.5))

    def test_compose_uncertainty_clamped_at_one(self):
        a = make_contract(contract_id="a", claim="alpha", uncertainty=0.9)
        b = make_contract(contract_id="b", claim="beta", uncertainty=0.9)

        composed = ContractAlgebra.compose(a, b)

        assert composed.uncertainty == pytest.approx(1.0)
        assert composed.uncertainty <= 1.0
        assert composed.contradiction_state == ContradictionState.CONTESTED

    def test_compose_observability_takes_best_of_both(self):
        a = make_contract(
            contract_id="a",
            reachability=0.2,
            visibility=0.9,
            accessibility=0.4,
            identifiability=0.1,
        )
        b = make_contract(
            contract_id="b",
            reachability=0.7,
            visibility=0.3,
            accessibility=0.8,
            identifiability=0.6,
        )

        obs = ContractAlgebra.compose(a, b).observability

        assert obs.reachability == pytest.approx(0.7)
        assert obs.visibility == pytest.approx(0.9)
        assert obs.accessibility == pytest.approx(0.8)
        assert obs.identifiability == pytest.approx(0.6)

    def test_compose_resolution_mixed_when_differing(self):
        a = make_contract(contract_id="a", resolution="high")
        b = make_contract(contract_id="b", resolution="low")

        assert ContractAlgebra.compose(a, b).observability.resolution == "mixed"

    def test_compose_resolution_preserved_when_equal(self):
        a = make_contract(contract_id="a", resolution="high")
        b = make_contract(contract_id="b", resolution="high")

        assert ContractAlgebra.compose(a, b).observability.resolution == "high"

    def test_compose_stability_is_mean(self):
        a = make_contract(contract_id="a", stability=1.0)
        b = make_contract(contract_id="b", stability=0.5)

        composed = ContractAlgebra.compose(a, b)

        assert composed.temporal_validity.stability_expectation == pytest.approx(0.75)
        assert composed.temporal_validity.decay_model == "composite"

    def test_compose_is_commutative(self):
        a = make_contract(contract_id="a", claim="same", uncertainty=0.6, reachability=0.2)
        b = make_contract(contract_id="b", claim="same", uncertainty=0.3, reachability=0.8)

        ab = ContractAlgebra.compose(a, b)
        ba = ContractAlgebra.compose(b, a)

        assert ab.uncertainty == pytest.approx(ba.uncertainty)
        assert ab.contradiction_state == ba.contradiction_state
        assert ab.claim == ba.claim
        assert ab.scale_anchor == ba.scale_anchor
        assert ab.observability.reachability == ba.observability.reachability
        assert ab.observability.visibility == ba.observability.visibility
        assert ab.temporal_validity.stability_expectation == pytest.approx(
            ba.temporal_validity.stability_expectation
        )
        assert ab.temporal_validity.valid_from == ba.temporal_validity.valid_from
        assert ab.temporal_validity.valid_until == ba.temporal_validity.valid_until

    def test_compose_does_not_mutate_inputs(self):
        a = make_contract(contract_id="a", claim="same", uncertainty=0.6)
        b = make_contract(contract_id="b", claim="same", uncertainty=0.3)
        a_before = _snapshot(a)
        b_before = _snapshot(b)

        ContractAlgebra.compose(a, b)

        assert _snapshot(a) == a_before
        assert _snapshot(b) == b_before

    def test_compose_records_upstream_lineage(self):
        a = make_contract(contract_id="alpha")
        b = make_contract(contract_id="beta")

        composed = ContractAlgebra.compose(a, b)

        assert composed.contract_id == "comp_alpha_beta"
        assert composed.invalidation_dependencies.upstream_contract_ids == ["alpha", "beta"]

    def test_compose_temporal_validity_both_unbounded(self):
        # Both contracts are open-ended at the far end (valid_until is None),
        # which must yield an open-ended composition rather than a crash.
        a = make_contract(contract_id="a", valid_from=VALID_FROM_A, valid_until=None)
        b = make_contract(contract_id="b", valid_from=VALID_FROM_B, valid_until=None)

        composed = ContractAlgebra.compose(a, b)

        assert composed.temporal_validity.valid_until is None
        assert composed.temporal_validity.valid_from == VALID_FROM_B

    def test_compose_temporal_validity_intersects_bounded_windows(self):
        a = make_contract(contract_id="a", valid_from=VALID_FROM_A, valid_until=VALID_UNTIL_A)
        b = make_contract(contract_id="b", valid_from=VALID_FROM_B, valid_until=VALID_UNTIL_B)

        tv = ContractAlgebra.compose(a, b).temporal_validity

        assert tv.valid_from == VALID_FROM_B
        assert tv.valid_until == VALID_UNTIL_B

    def test_compose_across_scale_anchors_raises(self):
        a = make_contract(contract_id="a", scale_anchor="cell")
        b = make_contract(contract_id="b", scale_anchor="organism")

        with pytest.raises(ValueError):
            ContractAlgebra.compose(a, b)


# ---------------------------------------------------------------------------
# refine
# ---------------------------------------------------------------------------


class TestRefine:
    def test_refine_bayesian_uncertainty_update(self):
        prior = make_contract(contract_id="prior", uncertainty=0.5)
        new = make_contract(contract_id="new", uncertainty=0.5)

        refined = ContractAlgebra.refine(prior, new)

        # u_post = (0.5*0.5) / (0.5 + 0.5 - 0.25) = 1/3
        assert refined.uncertainty == pytest.approx(1.0 / 3.0)
        assert refined.uncertainty < prior.uncertainty
        assert refined.contradiction_state == ContradictionState.SUPPORTED

    def test_refine_zero_uncertainty_yields_zero(self):
        prior = make_contract(contract_id="prior", uncertainty=0.0)
        new = make_contract(contract_id="new", uncertainty=0.0)

        assert ContractAlgebra.refine(prior, new).uncertainty == pytest.approx(0.0)

    def test_refine_observability_and_resolution(self):
        prior = make_contract(contract_id="prior", reachability=0.2, resolution="low")
        new = make_contract(contract_id="new", reachability=0.9, resolution="high")

        obs = ContractAlgebra.refine(prior, new).observability

        assert obs.reachability == pytest.approx(0.9)
        assert obs.resolution == "high"

    def test_refine_metadata_and_lineage(self):
        prior = make_contract(contract_id="prior", claim="p")
        new = make_contract(contract_id="new", claim="n")

        refined = ContractAlgebra.refine(prior, new)

        assert refined.contract_id == "refinement_prior_new"
        assert refined.claim == "REFINED_PRIOR(p | n)"
        assert refined.invalidation_dependencies.upstream_contract_ids == ["prior", "new"]
        assert refined.temporal_validity is new.temporal_validity

    def test_refine_does_not_mutate_inputs(self):
        prior = make_contract(contract_id="prior", uncertainty=0.5)
        new = make_contract(contract_id="new", uncertainty=0.4)
        prior_before = _snapshot(prior)
        new_before = _snapshot(new)

        ContractAlgebra.refine(prior, new)

        assert _snapshot(prior) == prior_before
        assert _snapshot(new) == new_before

    def test_refine_across_scale_anchors_raises(self):
        prior = make_contract(contract_id="prior", scale_anchor="cell")
        new = make_contract(contract_id="new", scale_anchor="organism")

        with pytest.raises(ValueError):
            ContractAlgebra.refine(prior, new)


# ---------------------------------------------------------------------------
# partition (⫴)
# ---------------------------------------------------------------------------


class TestPartition:
    def test_partition_keys_and_ids(self):
        prior = make_contract(contract_id="prior", claim="general")
        contexts = {
            "tissue": make_contract(contract_id="t", uncertainty=0.3),
            "ancestry": make_contract(contract_id="anc", uncertainty=0.7),
        }

        result = ContractAlgebra.partition(prior, contexts)

        assert set(result) == {"tissue", "ancestry"}
        assert result["tissue"].contract_id == "partition_prior_tissue"
        assert result["ancestry"].contract_id == "partition_prior_ancestry"

    def test_partition_claims_and_state(self):
        prior = make_contract(contract_id="prior", claim="general")
        contexts = {"tissue": make_contract(contract_id="t")}

        result = ContractAlgebra.partition(prior, contexts)

        assert result["tissue"].claim == "PARTITION(general | Context=tissue)"
        assert result["tissue"].contradiction_state == ContradictionState.CONDITIONALLY_VALID

    def test_partition_carries_context_evidence(self):
        prior = make_contract(contract_id="prior", scale_anchor="cell")
        contexts = {"tissue": make_contract(contract_id="t", uncertainty=0.25, reachability=0.9)}

        part = ContractAlgebra.partition(prior, contexts)["tissue"]

        assert part.uncertainty == pytest.approx(0.25)
        assert part.observability.reachability == pytest.approx(0.9)
        assert part.scale_anchor == prior.scale_anchor
        assert part.compressibility == prior.compressibility
        assert part.temporal_validity is contexts["tissue"].temporal_validity
        assert part.invalidation_dependencies.upstream_contract_ids == ["prior", "t"]

    def test_partition_empty_context_returns_empty(self):
        prior = make_contract(contract_id="prior")

        assert ContractAlgebra.partition(prior, {}) == {}

    def test_partition_does_not_mutate_prior(self):
        prior = make_contract(contract_id="prior", claim="general")
        prior_before = _snapshot(prior)
        contexts = {"tissue": make_contract(contract_id="t")}

        ContractAlgebra.partition(prior, contexts)

        assert _snapshot(prior) == prior_before
