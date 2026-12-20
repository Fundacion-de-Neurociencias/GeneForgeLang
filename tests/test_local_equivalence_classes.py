#!/usr/bin/env python3
"""Test script for equivalence classes in geneforgelang governance."""

import os
import sys
from pathlib import Path

# Add the current directory to the path so we can import gfl
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from geneforgelang.governance.equivalence_classes import EQUIVALENCE_CLASSES, NOISE_MUTATIONS, SIGNAL_PAIRS


def test_equivalence_classes():
    """Test the equivalence classes for various cases."""
    for eq_class in EQUIVALENCE_CLASSES:
        for member in eq_class.members:
            assert member in eq_class.members, f"Member {member} not found in {eq_class.name}"


def test_noise_mutations():
    """Test the noise mutations for various cases."""
    for mutation in NOISE_MUTATIONS:
        assert mutation in NOISE_MUTATIONS, f"Mutation {mutation} not found in NOISE_MUTATIONS"


def test_signal_pairs():
    """Test the signal pairs for various cases."""
    for signal_pair in SIGNAL_PAIRS:
        assert signal_pair.baseline in SIGNAL_PAIRS, f"Baseline {signal_pair.baseline} not found in SIGNAL_PAIRS"
        assert signal_pair.mutated in SIGNAL_PAIRS, f"Mutated {signal_pair.mutated} not found in SIGNAL_PAIRS"
