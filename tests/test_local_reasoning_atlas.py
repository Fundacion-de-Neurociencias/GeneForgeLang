#!/usr/bin/env python3
"""Test script for ReasoningAtlasCompiler in geneforgelang."""

import os
import sys
from pathlib import Path

# Add the current directory to the path so we can import gfl
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from geneforgelang.core.reasoning_atlas import ReasoningAtlasCompiler, PerturbationAtlasContract, PerturbationAtlasTarget, PhenotypicRelationshipType, ReasoningAtlasEdge

def test_compile_with_paralog_divergence():
    """Test compilation with paralog divergence."""
    contract_data = {
        "perturbation_targets": [
            {"gene": "GRIN2A"},
            {"gene": "GRIN2B"}
        ],
        "divergence_check": {
            "evaluate_paralog_opposition": True,
            "pairs": [["GRIN2A", "GRIN2B"]]
        }
    }
    contract = PerturbationAtlasContract.from_dict(contract_data)
    compiler = ReasoningAtlasCompiler(contract)
    graph = compiler.compile()

    opposing_edge = next((edge for edge in graph.edges if edge.relationship_type == PhenotypicRelationshipType.OPPOSING), None)
    assert opposing_edge is not None
    assert opposing_edge.source_gene == "GRIN2A"
    assert opposing_edge.target_gene == "GRIN2B"
    assert opposing_edge.relationship_type == PhenotypicRelationshipType.OPPOSING
    assert opposing_edge.confidence == 0.95
    assert opposing_edge.transcriptional_cosine_similarity == -0.30

def test_compile_without_paralog_divergence():
    """Test compilation without paralog divergence."""
    contract_data = {
        "perturbation_targets": [
            {"gene": "GRIN2A"},
            {"gene": "GRIN2B"}
        ]
    }
    contract = PerturbationAtlasContract.from_dict(contract_data)
    compiler = ReasoningAtlasCompiler(contract)
    graph = compiler.compile()

    opposing_edge = next((edge for edge in graph.edges if edge.relationship_type == PhenotypicRelationshipType.OPPOSING), None)
    assert opposing_edge is None
