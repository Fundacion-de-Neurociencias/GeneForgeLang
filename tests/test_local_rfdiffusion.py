"""Unit tests for geneforgelang.plugins.rfdiffusion."""

import shutil
from pathlib import Path

import pytest

from geneforgelang.plugins.interfaces import EntityType
from geneforgelang.plugins.rfdiffusion import (
    DependencyMissingError,
    RFdiffusionPlugin,
    _ENTRYPOINT_NAMES,
)


# ---------------------------------------------------------------------------
# Plugin metadata
# ---------------------------------------------------------------------------
def test_plugin_metadata():
    plugin = RFdiffusionPlugin()
    assert plugin.name == "rfdiffusion"
    assert plugin.version == "1.0.0"
    assert plugin.supported_entities == [EntityType.PROTEIN_SEQUENCE]


def test_dependency_missing_error_is_runtime_error():
    assert issubclass(DependencyMissingError, RuntimeError)


# ---------------------------------------------------------------------------
# _resolve_device
# ---------------------------------------------------------------------------
def test_resolve_device_cpu():
    plugin = RFdiffusionPlugin()
    assert plugin._resolve_device("cpu") == "cpu"


def test_resolve_device_invalid():
    plugin = RFdiffusionPlugin()
    with pytest.raises(ValueError, match="Invalid device"):
        plugin._resolve_device("tpu")


def test_resolve_device_gpu_no_torch(monkeypatch):
    import geneforgelang.plugins.rfdiffusion as mod

    monkeypatch.setattr(mod, "torch", None)
    plugin = RFdiffusionPlugin()
    assert plugin._resolve_device("gpu") == "cpu"


def test_resolve_device_gpu_cuda_unavailable(monkeypatch):
    import geneforgelang.plugins.rfdiffusion as mod

    class FakeCuda:
        @staticmethod
        def is_available():
            return False

    class FakeTorch:
        cuda = FakeCuda

    monkeypatch.setattr(mod, "torch", FakeTorch)
    plugin = RFdiffusionPlugin()
    assert plugin._resolve_device("gpu") == "cpu"


def test_resolve_device_gpu_cuda_available(monkeypatch):
    import geneforgelang.plugins.rfdiffusion as mod

    class FakeCuda:
        @staticmethod
        def is_available():
            return True

    class FakeTorch:
        cuda = FakeCuda

    monkeypatch.setattr(mod, "torch", FakeTorch)
    plugin = RFdiffusionPlugin()
    assert plugin._resolve_device("gpu") == "cuda"


# ---------------------------------------------------------------------------
# _locate_entrypoint
# ---------------------------------------------------------------------------
def test_locate_entrypoint_file(tmp_path):
    f = tmp_path / "run_inference.py"
    f.write_text("")
    assert RFdiffusionPlugin._locate_entrypoint(f) == f


@pytest.mark.parametrize("entrypoint_name", _ENTRYPOINT_NAMES)
def test_locate_entrypoint_dir_with_entrypoint(tmp_path, entrypoint_name):
    d = tmp_path / "rfdiffusion"
    d.mkdir()
    entry = d / entrypoint_name
    entry.write_text("")
    assert RFdiffusionPlugin._locate_entrypoint(d) == entry


def test_locate_entrypoint_dir_nested(tmp_path):
    d = tmp_path / "rfdiffusion"
    nested = d / "scripts"
    nested.mkdir(parents=True)
    entry = nested / "main.py"
    entry.write_text("")
    assert RFdiffusionPlugin._locate_entrypoint(d) == entry


def test_locate_entrypoint_missing(tmp_path):
    missing = tmp_path / "nonexistent"
    assert RFdiffusionPlugin._locate_entrypoint(missing) is None


def test_locate_entrypoint_dir_no_entrypoint(tmp_path):
    d = tmp_path / "rfdiffusion"
    d.mkdir()
    (d / "readme.txt").write_text("")
    assert RFdiffusionPlugin._locate_entrypoint(d) is None


def test_locate_entrypoint_scan_limit(tmp_path, monkeypatch):
    import geneforgelang.plugins.rfdiffusion as mod

    monkeypatch.setattr(mod, "_MAX_ENTRYPOINT_SCAN", 2)
    d = tmp_path / "rfdiffusion"
    nested = d / "sub"
    nested.mkdir(parents=True)
    for i in range(3):
        (nested / f"file{i}.txt").write_text("")
    entry = nested / "run_inference.py"
    entry.write_text("")
    # Scan limit of 2 means the entrypoint (4th file alphabetically) is never reached.
    assert RFdiffusionPlugin._locate_entrypoint(d) is None


# ---------------------------------------------------------------------------
# _resolve_engine
# ---------------------------------------------------------------------------
def test_resolve_engine_from_kwarg(tmp_path):
    plugin = RFdiffusionPlugin()
    f = tmp_path / "run_inference.py"
    f.write_text("")
    assert plugin._resolve_engine({"engine_path": str(f)}) == f


def test_resolve_engine_kwarg_aliases(tmp_path):
    plugin = RFdiffusionPlugin()
    f = tmp_path / "run_inference.py"
    f.write_text("")
    for alias in (
        "engine_path",
        "engine",
        "executable",
        "rfdiffusion_path",
        "rfdiffusion_executable",
        "script",
        "run_script",
    ):
        result = plugin._resolve_engine({alias: str(f)})
        assert result == f, f"Failed for alias {alias}"


