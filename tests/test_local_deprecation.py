#!/usr/bin/env python3
"""Unit tests for geneforgelang.governance.deprecation."""

import json
import warnings

import pytest

from geneforgelang.governance import deprecation as deprecation_module
from geneforgelang.governance.deprecation import (
    GFLDeprecationWarning,
    deprecated,
)


UNMANAGED_SYMBOL = "__gfl_test_symbol_absent_from_manifest__"


def _schedule_entry(module_name, symbol_name):
    return deprecation_module._SUNSET_SCHEDULE.get(
        f"{module_name}.{symbol_name}"
    )


# ---------------------------------------------------------------------------
# Warning category
# ---------------------------------------------------------------------------


def test_warning_category_is_deprecation_warning():
    assert issubclass(GFLDeprecationWarning, DeprecationWarning)


def test_warning_category_is_distinct_from_plain_deprecation_warning():
    assert GFLDeprecationWarning is not DeprecationWarning


def test_warning_category_can_be_silenced_via_parent_category():
    @deprecated(UNMANAGED_SYMBOL, "gfl.test.parent_filter")
    def legacy():
        return "value"

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("ignore", DeprecationWarning)
        assert legacy() == "value"

    assert caught == []


# ---------------------------------------------------------------------------
# Basic decoration behaviour
# ---------------------------------------------------------------------------


def test_decorator_preserves_return_value():
    @deprecated(UNMANAGED_SYMBOL, "gfl.test.basic")
    def add(a, b):
        return a + b

    with warnings.catch_warnings():
        warnings.simplefilter("ignore", GFLDeprecationWarning)
        assert add(2, 3) == 5


def test_decorator_preserves_arguments_and_kwargs():
    @deprecated(UNMANAGED_SYMBOL, "gfl.test.args")
    def build(a, b=2, *, c=3):
        return (a, b, c)

    with warnings.catch_warnings():
        warnings.simplefilter("ignore", GFLDeprecationWarning)
        assert build(1) == (1, 2, 3)
        assert build(1, 9, c=7) == (1, 9, 7)


def test_decoration_itself_does_not_emit_a_warning():
    def _impl():
        return "ok"

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        decorated = deprecated(UNMANAGED_SYMBOL, "gfl.test.importtime")(_impl)
        assert caught == []

    # The warning must only fire when the symbol is actually used.
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        decorated()
        assert len(caught) == 1
        assert issubclass(caught[0].category, GFLDeprecationWarning)


def test_undecorated_function_emits_no_warning():
    def plain():
        return 1

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        assert plain() == 1

    assert caught == []


def test_warning_is_emitted_on_every_call():
    @deprecated(UNMANAGED_SYMBOL, "gfl.test.repeat")
    def legacy():
        return 1

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        legacy()
        legacy()
        legacy()

    assert len(caught) == 3
    assert all(issubclass(w.category, GFLDeprecationWarning) for w in caught)


def test_wraps_preserves_function_metadata():
    @deprecated(UNMANAGED_SYMBOL, "gfl.test.metadata")
    def documented(a, b):
        """Docstring for documented."""
        return a * b

    assert documented.__name__ == "documented"
    assert documented.__doc__ == "Docstring for documented."
    assert documented.__qualname__ == "test_wraps_preserves_function_metadata.<locals>.documented"
    assert documented.__wrapped__(1, 2) == 2


def test_underlying_exception_propagates_after_warning():
    @deprecated(UNMANAGED_SYMBOL, "gfl.test.errors")
    def boom():
        raise ValueError("boom")

    with pytest.warns(GFLDeprecationWarning):
        with pytest.raises(ValueError, match="boom"):
            boom()


# ---------------------------------------------------------------------------
# Warning message content
# ---------------------------------------------------------------------------


def test_message_mentions_symbol_and_module_for_unmanaged_symbol():
    @deprecated(UNMANAGED_SYMBOL, "gfl.test.message")
    def legacy():
        return None

    with pytest.warns(GFLDeprecationWarning) as record:
        legacy()

    assert len(record) == 1
    message = str(record[0].message)
    assert "[GFL NOTICE]" in message
    assert UNMANAGED_SYMBOL in message
    assert "gfl.test.message" in message
    assert "No migration path specified." in message
    assert "a future major release" in message


