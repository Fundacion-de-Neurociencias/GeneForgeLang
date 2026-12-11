#!/usr/bin/env python3
"""Test script for equivalence classes in geneforgelang."""

import os
import sys
from pathlib import Path

# Add the current directory to the path so we can import gfl
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from geneforgelang.governance.equivalence_classes import (
    EquivalenceClass,
    SignalPair,
    EQUIVALENCE_CLASSES,
    NOISE_MUTATIONS,
    SIGNAL_PAIRS,
)


def test_equivalence_class_creation():
    """Test the creation of an EquivalenceClass instance."""
    eq_class = EquivalenceClass(
        name="test_class",
        members=(
            "member1",
            {"key": "value"},
        ),
    )
    assert eq_class.name == "test_class"
    assert eq_class.members == ("member1", {"key": "value"})


def test_signal_pair_creation():
    """Test the creation of a SignalPair instance."""
    signal_pair = SignalPair(
        name="test_pair",
        baseline="baseline_example",
        mutated="mutated_example",
    )
    assert signal_pair.name == "test_pair"
    assert signal_pair.baseline == "baseline_example"
    assert signal_pair.mutated == "mutated_example"


def test_equivalence_classes():
    """Test the predefined EQUIVALENCE_CLASSES."""
    for eq_class in EQUIVALENCE_CLASSES:
        assert isinstance(eq_class, EquivalenceClass)
        assert isinstance(eq_class.name, str)
        assert isinstance(eq_class.members, tuple)


def test_noise_mutations():
    """Test the predefined NOISE_MUTATIONS."""
    for mutation in NOISE_MUTATIONS:
        assert isinstance(mutation, dict)


def test_signal_pairs():
    """Test the predefined SIGNAL_PAIRS."""
    for pair in SIGNAL_PAIRS:
        assert isinstance(pair, SignalPair)
        assert isinstance(pair.name, str)
        assert isinstance(pair.baseline, (str, dict))
        assert isinstance(pair.mutated, (str, dict))
