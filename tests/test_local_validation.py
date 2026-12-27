#!/usr/bin/env python3
"""Unit tests for :mod:`geneforgelang.utils.validation`.

The module under test exposes a single public class, ``ValidationPipeline``,
which wires together a model, a data loader, a label column and a feature
extractor and produces a classification report.

``sklearn`` is an optional third-party dependency that is not installed in
every environment.  When it is missing we install a *faithful, self-contained*
implementation of ``sklearn.metrics.classification_report`` (standard
precision / recall / f1 / support / accuracy / macro-avg / weighted-avg
semantics) so that the real pipeline logic can still be exercised end to end.
No part of the code under test is stubbed out.
"""

from __future__ import annotations

import os
import sys
import types
from typing import Any

import pandas as pd
import pytest


# --------------------------------------------------------------------------- #
# optional third-party dependency shim (only used when sklearn is absent)
# --------------------------------------------------------------------------- #
def _sorted_labels(values: Any) -> list[Any]:
    try:
        return sorted(values)
    except TypeError:  # mixed / unorderable label types
        return sorted(values, key=lambda v: (type(v).__name__, str(v)))


def _classification_report(
    y_true: Any,
    y_pred: Any,
    *,
    labels: Any = None,
    output_dict: bool = False,
    **_kwargs: Any,
) -> Any:
    """Minimal but faithful re-implementation of the sklearn report."""
    y_true_list = list(y_true)
    y_pred_list = list(y_pred)

    if len(y_true_list) != len(y_pred_list):
        raise ValueError("y_true and y_pred must have the same number of entries")
    if not y_true_list:
        raise ValueError("Classification report requires at least one sample")

    if labels is None:
        label_list = _sorted_labels(set(y_true_list) | set(y_pred_list))
    else:
        label_list = list(labels)

    per_label: dict[str, dict[str, Any]] = {}
    supports: list[int] = []

    for label in label_list:
        tp = fp = fn = support = 0
        for t, p in zip(y_true_list, y_pred_list):
            if t == label:
                support += 1
                if p == label:
                    tp += 1
                else:
                    fn += 1
            elif p == label:
                fp += 1

        precision = tp / (tp + fp) if (tp + fp) else 0.0
        recall = tp / (tp + fn) if (tp + fn) else 0.0
        f1 = (2 * precision * recall / (precision + recall)) if (precision + recall) else 0.0

        per_label[str(label)] = {
            "precision": precision,
            "recall": recall,
            "f1-score": f1,
            "support": support,
        }
        supports.append(support)

    total = sum(supports)
    correct = sum(1 for t, p in zip(y_true_list, y_pred_list) if t == p)

    report: dict[str, Any] = dict(per_label)
    report["accuracy"] = correct / len(y_true_list)

    n_labels = len(label_list)
    if n_labels:
        report["macro avg"] = {
            "precision": sum(v["precision"] for v in per_label.values()) / n_labels,
            "recall": sum(v["recall"] for v in per_label.values()) / n_labels,
            "f1-score": sum(v["f1-score"] for v in per_label.values()) / n_labels,
            "support": total,
        }
        weight = total if total else 1
        report["weighted avg"] = {
            "precision": sum(v["precision"] * v["support"] for v in per_label.values()) / weight,
            "recall": sum(v["recall"] * v["support"] for v in per_label.values()) / weight,
            "f1-score": sum(v["f1-score"] * v["support"] for v in per_label.values()) / weight,
            "support": total,
        }

    if output_dict:
        return report

    lines = ["{" + " " * 23 + "precision" + " " * 8 + "recall" + " " * 8 + "f1-score"
             + " " * 9 + "support", ""]
    for name, metrics in report.items():
        if isinstance(metrics, dict):
            lines.append(
                f"{name:<23}{metrics['precision']:.2f}"
                f"{metrics['recall']:.2f}{metrics['f1-score']:.2f}{metrics['support']:<11d}"
            )
        else:
            lines.append(f"{name:<23}{metrics:.2f}")
    lines.append("")
    lines.append(f"{'accuracy':<23}{report['accuracy']:.2f}   {total}")
    lines.append(f"{'macro avg':<23}{report['macro avg']['precision']:.2f}"
                 f"{report['macro avg']['recall']:.2f}"
                 f"{report['macro avg']['f1-score']:.2f}{total:<11d}")
    lines.append(f"{'weighted avg':<23}{report['weighted avg']['precision']:.2f}"
                 f"{report['weighted avg']['recall']:.2f}"
                 f"{report['weighted avg']['f1-score']:.2f}{total:<11d}")
    return "\n".join(lines)


try:  # pragma: no cover - depends on the environment
    import sklearn.metrics  # noqa: F401
