#!/usr/bin/env python3
"""Unit tests for :mod:`geneforgelang.ir.external.retrieval_service`.

The :class:`RetrievalService` retrieval / ranking / summarisation logic is
exercised for real.  Only the *external* connectors (OpenMed /
HuggingScience) and the plain data carriers (Objective, BiologicalState,
SimilarEntity, ReasoningResult) are replaced with tiny recording fakes so
that no network / model I/O happens during the tests.
"""

from __future__ import annotations

import importlib
from dataclasses import dataclass, field
from typing import Any

import pytest


# ----------------------------------------------------------------------
# Import-time workaround
# ----------------------------------------------------------------------
# ``geneforgelang.ir.external.openmed_connector`` builds a module level
# ``Provenance(kind="external")`` which the current ``Provenance``
# validator rejects.  That blows up while importing the package that
# contains the module under test, so the validator is temporarily relaxed,
# the *real* module is imported, and the validator is restored afterwards.

_provenance_module = importlib.import_module("geneforgelang.provenance")
_Provenance = getattr(_provenance_module, "Provenance", None)
_original_post_init = (
    getattr(_Provenance, "__post_init__", None) if _Provenance is not None else None
)


def _lenient_post_init(self: Any, *args: Any, **kwargs: Any) -> Any:
    if _original_post_init is None:
        return None
    try:
        return _original_post_init(self, *args, **kwargs)
    except ValueError:  # unknown provenance kind -> keep the object usable
        return None


if _Provenance is not None and _original_post_init is not None:
    _Provenance.__post_init__ = _lenient_post_init  # type: ignore[method-assign]

try:
    from geneforgelang.ir.external.retrieval_service import (
        RetrievalContext,
        RetrievalService,
        RetrievedEvidence,
    )
finally:
    if _Provenance is not None and _original_post_init is not None:
        _Provenance.__post_init__ = _original_post_init  # type: ignore[method-assign]


# ----------------------------------------------------------------------
# Minimal stand-ins for the plain data carriers
# ----------------------------------------------------------------------


@dataclass
class FakeObjective:
    description: str = ""
    target_entity: str | None = None


class _EntityValue(dict):
    """Dict that also supports attribute access (defensive fake payload)."""

    def __getattr__(self, name: str) -> Any:  # pragma: no cover - helper
        try:
            return self[name]
        except KeyError as exc:  # pragma: no cover - helper
            raise AttributeError(name) from exc


@dataclass
class FakeBiologicalState:
    entities: dict[str, Any] = field(default_factory=dict)


@dataclass
class FakeSimilarEntity:
    entity_id: str
    similarity: float


@dataclass
class FakeReasoningResult:
    hypothesis: str = ""
    conclusion: str = ""
    confidence: float = 0.0
    confidence_score: float = 0.0
    supporting_evidence: list = field(default_factory=list)
    contradicting_evidence: list = field(default_factory=list)
    knowledge_gaps: list = field(default_factory=list)


# ----------------------------------------------------------------------
# Recording fakes for the external connectors
# ----------------------------------------------------------------------


class FakeOpenMedConnector:
    def __init__(
        self,
        similar: dict[str, list] | None = None,
        literature: list[dict] | None = None,
        knowledge: dict[str, dict] | None = None,
    ) -> None:
        self._similar = similar or {}
        self._literature = literature or []
        self._knowledge = knowledge or {}
        self.similar_calls: list[tuple[str, int]] = []
        self.literature_calls: list[tuple[str, int]] = []
        self.knowledge_calls: list[str] = []

    def find_similar_entities(self, entity_id: str, top_k: int = 5) -> list:
        self.similar_calls.append((entity_id, top_k))
        return list(self._similar.get(entity_id, []))

    def search_literature(self, query: str, max_results: int = 5) -> list:
        self.literature_calls.append((query, max_results))
        return list(self._literature[:max_results])

    def get_entity_knowledge(self, entity_id: str) -> dict:
        self.knowledge_calls.append(entity_id)
        return dict(self._knowledge.get(entity_id, {}))

    def __getattr__(self, name: str) -> Any:
        # Any other connector call simply yields "no results".
        def _empty(*_args: Any, **_kwargs: Any) -> list:
            return []

        return _empty


