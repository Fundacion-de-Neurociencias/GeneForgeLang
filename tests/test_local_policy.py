#!/usr/bin/env python3
"""Unit tests for geneforgelang.governance.policy (Governance & Policy Envelope Fabric)."""

import dataclasses
import importlib
import sys
from dataclasses import FrozenInstanceError, fields
from pathlib import Path

import pytest

# ---------------------------------------------------------------------------
# Import plumbing: make the package importable from repo root or tests/ layout.
# ---------------------------------------------------------------------------
_HERE = Path(__file__).resolve().parent
_CANDIDATES = [
    _HERE,
    _HERE / "src",
    _HERE.parent,
    _HERE.parent / "src",
]
for _candidate in _CANDIDATES:
    if (_candidate / "geneforgelang").is_dir():
        if str(_candidate) not in sys.path:
            sys.path.insert(0, str(_candidate))
        break

policy_mod = importlib.import_module("geneforgelang.governance.policy")

ConsentScope = policy_mod.ConsentScope
GovernancePolicy = policy_mod.GovernancePolicy
PolicyEnvelope = policy_mod.PolicyEnvelope
PopulationScope = policy_mod.PopulationScope
ProvenanceScope = policy_mod.ProvenanceScope


# ---------------------------------------------------------------------------
# Enum surface
# ---------------------------------------------------------------------------
def test_provenance_scope_members_and_values():
    assert {s.name for s in ProvenanceScope} == {
        "PUBLIC",
        "CONTROLLED",
        "CLINICAL",
        "COMMERCIAL",
        "RESTRICTED",
    }
    assert ProvenanceScope.PUBLIC.value == "PUBLIC"
    assert ProvenanceScope.RESTRICTED.value == "RESTRICTED"


def test_consent_scope_members_and_values():
    assert {s.name for s in ConsentScope} == {
        "RESEARCH_ONLY",
        "CLINICAL_CARE",
        "COMMERCIAL_USE",
        "POPULATION_GENOMICS",
        "UNKNOWN",
    }
    assert ConsentScope.UNKNOWN.value == "UNKNOWN"


def test_population_scope_members_and_values():
    assert {s.name for s in PopulationScope} == {
        "INDIVIDUAL",
        "COHORT",
        "POPULATION",
        "ANCESTRY_SPECIFIC",
    }
    assert PopulationScope.ANCESTRY_SPECIFIC.value == "ANCESTRY_SPECIFIC"


@pytest.mark.parametrize("enum_cls", [ProvenanceScope, ConsentScope, PopulationScope])
def test_enum_value_lookup_roundtrip_and_rejects_unknown(enum_cls):
    for member in enum_cls:
        assert enum_cls(member.value) is member
    with pytest.raises(ValueError):
        enum_cls("NOT_A_REAL_SCOPE")


# ---------------------------------------------------------------------------
# GovernancePolicy defaults
# ---------------------------------------------------------------------------
def test_default_policy_is_permissive_public_research():
    policy = GovernancePolicy()
    assert policy.provenance_scope is ProvenanceScope.PUBLIC
    assert policy.consent_scope is ConsentScope.RESEARCH_ONLY
    assert policy.population_scope is PopulationScope.POPULATION
    assert policy.jurisdiction == "GLOBAL"
    assert policy.biosecurity_restricted is False
    assert policy.privacy_risk_score == 0.0


def test_policy_field_order_and_defaults():
    names = [f.name for f in fields(GovernancePolicy)]
    assert names == [
        "provenance_scope",
        "consent_scope",
        "population_scope",
        "jurisdiction",
        "biosecurity_restricted",
        "privacy_risk_score",
    ]
    defaults = {f.name: f.default for f in fields(GovernancePolicy)}
    assert defaults["provenance_scope"] is ProvenanceScope.PUBLIC
    assert defaults["consent_scope"] is ConsentScope.RESEARCH_ONLY
    assert defaults["population_scope"] is PopulationScope.POPULATION
    assert defaults["jurisdiction"] == "GLOBAL"
    assert defaults["biosecurity_restricted"] is False
    assert defaults["privacy_risk_score"] == 0.0


