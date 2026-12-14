#!/usr/bin/env python3
"""Test script for the GovernancePolicy and PolicyEnvelope classes."""

import pytest
from geneforgelang.governance.policy import GovernancePolicy, PolicyEnvelope, ProvenanceScope, ConsentScope, PopulationScope

def test_governance_policy_valid():
    """Test the creation of a valid GovernancePolicy instance."""
    policy = GovernancePolicy(
        provenance_scope=ProvenanceScope.PUBLIC,
        consent_scope=ConsentScope.RESEARCH_ONLY,
        population_scope=PopulationScope.POPULATION,
        jurisdiction="GLOBAL",
        biosecurity_restricted=False,
        privacy_risk_score=0.5
    )
    assert policy.provenance_scope == ProvenanceScope.PUBLIC
    assert policy.consent_scope == ConsentScope.RESEARCH_ONLY
    assert policy.population_scope == PopulationScope.POPULATION
    assert policy.jurisdiction == "GLOBAL"
    assert policy.biosecurity_restricted == False
    assert policy.privacy_risk_score == 0.5

def test_governance_policy_invalid_privacy_risk_score():
    """Test the creation of a GovernancePolicy instance with an invalid privacy risk score."""
    with pytest.raises(ValueError):
        GovernancePolicy(
            provenance_scope=ProvenanceScope.PUBLIC,
            consent_scope=ConsentScope.RESEARCH_ONLY,
            population_scope=PopulationScope.POPULATION,
            jurisdiction="GLOBAL",
            biosecurity_restricted=False,
            privacy_risk_score=1.5
        )

def test_governance_policy_invalid_biosecurity_restricted():
    """Test the creation of a GovernancePolicy instance with invalid biosecurity restrictions."""
    with pytest.raises(ValueError):
        GovernancePolicy(
            provenance_scope=ProvenanceScope.PUBLIC,
            consent_scope=ConsentScope.RESEARCH_ONLY,
            population_scope=PopulationScope.POPULATION,
            jurisdiction="GLOBAL",
            biosecurity_restricted=True,
            privacy_risk_score=0.5
        )

def test_policy_envelope_valid():
    """Test the creation of a valid PolicyEnvelope instance."""
    policy = GovernancePolicy()
    envelope = PolicyEnvelope(
        artifact="example_artifact",
        policy=policy
    )
    assert envelope.artifact == "example_artifact"
    assert envelope.policy == policy

def test_policy_envelope_default_policy():
    """Test the creation of a PolicyEnvelope instance with a default policy."""
    envelope = PolicyEnvelope(
        artifact="example_artifact"
    )
    assert envelope.artifact == "example_artifact"
    assert envelope.policy.provenance_scope == ProvenanceScope.PUBLIC
    assert envelope.policy.consent_scope == ConsentScope.RESEARCH_ONLY
    assert envelope.policy.population_scope == PopulationScope.POPULATION
    assert envelope.policy.jurisdiction == "GLOBAL"
    assert envelope.policy.biosecurity_restricted == False
    assert envelope.policy.privacy_risk_score == 0.0
