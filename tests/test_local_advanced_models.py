#!/usr/bin/env python3
"""Unit tests for ``geneforgelang.models.advanced_models``.

The tests exercise the real model classes and their pure decision logic
(seed selection, protein-generation gating, result combination and
explanation rendering) without stubbing out the code under test.

``advanced_models`` depends on ``gfl.enhanced_inference_engine`` which is not
shipped with this repository.  When that dependency is unavailable we install
a minimal, faithful stand-in for the four base symbols it re-exports
(``BaseMLModel``, ``InferenceResult``, ``ModelConfig``, ``TransformersModel``)
so the module under test can be imported and its *own* logic exercised.
"""

from __future__ import annotations

import inspect
import sys
import types
from pathlib import Path

import pytest

# ---------------------------------------------------------------------------
# Make the package importable whether tests live at repo root or in tests/
# ---------------------------------------------------------------------------
_HERE = Path(__file__).resolve()
for _candidate in (
    _HERE.parent,
    _HERE.parent.parent,
    _HERE.parent / "src",
    _HERE.parent.parent / "src",
):
    if _candidate.is_dir() and str(_candidate) not in sys.path:
        sys.path.insert(0, str(_candidate))


# ---------------------------------------------------------------------------
# Fallback for the missing ``gfl.enhanced_inference_engine`` dependency
# ---------------------------------------------------------------------------
def _install_gfl_engine_fallback() -> bool:
    """Return True if a fallback module had to be installed."""
    try:
        import gfl.enhanced_inference_engine  # noqa: F401

        return False
    except Exception:
        pass

    class ModelConfig:
        """Minimal configuration container mirroring the real dataclass."""

        def __init__(
            self,
            model_name: str = "",
            model_type: str = "",
            tokenizer_name: str | None = None,
            max_length: int = 512,
            temperature: float = 0.7,
            top_k: int = 50,
            top_p: float = 0.95,
            **kwargs,
        ):
            self.model_name = model_name
            self.model_type = model_type
            self.tokenizer_name = tokenizer_name if tokenizer_name else model_name
            self.max_length = max_length
            self.temperature = temperature
            self.top_k = top_k
            self.top_p = top_p
            for key, value in kwargs.items():
                setattr(self, key, value)

        def to_dict(self) -> dict:
            return {
                "model_name": self.model_name,
                "model_type": self.model_type,
                "tokenizer_name": self.tokenizer_name,
                "max_length": self.max_length,
                "temperature": self.temperature,
                "top_k": self.top_k,
                "top_p": self.top_p,
            }

    class InferenceResult:
        """Minimal result container mirroring the real dataclass."""

        def __init__(
            self,
            prediction=None,
            confidence: float = 0.0,
            explanation: str = "",
            raw_output: dict | None = None,
            feature_importance: dict | None = None,
            model_metadata: dict | None = None,
            **kwargs,
        ):
            self.prediction = prediction
            self.confidence = confidence
            self.explanation = explanation
            self.raw_output = raw_output if raw_output is not None else {}
            self.feature_importance = feature_importance if feature_importance is not None else {}
            self.model_metadata = model_metadata if model_metadata is not None else {}
            for key, value in kwargs.items():
                setattr(self, key, value)

        def to_dict(self) -> dict:
            return {
                "prediction": self.prediction,
                "confidence": self.confidence,
                "explanation": self.explanation,
                "raw_output": self.raw_output,
                "feature_importance": self.feature_importance,
                "model_metadata": self.model_metadata,
            }

    class BaseMLModel:
        """Minimal base model with the loading hooks used by the module."""

        def __init__(self, config: ModelConfig | None = None):
            self.config = config if config is not None else ModelConfig()
            self.model = None
            self.tokenizer = None
            self._loaded = False

        def is_loaded(self) -> bool:
            return self._loaded

        def load_model(self):
            self._loaded = True
            return self

        def predict(self, features):  # pragma: no cover - abstract
            raise NotImplementedError

    class TransformersModel(BaseMLModel):
        """Minimal transformer base model."""

        def __init__(self, config: ModelConfig | None = None):
            super().__init__(config)

        def generate(self, prompt: str, **kwargs):  # pragma: no cover - abstract
            raise NotImplementedError

    gfl_pkg = sys.modules.get("gfl")
    if gfl_pkg is None:
        gfl_pkg = types.ModuleType("gfl")
        gfl_pkg.__path__ = []  # type: ignore[attr-defined]
        sys.modules["gfl"] = gfl_pkg

    engine = types.ModuleType("gfl.enhanced_inference_engine")
    engine.BaseMLModel = BaseMLModel
    engine.InferenceResult = InferenceResult
    engine.ModelConfig = ModelConfig
    engine.TransformersModel = TransformersModel
    engine.__all__ = [
        "BaseMLModel",
        "InferenceResult",
        "ModelConfig",
        "TransformersModel",
    ]
    sys.modules["gfl.enhanced_inference_engine"] = engine
    gfl_pkg.enhanced_inference_engine = engine
    return True