def test_policy_accepts_full_explicit_configuration():
    policy = GovernancePolicy(
        provenance_scope=ProvenanceScope.CONTROLLED,
        consent_scope=ConsentScope.CLINICAL_CARE,
        population_scope=PopulationScope.ANCESTRY_SPECIFIC,
        jurisdiction="EU-GDPR",
        biosecurity_restricted=True,
        privacy_risk_score=0.85,
    )
    assert policy.provenance_scope is ProvenanceScope.CONTROLLED
    assert policy.consent_scope is ConsentScope.CLINICAL_CARE
    assert policy.population_scope is PopulationScope.ANCESTRY_SPECIFIC
    assert policy.jurisdiction == "EU-GDPR"
    assert policy.biosecurity_restricted is True
    assert policy.privacy_risk_score == 0.85


def test_policy_accepts_positional_arguments_in_field_order():
    policy = GovernancePolicy(
        ProvenanceScope.CLINICAL,
        ConsentScope.POPULATION_GENOMICS,
        PopulationScope.COHORT,
        "US-HIPAA",
        False,
        0.25,
    )
    assert policy.provenance_scope is ProvenanceScope.CLINICAL
    assert policy.consent_scope is ConsentScope.POPULATION_GENOMICS
    assert policy.population_scope is PopulationScope.COHORT
    assert policy.jurisdiction == "US-HIPAA"
    assert policy.biosecurity_restricted is False
    assert policy.privacy_risk_score == 0.25


def test_policy_allows_null_jurisdiction():
    policy = GovernancePolicy(jurisdiction=None)
    assert policy.jurisdiction is None


# ---------------------------------------------------------------------------
# GovernancePolicy validation
# ---------------------------------------------------------------------------
@pytest.mark.parametrize("score", [0.0, 0.5, 1.0])
def test_privacy_risk_score_boundaries_are_inclusive(score):
    policy = GovernancePolicy(privacy_risk_score=score)
    assert policy.privacy_risk_score == score


@pytest.mark.parametrize("score", [-0.01, -1.0, 1.01, 2.0])
def test_privacy_risk_score_out_of_range_raises(score):
    with pytest.raises(ValueError, match=r"privacy_risk_score must be in range"):
        GovernancePolicy(privacy_risk_score=score)


def test_range_check_runs_before_coherence_check():
    with pytest.raises(ValueError, match=r"privacy_risk_score must be in range"):
        GovernancePolicy(
            provenance_scope=ProvenanceScope.PUBLIC,
            biosecurity_restricted=True,
            privacy_risk_score=1.5,
        )


def test_biosecurity_restricted_with_public_provenance_is_incoherent():
    with pytest.raises(ValueError, match="Biosecurity restricted data cannot have PUBLIC"):
        GovernancePolicy(
            provenance_scope=ProvenanceScope.PUBLIC,
            biosecurity_restricted=True,
        )


@pytest.mark.parametrize(
    "scope",
    [
        ProvenanceScope.CONTROLLED,
        ProvenanceScope.CLINICAL,
        ProvenanceScope.COMMERCIAL,
        ProvenanceScope.RESTRICTED,
    ],
)
def test_biosecurity_restricted_allowed_for_non_public_scopes(scope):
    policy = GovernancePolicy(provenance_scope=scope, biosecurity_restricted=True)
    assert policy.biosecurity_restricted is True
    assert policy.provenance_scope is scope


def test_public_provenance_without_biosecurity_is_valid():
    policy = GovernancePolicy(provenance_scope=ProvenanceScope.PUBLIC, biosecurity_restricted=False)
    assert policy.provenance_scope is ProvenanceScope.PUBLIC
    assert policy.biosecurity_restricted is False


# ---------------------------------------------------------------------------
# GovernancePolicy immutability / value semantics
# ---------------------------------------------------------------------------
def test_policy_is_frozen():
    policy = GovernancePolicy()
    with pytest.raises(FrozenInstanceError):
        policy.jurisdiction = "MARS"
    with pytest.raises(FrozenInstanceError):
        policy.privacy_risk_score = 0.9


def test_policy_is_hashable_and_value_equal():
    a = GovernancePolicy(provenance_scope=ProvenanceScope.CONTROLLED, privacy_risk_score=0.4)
    b = GovernancePolicy(provenance_scope=ProvenanceScope.CONTROLLED, privacy_risk_score=0.4)
    assert a == b
    assert hash(a) == hash(b)
    assert len({a, b}) == 1
    assert a != GovernancePolicy()


