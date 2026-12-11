#!/usr/bin/env python3
"""Test script for HuggingScienceConnector in GFL IR."""

import pytest
from geneforgelang.ir.external.huggingscience_connector import (
    HuggingScienceConnector,
    ReasoningResult,
)

# Mock API token for testing
API_TOKEN = "test_api_token"

def test_reason_about_hypothesis():
    """Test the reason_about_hypothesis method."""
    connector = HuggingScienceConnector(api_token=API_TOKEN)
    
    # Test with a hypothesis containing TP53 knockout
    result_tp53 = connector.reason_about_hypothesis("TP53 knockout")
    assert isinstance(result_tp53, ReasoningResult)
    assert "disrupts apoptosis and cell cycle control" in result_tp53.conclusion
    assert result_tp53.confidence == 0.92

    # Test with a hypothesis containing Kras gain
    result_kras = connector.reason_about_hypothesis("KRAS gain")
    assert isinstance(result_kras, ReasoningResult)
    assert "increase oncogenic potential" in result_kras.conclusion
    assert result_kras.confidence == 0.70

    # Test with a hypothesis requiring validation
    result_unvalidated = connector.reason_about_hypothesis("unknown gene activation")
    assert isinstance(result_unvalidated, ReasoningResult)
    assert "requires experimental validation" in result_unvalidated.conclusion
    assert result_unvalidated.confidence == 0.50

def test_mock_reasoning():
    """Test the _mock_reasoning method."""
    connector = HuggingScienceConnector(api_token=API_TOKEN)
    
    # Test with a hypothesis containing TP53 knockout
    result_tp53 = connector._mock_reasoning("TP53 knockout", [])
    assert isinstance(result_tp53, ReasoningResult)
    assert "disrupts apoptosis and cell cycle control" in result_tp53.conclusion
    assert result_tp53.confidence == 0.92

    # Test with a hypothesis containing Kras gain
    result_kras = connector._mock_reasoning("KRAS gain", [])
    assert isinstance(result_kras, ReasoningResult)
    assert "increase oncogenic potential" in result_kras.conclusion
    assert result_kras.confidence == 0.70

    # Test with a hypothesis requiring validation
    result_unvalidated = connector._mock_reasoning("unknown gene activation", [])
    assert isinstance(result_unvalidated, ReasoningResult)
    assert "requires experimental validation" in result_unvalidated.conclusion
    assert result_unvalidated.confidence == 0.50
