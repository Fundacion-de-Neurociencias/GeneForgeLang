"""Tests for the RFdiffusion plugin's device selection."""

import logging

import pytest

from geneforgelang.plugins import rfdiffusion as rfd
from geneforgelang.plugins.rfdiffusion import RFdiffusionPlugin


@pytest.fixture
def plugin():
    return RFdiffusionPlugin()


@pytest.fixture
def no_gpu(monkeypatch):
    """Simulate a machine with neither CUDA nor MPS."""
    monkeypatch.setattr(rfd, "_detect_accelerators", lambda: (False, False))


@pytest.fixture
def cuda_gpu(monkeypatch):
    """Simulate a machine with a CUDA device."""
    monkeypatch.setattr(rfd, "_detect_accelerators", lambda: (True, False))


@pytest.fixture
def mps_only(monkeypatch):
    """Simulate Apple Silicon: MPS present, CUDA absent."""
    monkeypatch.setattr(rfd, "_detect_accelerators", lambda: (False, True))


class TestResolveDevice:
    def test_cpu_requested_stays_cpu_even_with_gpu(self, plugin, cuda_gpu):
        info = plugin._resolve_device("cpu")
        assert info["device"] == "cpu"
        assert info["requested_device"] == "cpu"
        assert info["device_fallback"] is False

    def test_cuda_requested_and_available(self, plugin, cuda_gpu):
        info = plugin._resolve_device("cuda")
        assert info["device"] == "cuda"
        assert info["device_fallback"] is False

    def test_cuda_requested_without_gpu_falls_back(self, plugin, no_gpu, caplog):
        with caplog.at_level(logging.WARNING, logger=rfd.__name__):
            info = plugin._resolve_device("cuda")

        assert info["device"] == "cpu"
        assert info["requested_device"] == "cuda"
        assert info["device_fallback"] is True
        assert "no CUDA device is available" in caplog.text

    def test_auto_picks_cuda_when_available(self, plugin, cuda_gpu):
        info = plugin._resolve_device("auto")
        assert info["device"] == "cuda"
        assert info["device_fallback"] is False

    def test_auto_falls_to_cpu_without_gpu_and_is_not_a_fallback(self, plugin, no_gpu):
        info = plugin._resolve_device("auto")
        assert info["device"] == "cpu"
        assert info["device_fallback"] is False

    def test_mps_is_reported_but_not_used(self, plugin, mps_only, caplog):
        """RFdiffusion cannot use Metal, so MPS must not be selected."""
        with caplog.at_level(logging.WARNING, logger=rfd.__name__):
            info = plugin._resolve_device("cuda")

        assert info["device"] == "cpu"
        assert "MPS" in caplog.text

    @pytest.mark.parametrize("bad", ["gpu", "CUDA", "metal", "", None, 3])
    def test_invalid_device_raises(self, plugin, bad):
        with pytest.raises(ValueError, match="Invalid device"):
            plugin._resolve_device(bad)


class TestSubprocessEnv:
    def test_cpu_hides_cuda_devices(self, plugin):
        env = plugin._build_subprocess_env("cpu", base_env={})
        assert env["CUDA_VISIBLE_DEVICES"] == ""
        assert env["DGLBACKEND"] == "pytorch"

    def test_cuda_does_not_hide_devices(self, plugin):
        env = plugin._build_subprocess_env("cuda", base_env={})
        assert "CUDA_VISIBLE_DEVICES" not in env
        assert env["DGLBACKEND"] == "pytorch"

    def test_base_env_is_not_mutated(self, plugin):
        base = {"PATH": "/usr/bin"}
        env = plugin._build_subprocess_env("cpu", base_env=base)
        assert base == {"PATH": "/usr/bin"}
        assert env["PATH"] == "/usr/bin"


class TestGenerateDeviceMetadata:
    def _generate(self, plugin, **kwargs):
        return plugin.generate(
            entity="ProteinSequence",
            objective={"maximize": "diversity"},
            constraints=[],
            count=2,
            mode="unconditional",
            length=20,
            **kwargs,
        )

    def test_defaults_to_auto(self, plugin, no_gpu):
        candidates = self._generate(plugin)
        assert all(c.metadata["requested_device"] == "auto" for c in candidates)
        assert all(c.metadata["device"] == "cpu" for c in candidates)

    def test_records_fallback_in_metadata(self, plugin, no_gpu):
        candidates = self._generate(plugin, device="cuda")
        assert all(c.metadata["device_fallback"] is True for c in candidates)
        assert all(c.metadata["requested_device"] == "cuda" for c in candidates)
        assert all(c.metadata["device"] == "cpu" for c in candidates)

    def test_invalid_device_raises_from_generate(self, plugin, no_gpu):
        with pytest.raises(ValueError, match="Invalid device"):
            self._generate(plugin, device="gpu")
