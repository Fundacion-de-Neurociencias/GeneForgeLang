"""Tests of the GFL side; skipped when GeneForgeLang is not installed."""

import pytest

pytest.importorskip("geneforgelang")

from gfl_plugin_rnaseq_splam import plugin as plugin_module  # noqa: E402


@pytest.mark.parametrize(
    ("status", "outputs", "labelled"),
    [
        ("completed", {"dea": []}, True),
        ("completed", None, False),
        ("collected", {"dea": []}, False),
        ("started", None, False),
    ],
)
def test_only_a_finished_run_is_labelled_computed(monkeypatch, status, outputs, labelled):
    result = {"status": status, "outputs": outputs, "module_version": "2.0.0"}
    monkeypatch.setattr(plugin_module, "execute", lambda data: dict(result))
    answer = plugin_module.RnaseqSplamPlugin().process({})
    assert ("provenance" in answer) is labelled
    if labelled:
        assert answer["provenance"] == {"kind": "computed", "source": "rnaseq_splam", "version": "2.0.0"}