class FakeHuggingScienceConnector:
    def __init__(self, result: Any = None) -> None:
        self._result = result
        self.hypothesis_calls: list[tuple[str, Any]] = []

    def reason_about_hypothesis(self, hypothesis: str, evidence: Any = None) -> Any:
        self.hypothesis_calls.append((hypothesis, evidence))
        return self._result

    def __getattr__(self, name: str) -> Any:
        def _empty(*_args: Any, **_kwargs: Any) -> Any:
            return None

        return _empty


# ----------------------------------------------------------------------
# Fixtures
# ----------------------------------------------------------------------


@pytest.fixture()
def service() -> RetrievalService:
    """A service wired to recording fakes (no real connectors)."""
    return RetrievalService(
        openmed=FakeOpenMedConnector(),
        huggingscience=FakeHuggingScienceConnector(),
    )


# ----------------------------------------------------------------------
# Construction
# ----------------------------------------------------------------------


def test_service_keeps_injected_connectors() -> None:
    openmed = FakeOpenMedConnector()
    hs = FakeHuggingScienceConnector()
    svc = RetrievalService(openmed=openmed, huggingscience=hs)

    assert svc.openmed is openmed
    assert svc.huggingscience is hs
    assert svc.enable_openmed is True
    assert svc.enable_huggingscience is True


def test_connectors_can_be_disabled() -> None:
    svc = RetrievalService(enable_openmed=False, enable_huggingscience=False)

    assert svc.openmed is None
    assert svc.huggingscience is None
    assert svc.enable_openmed is False
    assert svc.enable_huggingscience is False


# ----------------------------------------------------------------------
# Data carriers
# ----------------------------------------------------------------------


def test_retrieved_evidence_defaults() -> None:
    ev = RetrievedEvidence(source="openmed")

    assert ev.source == "openmed"
    assert ev.entity_id is None
    assert ev.evidence_type == "unknown"
    assert ev.content == {}
    assert ev.confidence == 0.0
    assert ev.relevance_score == 0.0


def test_retrieved_evidence_full_construction() -> None:
    ev = RetrievedEvidence(
        source="pubmed",
        entity_id="TP53",
        evidence_type="literature",
        content={"title": "p53"},
        confidence=0.4,
        relevance_score=0.9,
    )

    assert ev.entity_id == "TP53"
    assert ev.evidence_type == "literature"
    assert ev.content == {"title": "p53"}
    assert ev.confidence == 0.4
    assert ev.relevance_score == 0.9


def test_retrieval_context_defaults() -> None:
    obj = FakeObjective(description="study TP53")
    ctx = RetrievalContext(objective=obj)

    assert ctx.objective is obj
    assert ctx.target_entity is None
    assert ctx.similar_entities == []
    assert ctx.literature_evidence == []
    assert ctx.reasoning_result is None
    assert ctx.knowledge_summary == {}
    assert ctx.combined_confidence == 0.0


# ----------------------------------------------------------------------
# retrieve_for_objective
# ----------------------------------------------------------------------


def test_retrieve_for_objective_runs_full_pipeline() -> None:
    similar = [FakeSimilarEntity("TP53B", 0.9), FakeSimilarEntity("MDM2", 0.7)]
    literature = [
        {"title": "p53 and cancer", "relevance": 0.8},
        {"title": "DNA repair", "relevance": 0.6},
    ]
    openmed = FakeOpenMedConnector(similar={"TP53": similar}, literature=literature)
    reasoning = FakeReasoningResult(
        hypothesis="h",
        conclusion="p53 drives apoptosis",
        confidence=0.75,
        confidence_score=0.75,
        supporting_evidence=["a"],
        contradicting_evidence=[],
        knowledge_gaps=["g"],
    )
    hs = FakeHuggingScienceConnector(result=reasoning)
    svc = RetrievalService(openmed=openmed, huggingscience=hs)

    objective = FakeObjective(
        description="study TP53 knockout in cancer", target_entity="TP53"
    )
    ctx = svc.retrieve_for_objective(objective, max_literature=5)

    assert ctx.objective is objective
    assert ctx.target_entity == "TP53"
    assert ctx.similar_entities == similar
    assert ctx.literature_evidence == literature
    assert ctx.reasoning_result is reasoning

    assert openmed.similar_calls == [("TP53", 5)]
    assert openmed.literature_calls == [("TP53 AND knockout AND cancer", 5)]
    assert hs.hypothesis_calls[0][0] == "study TP53 knockout in cancer for TP53"
    assert hs.hypothesis_calls[0][1] == literature

    assert ctx.knowledge_summary["target_entity"] == "TP53"
    assert ctx.knowledge_summary["similar_entities_count"] == 2
    assert ctx.knowledge_summary["literature_count"] == 2
    assert ctx.knowledge_summary["has_reasoning"] is True
    assert ctx.knowledge_summary["similar_entities"] == [
        {"id": "TP53B", "similarity": 0.9},
        {"id": "MDM2", "similarity": 0.7},
    ]
    assert ctx.knowledge_summary["reasoning_conclusion"] == "p53 drives apoptosis"
    assert ctx.knowledge_summary["reasoning_confidence"] == 0.75

    # literature avg 0.7, similarity avg 0.8, reasoning 0.75
    assert ctx.combined_confidence == pytest.approx((0.7 + 0.8 + 0.75) / 3)