except ImportError:  # pragma: no cover - sklearn is optional
    _sklearn_shim = types.ModuleType("sklearn")
    _metrics_shim = types.ModuleType("sklearn.metrics")
    _metrics_shim.classification_report = _classification_report
    _sklearn_shim.metrics = _metrics_shim
    sys.modules.setdefault("sklearn", _sklearn_shim)
    sys.modules["sklearn.metrics"] = _metrics_shim


# --------------------------------------------------------------------------- #
# import the module under test (after the optional-dependency shim)
# --------------------------------------------------------------------------- #
_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_SRC_DIR = os.path.join(_REPO_ROOT, "src")
if os.path.isdir(_SRC_DIR) and _SRC_DIR not in sys.path:
    sys.path.insert(0, _SRC_DIR)

from geneforgelang.utils.validation import ValidationPipeline  # noqa: E402


# --------------------------------------------------------------------------- #
# helpers / deterministic stand-ins
# --------------------------------------------------------------------------- #
class _DictFeatureModel:
    """Deterministic model: predicts ``X[i][key]`` and records what it saw."""

    def __init__(self, key: str = "effect") -> None:
        self.key = key
        self.seen_features: list[Any] | None = None

    def predict(self, X: Any) -> list[Any]:
        self.seen_features = list(X)
        return [x[self.key] for x in X]


class _NestedFeatureModel:
    """Model that digs the prediction out of a deeply nested feature dict."""

    def __init__(self) -> None:
        self.seen_features: list[Any] | None = None

    def predict(self, X: Any) -> list[Any]:
        self.seen_features = list(X)
        return [x["payload"]["nested"][1] for x in X]


class _ConstantModel:
    def __init__(self, value: Any) -> None:
        self.value = value
        self.seen_features: list[Any] | None = None

    def predict(self, X: Any) -> list[Any]:
        self.seen_features = list(X)
        return [self.value] * len(list(X))


def _make_df(rows: list[tuple[dict[str, Any], Any]], label_column: str = "true_effect") -> pd.DataFrame:
    return pd.DataFrame(
        {
            "gfl_ast": [ast for ast, _ in rows],
            label_column: [label for _, label in rows],
        }
    )


def _basic_rows() -> list[tuple[dict[str, Any], Any]]:
    return [
        ({"edit": "knockout", "target": "geneA", "effect": "loss"}, "loss"),
        ({"edit": "knockout", "target": "geneB", "effect": "loss"}, "loss"),
        ({"edit": "activation", "target": "geneC", "effect": "gain"}, "gain"),
        ({"edit": "activation", "target": "geneD", "effect": "gain"}, "gain"),
    ]


def _identity_extractor(ast: dict[str, Any]) -> dict[str, Any]:
    return dict(ast)


# --------------------------------------------------------------------------- #
# tests
# --------------------------------------------------------------------------- #
def test_run_returns_report_and_both_label_sequences() -> None:
    rows = _basic_rows()
    pipeline = ValidationPipeline(
        model=_DictFeatureModel(),
        data_loader=lambda: _make_df(rows),
        label_column="true_effect",
        feature_extractor=_identity_extractor,
    )

    results = pipeline.run()

    assert set(results) == {"report", "true_labels", "predicted_labels"}
    assert results["true_labels"] == ["loss", "loss", "gain", "gain"]
    assert results["predicted_labels"] == ["loss", "loss", "gain", "gain"]
    assert results["report"]["accuracy"] == pytest.approx(1.0)


def test_report_contains_per_label_and_average_entries() -> None:
    pipeline = ValidationPipeline(
        model=_DictFeatureModel(),
        data_loader=lambda: _make_df(_basic_rows()),
        label_column="true_effect",
        feature_extractor=_identity_extractor,
    )

    report = pipeline.run()["report"]

    assert {"loss", "gain", "accuracy", "macro avg", "weighted avg"} <= set(report)
    for label in ("loss", "gain"):
        assert set(report[label]) == {"precision", "recall", "f1-score", "support"}
        assert report[label]["support"] == 2
    assert report["macro avg"]["support"] == 4
    assert report["weighted avg"]["support"] == 4


def test_feature_extractor_is_called_once_per_row_with_the_ast() -> None:
    rows = _basic_rows()
    seen: list[Any] = []

    def extractor(ast: dict[str, Any]) -> dict[str, Any]:
        seen.append(ast)
        return {"effect": ast["effect"]}

    model = _DictFeatureModel()
    pipeline = ValidationPipeline(
        model=model,
        data_loader=lambda: _make_df(rows),
        label_column="true_effect",
        feature_extractor=extractor,
    )

    results = pipeline.run()

    assert seen == [ast for ast, _ in rows]
    assert model.seen_features == [{"effect": "loss"}, {"effect": "loss"},
                                   {"effect": "gain"}, {"effect": "gain"}]
    assert results["predicted_labels"] == ["loss", "loss", "gain", "gain"]


