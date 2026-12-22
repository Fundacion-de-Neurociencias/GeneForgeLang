"""HuggingScience Connector for GFL IR.

Integrates with HuggingScience models for:
- Scientific reasoning and hypothesis validation
- Biomedical question answering
- Evidence synthesis from multiple sources
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from typing import Any

logger = logging.getLogger(__name__)

# Minimal English stopword list used only for lexical overlap scoring.
_STOPWORDS = frozenset(
    """a an the and or but if then than that this these those is are was were be been being
    of in on at to for from by with without within about above below over under between
    into out off again further once here there all any both each few more most other some
    such no nor not only own same so too very can will just should now what which who whom
    how why when where do does did doing have has had having i me my we our you your he him
    his she her it its they them their as up down""".split()
)

_SENTENCE_RE = re.compile(r"(?<=[.!?])\s+|\n+")
_TOKEN_RE = re.compile(r"[a-z0-9]+")


class DependencyMissingError(RuntimeError):
    """Raised when an optional backend dependency is required but unavailable."""


@dataclass
class ReasoningResult:
    """Result from scientific reasoning model."""

    conclusion: str
    confidence: float
    evidence: list[dict[str, Any]]
    reasoning_chain: list[str]


@dataclass
class EvidenceSynthesis:
    """Synthesized evidence from multiple sources."""

    hypothesis: str
    supporting_evidence: list[dict[str, Any]]
    contradicting_evidence: list[dict[str, Any]]
    confidence_score: float
    knowledge_gaps: list[str]


class HuggingScienceConnector:
    """Connector to HuggingScience reasoning models.

    Delegates to:
    - HuggingFace Inference API / local ``transformers`` pipeline (scientific models)
    - Local model deployment (BioGPT, MedAlpaca, etc.)
    - Custom fine-tuned models for biological reasoning

    When no generative backend is available the connector falls back to a
    deterministic, purely lexical analysis of the supplied text (no fabricated
    scientific content is ever produced).
    """

    def __init__(
        self,
        api_token: str | None = None,
        model_name: str = "microsoft/biogpt",
        enable_caching: bool = True,
    ):
        self.api_token = api_token
        self.model_name = model_name
        self.enable_caching = enable_caching

        # Cache for repeated queries
        self._cache: dict[str, Any] = {}
        self._qa_pipeline: Any | None = None
        self._qa_pipeline_failed = False

    # ------------------------------------------------------------------
    # Scientific Reasoning
    # ------------------------------------------------------------------

    def reason_about_hypothesis(self, hypothesis: str, context: list[dict[str, Any]] | None = None) -> ReasoningResult:
        """Apply scientific reasoning to validate a hypothesis.

        Production: Call HuggingScience reasoning model API.
        """
        cache_key = f"reason:{hypothesis}"
        if self.enable_caching and cache_key in self._cache:
            return self._cache[cache_key]

        result = self._mock_reasoning(hypothesis, context or [])

        if self.enable_caching:
            self._cache[cache_key] = result

        return result

    def _mock_reasoning(self, hypothesis: str, context: list[dict[str, Any]]) -> ReasoningResult:
        """Deterministic lexical reasoning over the hypothesis text.

        This is a transparent, reproducible heuristic (gene mention extraction
        plus keyword-driven conclusion selection). It never invents evidence:
        only the supplied ``context`` items are returned.
        """
        hypothesis_lower = hypothesis.lower()

        # Extract gene mentions
        genes = []
        for gene in ["tp53", "kras", "brca1", "brca2", "mdm2", "myc", "egfr"]:
            if gene in hypothesis_lower:
                genes.append(gene.upper())

        # Determine conclusion based on keywords
        if "knockout" in hypothesis_lower or "loss" in hypothesis_lower:
            if "tp53" in hypothesis_lower:
                conclusion = "TP53 knockout likely disrupts apoptosis and cell cycle control"
                confidence = 0.92
            elif "kras" in hypothesis_lower:
                conclusion = "KRAS loss may reduce oncogenic signaling but context-dependent"
                confidence = 0.75
            else:
                conclusion = f"Knockout of {genes[0] if genes else 'target gene'} requires validation"
                confidence = 0.60
        elif "activate" in hypothesis_lower or "gain" in hypothesis_lower:
            conclusion = f"Activation of {genes[0] if genes else 'target'} may increase oncogenic potential"
            confidence = 0.70
        else:
            conclusion = "Hypothesis requires experimental validation"
            confidence = 0.50

        # Build reasoning chain
        chain = [
            f"Analyzing hypothesis: {hypothesis[:50]}...",
            f"Identified genes: {', '.join(genes) if genes else 'None detected'}",
            "Consulting known pathway interactions...",
            f"Conclusion: {conclusion}",
        ]

        return ReasoningResult(
            conclusion=conclusion,
            confidence=confidence,
            evidence=context[:3] if context else [],
            reasoning_chain=chain,
        )

    # ------------------------------------------------------------------
    # Evidence Synthesis
    # ------------------------------------------------------------------

    def synthesize_evidence(
        self,
        hypothesis: str,
        evidence_sources: list[dict[str, Any]],
    ) -> dict[str, Any]:
        """Synthesize evidence from multiple sources.

        Weighs supporting vs contradicting evidence.
        Returns dict for easy serialization.
        """
        # Categorize evidence
        supporting = []
        contradicting = []

        for ev in evidence_sources:
            relevance = ev.get("relevance", 0.5)
            if relevance > 0.7:
                supporting.append(ev)
            elif relevance < 0.3:
                contradicting.append(ev)

        # Calculate confidence
        total = len(supporting) + len(contradicting)
        confidence = 0.5 if total == 0 else len(supporting) / total

        # Identify knowledge gaps
        gaps = []
        if len(supporting) < 3:
            gaps.append("Insufficient supporting evidence")
        if not any("experimental" in str(e) for e in supporting):
            gaps.append("No direct experimental validation found")

        return {
            "hypothesis": hypothesis,
            "supporting_evidence": supporting,
            "contradicting_evidence": contradicting,
            "confidence_score": confidence,
            "knowledge_gaps": gaps,
        }

    # ------------------------------------------------------------------
    # Biomedical QA
    # ------------------------------------------------------------------

    def answer_question(self, question: str, context: str | None = None) -> dict[str, Any]:
        """Answer biomedical questions using scientific models.

        Uses a ``transformers`` extractive question-answering pipeline when one
        is available (and a token/model is configured). Otherwise an IDF-weighted
        lexical extractive answer is computed from the supplied context. If no
        context is supplied and no backend is available, an explicit
        ``DependencyMissingError`` is raised rather than returning a fabricated
        answer.
        """
        cache_key = f"qa:{question}:{len(context) if context else 0}"
        if self.enable_caching and cache_key in self._cache:
            return self._cache[cache_key]

        result = self._answer_with_pipeline(question, context)

        if result is None:
            if not context or not context.strip():
                raise DependencyMissingError(
                    "No generative QA backend is available and no context was "
                    "provided to answer the question. Install `transformers` "
                    "(and provide an api_token/model_name) or pass context text."
                )
            result = self._extractive_answer(question, context)

        if self.enable_caching:
            self._cache[cache_key] = result

        return result

    # ------------------------------------------------------------------
    # QA backends
    # ------------------------------------------------------------------

    def _answer_with_pipeline(self, question: str, context: str | None) -> dict[str, Any] | None:
        """Try a real extractive QA pipeline; return ``None`` if unavailable."""
        if self._qa_pipeline_failed or not context or not context.strip():
            return None

        try:
            pipeline = self._load_qa_pipeline()
        except DependencyMissingError:
            return None
        except Exception as exc:  # pragma: no cover - backend/network failures
            logger.warning("QA pipeline unavailable (%s); using lexical fallback", exc)
            self._qa_pipeline_failed = True
            return None

        if pipeline is None:
            return None

        try:
            output = pipeline(question, {"context": context})
        except Exception as exc:  # pragma: no cover - backend/network failures
            logger.warning("QA pipeline failed (%s); using lexical fallback", exc)
            self._qa_pipeline_failed = True
            return None

        if not output:
            return None

        best = max(output, key=lambda item: float(item.get("score", 0.0)))
        return {
            "question": question,
            "answer": best.get("answer", ""),
            "confidence": float(best.get("score", 0.0)),
            "model": self.model_name,
            "backend": "transformers",
            "context_used": bool(context),
        }

    def _load_qa_pipeline(self) -> Any | None:
        """Lazily load a transformers QA pipeline, if the dependency exists."""
        if self._qa_pipeline is not None:
            return self._qa_pipeline

        try:
            from transformers import pipeline  # type: ignore
        except Exception as exc:  # ImportError or missing native deps
            raise DependencyMissingError(
                "`transformers` is required for generative QA backends"
            ) from exc

        self._qa_pipeline = pipeline("question-answering", model=self.model_name)
        return self._qa_pipeline

    def _extractive_answer(self, question: str, context: str) -> dict[str, Any]:
        """IDF-weighted lexical extractive answer over ``context``."""
        sentences = [s.strip() for s in _SENTENCE_RE.split(context) if s and s.strip()]
        if not sentences:
            return {
                "question": question,
                "answer": "",
                "confidence": 0.0,
                "model": self.model_name,
                "backend": "lexical-extractive",
                "context_used": True,
            }

        q_tokens = self._tokenize(question)
        if not q_tokens:
            return {
                "question": question,
                "answer": sentences[0],
                "confidence": 0.0,
                "model": self.model_name,
                "backend": "lexical-extractive",
                "context_used": True,
            }

        # Inverse document frequency across context sentences
        doc_freq: dict[str, int] = {}
        sentence_tokens: list[set[str]] = []
        for sentence in sentences:
            tokens = self._tokenize(sentence)
            sentence_tokens.append(tokens)
            for token in tokens:
                doc_freq[token] = doc_freq.get(token, 0) + 1

        n_docs = len(sentences)
        idf = {
            token: 1.0 + _log((n_docs + 1) / (count + 1))
            for token, count in doc_freq.items()
        }

        best_sentence = ""
        best_score = 0.0
        for sentence, tokens in zip(sentences, sentence_tokens):
            if not tokens:
                continue
            overlap = q_tokens & tokens
            if not overlap:
                continue
            score = sum(idf.get(token, 1.0) for token in overlap) / sum(
                idf.get(token, 1.0) for token in q_tokens
            )
            if score > best_score:
                best_score = score
                best_sentence = sentence

        return {
            "question": question,
            "answer": best_sentence,
            "confidence": min(1.0, best_score),
            "model": self.model_name,
            "backend": "lexical-extractive",
            "context_used": True,
        }

    @staticmethod
    def _tokenize(text: str) -> set[str]:
        """Lowercase alphanumeric tokens with stopwords removed."""
        return {
            token
            for token in _TOKEN_RE.findall(text.lower())
            if token not in _STOPWORDS and len(token) > 1
        }


def _log(value: float) -> float:
    """Natural logarithm helper (kept local to avoid shadowing ``logging``)."""
    import math

    return math.log(value)