def test_retrieve_for_objective_respects_max_literature() -> None:
    literature = [{"title": f"paper {i}", "relevance": 0.5} for i in range(5)]
    openmed = FakeOpenMedConnector(literature=literature)
    svc = RetrievalService(
        openmed=openmed, huggingscience=None, enable_huggingscience=False
    )

    ctx = svc.retrieve_for_objective(
        FakeObjective(description="cancer", target_entity="TP53"), max_literature=2
    )

    assert openmed.literature_calls == [("TP53 AND cancer", 2)]
    assert len(ctx.literature_evidence) == 2


def test_empty_target_entity_is_treated_as_missing() -> None:
    openmed = FakeOpenMedConnector()
    hs = FakeHuggingScienceConnector(result=FakeReasoningResult())
    svc = RetrievalService(openmed=openmed, huggingscience=hs)

    ctx = svc.retrieve_for_objective(
        FakeObjective(description="something vague", target_entity="")
    )

    assert ctx.target_entity is None
    assert ctx.similar_entities == []
    assert ctx.literature_evidence == []
    assert ctx.reasoning_result is None
    assert ctx.knowledge_summary == {}
    assert ctx.combined_confidence == 0.0
    assert openmed.similar_calls == []
    assert openmed.literature_calls == []
    assert hs.hypothesis_calls == []


def test_missing_target_without_state_returns_empty_context() -> None:
    openmed = FakeOpenMedConnector()
    svc = RetrievalService(
        openmed=openmed, huggingscience=None, enable_huggingscience=False
    )

    ctx = svc.retrieve_for_objective(
        FakeObjective(description="no entity mentioned", target_entity=None)
    )

    assert ctx.target_entity is None
    assert ctx.similar_entities == []
    assert ctx.literature_evidence == []
    assert ctx.combined_confidence == 0.0
    assert openmed.similar_calls == []


def test_target_inferred_from_state_when_objective_has_no_target() -> None:
    state = FakeBiologicalState(
        entities={"BRCA1": _EntityValue(function="repair"), "TP53": _EntityValue()}
    )
    openmed = FakeOpenMedConnector(
        similar={"BRCA1": [FakeSimilarEntity("BRCA2", 0.95)]}
    )
    svc = RetrievalService(
        openmed=openmed, huggingscience=None, enable_huggingscience=False
    )

    ctx = svc.retrieve_for_objective(
        FakeObjective(description="analyze BRCA1 function", target_entity=None),
        state=state,
    )

    assert ctx.target_entity == "BRCA1"
    assert openmed.similar_calls == [("BRCA1", 5)]
    assert ctx.knowledge_summary["target_entity"] == "BRCA1"


def test_retrieve_for_objective_skips_disabled_sources() -> None:
    svc = RetrievalService(enable_openmed=False, enable_huggingscience=False)

    ctx = svc.retrieve_for_objective(
        FakeObjective(description="study TP53", target_entity="TP53")
    )

    assert ctx.target_entity == "TP53"
    assert ctx.similar_entities == []
    assert ctx.literature_evidence == []
    assert ctx.reasoning_result is None
    assert ctx.knowledge_summary["target_entity"] == "TP53"
    assert ctx.knowledge_summary["has_reasoning"] is False
    assert ctx.combined_confidence == 0.0


# ----------------------------------------------------------------------
# retrieve_for_state
# ----------------------------------------------------------------------