def test_data_loader_is_called_once_per_run() -> None:
    calls = {"n": 0}

    def loader() -> pd.DataFrame:
        calls["n"] += 1
        return _make_df(_basic_rows())

    pipeline = ValidationPipeline(
        model=_DictFeatureModel(),
        data_loader=loader,
        label_column="true_effect",
        feature_extractor=_identity_extractor,
    )

    pipeline.run()
    assert calls["n"] == 1
    pipeline.run()
    assert calls["n"] == 2


def test_feature_extractor_may_return_arbitrary_values() -> None:
    """The extractor may return any structure; the model consumes it as-is."""
    rows = [
        ({"edit": "knockout", "target": "geneA", "effect": "loss"}, "loss"),
        ({"edit": "insertion", "target": "geneB", "effect": "gain"}, "gain"),
        ({"edit": "knockout", "target": "geneC", "effect": "loss"}, "loss"),
        ({"edit": "activation", "target": "geneD", "effect": "neutral"}, "neutral"),
    ]

    def extractor(ast: dict[str, Any]) -> dict[str, Any]:
        return {
            "payload": {
                "nested": [ast["target"], ast["effect"], None],
                "weights": {"knockout": 1.0, "insertion": 0.5, "activation": 0.25},
                "meta": {"row_id": ast["target"].lower(), "flags": [True, False]},
            }
        }

    model = _NestedFeatureModel()
    pipeline = ValidationPipeline(
        model=model,
        data_loader=lambda: _make_df(rows),
        label_column="true_effect",
        feature_extractor=extractor,
    )

    results = pipeline.run()

    assert results["true_labels"] == ["loss", "gain", "loss", "neutral"]
    assert results["predicted_labels"] == ["loss", "gain", "loss", "neutral"]
    assert model.seen_features == [
        {"payload": {"nested": ["geneA", "loss", None],
                     "weights": {"knockout": 1.0, "insertion": 0.5, "activation": 0.25},
                     "meta": {"row_id": "genea", "flags": [True, False]}}},
        {"payload": {"nested": ["geneB", "gain", None],
                     "weights": {"knockout": 1.0, "insertion": 0.5, "activation": 0.25},
                     "meta": {"row_id": "geneb", "flags": [True, False]}}},
        {"payload": {"nested": ["geneC", "loss", None],
                     "weights": {"knockout": 1.0, "insertion": 0.5, "activation": 0.25},
                     "meta": {"row_id": "genec", "flags": [True, False]}}},
        {"payload": {"nested": ["geneD", "neutral", None],
                     "weights": {"knockout": 1.0, "insertion": 0.5, "activation": 0.25},
                     "meta": {"row_id": "gened", "flags": [True, False]}}},
    ]
    assert results["report"]["accuracy"] == pytest.approx(1.0)
    assert results["report"]["macro avg"]["f1-score"] == pytest.approx(1.0)


def test_feature_extractor_output_is_passed_to_the_model_verbatim() -> None:
    rows = _basic_rows()
    captured: dict[str, Any] = {}

    class _CapturingModel:
        def predict(self, X: Any) -> list[Any]:
            captured["X"] = X
            return ["loss"] * len(list(X))

    pipeline = ValidationPipeline(
        model=_CapturingModel(),
        data_loader=lambda: _make_df(rows),
        label_column="true_effect",
        feature_extractor=lambda ast: [ast["target"], ast["effect"], None, 3.5],
    )

    results = pipeline.run()

    assert captured["X"] == [
        ["geneA", "loss", None, 3.5],
        ["geneB", "loss", None, 3.5],
        ["geneC", "gain", None, 3.5],
        ["geneD", "gain", None, 3.5],
    ]
    assert results["predicted_labels"] == ["loss"] * 4


def test_imperfect_predictions_are_reflected_in_the_report() -> None:
    rows = _basic_rows()
    pipeline = ValidationPipeline(
        model=_ConstantModel("loss"),
        data_loader=lambda: _make_df(rows),
        label_column="true_effect",
        feature_extractor=_identity_extractor,
    )

    report = pipeline.run()["report"]

    assert report["accuracy"] == pytest.approx(0.5)
    assert report["loss"]["precision"] == pytest.approx(0.5)
    assert report["loss"]["recall"] == pytest.approx(1.0)
    assert report["loss"]["f1-score"] == pytest.approx(2 / 3)
    assert report["loss"]["support"] == 2
    assert report["gain"]["precision"] == pytest.approx(0.0)
    assert report["gain"]["recall"] == pytest.approx(0.0)
    assert report["gain"]["f1-score"] == pytest.approx(0.0)
    assert report["gain"]["support"] == 2
    assert report["macro avg"]["precision"] == pytest.approx(0.25)
    assert report["macro avg"]["recall"] == pytest.approx(0.5)
    assert report["macro avg"]["f1-score"] == pytest.approx(1 / 3)
    assert report["weighted avg"]["precision"] == pytest.approx(0.25)
    assert report["weighted avg"]["recall"] == pytest.approx(0.5)


