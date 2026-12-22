"""Feedback loop for retrieval quality improvement.

Tracks retrieval outcomes and learns to improve future retrievals.
Provides:
- Success/failure tracking per query type
- Quality scoring for retrieved evidence
- Adaptive retrieval strategies based on feedback
"""

from __future__ import annotations

import inspect
import json
import logging
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

logger = logging.getLogger(__name__)


@dataclass
class RetrievalFeedback:
    """Feedback record for a retrieval operation."""

    query: str
    query_type: str  # "entity", "literature", "reasoning", "objective"
    target_entity: str | None = None

    # Outcome
    success: bool = True
    confidence_score: float = 0.0
    user_rating: int | None = None  # 1-5 scale

    # Retrieved data quality
    results_count: int = 0
    relevance_scores: list[float] = field(default_factory=list)

    # Timing
    retrieval_time_ms: float = 0.0
    timestamp: str = field(default_factory=lambda: datetime.now().isoformat())

    # Context
    iteration: int = 0  # Reasoning loop iteration
    final_objective_achieved: bool | None = None

    def quality_score(self) -> float:
        """Calculate overall quality score from feedback."""
        if self.user_rating:
            return self.user_rating / 5.0

        if self.relevance_scores:
            avg_relevance = sum(self.relevance_scores) / len(self.relevance_scores)
            return avg_relevance * self.confidence_score

        return self.confidence_score


