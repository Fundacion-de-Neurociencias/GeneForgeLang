#!/usr/bin/env python3
"""Test script for behavioral audit functions."""

import os
import sys
from pathlib import Path

# Add the current directory to the path so we can import gfl
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from geneforgelang.governance.behavioral.behavioral_audit import audit_ast
from geneforgelang.core.api import parse


def test_audit_ast():
    """Test the audit_ast function with a simple AST node."""
    # Define a simple AST node (example structure)
    ast_node = {
        "type": "FunctionDeclaration",
        "name": "exampleFunction",
        "parameters": [],
        "body": []
    }
    
    # Audit the AST node
    result = audit_ast(ast_node)
    
    # Assert that the result is a non-empty string (hash value)
    assert isinstance(result, str)
    assert len(result) > 0


def test_audit_ast_with_complex_ast():
    """Test the audit_ast function with a complex AST node."""
    # Define a more complex AST node
    ast_node = {
        "type": "Program",
        "body": [
            {
                "type": "FunctionDeclaration",
                "name": "main",
                "parameters": [],
                "body": [
                    {
                        "type": "ExpressionStatement",
                        "expression": {
                            "type": "CallExpression",
                            "callee": {
                                "type": "Identifier",
                                "name": "console.log"
                            },
                            "arguments": [
                                {
                                    "type": "Literal",
                                    "value": "Hello, World!"
                                }
                            ]
                        }
                    }
                ]
            }
        ]
    }
    
    # Audit the AST node
    result = audit_ast(ast_node)
    
    # Assert that the result is a non-empty string (hash value)
    assert isinstance(result, str)
    assert len(result) > 0


def test_audit_ast_with_empty_body():
    """Test the audit_ast function with an AST node having an empty body."""
    # Define an AST node with an empty body
    ast_node = {
        "type": "FunctionDeclaration",
        "name": "emptyFunction",
        "parameters": [],
        "body": []
    }
    
    # Audit the AST node
    result = audit_ast(ast_node)
    
    # Assert that the result is a non-empty string (hash value)
    assert isinstance(result, str)
    assert len(result) > 0


def test_audit_ast_with_invalid_ast():
    """Test the audit_ast function with an invalid AST node."""
    # Define an invalid AST node
    ast_node = {
        "type": "InvalidType",
        "name": "invalidFunction"
    }
    
    # Audit the AST node
    result = audit_ast(ast_node)
    
    # Assert that the result is a non-empty string (hash value)
    assert isinstance(result, str)
    assert len(result) > 0
