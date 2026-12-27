#!/usr/bin/env python3
"""Unit tests for the GeneForgeLang natural-language -> GFL translator app.

The module under test performs three kinds of work:

* module import-time wiring (API key check, model construction, Gradio UI),
* prompt assembly inside ``translate_to_gfl``,
* post-processing (whitespace / code-fence stripping) of the model output.

Only the *external* Gemini transport (``model.start_chat(...).send_message``)
is replaced with a recording fake, so the real ``translate_to_gfl`` logic,
the real prompt constant and the real module-level wiring are exercised.
"""

from __future__ import annotations

import importlib
import sys
import types

import pytest

APP_MODULE = "geneforgelang.web.apps.translator_app.app"


# --------------------------------------------------------------------------- #
# Optional-dependency stubs (only used when the real package is unavailable)  #
# --------------------------------------------------------------------------- #
def _ensure_dotenv_stub() -> None:
    try:
        import dotenv  # noqa: F401
        return
    except Exception:  # pragma: no cover - depends on environment
        dotenv = types.ModuleType("dotenv")
        dotenv.load_dotenv = lambda *a, **k: False
        sys.modules["dotenv"] = dotenv


class _StubGenerativeModel:
    """Records the model name requested at import time."""

    created: list = []

    def __init__(self, name: str) -> None:
        self.name = name
        _StubGenerativeModel.created.append(name)


def _ensure_genai_stub() -> None:
    try:
        import google.generativeai  # noqa: F401
        return
    except Exception:  # pragma: no cover - depends on environment
        google = sys.modules.get("google")
        if google is None:
            google = types.ModuleType("google")
            google.__path__ = []  # type: ignore[attr-defined]
            sys.modules["google"] = google
        genai = types.ModuleType("google.generativeai")
        genai.configure = lambda **kwargs: None
        genai.GenerativeModel = _StubGenerativeModel
        sys.modules["google.generativeai"] = genai
        try:
            google.generativeai = genai  # type: ignore[attr-defined]
        except Exception:  # pragma: no cover
            pass


class _StubComponent:
    def __init__(self, *args, **kwargs) -> None:
        self.args = args
        self.kwargs = kwargs


class _StubInterface:
    def __init__(self, fn=None, inputs=None, outputs=None, title=None,
                 description=None, **kwargs) -> None:
        self.fn = fn
        self.inputs = inputs
        self.outputs = outputs
        self.title = title
        self.description = description
        self.kwargs = kwargs


def _ensure_gradio_stub() -> bool:
    try:
        import gradio  # noqa: F401
        return False
    except Exception:  # pragma: no cover - depends on environment
        gradio = types.ModuleType("gradio")
        gradio.Textbox = _StubComponent
        gradio.Code = _StubComponent
        gradio.Interface = _StubInterface
        sys.modules["gradio"] = gradio
        return True


# --------------------------------------------------------------------------- #
# Recording fake for the Gemini chat transport                                #
# --------------------------------------------------------------------------- #
class _Recorder:
    def __init__(self, response_text) -> None:
        self.response_text = response_text
        self.prompts: list = []
        self.histories: list = []


class _FakeResponse:
    def __init__(self, text) -> None:
        self.text = text


class _FakeChat:
    def __init__(self, recorder: _Recorder) -> None:
        self._recorder = recorder

    def send_message(self, prompt):
        self._recorder.prompts.append(prompt)
        return _FakeResponse(self._recorder.response_text)


class _FakeModel:
    def __init__(self, recorder: _Recorder) -> None:
        self._recorder = recorder

    def start_chat(self, history=None):
        self._recorder.histories.append(history)
        return _FakeChat(self._recorder)


def _install_fake_model(monkeypatch, app, response_text) -> _Recorder:
    recorder = _Recorder(response_text)
    monkeypatch.setattr(app, "model", _FakeModel(recorder))
    return recorder


# --------------------------------------------------------------------------- #
# Fixtures / helpers                                                          #
# --------------------------------------------------------------------------- #
def _prepare(monkeypatch, api_key: str = "test-api-key") -> None:
    _ensure_dotenv_stub()
    _ensure_genai_stub()
    _ensure_gradio_stub()
    monkeypatch.setenv("GOOGLE_API_KEY", api_key)
    sys.modules.pop(APP_MODULE, None)


@pytest.fixture()
def app(monkeypatch):
    _prepare(monkeypatch)
    module = importlib.import_module(APP_MODULE)
    yield module
    sys.modules.pop(APP_MODULE, None)


# --------------------------------------------------------------------------- #
# Import-time wiring                                                          #
# --------------------------------------------------------------------------- #
def test_module_imports_and_exposes_public_api(app):
    assert isinstance(app.GFL_MASTER_PROMPT, str)
    assert app.GFL_MASTER_PROMPT.strip()
    assert callable(app.translate_to_gfl)
    assert app.model is not None
    assert app.iface is not None