def test_default_module_name_is_unknown():
    @deprecated("some_symbol")
    def legacy():
        return None

    with pytest.warns(GFLDeprecationWarning) as record:
        legacy()

    assert "from 'unknown'" in str(record[0].message)
    assert "'some_symbol'" in str(record[0].message)


def test_manifest_entry_supplies_migration_and_sunset_version(monkeypatch):
    key = "gfl.test.scheduled.widget"
    monkeypatch.setitem(
        deprecation_module._SUNSET_SCHEDULE,
        key,
        {"migration": "Use widget_v2()", "sunset_version": "3.0"},
    )

    @deprecated("widget", "gfl.test.scheduled")
    def widget():
        return "old"

    with pytest.warns(GFLDeprecationWarning) as record:
        assert widget() == "old"

    message = str(record[0].message)
    assert "Use widget_v2()" in message
    assert "GFL 3.0" in message
    assert "No migration path specified." not in message


def test_partial_manifest_entry_falls_back_to_default_sunset(monkeypatch):
    key = "gfl.test.partial.thing"
    monkeypatch.setitem(
        deprecation_module._SUNSET_SCHEDULE,
        key,
        {"migration": "Use thing_v2()"},
    )

    @deprecated("thing", "gfl.test.partial")
    def thing():
        return 1

    with pytest.warns(GFLDeprecationWarning) as record:
        thing()

    message = str(record[0].message)
    assert "Use thing_v2()" in message
    assert "a future major release" in message


def test_lookup_does_not_mutate_the_sunset_schedule():
    before = dict(deprecation_module._SUNSET_SCHEDULE)

    @deprecated(UNMANAGED_SYMBOL, "gfl.test.no_mutation")
    def legacy():
        return None

    with warnings.catch_warnings():
        warnings.simplefilter("ignore", GFLDeprecationWarning)
        legacy()

    assert deprecation_module._SUNSET_SCHEDULE == before


# ---------------------------------------------------------------------------
# Warning escalation
# ---------------------------------------------------------------------------


def test_warning_can_be_escalated_to_an_error():
    @deprecated(UNMANAGED_SYMBOL, "gfl.test.escalation")
    def legacy():
        return 42

    with warnings.catch_warnings():
        warnings.simplefilter("error", GFLDeprecationWarning)
        with pytest.raises(GFLDeprecationWarning):
            legacy()


def test_escalation_does_not_affect_undecorated_code():
    def plain():
        return 7

    with warnings.catch_warnings():
        warnings.simplefilter("error", GFLDeprecationWarning)
        assert plain() == 7


# ---------------------------------------------------------------------------
# Reuse of a single decorator factory
# ---------------------------------------------------------------------------


def test_decorator_is_reusable_for_multiple_functions():
    decorator = deprecated(UNMANAGED_SYMBOL, "gfl.test.reuse")

    @decorator
    def first():
        return 1

    @decorator
    def second():
        return 2

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        assert first() == 1
        assert second() == 2

    assert len(caught) == 2
    assert all(issubclass(w.category, GFLDeprecationWarning) for w in caught)
    assert all(UNMANAGED_SYMBOL in str(w.message) for w in caught)


def test_reused_decorator_produces_independent_wrappers():
    decorator = deprecated(UNMANAGED_SYMBOL, "gfl.test.independent")

    @decorator
    def first():
        return "first"

    @decorator
    def second():
        return "second"

    assert first is not second
    assert first.__name__ == "first"
    assert second.__name__ == "second"


def test_different_symbols_produce_distinct_messages():
    @deprecated("symbol_a", "gfl.test.distinct")
    def a():
        return None

    @deprecated("symbol_b", "gfl.test.distinct")
    def b():
        return None

    with pytest.warns(GFLDeprecationWarning) as record:
        a()
        b()

    messages = [str(w.message) for w in record]
    assert len(messages) == 2
    assert "'symbol_a'" in messages[0]
    assert "'symbol_b'" in messages[1]
    assert messages[0] != messages[1]


