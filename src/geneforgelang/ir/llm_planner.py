from __future__ import annotations

import ast
import json
import os
import urllib.error
import urllib.request
from abc import ABC, abstractmethod
from typing import Any

from geneforgelang.ir.instruction import Insert, Instruction, Substitute
from geneforgelang.ir.strategy import Constraint, Objective, Strategy


class DependencyMissingError(RuntimeError):
    """Raised when a real engine required for grounded computation is unavailable."""


def _scipy_namespace() -> dict[str, Any]:
    """Import the scientific engine used for numeric constraint grounding.

    Fails closed with :class:`DependencyMissingError` instead of substituting
    a hand-rolled approximation when scipy is not installed.
    """
    try:
        import scipy.special as special
        import scipy.stats as stats
    except ImportError as exc:  # pragma: no cover - environment dependent
        raise DependencyMissingError(
            "scipy is required to ground numeric strategy constraints; "
            "install it with `pip install scipy`."
        ) from exc
    return {"special": special, "stats": stats}


_SAFE_NODES: tuple[type[ast.AST], ...] = (
    ast.Expression,
    ast.BoolOp,
    ast.And,
    ast.Or,
    ast.UnaryOp,
    ast.Not,
    ast.UAdd,
    ast.USub,
    ast.BinOp,
    ast.Add,
    ast.Sub,
    ast.Mult,
    ast.Div,
    ast.FloorDiv,
    ast.Mod,
    ast.Pow,
    ast.Compare,
    ast.Eq,
    ast.NotEq,
    ast.Lt,
    ast.LtE,
    ast.Gt,
    ast.GtE,
    ast.Is,
    ast.IsNot,
    ast.In,
    ast.NotIn,
    ast.Call,
    ast.keyword,
    ast.Name,
    ast.Load,
    ast.Constant,
    ast.Attribute,
    ast.Subscript,
    ast.Slice,
    ast.Tuple,
    ast.List,
    ast.Dict,
)


def _assert_safe_expression(tree: ast.AST) -> None:
    """Reject anything that is not a pure comparison/arith expression."""
    for node in ast.walk(tree):
        if not isinstance(node, _SAFE_NODES):
            raise ValueError(f"Disallowed construct in constraint expression: {type(node).__name__}")
        if isinstance(node, ast.Name) and node.id.startswith("_"):
            raise ValueError(f"Disallowed name in constraint expression: {node.id!r}")
        if isinstance(node, ast.Attribute) and node.attr.startswith("_"):
            raise ValueError(f"Disallowed attribute in constraint expression: {node.attr!r}")


class ScipyConstraintEvaluator:
    """Evaluates strategy constraint expressions against measured values.

    Expressions are parsed into an AST and executed in a namespace that exposes
    the real scipy ``special``/``stats`` engines plus the caller-supplied
    measurements. No builtins and no dunder access are available.
    """

    def __init__(self, extra_namespace: dict[str, Any] | None = None):
        self._namespace: dict[str, Any] = _scipy_namespace()
        if extra_namespace:
            self._namespace.update(extra_namespace)

    def evaluate(self, expression: str, values: dict[str, Any] | None = None) -> bool:
        tree = ast.parse(expression, mode="eval")
        _assert_safe_expression(tree)
        namespace: dict[str, Any] = dict(self._namespace)
        namespace.update(values or {})
        result = eval(  # noqa: S307 - AST is whitelisted above, builtins stripped
            compile(tree, "<constraint>", "eval"),
            {"__builtins__": {}},
            namespace,
        )
        return bool(result)


class LLMBackend(ABC):
    @abstractmethod
    def generate(self, prompt: str, context: dict[str, Any] | None = None) -> dict[str, Any]:
        """Return a JSON-serialisable strategy description for ``prompt``.

        Implementations must return a mapping with ``objective``,
        ``constraints`` and ``steps`` keys, or raise :class:`RuntimeError`.
        """


class MockLLMBackend(LLMBackend):
    """Deterministic offline test double used by the unit tests.

    It performs no scientific computation and talks to no model; it only maps
    prompt keywords onto a canned strategy skeleton so the IR layer can be
    exercised without network access or credentials.
    """

    def generate(self, prompt: str, context: dict[str, Any] | None = None) -> dict[str, Any]:
        prompt_lower = prompt.lower()
        if "knockout" in prompt_lower and "tp53" in prompt_lower:
            return {
                "objective": {
                    "description": "Knockout TP53",
                    "target_entity": "TP53",
                    "desired_outcome": "loss_of_function",
                },
                "constraints": ["KRAS_mutation == True"],
                "steps": [
                    {
                        "op": "SUBSTITUTE",
                        "gene_id": "TP53",
                        "position": 100,
                        "ref": "A",
                        "alt": "T",
                    },
                ],
            }
        return {
            "objective": {
                "description": "Generic strategy",
                "target_entity": "",
                "desired_outcome": "",
            },
            "constraints": [],
            "steps": [],
        }


