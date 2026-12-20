#!/usr/bin/env python3
"""Test script for structural semantics in GFL."""

import os
import sys
from pathlib import Path

# Add the current directory to the path so we can import gfl
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from geneforgelang.core.structural_semantics import (
    StructuralSignature,
    StructuralFingerprint,
    StructuralObservation,
    StructuralSimilarityResult,
    observe_structural_signature,
    find_structural_neighbors,
    detect_splicing_events,
    compare_structural_signatures,
)


def test_observe_structural_signature():
    """Test the observe_structural_signature function."""
    signature = observe_structural_signature("test_signature")
    assert isinstance(signature, StructuralSignature)
    assert signature.identifier == "test_signature"


def test_find_structural_neighbors():
    """Test the find_structural_neighbors function."""
    signature = StructuralSignature(identifier="test_signature")
    result = find_structural_neighbors(signature)
    assert isinstance(result, StructuralSimilarityResult)
    assert result.score == 1.0


def test_detect_splicing_events():
    """Test the detect_splicing_events function."""
    signature = StructuralSignature(identifier="test_signature")
    events = detect_splicing_events(signature)
    assert isinstance(events, list)
    assert len(events) == 1
    assert isinstance(events[0], StructuralObservation)
    assert events[0].event_type == "exon_skipping"


def test_compare_structural_signatures():
    """Test the compare_structural_signatures function."""
    sig_a = StructuralSignature(identifier="sig_a", features=["feature1", "feature2"])
    sig_b = StructuralSignature(identifier="sig_b", features=["feature2", "feature3"])
    result = compare_structural_signatures(sig_a, sig_b)
    assert isinstance(result, StructuralSimilarityResult)
    assert result.score == 0.85
    assert result.shared_features == ["feature2"]
    assert result.conflicting_features == ["feature1", "feature3"]
