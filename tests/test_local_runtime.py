#!/usr/bin/env python3
"""Test script for the SemanticRuntime class in geneforgelang."""

import os
import sys
from pathlib import Path

# Add the current directory to the path so we can import gfl
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from geneforgelang.semantic.runtime import SemanticRuntime

def test_semantic_runtime_initialization():
    """Test the initialization of the SemanticRuntime class."""
    runtime = SemanticRuntime()
    assert isinstance(runtime.epistemic, Epistemic)
    assert isinstance(runtime.epistemic.belief_state, BeliefState)

def test_belief_state_initialization():
    """Test the initialization of the BeliefState class."""
    belief_state = BeliefState()
    assert isinstance(belief_state.statuses, dict)

def test_epistemic_initialization():
    """Test the initialization of the Epistemic class."""
    epistemic = Epistemic()
    assert isinstance(epistemic.belief_state, BeliefState)