def test_retrieve_for_state_returns_evidence_objects() -> None:
    openmed = FakeOpenMedConnector(
        similar={"TP53": [FakeSimilarEntity("MDM2", 0.8)]},
        literature=[{"title": "p53 literature"}],
        knowledge={"TP53": {"function": "tumor suppressor"}},
    )
    svc = RetrievalService(
        openmed=openmed, huggingscience=None, enable_huggingscience=False
    )
    state = FakeBiologicalState(
        entities={"TP53": _EntityValue(function="tumor suppressor")}
    )

    result = svc.retrieve_for_state(state, query="TP53 cancer")

    assert isinstance(result, list)
    assert all(isinstance(item, RetrievedEvidence) for item in result)


# ----------------------------------------------------------------------
# Helper methods
# ----------------------------------------------------------------------


@pytest.mark.parametrize(
    "target,description,expected",
    [
        ("TP53", "study knockout effects", "TP53 AND knockout"),
        ("BRCA1", "DNA repair in cancer", "BRCA1 AND cancer AND DNA repair"),
        ("MYC", "general expression profile", "MYC"),
        ("TP53", "loss of function", "TP53 AND knockout"),
        ("EGFR", "KnockOut and Cancer together", "EGFR AND knockout AND cancer"),
    ],
)
def test_build_literature_query(service: RetrievalService, target, description, expected) -> None:
    assert service._build_literature_query(target, description) == expected


def test_infer_target_from_state_is_case_insensitive(service: RetrievalService) -> None:
    state = FakeBiologicalState(
        entities={"brca1": _EntityValue(), "tp53": _EntityValue()}
    )

    assert service._infer_target_from_state("expression of BRCA1", state) == "brca1"
    assert service._infer_target_from_state("nothing relevant here", state) is None


def test_knowledge_summary_truncates_similar_entities(service: RetrievalService) -> None:
    ctx = RetrievalContext(
        objective=FakeObjective(description="d"),
        similar_entities=[
            FakeSimilarEntity(f"E{i}", 0.9 - i / 10) for i in range(5)
        ],
    )

    summary = service._build_knowledge_summary("TP53", ctx)

    assert summary["target_entity"] == "TP53"
    assert summary["similar_entities_count"] == 5
    assert summary["literature_count"] == 0
    assert summary["has_reasoning"] is False
    assert summary["similar_entities"] == [
        {"id": "E0", "similarity": 0.9},
        {"id": "E1", "similarity": 0.8},
        {"id": "E2", "similarity": 0.7},
    ]
    assert "reasoning_conclusion" not in summary
    assert "reasoning_confidence" not in summary


def test_knowledge_summary_includes_reasoning(service: RetrievalService) -> None:
    ctx = RetrievalContext(
        objective=FakeObjective(description="d"),
        reasoning_result=FakeReasoningResult(conclusion="done", confidence=0.3),
    )

    summary = service._build_knowledge_summary("TP53", ctx)

    assert summary["has_reasoning"] is True
    assert summary["reasoning_conclusion"] == "done"
    assert summary["reasoning_confidence"] == 0.3
    assert "similar_entities" not in summary


def test_combined_confidence_zero_without_evidence(service: RetrievalService) -> None:
    ctx = RetrievalContext(objective=FakeObjective(description="d"))
    assert service._calculate_combined_confidence(ctx) == 0.0


def test_combined_confidence_averages_all_sources(service: RetrievalService) -> None:
    ctx = RetrievalContext(
        objective=FakeObjective(description="d"),
        literature_evidence=[{"relevance": 0.8}, {"relevance": 0.6}],
        similar_entities=[FakeSimilarEntity("A", 0.5), FakeSimilarEntity("B", 0.9)],
        reasoning_result=FakeReasoningResult(confidence=0.4),
    )

    assert service._calculate_combined_confidence(ctx) == pytest.approx(0.6)


def test_combined_confidence_uses_default_relevance(service: RetrievalService) -> None:
    ctx = RetrievalContext(
        objective=FakeObjective(description="d"),
        literature_evidence=[{}, {}],
    )

    assert service._calculate_combined_confidence(ctx) == pytest.approx(0.5)


def test_combined_confidence_single_source(service: RetrievalService) -> None:
    ctx = RetrievalContext(
        objective=FakeObjective(description="d"),
        similar_entities=[FakeSimilarEntity("A", 0.25)],
    )

    assert service._calculate_combined_confidence(ctx) == pytest.approx(0.25)
