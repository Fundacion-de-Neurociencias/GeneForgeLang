"""Feedback loop for retrieval quality improvement.

Tracks retrieval outcomes and learns to improve future retrievals.
Provides:
- Success/failure tracking per query type
- Quality scoring for retrieved evidence
- Adaptive retrieval strategies based on feedback

Similarity computations are performed with SciPy/NumPy.  If those
engines are unavailable a :class:`DependencyMissingError` is raised
instead of silently degrading to an ungrounded approximation.
"""

from __future__ import annotations

import asyncio
import inspect
import json
import logging
import re
import time
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Optional engine handling (fail closed, never fake)
# ---------------------------------------------------------------------------


class DependencyMissingError(RuntimeError):
    """Raised when a required optional scientific engine is unavailable."""


_SCIPY_ENGINES: Optional[tuple[Any, Any]] = None


def _require_scipy() -> tuple[Any, Any]:
    """Return ``(numpy, scipy.spatial.distance.cosine)`` or raise."""
    global _SCIPY_ENGINES
    if _SCIPY_ENGINES is not None:
        return _SCIPY_ENGINES
    try:
        import numpy as np
        from scipy.spatial.distance import cosine
    except ImportError as exc:  # pragma: no cover - environment dependent
        raise DependencyMissingError(
            "SciPy/NumPy are required for grounded feedback similarity "
            "analysis. Install them with `pip install scipy numpy`."
        ) from exc
    _SCIPY_ENGINES = (np, cosine)
    return _SCIPY_ENGINES


# ---------------------------------------------------------------------------
# Tunable thresholds (explicit, documented, not magic inline numbers)
# ---------------------------------------------------------------------------

_SIMILARITY_THRESHOLD = 0.7
_FAILURE_RATE_THRESHOLD = 0.3
_SLOW_RETRIEVAL_MS = 5000.0
_LOW_CONFIDENCE = 0.5
_HIGH_CONFIDENCE = 0.7
_RECENT_WINDOW = 5
_MAX_EXPANSION_TERMS = 3

_TOKEN_RE = re.compile(r"[a-z0-9]+")


def _tokenize(text: str) -> list[str]:
    return _TOKEN_RE.findall(text.lower())


# ---------------------------------------------------------------------------
# Feedback record
# ---------------------------------------------------------------------------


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


# ---------------------------------------------------------------------------
# Feedback store
# ---------------------------------------------------------------------------


class FeedbackStore:
    """Store and analyze retrieval feedback for learning.

    Persistent storage of feedback with analytics for
    improving retrieval strategies.
    """

    def __init__(self, storage_path: str = "./gfl_feedback.jsonl"):
        self.storage_path = Path(storage_path)
        self._feedback_cache: list[RetrievalFeedback] = []
        self._load_existing()

    # -- persistence --------------------------------------------------------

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

    # -- accessors ----------------------------------------------------------

    def records(self, query_type: str | None = None) -> list[RetrievalFeedback]:
        """Return cached records, optionally filtered by query type."""
        if query_type is None:
            return list(self._feedback_cache)
        return [r for r in self._feedback_cache if r.query_type == query_type]

    # -- statistics ---------------------------------------------------------

    @staticmethod
    def _stats_for(records: list[RetrievalFeedback]) -> dict[str, Any]:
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

    def get_stats(self, query_type: str | None = None) -> dict[str, Any]:
        """Get statistics for feedback records."""
        return self._stats_for(self.records(query_type))

    def get_entity_stats(self, entity_id: str) -> dict[str, Any]:
        """Get feedback statistics for a specific entity."""
        target = entity_id.upper()
        records = [r for r in self._feedback_cache if r.target_entity == target]

        if not records:
            return {"entity": entity_id, "count": 0}

        return {
            "entity": entity_id,
            "count": len(records),
            "stats": self._stats_for(records),
            "last_success": any(r.success for r in records[-_RECENT_WINDOW:]),
        }

    # -- learning -----------------------------------------------------------

    def suggest_improvements(self, query: str, query_type: str) -> list[str]:
        """Suggest improvements based on similar past queries."""
        suggestions = []

        # Find similar past queries
        similar = [
            r
            for r in self._feedback_cache
            if r.query_type == query_type and self._similarity(r.query, query) > _SIMILARITY_THRESHOLD
        ]

        if not similar:
            return suggestions

        # Analyze failures
        failures = [r for r in similar if not r.success]
        if len(failures) > len(similar) * _FAILURE_RATE_THRESHOLD:
            suggestions.append("High failure rate detected - consider alternative query formulation")

        # Check timing
        avg_time = sum(r.retrieval_time_ms for r in similar) / len(similar)
        if avg_time > _SLOW_RETRIEVAL_MS:
            suggestions.append("Slow retrieval times - consider caching or prefetching")

        # Check confidence
        avg_conf = sum(r.confidence_score for r in similar) / len(similar)
        if avg_conf < _LOW_CONFIDENCE:
            suggestions.append("Low confidence scores - verify data sources or query specificity")

        return suggestions

    def _similarity(self, a: str, b: str) -> float:
        """Cosine similarity over term-frequency vectors (SciPy/NumPy)."""
        tokens_a = _tokenize(a)
        tokens_b = _tokenize(b)
        if not tokens_a or not tokens_b:
            return 0.0

        np, cosine = _require_scipy()

        vocab = sorted(set(tokens_a) | set(tokens_b))
        index = {term: i for i, term in enumerate(vocab)}

        va = np.zeros(len(vocab), dtype=float)
        vb = np.zeros(len(vocab), dtype=float)
        for term in tokens_a:
            va[index[term]] += 1.0
        for term in tokens_b:
            vb[index[term]] += 1.0

        if not va.any() or not vb.any():
            return 0.0

        similarity = 1.0 - float(cosine(va, vb))
        return float(min(max(similarity, 0.0), 1.0))

    def get_best_practices(self) -> dict[str, list[str]]:
        """Extract best practices from successful retrievals."""
        best_practices: dict[str, list[str]] = {}

        query_types = sorted({r.query_type for r in self._feedback_cache})

        for query_type in query_types:
            records = [r for r in self._feedback_cache if r.query_type == query_type]
            successful = [r for r in records if r.success and r.confidence_score > _HIGH_CONFIDENCE]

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