def test_resolve_engine_from_env(tmp_path, monkeypatch):
    plugin = RFdiffusionPlugin()
    f = tmp_path / "inference.py"
    f.write_text("")
    monkeypatch.setenv("RFDIFFUSION_PATH", str(f))
    assert plugin._resolve_engine({}) == f


def test_resolve_engine_prefers_kwargs_over_env(tmp_path, monkeypatch):
    plugin = RFdiffusionPlugin()
    kwarg_file = tmp_path / "kwarg_entry.py"
    kwarg_file.write_text("")
    env_file = tmp_path / "env_entry.py"
    env_file.write_text("")
    monkeypatch.setenv("RFDIFFUSION_PATH", str(env_file))
    assert plugin._resolve_engine({"engine_path": str(kwarg_file)}) == kwarg_file


def test_resolve_engine_none(monkeypatch):
    plugin = RFdiffusionPlugin()
    for var in ("RFDIFFUSION_PATH", "RFDIFFUSION_HOME", "RF_DIFFUSION_PATH", "RF_DIFFUSION_HOME"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setattr(shutil, "which", lambda x: None)
    monkeypatch.setattr(plugin, "_locate_installed_package", lambda: None)
    assert plugin._resolve_engine({}) is None


# ---------------------------------------------------------------------------
# generate — validation
# ---------------------------------------------------------------------------
def test_generate_invalid_entity():
    plugin = RFdiffusionPlugin()
    with pytest.raises(ValueError, match="only supports ProteinSequence"):
        plugin.generate("DNA", {}, [], 1, mode="unconditional")


def test_generate_invalid_mode():
    plugin = RFdiffusionPlugin()
    with pytest.raises(ValueError, match="Invalid or missing 'mode'"):
        plugin.generate(EntityType.PROTEIN_SEQUENCE.value, {}, [], 1, mode="invalid")


def test_generate_missing_mode():
    plugin = RFdiffusionPlugin()
    with pytest.raises(ValueError, match="Invalid or missing 'mode'"):
        plugin.generate(EntityType.PROTEIN_SEQUENCE.value, {}, [], 1)


# ---------------------------------------------------------------------------
# generate — simulated fallback (no engine)
# ---------------------------------------------------------------------------
def test_generate_simulated(monkeypatch):
    plugin = RFdiffusionPlugin()
    monkeypatch.setattr(plugin, "_resolve_engine", lambda kwargs: None)
    candidates = plugin.generate(
        EntityType.PROTEIN_SEQUENCE.value,
        {},
        [],
        3,
        mode="unconditional",
        length=50,
    )
    assert len(candidates) == 3
    for i, c in enumerate(candidates):
        assert c.sequence == "X" * 50
        assert c.metadata["evidence_status"] == "simulated"
        assert c.metadata["design_index"] == i
        assert c.confidence is None


def test_generate_simulated_default_length(monkeypatch):
    plugin = RFdiffusionPlugin()
    monkeypatch.setattr(plugin, "_resolve_engine", lambda kwargs: None)
    candidates = plugin.generate(
        EntityType.PROTEIN_SEQUENCE.value,
        {},
        [],
        2,
        mode="binder",
    )
    assert len(candidates) == 2
    for c in candidates:
        assert c.sequence == "X" * 100


def test_generate_simulated_non_int_length(monkeypatch):
    plugin = RFdiffusionPlugin()
    monkeypatch.setattr(plugin, "_resolve_engine", lambda kwargs: None)
    candidates = plugin.generate(
        EntityType.PROTEIN_SEQUENCE.value,
        {},
        [],
        1,
        mode="unconditional",
        length="50",
    )
    assert candidates[0].sequence == "X" * 100


def test_generate_require_engine(monkeypatch):
    plugin = RFdiffusionPlugin()
    monkeypatch.setattr(plugin, "_resolve_engine", lambda kwargs: None)
    with pytest.raises(DependencyMissingError, match="RFdiffusion engine not found"):
        plugin.generate(
            EntityType.PROTEIN_SEQUENCE.value,
            {},
            [],
            1,
            mode="unconditional",
            require_engine=True,
        )


def test_generate_device_metadata(monkeypatch):
    plugin = RFdiffusionPlugin()
    monkeypatch.setattr(plugin, "_resolve_engine", lambda kwargs: None)
    candidates = plugin.generate(
        EntityType.PROTEIN_SEQUENCE.value,
        {},
        [],
        1,
        mode="unconditional",
        device="cpu",
    )
    assert candidates[0].metadata["device"] == "cpu"
    assert candidates[0].metadata["requested_device"] == "cpu"


def test_generate_modes_accepted(monkeypatch):
    plugin = RFdiffusionPlugin()
    monkeypatch.setattr(plugin, "_resolve_engine", lambda kwargs: None)
    for mode in ("unconditional", "scaffolding", "binder"):
        candidates = plugin.generate(
            EntityType.PROTEIN_SEQUENCE.value,
            {},
            [],
            1,
            mode=mode,
        )
        assert len(candidates) == 1
        assert candidates[0].properties["mode"] == mode
