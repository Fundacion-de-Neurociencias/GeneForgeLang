#!/usr/bin/env python3
"""Test script for rules module in geneforgelang."""

import os
import sys
from pathlib import Path

# Add the current directory to the path so we can import gfl
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from geneforgelang.utils.rules import default_rules

def test_default_rules_structure():
    """Test the structure of the default_rules dictionary."""
    assert isinstance(default_rules, dict)
    assert "gene_editing" in default_rules
    assert "protein_design" in default_rules
    assert "optimization" in default_rules

def test_gene_editing_rules():
    """Test the rules for gene editing."""
    gene_editing_rules = default_rules["gene_editing"]
    assert isinstance(gene_editing_rules, dict)
    assert "efficiency" in gene_editing_rules
    assert "off_target_risk" in gene_editing_rules
    assert "confidence" in gene_editing_rules
    assert 0.0 <= gene_editing_rules["efficiency"] <= 1.0
    assert 0.0 <= gene_editing_rules["off_target_risk"] <= 1.0
    assert 0.0 <= gene_editing_rules["confidence"] <= 1.0

def test_protein_design_rules():
    """Test the rules for protein design."""
    protein_design_rules = default_rules["protein_design"]
    assert isinstance(protein_design_rules, dict)
    assert "stability" in protein_design_rules
    assert "expression" in protein_design_rules
    assert "confidence" in protein_design_rules
    assert 0.0 <= protein_design_rules["stability"] <= 1.0
    assert 0.0 <= protein_design_rules["expression"] <= 1.0
    assert 0.0 <= protein_design_rules["confidence"] <= 1.0

def test_optimization_rules():
    """Test the rules for optimization."""
    optimization_rules = default_rules["optimization"]
    assert isinstance(optimization_rules, dict)
    assert "convergence" in optimization_rules
    assert "improvement" in optimization_rules
    assert "confidence" in optimization_rules
    assert 0.0 <= optimization_rules["convergence"] <= 1.0
    assert 0.0 <= optimization_rules["improvement"] <= 1.0
    assert 0.0 <= optimization_rules["confidence"] <= 1.0
