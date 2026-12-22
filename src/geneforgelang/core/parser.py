import hashlib
import json
import logging
import re
from typing import Any, Optional

import yaml

from geneforgelang.core.performance import cached, get_monitor

logger = logging.getLogger(__name__)

_CALL_PREDICATE_ITEM_RE = re.compile(r"^(\s*-\s+)([a-zA-Z_][a-zA-Z0-9_]*\([^()\n]*:[^()\n]*\))(\s*(?:#.*)?)$")


def _quote_call_style_predicates(gfl_string: str) -> str:
    """Quote YAML list items using call-style predicates (e.g. ``- expression_is(gene: "FXN")``)."""
    lines = gfl_string.splitlines()
    out: list[str] = []
    for line in lines:
        match = _CALL_PREDICATE_ITEM_RE.match(line)
        if match:
            prefix, expr, suffix = match.groups()
            out.append(f"{prefix}{json.dumps(expr)}{suffix}")
        else:
            out.append(line)
    return "\n".join(out) + ("\n" if gfl_string.endswith("\n") else "")


@cached(cache_name="ast_parse", ttl=300.0, max_size=100)
def parse_gfl(gfl_string: str) -> Optional[dict[str, Any]]:
    """
    Parses a GFL string (in YAML format) into a Python dictionary.

    This function is cached for performance - identical GFL strings
    will return cached results for up to 5 minutes.

    Args:
        gfl_string: The GFL source code as a string.

    Returns:
        Parsed AST as a dictionary, or None if parsing fails.

    Raises:
        yaml.YAMLError: If YAML parsing fails (invalid syntax, indentation, etc.)
    """
    with get_monitor().time_operation("gfl_parse"):
        try:
            # Hash the input for cache key generation
            input_hash = hashlib.sha256(gfl_string.encode()).hexdigest()[:16]
            logger.debug(f"Parsing GFL content (hash: {input_hash})")

            # Reject empty documents
            if len(gfl_string) == 0:
                raise ValueError("Empty document is not valid GFL")

            data = yaml.safe_load(_quote_call_style_predicates(gfl_string))

            if data is None:
                logger.warning("GFL parsing resulted in None (empty document?)")

            return data

        except yaml.YAMLError as e:
            logger.error(f"Error parsing GFL YAML: {e}")
            raise

        except Exception as e:
            logger.error(f"Unexpected error during GFL parsing: {e}")
            raise


def parse_gfl_with_schema_imports(gfl_string: str, base_path: Optional[str] = None) -> Optional[dict[str, Any]]:
    """
    Parses a GFL string with schema import support.

    This function processes import_schemas directives before parsing the main content.

    Args:
        gfl_string: The GFL source code as a string.
        base_path: Base path for resolving relative schema file paths.

    Returns:
        Parsed AST as a dictionary, or None if parsing fails.
    """
    # First, we need to extract any import_schemas directives
    # Since we're working with YAML, we can parse it as a dictionary first
    try:
        data = yaml.safe_load(gfl_string)
        if not isinstance(data, dict):
            return data

        # Process import_schemas if present
        if "import_schemas" in data:
            # We'll handle schema imports in the validator, not the parser
            # The parser just needs to pass through the import_schemas directive
            pass

        return data

    except yaml.YAMLError as e:
        logger.error(f"Error parsing GFL YAML: {e}")
        return None
    except Exception as e:
        logger.error(f"Unexpected error during GFL parsing: {e}")
        return None