def test_label_column_is_configurable_and_extra_columns_are_ignored() -> None:
    df = pd.DataFrame(
        {
            "gfl_ast": [
                {"edit": "knockout", "target": "geneA", "effect": "loss"},
                {"edit": "activation", "target": "geneB", "effect": "gain"},
            ],
            "expected": ["loss", "gain"],
            "ignored": [1, 2],
            "note": ["a", "b"],
        }
    )

    pipeline = ValidationPipeline(
        model=_DictFeatureModel(),
        data_loader=lambda: df,
        label_column="expected",
        feature_extractor=_identity_extractor,
    )

    results = pipeline.run()

    assert results["true_labels"] == ["loss", "gain"]
    assert results["predicted_labels"] == ["loss", "gain"]
    assert results["report"]["accuracy"] == pytest.approx(1.0)


def test_numeric_labels_are_supported() -> None:
    rows = [
        ({"edit": "knockout", "target": "geneA", "effect": 0}, 0),
        ({"edit": "knockout", "target": "geneB", "effect": 0}, 0),
        ({"edit": "activation", "target": "geneC", "effect": 1}, 1),
        ({"edit": "activation", "target": "geneD", "effect": 1}, 1),
    ]

    pipeline = ValidationPipeline(
        model=_DictFeatureModel(),
        data_loader=lambda: _make_df(rows),
        label_column="true_effect",
        feature_extractor=_identity_extractor,
    )

    results = pipeline.run()

    assert results["true_labels"] == [0, 0, 1, 1]
    assert results["predicted_labels"] == [0, 0, 1, 1]
    assert results["report"]["accuracy"] == pytest.approx(1.0)
    assert results["report"]["0"]["support"] == 2
    assert results["report"]["1"]["support"] == 2


def test_small_input_with_two_classes_produces_a_report() -> None:
    rows = [
        ({"edit": "knockout", "target": "geneA", "effect": "loss"}, "loss"),
        ({"edit": "activation", "target": "geneB", "effect": "gain"}, "gain"),
    ]

    pipeline = ValidationPipeline(
        model=_DictFeatureModel(),
        data_loader=lambda: _make_df(rows),
        label_column="true_effect",
        feature_extractor=_identity_extractor,
    )

    results = pipeline.run()

    assert results["report"]["accuracy"] == pytest.approx(1.0)
    assert results["report"]["loss"]["f1-score"] == pytest.approx(1.0)
    assert results["report"]["gain"]["f1-score"] == pytest.approx(1.0)


def test_pipeline_can_be_reused_with_different_data() -> None:
    pipeline = ValidationPipeline(
        model=_DictFeatureModel(),
        data_loader=lambda: _make_df(_basic_rows()),
        label_column="true_effect",
        feature_extractor=_identity_extractor,
    )

    first = pipeline.run()
    second = pipeline.run()

    assert first["report"]["accuracy"] == pytest.approx(1.0)
    assert second["report"]["accuracy"] == pytest.approx(1.0)
    assert first["true_labels"] == second["true_labels"]


def test_pipeline_stores_the_collaborators_it_was_given() -> None:
    model = _DictFeatureModel()
    loader = lambda: _make_df(_basic_rows())  # noqa: E731
    extractor = _identity_extractor

    pipeline = ValidationPipeline(model, loader, "true_effect", extractor)

    assert pipeline.model is model
    assert pipeline.data_loader is loader
    assert pipeline.label_column == "true_effect"
    assert pipeline.feature_extractor is extractor


def test_report_is_a_plain_dict_with_float_metrics() -> None:
    pipeline = ValidationPipeline(
        model=_DictFeatureModel(),
        data_loader=lambda: _make_df(_basic_rows()),
        label_column="true_effect",
        feature_extractor=_identity_extractor,
    )

    report = pipeline.run()["report"]

    assert isinstance(report, dict)
    assert isinstance(report["accuracy"], float)
    for key in ("loss", "gain"):
        for metric in ("precision", "recall", "f1-score"):
            assert isinstance(report[key][metric], float)
        assert isinstance(report[key]["support"], int)