class OpenAICompatLLMBackend(LLMBackend):
    """Real backend that calls an OpenAI-compatible chat-completions endpoint.

    Uses the standard library HTTP stack, so no optional client package is
    required. Fails closed with :class:`DependencyMissingError` when no API
    key is configured, and with :class:`RuntimeError` on transport or
    malformed-response failures.
    """

    def __init__(
        self,
        model: str | None = None,
        api_key: str | None = None,
        base_url: str | None = None,
        timeout: float = 60.0,
    ):
        self.model = model or os.environ.get("GENEFORGE_LLM_MODEL", "gpt-4o-mini")
        self.api_key = api_key or os.environ.get("OPENAI_API_KEY") or os.environ.get("GENEFORGE_LLM_API_KEY")
        self.base_url = (
            base_url
            or os.environ.get("OPENAI_BASE_URL")
            or os.environ.get("GENEFORGE_LLM_BASE_URL")
            or "https://api.openai.com/v1"
        ).rstrip("/")
        self.timeout = float(timeout)
        if not self.api_key:
            raise DependencyMissingError(
                "No LLM credentials found: set OPENAI_API_KEY (or GENEFORGE_LLM_API_KEY) "
                "or pass an explicit backend to LLMPlanner."
            )

    def generate(self, prompt: str, context: dict[str, Any] | None = None) -> dict[str, Any]:
        system_prompt = (
            "You translate natural-language genome-engineering goals into JSON. "
            'Respond with an object having keys "objective" '
            '({"description", "target_entity", "desired_outcome"}), '
            '"constraints" (list of expression strings) and "steps" '
            '(list of {"op": "SUBSTITUTE"|"INSERT", ...} objects).'
        )
        messages: list[dict[str, Any]] = [{"role": "system", "content": system_prompt}]
        if context:
            messages.append(
                {
                    "role": "user",
                    "content": "Context JSON:\n" + json.dumps(context, sort_keys=True, default=str),
                }
            )
        messages.append({"role": "user", "content": prompt})

        payload = json.dumps(
            {"model": self.model, "messages": messages, "response_format": {"type": "json_object"}}
        ).encode("utf-8")
        request = urllib.request.Request(
            f"{self.base_url}/chat/completions",
            data=payload,
            headers={
                "Content-Type": "application/json",
                "Authorization": f"Bearer {self.api_key}",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                body = json.loads(response.read().decode("utf-8"))
        except urllib.error.URLError as exc:
            raise RuntimeError(f"LLM request to {self.base_url} failed: {exc}") from exc

        try:
            content = body["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as exc:
            raise RuntimeError(f"Malformed LLM response: {body!r}") from exc

        if isinstance(content, dict):
            parsed = content
        else:
            try:
                parsed = json.loads(content)
            except json.JSONDecodeError as exc:
                raise RuntimeError(f"LLM returned non-JSON content: {content!r}") from exc

        if not isinstance(parsed, dict):
            raise RuntimeError(f"LLM returned unexpected payload type: {type(parsed).__name__}")
        return parsed


class LLMPlanner:
    """Planner that turns a natural-language prompt into a typed GFL Strategy.

    The planner is backend-agnostic: swap the LLMBackend for a real model
    (OpenAI, local Llama, etc.) without touching the IR layer.
    """

    def __init__(self, backend: LLMBackend | None = None):
        self.backend = backend or MockLLMBackend()

    def generate_strategy(self, prompt: str, context: dict[str, Any] | None = None) -> Strategy:
        raw = self.backend.generate(prompt, context)
        obj = raw.get("objective", {})
        objective = Objective(
            description=obj.get("description", ""),
            target_entity=obj.get("target_entity", ""),
            desired_outcome=obj.get("desired_outcome", ""),
        )
        constraints = [Constraint(expression=c) for c in raw.get("constraints", [])]
        steps: list[Instruction] = []
        for step in raw.get("steps", []):
            op = step.get("op", "").upper()
            if op == "SUBSTITUTE":
                steps.append(
                    Substitute(
                        gene_id=step["gene_id"],
                        position=step["position"],
                        ref=step["ref"],
                        alt=step["alt"],
                    )
                )
            elif op == "INSERT":
                steps.append(
                    Insert(
                        gene_id=step["gene_id"],
                        position=step["position"],
                        sequence=step["sequence"],
                    )
                )
            else:
                raise ValueError(f"Unsupported step op: {op}")
        return Strategy(objective=objective, constraints=constraints, steps=steps)

    def validate_constraints(
        self,
        strategy: Strategy,
        values: dict[str, Any] | None = None,
        evaluator: ScipyConstraintEvaluator | None = None,
    ) -> list[str]:
        """Check every constraint of ``strategy`` against measured ``values``.

        Returns the list of human-readable failures (empty when all constraints
        hold). Raises :class:`DependencyMissingError` if scipy is unavailable.
        """
        evaluator = evaluator or ScipyConstraintEvaluator()
        failures: list[str] = []
        for constraint in strategy.constraints:
            try:
                satisfied = evaluator.evaluate(constraint.expression, values)
            except DependencyMissingError:
                raise
            except Exception as exc:  # malformed or ungroundable expression
                failures.append(f"{constraint.expression!r} could not be evaluated: {exc}")
                continue
            if not satisfied:
                failures.append(f"{constraint.expression!r} evaluated to False")
        return failures