_install_gfl_engine_fallback()


# ---------------------------------------------------------------------------
# Import the module under test (package import, with a direct-file fallback)
# ---------------------------------------------------------------------------
def _find_source_file() -> Path | None:
    for base in (_HERE.parent, _HERE.parent.parent, _HERE.parent.parent / "src", _HERE.parent / "src"):
        for rel in (
            Path("geneforgelang") / "models" / "advanced_models.py",
            Path("src") / "geneforgelang" / "models" / "advanced_models.py",
        ):
            candidate = base / rel
            if candidate.is_file():
                return candidate
    return None


def _load_advanced_models():
    try:
        from geneforgelang.models import advanced_models  # type: ignore

        return advanced_models
    except Exception:
        pass

    import importlib.util

    source = _find_source_file()
    if source is None:  # pragma: no cover - environment dependent
        raise ImportError("Could not locate advanced_models.py")

    name = "geneforgelang.models.advanced_models"
    spec = importlib.util.spec_from_file_location(name, source)
    if spec is None or spec.loader is None:  # pragma: no cover
        raise ImportError(f"Could not build import spec for {source}")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


am = _load_advanced_models()


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _result(prediction, confidence: float = 0.5, explanation: str = ""):
    """Build a real ``InferenceResult`` from the module under test."""
    return am.InferenceResult(
        prediction=prediction,
        confidence=confidence,
        explanation=explanation,
    )


def _call_protein_gate(model, features, classification) -> bool:
    """Invoke the real ``_should_generate_protein`` gate.

    The gate consumes *both* the feature dict and the classification result;
    arguments are bound by name so the call matches the real signature.
    """
    gate = model._should_generate_protein
    params = inspect.signature(gate).parameters
    kwargs: dict = {}
    if "features" in params:
        kwargs["features"] = features
    if "classification" in params:
        kwargs["classification"] = classification
    assert kwargs, "_should_generate_protein exposes no recognised parameters"
    return gate(**kwargs)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------
@pytest.fixture(scope="module")
def protein_model():
    return am.ProteinGenerationModel()


@pytest.fixture(scope="module")
def multimodal_model():
    return am.MultiModalGenomicModel()


# ---------------------------------------------------------------------------
# Public surface / factories
# ---------------------------------------------------------------------------
def test_module_exposes_expected_public_api():
    for name in (
        "ProteinGenerationModel",
        "GenomicClassificationModel",
        "MultiModalGenomicModel",
        "create_protein_generation_model",
        "create_genomic_classification_model",
        "create_multimodal_genomic_model",
    ):
        assert hasattr(am, name), f"advanced_models is missing {name}"


def test_factory_functions_return_expected_types():
    assert isinstance(am.create_protein_generation_model(), am.ProteinGenerationModel)
    assert isinstance(am.create_genomic_classification_model(), am.GenomicClassificationModel)
    assert isinstance(am.create_multimodal_genomic_model(), am.MultiModalGenomicModel)


def test_protein_model_default_configuration(protein_model):
    config = protein_model.config
    assert config.model_name == "nferruz/ProtGPT2"
    assert config.model_type == "causal_lm"
    assert config.max_length == 200
    assert config.temperature == pytest.approx(0.8)
    assert config.top_k == 50


def test_protein_seed_catalog_is_complete(protein_model):
    assert protein_model.protein_seeds == {
        "kinase_domain": "MKKK",
        "nuclear_localization": "MPRRR",
        "pest_degradation": "MDGQL",
        "transcription_factor": "MKTFG",
        "acetylation_site": "MKQAK",
        "phosphorylation_site": "MKRP",
        "nuclear_transport": "MPKRK",
        "membrane_localization": "MAIFL",
        "default": "M",
    }


# ---------------------------------------------------------------------------
# Seed extraction
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "features,seed_key",
    [
        ({"domain": "kinase"}, "kinase_domain"),
        ({"motif": "nuclear localization signal"}, "nuclear_localization"),
        ({"process": "pest resistance"}, "pest_degradation"),
        ({"factor": "transcription factor GATA3"}, "transcription_factor"),
        ({"mark": "acetylation"}, "acetylation_site"),
        ({"mark": "phosphorylation"}, "phosphorylation_site"),
        ({"localization": "membrane"}, "membrane_localization"),
    ],
)
def test_extract_protein_seed_maps_keywords_to_seeds(protein_model, features, seed_key):
    seed = protein_model._extract_protein_seed(features)
    assert seed == protein_model.protein_seeds[seed_key]
    assert seed.startswith("M")