def test_module_requires_api_key(monkeypatch):
    """An empty/missing GOOGLE_API_KEY aborts the import (real behaviour)."""
    _prepare(monkeypatch, api_key="")
    with pytest.raises(SystemExit):
        importlib.import_module(APP_MODULE)


def test_master_prompt_contains_required_keywords(app):
    prompt = app.GFL_MASTER_PROMPT
    for keyword in ("experiment", "simulate", "analyze", "branch"):
        assert keyword in prompt
    # The prompt must state the output contract.
    assert "Output only the GFL code block" in prompt


def test_interface_is_bound_to_translate_function(app):
    assert app.iface.fn is app.translate_to_gfl


# --------------------------------------------------------------------------- #
# translate_to_gfl: prompt assembly                                           #
# --------------------------------------------------------------------------- #
def test_translate_builds_prompt_from_master_prompt_and_request(app, monkeypatch):
    recorder = _install_fake_model(monkeypatch, app, "experiment:\n  name: x")

    app.translate_to_gfl("Simular un experimento de RNA-seq")

    assert len(recorder.prompts) == 1
    sent = recorder.prompts[0]
    assert app.GFL_MASTER_PROMPT in sent
    assert "Simular un experimento de RNA-seq" in sent
    assert sent.startswith(app.GFL_MASTER_PROMPT)
    assert sent.rstrip().endswith("GFL:")


def test_translate_starts_a_fresh_chat_for_every_call(app, monkeypatch):
    recorder = _install_fake_model(monkeypatch, app, "ok")

    app.translate_to_gfl("first")
    app.translate_to_gfl("second")

    assert recorder.histories == [[], []]
    assert len(recorder.prompts) == 2
    assert "first" in recorder.prompts[0]
    assert "second" in recorder.prompts[1]


def test_translate_passes_multiline_request_verbatim(app, monkeypatch):
    recorder = _install_fake_model(monkeypatch, app, "ok")
    request = "1) load data\n2) analyze p_value < 0.05\n3) branch if significant"

    app.translate_to_gfl(request)

    assert request in recorder.prompts[0]


def test_translate_passes_empty_request(app, monkeypatch):
    recorder = _install_fake_model(monkeypatch, app, "ok")

    app.translate_to_gfl("")

    assert len(recorder.prompts) == 1
    assert recorder.prompts[0].rstrip().endswith("GFL:")


# --------------------------------------------------------------------------- #
# translate_to_gfl: output post-processing                                    #
# --------------------------------------------------------------------------- #
def test_translate_strips_gfl_code_fence(app, monkeypatch):
    _install_fake_model(
        monkeypatch, app, "```gfl\nexperiment:\n  simulate: pcr\n```"
    )

    result = app.translate_to_gfl("simulate pcr")

    assert result == "experiment:\n  simulate: pcr"


def test_translate_strips_surrounding_whitespace(app, monkeypatch):
    _install_fake_model(monkeypatch, app, "\n\n   experiment: a   \n\n")

    assert app.translate_to_gfl("anything") == "experiment: a"


def test_translate_strips_fence_and_trailing_whitespace(app, monkeypatch):
    _install_fake_model(monkeypatch, app, "```gfl\n  analyze: de\n```   \n")

    assert app.translate_to_gfl("anything") == "analyze: de"


def test_translate_only_fence_returns_empty_string(app, monkeypatch):
    _install_fake_model(monkeypatch, app, "```gfl```")

    assert app.translate_to_gfl("anything") == ""


def test_translate_none_response_returns_empty_string(app, monkeypatch):
    _install_fake_model(monkeypatch, app, None)

    assert app.translate_to_gfl("anything") == ""


def test_translate_empty_response_returns_empty_string(app, monkeypatch):
    _install_fake_model(monkeypatch, app, "")

    assert app.translate_to_gfl("anything") == ""


def test_translate_plain_fence_only_strips_trailing_marker(app, monkeypatch):
    """Documented current behaviour: only the ```` ```gfl ```` prefix is removed."""
    _install_fake_model(monkeypatch, app, "```\nexperiment: a\n```")

    assert app.translate_to_gfl("anything") == "```\nexperiment: a"


def test_translate_preserves_inner_blank_lines(app, monkeypatch):
    body = "experiment:\n  name: x\n\n  steps:\n    - analyze: de"
    _install_fake_model(monkeypatch, app, f"```gfl\n{body}\n```")

    assert app.translate_to_gfl("anything") == body


def test_translate_does_not_strip_non_gfl_prefix(app, monkeypatch):
    _install_fake_model(monkeypatch, app, "```python\nprint('hi')\n```")

    assert app.translate_to_gfl("anything") == "```python\nprint('hi')"


def test_translate_is_repeatable_with_same_model(app, monkeypatch):
    recorder = _install_fake_model(monkeypatch, app, "```gfl\nexperiment: a\n```")

    first = app.translate_to_gfl("a")
    second = app.translate_to_gfl("b")

    assert first == second == "experiment: a"
    assert len(recorder.prompts) == 2
