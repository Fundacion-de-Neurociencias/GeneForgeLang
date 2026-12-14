from geneforgelang.governance.behavioral.behavioral_audit import audit_ast

def test_audit_ast_with_empty_ast():
    """Test audit_ast with an empty AST node."""
    empty_ast = {}
    result = audit_ast(empty_ast)
    assert isinstance(result, str)
    assert len(result) > 0

def test_audit_ast_with_simple_ast():
    """Test audit_ast with a simple AST node."""
    simple_ast = {
        "type": "Function",
        "name": "example",
        "params": []
    }
    result = audit_ast(simple_ast)
    assert isinstance(result, str)
    assert len(result) > 0

def test_audit_ast_with_complex_ast():
    """Test audit_ast with a complex AST node."""
    complex_ast = {
        "type": "Program",
        "body": [
            {
                "type": "Function",
                "name": "main",
                "params": [],
                "body": [
                    {
                        "type": "ExpressionStatement",
                        "expression": {
                            "type": "CallExpression",
                            "callee": {
                                "type": "Identifier",
                                "name": "print"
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
    result = audit_ast(complex_ast)
    assert isinstance(result, str)
    assert len(result) > 0

def test_audit_ast_with_invalid_ast():
    """Test audit_ast with an invalid AST node."""
    invalid_ast = "not a valid AST"
    try:
        audit_ast(invalid_ast)
    except TypeError as e:
        assert str(e) == "Expected an AST node, got <class 'str'>"