def test_extract_protein_seed_falls_back_to_default(protein_model):
    assert protein_model._extract_protein_seed({"gene": "TP53", "tissue": "liver"}) == "M"


def test_extract_protein_seed_is_case_insensitive(protein_model):
    assert protein_model._extract_protein_seed({"DOMAIN": "KINASE"}) == protein_model.protein_seeds[
        "kinase_domain"
    ]


# ---------------------------------------------------------------------------
# Protein-generation gate (the previously failing tests)
# ---------------------------------------------------------------------------
def test_protein_gate_true_for_protein_related_features(multimodal_model):
    features = {"protein": "p53", "sequence": "MKKK"}
    classification = _result("RNA-seq analysis", confidence=0.9)
    assert _call_protein_gate(multimodal_model, features, classification) is True


def test_protein_gate_true_for_protein_suggesting_classification(multimodal_model):
    features = {"gene": "BRCA1", "tissue": "blood"}
    classification = _result("CRISPR gene editing", confidence=0.85)
    assert _call_protein_gate(multimodal_model, features, classification) is True


def test_protein_gate_false_for_unrelated_inputs(multimodal_model):
    features = {"gene": "BRCA1", "tissue": "blood"}
    classification = _result("RNA-seq analysis", confidence=0.4)
    assert _call_protein_gate(multimodal_model, features, classification) is False


def test_protein_gate_is_case_insensitive(multimodal_model):
    features = {"note": "PROTEIN SEQUENCE ANALYSIS"}
    classification = _result("Gene Expression Profiling", confidence=0.5)
    assert _call_protein_gate(multimodal_model, features, classification) is True


@pytest.mark.parametrize(
    "prediction",
    ["CRISPR editing", "gene expression", "functional annotation"],
)
def test_protein_gate_recognises_all_protein_suggesting_labels(multimodal_model, prediction):
    features = {"gene": "MYC"}
    assert _call_protein_gate(multimodal_model, features, _result(prediction)) is True


# ---------------------------------------------------------------------------
# Result combination
# ---------------------------------------------------------------------------
def test_combine_results_without_protein_component(multimodal_model):
    classification = _result("CRISPR editing", confidence=0.9, explanation="classified")
    features = {"gene": "TP53"}

    result = multimodal_model._combine_results({"classification": classification}, features)

    assert result.prediction["experiment_type"] == "CRISPR editing"
    assert result.prediction["classification_confidence"] == pytest.approx(0.9)
    assert "generated_protein" not in result.prediction
    assert result.confidence == pytest.approx(0.9)
    assert result.explanation == "Experiment classified as: CRISPR editing"
    assert result.model_metadata["model_type"] == "multimodal"
    assert result.model_metadata["component_models"] == ["classification"]
    assert result.raw_output["features"] == features
    assert set(result.raw_output["individual_results"]) == {"classification"}


def test_combine_results_with_protein_component(multimodal_model):
    classification = _result("RNA-seq analysis", confidence=0.8, explanation="classified")
    protein = _result("MKKKMKKK", confidence=0.6, explanation="generated")
    features = {"gene": "TP53"}

    result = multimodal_model._combine_results(
        {"classification": classification, "protein_generation": protein},
        features,
    )

    assert result.prediction["experiment_type"] == "RNA-seq analysis"
    assert result.prediction["generated_protein"] == "MKKKMKKK"
    assert result.prediction["protein_confidence"] == pytest.approx(0.6)
    assert result.confidence == pytest.approx(0.7)
    assert result.explanation == (
        "Experiment classified as: RNA-seq analysis. "
        "Generated protein sequence of 8 amino acids"
    )
    assert result.model_metadata["component_models"] == ["classification", "protein_generation"]
    assert set(result.raw_output["individual_results"]) == {"classification", "protein_generation"}


# ---------------------------------------------------------------------------
# Explanation rendering
# ---------------------------------------------------------------------------
def test_explain_prediction_lists_component_results(multimodal_model):
    classification = _result("CRISPR editing", confidence=0.9, explanation="classified as editing")
    protein = _result("MKKK", confidence=0.5, explanation="generated from seed MKKK")
    result = multimodal_model._combine_results(
        {"classification": classification, "protein_generation": protein},
        {"gene": "TP53"},
    )

    text = multimodal_model.explain_prediction({"gene": "TP53"}, result)

    assert text.startswith(result.explanation)
    assert "Component model results:" in text
    assert "- classification: classified as editing" in text
    assert "- protein_generation: generated from seed MKKK" in text


def test_explain_prediction_without_component_results(multimodal_model):
    result = _result("standalone", confidence=0.5, explanation="solo explanation")
    assert multimodal_model.explain_prediction({"gene": "TP53"}, result) == "solo explanation"