# ---------------------------------------------------------------------------
# Adaptive retriever
# ---------------------------------------------------------------------------


class AdaptiveRetriever:
    """Retriever that adapts based on feedback.

    The wrapped ``base_retriever`` must expose a callable retrieval entry
    point (one of ``aretrieve``/``retrieve``/``search``/``query``/
    ``fetch``/``aget``/``get``, or the object itself).  If no usable
    interface is found a :class:`RuntimeError` is raised rather than
    returning fabricated results.
    """

    _ENTRY_POINTS = ("aretrieve", "retrieve", "search", "query", "fetch", "aget", "get")

    def __init__(self, base_retriever: Any, feedback_store: FeedbackStore):
        self.base = base_retriever
        self.feedback = feedback_store
        self._strategy_cache: dict[str, str] = {}

    async def retrieve_with_adaptation(self, query: str, query_type: str, **kwargs) -> tuple[Any, RetrievalFeedback]:
        """Retrieve with automatic strategy adaptation."""
        start = time.perf_counter()

        # Check for suggested improvements
        suggestions = self.feedback.suggest_improvements(query, query_type)

        # Adapt strategy based on feedback
        if "alternative query formulation" in str(suggestions):
            query = self._reformulate_query(query, query_type)

        # Execute retrieval
        result = await self._execute_retrieval(query, query_type, **kwargs)

        elapsed = (time.perf_counter() - start) * 1000.0

        relevance_scores = self._extract_relevance_scores(result)
        confidence = (sum(relevance_scores) / len(relevance_scores)) if relevance_scores else 0.0

        # Create feedback record
        feedback = RetrievalFeedback(
            query=query,
            query_type=query_type,
            target_entity=kwargs.get("target_entity"),
            success=result is not None,
            confidence_score=confidence,
            results_count=len(result) if isinstance(result, (list, tuple, set)) else (1 if result is not None else 0),
            relevance_scores=relevance_scores,
            retrieval_time_ms=elapsed,
        )

        # Record feedback
        self.feedback.record(feedback)

        return result, feedback

    # -- retrieval execution -------------------------------------------------

    def _resolve_entry_point(self):
        """Locate a real callable retrieval entry point on the base retriever."""
        for name in self._ENTRY_POINTS:
            attr = getattr(self.base, name, None)
            if callable(attr):
                return attr
        if callable(self.base):
            return self.base
        raise RuntimeError(
            f"base_retriever of type {type(self.base).__name__} exposes no callable "
            f"retrieval interface (expected one of {self._ENTRY_POINTS} or __call__)."
        )

    @staticmethod
    def _filter_kwargs(fn, kwargs: dict[str, Any]) -> dict[str, Any]:
        """Pass only kwargs the underlying callable actually accepts."""
        try:
            signature = inspect.signature(fn)
        except (TypeError, ValueError):
            return kwargs
        parameters = signature.parameters
        if any(p.kind is inspect.Parameter.VAR_KEYWORD for p in parameters.values()):
            return kwargs
        return {k: v for k, v in kwargs.items() if k in parameters}

    async def _execute_retrieval(self, query: str, query_type: str, **kwargs) -> Any:
        """Execute the actual retrieval against the wrapped retriever."""
        entry_point = self._resolve_entry_point()
        call_kwargs = self._filter_kwargs(entry_point, {"query": query, "query_type": query_type, **kwargs})

        result = entry_point(**call_kwargs)
        if inspect.isawaitable(result):
            result = await result
        return result

    # -- grounded query reformulation --------------------------------------

    @staticmethod
    def _extract_relevance_scores(result: Any) -> list[float]:
        """Extract per-result relevance scores when the retriever provides them."""
        if not isinstance(result, (list, tuple, set)):
            return []

        scores: list[float] = []
        for item in result:
            score: Any = None
            if isinstance(item, dict):
                for key in ("score", "relevance", "confidence", "similarity"):
                    if key in item:
                        score = item[key]
                        break
            else:
                for key in ("score", "relevance", "confidence", "similarity"):
                    if hasattr(item, key):
                        score = getattr(item, key)
                        break
            if isinstance(score, (int, float)) and not isinstance(score, bool):
                scores.append(float(score))
        return scores

    def _reformulate_query(self, query: str, query_type: str) -> str:
        """Reformulate query using terms empirically associated with success.

        Expansions are learned from high-quality successful retrievals of
        the same query type: terms that appear frequently in those queries
        but are missing from the current one are appended.  If no grounded
        evidence exists, the query is returned unchanged.
        """
        successful = [
            r
            for r in self.feedback.records(query_type)
            if r.success and r.confidence_score > _HIGH_CONFIDENCE
        ]
        if not successful:
            return query

        current_tokens = set(_tokenize(query))
        term_counts: Counter[str] = Counter()
        for record in successful:
            for term in set(_tokenize(record.query)):
                if term not in current_tokens:
                    term_counts[term] += 1

        if not term_counts:
            return query

        expansions = [term for term, _ in term_counts.most_common(_MAX_EXPANSION_TERMS)]
        return " ".join([query, *expansions])