# ---------------------------------------------------------------------------
# Class decoration (real behaviour: the class is replaced by a wrapper)
# ---------------------------------------------------------------------------


class _LegacyWidget:
    def __init__(self, value=1):
        self.value = value

    def describe(self):
        return f"widget:{self.value}"


def test_decorator_can_wrap_a_class():
    LegacyWidget = deprecated(UNMANAGED_SYMBOL, "gfl.test.classes")(
        _LegacyWidget
    )

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        instance = LegacyWidget(5)

    assert isinstance(instance, _LegacyWidget)
    assert instance.value == 5
    assert instance.describe() == "widget:5"
    assert len(caught) == 1
    assert issubclass(caught[0].category, GFLDeprecationWarning)
    assert UNMANAGED_SYMBOL in str(caught[0].message)


def test_decorated_class_wrapper_exposes_class_metadata():
    LegacyWidget = deprecated(UNMANAGED_SYMBOL, "gfl.test.class_meta")(
        _LegacyWidget
    )

    assert callable(LegacyWidget)
    assert LegacyWidget.__name__ == "_LegacyWidget"
    assert LegacyWidget.__wrapped__ is _LegacyWidget


def test_decorated_class_emits_warning_only_on_instantiation():
    LegacyWidget = deprecated(UNMANAGED_SYMBOL, "gfl.test.class_lazy")(
        _LegacyWidget
    )

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        factory = LegacyWidget
        assert factory is LegacyWidget

    assert caught == []

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        LegacyWidget()

    assert len(caught) == 1


def test_decorated_class_methods_do_not_emit_extra_warnings():
    LegacyWidget = deprecated(UNMANAGED_SYMBOL, "gfl.test.class_methods")(
        _LegacyWidget
    )

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        instance = LegacyWidget(3)
        assert instance.describe() == "widget:3"

    assert len(caught) == 1


# ---------------------------------------------------------------------------
# Manifest loading helpers
# ---------------------------------------------------------------------------


def test_sunset_schedule_is_a_dict():
    assert isinstance(deprecation_module._SUNSET_SCHEDULE, dict)


def test_load_sunset_schedule_reads_deprecations_key(tmp_path, monkeypatch):
    manifest = tmp_path / "public_manifest.json"
    manifest.write_text(
        json.dumps({"deprecations": {"a.b": {"migration": "Use c"}}}),
        encoding="utf-8",
    )
    monkeypatch.setattr(deprecation_module, "MANIFEST_PATH", manifest)

    assert deprecation_module._load_sunset_schedule() == {
        "a.b": {"migration": "Use c"}
    }


def test_load_sunset_schedule_returns_empty_dict_when_manifest_missing(
    tmp_path, monkeypatch
):
    monkeypatch.setattr(
        deprecation_module, "MANIFEST_PATH", tmp_path / "absent.json"
    )

    assert deprecation_module._load_sunset_schedule() == {}


def test_load_sunset_schedule_returns_empty_dict_on_invalid_json(
    tmp_path, monkeypatch
):
    manifest = tmp_path / "public_manifest.json"
    manifest.write_text("{not json", encoding="utf-8")
    monkeypatch.setattr(deprecation_module, "MANIFEST_PATH", manifest)

    assert deprecation_module._load_sunset_schedule() == {}


def test_load_sunset_schedule_returns_empty_dict_without_deprecations_key(
    tmp_path, monkeypatch
):
    manifest = tmp_path / "public_manifest.json"
    manifest.write_text(json.dumps({"other": 1}), encoding="utf-8")
    monkeypatch.setattr(deprecation_module, "MANIFEST_PATH", manifest)

    assert deprecation_module._load_sunset_schedule() == {}


def test_schedule_entry_helper_matches_decorator_lookup_key(monkeypatch):
    key = "gfl.test.helper.symbol"
    monkeypatch.setitem(
        deprecation_module._SUNSET_SCHEDULE, key, {"migration": "m"}
    )

    assert _schedule_entry("gfl.test.helper", "symbol") == {"migration": "m"}
    assert _schedule_entry("gfl.test.helper", "missing") is None
