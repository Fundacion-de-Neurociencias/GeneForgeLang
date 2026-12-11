#!/usr/bin/env python3
"""Test script for GFL rule utilities."""

import os
import sys
from pathlib import Path

# Add the current directory to the path so we can import gfl
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from geneforgelang.utils.rules import default_rules


def test_default_rules():
    """Test that the default rules are correctly defined."""
    assert isinstance(default_rules, dict)
    assert "gene_editing" in default_rules
    assert "protein_design" in default_rules
    assert "optimization" in default_rules

def test_gene_editing_rule():
    """Test the gene editing rule details."""
    gene_editing = default_rules["gene_editing"]
    assert isinstance(gene_editing, dict)
    assert "efficiency" in gene_editing
    assert "off_target_risk" in gene_editing
    assert "confidence" in gene_editing

def test_protein_design_rule():
    """Test the protein design rule details."""
    protein_design = default_rules["protein_design"]
    assert isinstance(protein_design, dict)
    assert "stability" in protein_design
    assert "expression" in protein_design
    assert "confidence" in protein_design

def test_optimization_rule():
    """Test the optimization rule details."""
    optimization = default_rules["optimization"]
    assert isinstance(optimization, dict)
    assert "convergence" in optimization
    assert "improvement" in optimization
    assert "confidence" in optimization