def test_policy_is_a_frozen_dataclass():
    assert dataclasses.is_dataclass(GovernancePolicy)
    assert GovernancePolicy.__dataclass_params__.frozen is True


# ---------------------------------------------------------------------------
# PolicyEnvelope
# ---------------------------------------------------------------------------
def test_envelope_wraps_artifact_with_default_policy():
    envelope = PolicyEnvelope(artifact={"gene": "BRCA1"})
    assert envelope.artifact == {"gene": "BRCA1"}
    assert isinstance(envelope.policy, GovernancePolicy)
    assert envelope.policy == GovernancePolicy()
    assert envelope.policy.provenance_scope is ProvenanceScope.PUBLIC


def test_envelope_policy_default_factory_creates_independent_instances():
    first = PolicyEnvelope(artifact="a")
    second = PolicyEnvelope(artifact="b")
    assert first.policy is not second.policy
    assert first.policy == second.policy


def test_envelope_accepts_explicit_policy():
    policy = GovernancePolicy(
        provenance_scope=ProvenanceScope.RESTRICTED,
        consent_scope=ConsentScope.UNKNOWN,
        population_scope=PopulationScope.INDIVIDUAL,
        jurisdiction="NONE",
        biosecurity_restricted=True,
        privacy_risk_score=1.0,
    )
    envelope = PolicyEnvelope(artifact="claim-42", policy=policy)
    assert envelope.policy is policy
    assert envelope.policy.provenance_scope is ProvenanceScope.RESTRICTED
    assert envelope.policy.privacy_risk_score == 1.0


def test_envelope_does_not_mutate_wrapped_artifact():
    payload = {"sequence": "ACGT", "locus": "TP53"}
    snapshot = dict(payload)
    envelope = PolicyEnvelope(
        artifact=payload,
        policy=GovernancePolicy(provenance_scope=ProvenanceScope.CONTROLLED),
    )
    assert payload == snapshot
    assert envelope.artifact is payload
    assert envelope.artifact["locus"] == "TP53"


def test_envelope_is_frozen():
    envelope = PolicyEnvelope(artifact="x")
    with pytest.raises(FrozenInstanceError):
        envelope.artifact = "y"
    with pytest.raises(FrozenInstanceError):
        envelope.policy = GovernancePolicy()


def test_envelope_value_equality_and_hashability():
    policy = GovernancePolicy(provenance_scope=ProvenanceScope.CLINICAL)
    a = PolicyEnvelope(artifact="claim", policy=policy)
    b = PolicyEnvelope(artifact="claim", policy=policy)
    assert a == b
    assert hash(a) == hash(b)
    assert a != PolicyEnvelope(artifact="other", policy=policy)


def test_envelope_supports_unhashable_artifacts():
    envelope = PolicyEnvelope(artifact=[1, 2, 3])
    assert envelope.artifact == [1, 2, 3]
    assert isinstance(envelope.policy, GovernancePolicy)


def test_envelope_requires_artifact_positionally():
    with pytest.raises(TypeError):
        PolicyEnvelope()


def test_envelope_validates_policy_on_construction():
    with pytest.raises(ValueError, match="privacy_risk_score must be in range"):
        PolicyEnvelope(artifact="x", policy=GovernancePolicy(privacy_risk_score=3.0))


# ---------------------------------------------------------------------------
# Orthogonality: policy layer does not touch scientific evidence
# ---------------------------------------------------------------------------
def test_policy_layer_exposes_no_epistemological_fields():
    names = {f.name for f in fields(GovernancePolicy)}
    assert names.isdisjoint({"evidence_contract", "causal_validity", "contradiction_state"})
    envelope_names = {f.name for f in fields(PolicyEnvelope)}
    assert envelope_names == {"artifact", "policy"}


def test_module_exports_expected_public_names():
    for name in (
        "ProvenanceScope",
        "ConsentScope",
        "PopulationScope",
        "GovernancePolicy",
        "PolicyEnvelope",
    ):
        assert hasattr(policy_mod, name)