class FeedbackStore:
    """Store and analyze retrieval feedback for learning.

    Persistent storage of feedback with analytics for
    improving retrieval strategies.
    """

    def __init__(self, storage_path: str = "./gfl_feedback.jsonl"):
        self.storage_path = Path(storage_path)
        self._feedback_cache: list[RetrievalFeedback] = []
        self._load_existing()

    def _load_existing(self) -> None:
        """Load existing feedback from disk."""
        if not self.storage_path.exists():
            return

        try:
            with open(self.storage_path, encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        data = json.loads(line)
                        feedback = RetrievalFeedback(**data)
                        self._feedback_cache.append(feedback)
                    except Exception:
                        continue
            logger.info(f"Loaded {len(self._feedback_cache)} feedback records")
        except Exception as e:
            logger.warning(f"Failed to load feedback: {e}")

    def record(self, feedback: RetrievalFeedback) -> bool:
        """Record new feedback."""
        self._feedback_cache.append(feedback)

        try:
            # Append to file
            with open(self.storage_path, "a", encoding="utf-8") as f:
                f.write(json.dumps(feedback.__dict__, default=str) + "\n")
            return True
        except Exception as e:
            logger.error(f"Failed to record feedback: {e}")
            return False

    def get_stats(self, query_type: str | None = None) -> dict[str, Any]:
        """Get statistics for feedback records."""
        records = self._feedback_cache
        if query_type:
            records = [r for r in records if r.query_type == query_type]

        if not records:
            return {"count": 0}

        success_rate = sum(1 for r in records if r.success) / len(records)
        avg_confidence = sum(r.confidence_score for r in records) / len(records)
        avg_quality = sum(r.quality_score() for r in records) / len(records)
        avg_time = sum(r.retrieval_time_ms for r in records) / len(records)

        return {
            "count": len(records),
            "success_rate": success_rate,
            "avg_confidence": avg_confidence,
            "avg_quality": avg_quality,
            "avg_retrieval_time_ms": avg_time,
        }

    def get_entity_stats(self, entity_id: str) -> dict[str, Any]:
        """Get feedback statistics for a specific entity."""
        records = [r for r in self._feedback_cache if r.target_entity == entity_id.upper()]

        if not records:
            return {"entity": entity_id, "count": 0}

        return {
            "entity": entity_id,
            "count": len(records),
            "stats": self.get_stats(),
            "last_success": any(r.success for r in records[-5:]),
        }

    def suggest_improvements(self, query: str, query_type: str) -> list[str]:
        """Suggest improvements based on similar past queries."""
        suggestions = []

        # Find similar past queries
        similar = [
            r for r in self._feedback_cache if r.query_type == query_type and self._similarity(r.query, query) > 0.7
        ]

        if not similar:
            return suggestions

        # Analyze failures
        failures = [r for r in similar if not r.success]
        if len(failures) > len(similar) * 0.3:
            suggestions.append("High failure rate detected - consider alternative query formulation")

        # Check timing
        avg_time = sum(r.retrieval_time_ms for r in similar) / len(similar)
        if avg_time > 5000:  # > 5 seconds
            suggestions.append("Slow retrieval times - consider caching or prefetching")

        # Check confidence
        avg_conf = sum(r.confidence_score for r in similar) / len(similar)
        if avg_conf < 0.5:
            suggestions.append("Low confidence scores - verify data sources or query specificity")

        return suggestions

    def _similarity(self, a: str, b: str) -> float:
        """Term-frequency cosine similarity between two queries.

        Uses scipy's sparse cosine distance when scipy is installed; falls back
        to a set-overlap ratio otherwise (both are real measurements, never
        synthesized values).
        """
        words_a = a.lower().split()
        words_b = b.lower().split()
        if not words_a or not words_b:
            return 0.0

        try:
            from scipy.sparse import csr_matrix
            from scipy.spatial.distance import cosine
        except Exception:  # pragma: no cover - optional dependency
            logger.debug("scipy unavailable; using set-overlap similarity fallback")
            set_a, set_b = set(words_a), set(words_b)
            return len(set_a & set_b) / max(len(set_a), len(set_b))

        vocab = {token: idx for idx, token in enumerate(sorted(set(words_a) | set(words_b)))}

        def _term_vector(words: list[str]):
            cols = [vocab[t] for t in words]
            data = [1.0] * len(cols)
            rows = [0] * len(cols)
            return csr_matrix((data, (rows, cols)), shape=(1, len(vocab)))

        try:
            distance = cosine(_term_vector(words_a), _term_vector(words_b))
        except Exception as e:  # pragma: no cover - degenerate vectors
            logger.debug(f"scipy cosine similarity failed ({e}); using set-overlap fallback")
            set_a, set_b = set(words_a), set(words_b)
            return len(set_a & set_b) / max(len(set_a), len(set_b))

        return float(max(0.0, min(1.0, 1.0 - distance)))

    def get_best_practices(self) -> dict[str, list[str]]:
        """Extract best practices from successful retrievals."""
        best_practices = {}

        for query_type in ["entity", "literature", "reasoning", "objective"]:
            records = [r for r in self._feedback_cache if r.query_type == query_type]
            successful = [r for r in records if r.success and r.confidence_score > 0.7]

            if not successful:
                continue

            # Extract common patterns
            avg_results = sum(r.results_count for r in successful) / len(successful)
            avg_time = sum(r.retrieval_time_ms for r in successful) / len(successful)

            practices = [
                f"Optimal results count: {avg_results:.1f}",
                f"Target retrieval time: {avg_time:.0f}ms",
            ]

            if len(successful) > 10:
                practices.append(f"High reliability ({len(successful)} successful retrievals)")

            best_practices[query_type] = practices

        return best_practices


class AdaptiveRetriever:
    """Retriever that adapts based on feedback."""

    def __init__(self, base_retriever: Any, feedback_store: FeedbackStore):
        self.base = base_retriever
        self.feedback = feedback_store
        self._strategy_cache: dict[str, str] = {}

    async def retrieve_with_adaptation(self, query: str, query_type: str, **kwargs) -> tuple[Any, RetrievalFeedback]:
        """Retrieve with automatic strategy adaptation."""
        import time

        start = time.time()

        # Check for suggested improvements
        suggestions = self.feedback.suggest_improvements(query, query_type)

        # Adapt strategy based on feedback
        if "alternative query formulation" in str(suggestions):
            query = self._reformulate_query(query)

        # Execute retrieval
        result = await self._execute_retrieval(query, query_type, **kwargs)

        elapsed = (time.time() - start) * 1000

        # Create feedback record
        feedback = RetrievalFeedback(
            query=query,
            query_type=query_type,
            success=result is not None,
            retrieval_time_ms=elapsed,
        )

        # Record feedback
        self.feedback.record(feedback)

        return result, feedback

    async def _execute_retrieval(self, query: str, query_type: str, **kwargs) -> Any:
        """Execute the actual retrieval against the wrapped base retriever.

        Supports async/sync callables and objects exposing a retrieval method
        (``aretrieve``/``retrieve``/``search``/``query``/``run``/``__call__``).
        Fails closed with ``RuntimeError`` when no usable retriever interface
        exists instead of returning a fabricated result.
        """
        retriever = self.base
        if retriever is None:
            raise RuntimeError(
                "AdaptiveRetriever requires a base retriever; got None. "
                "Provide a callable or an object exposing retrieve/search/query."
            )

        method: Any = None
        for name in ("aretrieve", "retrieve", "search", "query", "run", "__call__"):
            candidate = getattr(retriever, name, None)
            if callable(candidate):
                method = candidate
                break

        if method is None:
            raise RuntimeError(
                f"Base retriever {type(retriever).__name__} exposes no callable retrieval "
                "interface (expected aretrieve/retrieve/search/query/run/__call__)."
            )

        call_kwargs = dict(kwargs)
        positional = True
        try:
            params = list(inspect.signature(method).parameters.values())
            accepts_var_kwargs = any(
                p.kind is inspect.Parameter.VAR_KEYWORD for p in params
            )
            if accepts_var_kwargs or any(p.name == "query_type" for p in params):
                call_kwargs.setdefault("query_type", query_type)
            if params and (
                params[0].kind in (inspect.Parameter.KEYWORD_ONLY, inspect.Parameter.VAR_KEYWORD)
                or (params[0].name != "query" and any(p.name == "query" for p in params))
            ):
                positional = False
        except (TypeError, ValueError):
            # Signature introspection unsupported (e.g. builtins): call positionally.
            pass

        if positional:
            result = method(query, **call_kwargs)
        else:
            result = method(query=query, **call_kwargs)

        if inspect.isawaitable(result):
            result = await result

        return result

    def _reformulate_query(self, query: str) -> str:
        """Reformulate query based on learned patterns.

        Appends terms that co-occur with high-confidence, successful retrievals
        of similar queries. Returns the query unchanged when the feedback store
        holds no supporting evidence.
        """
        records = getattr(self.feedback, "_feedback_cache", None) or []
        if not records:
            return query

        query_tokens = set(query.lower().split())
        learned_terms: list[str] = []

        for record in records:
            if not record.success or record.confidence_score <= 0.7:
                continue
            if self.feedback._similarity(record.query, query) <= 0.7:
                continue
            for term in record.query.lower().split():
                if term not in query_tokens and term not in learned_terms:
                    learned_terms.append(term)

        if not learned_terms:
            return query

        return query + " " + " ".join(learned_terms[:3])
