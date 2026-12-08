import pytest
from src.geneforgelang.governance.policy import (
    ProvenanceScope,
    ConsentScope,
    PopulationScope,
    GovernancePolicy,
    PolicyEnvelope,
)

def test_governance_policy_default_values():
    policy = GovernancePolicy()
    assert policy.provenance_scope == ProvenanceScope.PUBLIC
    assert policy.consent_scope == ConsentScope.RESEARCH_ONLY
    assert policy.population_scope == PopulationScope.POPULATION
    assert policy.jurisdiction == "GLOBAL"
    assert not policy.biosecurity_restricted
    assert policy.privacy_risk_score == 0.0

def test_governance_policy_custom_values():
    policy = GovernancePolicy(
        provenance_scope=ProvenanceScope.CONTROLLED,
        consent_scope=ConsentScope.CLINICAL_CARE,
        population_scope=PopulationScope.COHORT,
        jurisdiction="USA",
        biosecurity_restricted=True,
        privacy_risk_score=0.5
    )
    assert policy.provenance_scope == ProvenanceScope.CONTROLLED
    assert policy.consent_scope == ConsentScope.CLINICAL_CARE
    assert policy.population_scope == PopulationScope.COHORT
    assert policy.jurisdiction == "USA"
    assert policy.biosecurity_restricted
    assert policy.privacy_risk_score == 0.5

def test_governance_policy_invalid_privacy_risk_score():
    with pytest.raises(ValueError):
        GovernancePolicy(privacy_risk_score=-0.1)

def test_governance_policy_invalid_biosecurity_restricted_public_provenance():
    with pytest.raises(ValueError):
        GovernancePolicy(provenance_scope=ProvenanceScope.PUBLIC, biosecurity_restricted=True)

def test_policy_envelope_default_values():
    envelope = PolicyEnvelope(artifact="example_artifact")
    assert envelope.artifact == "example_artifact"
    assert isinstance(envelope.policy, GovernancePolicy)
    assert envelope.policy.provenance_scope == ProvenanceScope.PUBLIC
    assert envelope.policy.consent_scope == ConsentScope.RESEARCH_ONLY

def test_policy_envelope_custom_values():
    policy = GovernancePolicy(provenance_scope=ProvenanceScope.CONTROLLED)
    envelope = PolicyEnvelope(artifact="example_artifact", policy=policy)
    assert envelope.artifact == "example_artifact"
    assert envelope.policy.provenance_scope == ProvenanceScope.CONTROLLED
