"""Tests for the RFdiffusion plugin's device selection."""

import logging
import os
import sys
from pathlib import Path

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
    def _generate(self, plugin, tmp_path, **kwargs):
        kwargs.setdefault("output_dir", str(tmp_path / "out"))
        return plugin.generate(
            entity="ProteinSequence",
            objective={},
            constraints=[],
            count=2,
            mode="unconditional",
            length=20,
            **kwargs,
        )

    def test_defaults_to_auto(self, plugin, no_gpu, runner, tmp_path):
        candidates = self._generate(plugin, tmp_path)
        assert all(c.metadata["requested_device"] == "auto" for c in candidates)
        assert all(c.metadata["device"] == "cpu" for c in candidates)

    def test_records_fallback_in_metadata(self, plugin, no_gpu, runner, tmp_path):
        candidates = self._generate(plugin, tmp_path, device="cuda")
        assert all(c.metadata["device_fallback"] is True for c in candidates)
        assert all(c.metadata["requested_device"] == "cuda" for c in candidates)
        assert all(c.metadata["device"] == "cpu" for c in candidates)

    def test_invalid_device_raises_from_generate(self, plugin, no_gpu, tmp_path):
        """Rejected before any path is resolved or any subprocess is started."""
        with pytest.raises(ValueError, match="Invalid device"):
            self._generate(plugin, tmp_path, device="gpu")


class TestNormalizeLength:
    @pytest.mark.parametrize(
        "given,expected",
        [(80, (80, 80)), (1, (1, 1)), ([70, 100], (70, 100)), ((70, 100), (70, 100))],
    )
    def test_accepts_size_and_range(self, plugin, given, expected):
        assert plugin._normalize_length(given) == expected

    @pytest.mark.parametrize(
        "bad", [0, -5, "ochenta", 80.5, True, None, [70], [70, 100, 130], [], [70, "cien"]]
    )
    def test_rejects_malformed(self, plugin, bad):
        with pytest.raises(ValueError):
            plugin._normalize_length(bad)

    def test_rejects_inverted_range(self, plugin):
        with pytest.raises(ValueError, match="inverted"):
            plugin._normalize_length([100, 70])


class TestContigMap:
    def test_unconditional_fixed_length(self, plugin):
        assert plugin._build_contig_map("unconditional", length=100) == "[100-100]"

    def test_unconditional_range(self, plugin):
        assert plugin._build_contig_map("unconditional", length=[70, 100]) == "[70-100]"

    def test_scaffolding_passes_motifs_through(self, plugin):
        contig = plugin._build_contig_map(
            "scaffolding", motifs="10-40/A163-181/10-40"
        )
        assert contig == "[10-40/A163-181/10-40]"

    def test_scaffolding_without_motifs_raises(self, plugin):
        with pytest.raises(ValueError, match="motifs"):
            plugin._build_contig_map("scaffolding")

    def test_binder_joins_target_and_new_chain(self, plugin):
        """The '/0 ' chain break is what separates target from binder."""
        contig = plugin._build_contig_map(
            "binder", length=[70, 100], target_region="A1-150"
        )
        assert contig == "[A1-150/0 70-100]"

    def test_binder_with_fixed_length(self, plugin):
        contig = plugin._build_contig_map(
            "binder", length=80, target_region="A1-150"
        )
        assert contig == "[A1-150/0 80-80]"

    def test_binder_motifs_override_the_high_level_fields(self, plugin):
        """The escape hatch for contigs the declarative fields cannot express."""
        contig = plugin._build_contig_map(
            "binder", length=[70, 100], target_region="A1-150", motifs="B5-99/0 50-60"
        )
        assert contig == "[B5-99/0 50-60]"

    def test_binder_without_target_region_or_pdb_raises(self, plugin):
        with pytest.raises(ValueError, match="input_pdb"):
            plugin._build_contig_map("binder", length=80)

    @pytest.mark.parametrize("bad_mode", ["gpu", "", None, "Binder"])
    def test_invalid_mode_raises(self, plugin, bad_mode):
        with pytest.raises(ValueError, match="mode"):
            plugin._build_contig_map(bad_mode, length=80)


def _write_pdb(path, rows):
    """Write a minimal PDB with the fixed columns the format mandates."""
    lines = []
    for index, (chain, residue) in enumerate(rows, start=1):
        lines.append(
            f"ATOM  {index:>5}  CA  GLY {chain}{residue:>4}      "
            f"0.000   0.000   0.000  1.00  0.00"
        )
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return str(path)


class TestInferTargetRegion:
    def test_single_chain_spans_first_to_last_residue(self, plugin, tmp_path):
        pdb = _write_pdb(tmp_path / "diana.pdb", [("A", r) for r in range(1, 151)])
        assert plugin._infer_target_region(pdb) == "A1-150"

    def test_numbering_need_not_start_at_one(self, plugin, tmp_path):
        pdb = _write_pdb(tmp_path / "diana.pdb", [("B", r) for r in (17, 18, 19, 42)])
        assert plugin._infer_target_region(pdb) == "B17-42"

    def test_several_chains_are_refused_not_guessed(self, plugin, tmp_path):
        """Choosing the wrong chain would design against the wrong molecule."""
        pdb = _write_pdb(tmp_path / "complejo.pdb", [("A", 1), ("A", 2), ("B", 1)])
        with pytest.raises(ValueError, match="several chains"):
            plugin._infer_target_region(pdb)

    def test_file_without_atoms_is_refused(self, plugin, tmp_path):
        empty = tmp_path / "vacio.pdb"
        empty.write_text("REMARK nada que ver aqui\n", encoding="utf-8")
        with pytest.raises(ValueError, match="No ATOM records"):
            plugin._infer_target_region(str(empty))

    def test_contig_map_uses_the_inferred_region(self, plugin, tmp_path):
        pdb = _write_pdb(tmp_path / "diana.pdb", [("A", r) for r in range(1, 151)])
        contig = plugin._build_contig_map("binder", length=[70, 100], input_pdb=pdb)
        assert contig == "[A1-150/0 70-100]"


class TestHotspotRes:
    def test_formats_a_residue_list(self, plugin):
        assert plugin._build_hotspot_res(["A59", "A83", "A91"]) == "[A59,A83,A91]"

    def test_strips_whitespace(self, plugin):
        assert plugin._build_hotspot_res([" A59 ", "A83"]) == "[A59,A83]"

    @pytest.mark.parametrize("empty", [None, [], ()])
    def test_absent_hotspots_give_no_argument(self, plugin, empty):
        assert plugin._build_hotspot_res(empty) is None

    def test_a_bare_string_is_refused(self, plugin):
        """'A59,A83' would silently become a single malformed residue."""
        with pytest.raises(ValueError, match="list of residues"):
            plugin._build_hotspot_res("A59,A83")

    def test_empty_residue_is_refused(self, plugin):
        with pytest.raises(ValueError, match="empty residue"):
            plugin._build_hotspot_res(["A59", "  "])


class TestOpenMPWorkaround:
    """KMP_DUPLICATE_LIB_OK is a macOS-only workaround, not a global default."""

    def test_set_on_macos(self, plugin):
        env = plugin._build_subprocess_env("cpu", base_env={}, platform="darwin")
        assert env["KMP_DUPLICATE_LIB_OK"] == "TRUE"

    @pytest.mark.parametrize("platform", ["linux", "win32"])
    def test_absent_elsewhere(self, plugin, platform):
        env = plugin._build_subprocess_env("cpu", base_env={}, platform=platform)
        assert "KMP_DUPLICATE_LIB_OK" not in env

    def test_set_on_macos_with_cuda_too(self, plugin):
        """The clash is between OpenMP runtimes, not about the device."""
        env = plugin._build_subprocess_env("cuda", base_env={}, platform="darwin")
        assert env["KMP_DUPLICATE_LIB_OK"] == "TRUE"

    def test_an_explicit_value_is_respected(self, plugin):
        """The user must be able to switch the workaround off from outside."""
        env = plugin._build_subprocess_env(
            "cpu", base_env={"KMP_DUPLICATE_LIB_OK": "FALSE"}, platform="darwin"
        )
        assert env["KMP_DUPLICATE_LIB_OK"] == "FALSE"

    def test_uses_the_running_platform_by_default(self, plugin, monkeypatch):
        monkeypatch.setattr(rfd.sys, "platform", "darwin")
        env = plugin._build_subprocess_env("cpu", base_env={})
        assert env["KMP_DUPLICATE_LIB_OK"] == "TRUE"


def _fake_install(tmp_path):
    """Lay out the minimum that resolve_rfdiffusion_paths accepts."""
    home = tmp_path / "RFdiffusion"
    (home / "scripts").mkdir(parents=True)
    (home / "scripts" / "run_inference.py").write_text("")
    (home / "models").mkdir()
    python = tmp_path / "env" / "bin" / "python"
    python.parent.mkdir(parents=True)
    python.write_text("")
    return home, python


@pytest.fixture
def install(tmp_path):
    home, python = _fake_install(tmp_path)
    return {
        "home": home,
        "python": python,
        "env": {
            rfd.ENV_HOME: str(home),
            rfd.ENV_PYTHON: str(python),
        },
    }


class TestResolvePaths:
    def test_resolves_every_path(self, install):
        paths = rfd.resolve_rfdiffusion_paths(install["env"])
        assert paths["home"] == install["home"]
        assert paths["python"] == install["python"]
        assert paths["inference_script"] == (
            install["home"] / "scripts" / "run_inference.py"
        )
        assert paths["models"] == install["home"] / "models"

    def test_models_can_live_elsewhere(self, install, tmp_path):
        elsewhere = tmp_path / "big_disk" / "weights"
        elsewhere.mkdir(parents=True)
        env = {**install["env"], rfd.ENV_MODELS: str(elsewhere)}
        assert rfd.resolve_rfdiffusion_paths(env)["models"] == elsewhere

    def test_reads_the_process_environment_by_default(self, install, monkeypatch):
        for key, value in install["env"].items():
            monkeypatch.setenv(key, value)
        monkeypatch.delenv(rfd.ENV_MODELS, raising=False)
        assert rfd.resolve_rfdiffusion_paths()["home"] == install["home"]

    @pytest.mark.parametrize("missing", [rfd.ENV_HOME, rfd.ENV_PYTHON])
    def test_an_unset_variable_is_named_with_an_example(self, install, missing):
        env = {k: v for k, v in install["env"].items() if k != missing}
        with pytest.raises(ValueError) as excinfo:
            rfd.resolve_rfdiffusion_paths(env)
        message = str(excinfo.value)
        assert missing in message
        assert f"export {missing}=" in message

    @pytest.mark.parametrize("blank", ["", "   "])
    def test_a_blank_home_counts_as_unset(self, install, blank):
        env = {**install["env"], rfd.ENV_HOME: blank}
        with pytest.raises(ValueError, match=rfd.ENV_HOME):
            rfd.resolve_rfdiffusion_paths(env)

    def test_home_must_exist(self, install, tmp_path):
        env = {**install["env"], rfd.ENV_HOME: str(tmp_path / "nope")}
        with pytest.raises(ValueError, match="does not exist"):
            rfd.resolve_rfdiffusion_paths(env)

    def test_home_must_hold_the_inference_script(self, install, tmp_path):
        empty = tmp_path / "not_rfdiffusion"
        empty.mkdir()
        env = {**install["env"], rfd.ENV_HOME: str(empty)}
        with pytest.raises(ValueError, match="does not look like an RFdiffusion"):
            rfd.resolve_rfdiffusion_paths(env)

    def test_python_must_exist(self, install, tmp_path):
        env = {**install["env"], rfd.ENV_PYTHON: str(tmp_path / "no" / "python")}
        with pytest.raises(ValueError, match="does not exist"):
            rfd.resolve_rfdiffusion_paths(env)

    def test_an_overridden_models_path_must_exist(self, install, tmp_path):
        env = {**install["env"], rfd.ENV_MODELS: str(tmp_path / "ghost")}
        with pytest.raises(ValueError) as excinfo:
            rfd.resolve_rfdiffusion_paths(env)
        assert rfd.ENV_MODELS in str(excinfo.value)

    def test_a_missing_default_models_dir_says_it_is_the_default(self, install):
        (install["home"] / "models").rmdir()
        with pytest.raises(ValueError) as excinfo:
            rfd.resolve_rfdiffusion_paths(install["env"])
        message = str(excinfo.value)
        assert "default weights directory" in message
        assert rfd.ENV_MODELS in message


_BACKBONE = """ATOM      1  N   GLY A   1      -1.000   2.000   3.000  1.00  0.00           N
ATOM      2  CA  GLY A   1       0.000   2.500   3.500  1.00  0.00           C
ATOM      3  C   GLY A   1       1.000   3.000   4.000  1.00  0.00           C
ATOM      4  O   GLY A   1       2.000   3.500   4.500  1.00  0.00           O
TER
END
"""


@pytest.fixture
def runner(monkeypatch, install):
    """Stand in for the subprocess, writing the backbone RFdiffusion would.

    Returns the list of calls, so tests can inspect the argv that a real run
    would have received without ever launching RFdiffusion.
    """

    calls = []

    def fake_run(self, command, cwd, env, log_path, timeout=None):
        prefix = next(
            argument.split("=", 1)[1]
            for argument in command
            if argument.startswith("inference.output_prefix=")
        )
        Path(f"{prefix}_0.pdb").write_text(_BACKBONE, encoding="utf-8")
        log_path.write_text("stub run\n", encoding="utf-8")
        calls.append(
            {"command": command, "cwd": cwd, "env": env, "timeout": timeout}
        )

    monkeypatch.setattr(RFdiffusionPlugin, "_run_inference", fake_run)
    for key, value in install["env"].items():
        monkeypatch.setenv(key, value)
    monkeypatch.delenv(rfd.ENV_MODELS, raising=False)
    return calls


def _generate(plugin, tmp_path, **kwargs):
    kwargs.setdefault("mode", "unconditional")
    kwargs.setdefault("length", 20)
    kwargs.setdefault("output_dir", str(tmp_path / "out"))
    return plugin.generate(
        entity="ProteinSequence",
        objective=kwargs.pop("objective", {}),
        constraints=kwargs.pop("constraints", []),
        count=kwargs.pop("count", 1),
        **kwargs,
    )


class TestBuildCommand:
    @pytest.fixture
    def paths(self, install):
        return rfd.resolve_rfdiffusion_paths(install["env"])

    def _argument(self, command, key):
        for argument in command:
            if argument.startswith(f"{key}="):
                return argument.split("=", 1)[1]
        return None

    def test_minimal_unconditional_command(self, plugin, paths, tmp_path):
        command = plugin._build_command(paths, tmp_path / "design_0", "[20-20]")
        assert command[0] == str(paths["python"])
        assert command[1] == str(paths["inference_script"])
        assert self._argument(command, "contigmap.contigs") == "[20-20]"
        assert self._argument(command, "inference.num_designs") == "1"
        assert self._argument(command, "inference.model_directory_path") == str(
            paths["models"]
        )
        assert not any(a.startswith("inference.input_pdb=") for a in command)
        assert not any(a.startswith("ppi.hotspot_res=") for a in command)

    def test_binder_command_carries_target_and_hotspots(
        self, plugin, paths, tmp_path
    ):
        command = plugin._build_command(
            paths,
            tmp_path / "design_0",
            "[A1-150/0 70-100]",
            hotspot_res="[A59,A83,A91]",
            input_pdb="/data/target.pdb",
        )
        assert self._argument(command, "inference.input_pdb") == "/data/target.pdb"
        assert self._argument(command, "ppi.hotspot_res") == "[A59,A83,A91]"

    def test_checkpoint_override_is_optional(self, plugin, paths, tmp_path):
        command = plugin._build_command(
            paths, tmp_path / "d", "[20-20]", checkpoint="/w/Complex_base_ckpt.pt"
        )
        assert (
            self._argument(command, "inference.ckpt_override_path")
            == "/w/Complex_base_ckpt.pt"
        )

    def test_extra_args_are_appended_verbatim(self, plugin, paths, tmp_path):
        command = plugin._build_command(
            paths, tmp_path / "d", "[20-20]", extra_args=["denoiser.noise_scale_ca=0"]
        )
        assert command[-1] == "denoiser.noise_scale_ca=0"


class TestGenerateRun:
    def test_candidate_carries_the_backbone_not_a_sequence(
        self, plugin, no_gpu, runner, tmp_path
    ):
        candidate = _generate(plugin, tmp_path)[0]
        assert candidate.structure == _BACKBONE
        assert candidate.sequence == ""
        # RFdiffusion writes a B-factor of 0.00: it has no confidence to give.
        assert candidate.confidence is None

    def test_one_subprocess_per_design_with_distinct_prefixes(
        self, plugin, no_gpu, runner, tmp_path
    ):
        candidates = _generate(plugin, tmp_path, count=3)
        assert len(candidates) == 3
        assert len(runner) == 3
        prefixes = [
            argument
            for call in runner
            for argument in call["command"]
            if argument.startswith("inference.output_prefix=")
        ]
        assert len(set(prefixes)) == 3

    def test_metadata_records_how_the_run_was_made(
        self, plugin, no_gpu, runner, tmp_path
    ):
        candidate = _generate(plugin, tmp_path)[0]
        assert candidate.metadata["source"] == "RFdiffusion"
        assert candidate.metadata["design_index"] == 0
        assert Path(candidate.metadata["pdb_path"]).is_file()
        assert Path(candidate.metadata["log_path"]).is_file()
        assert candidate.metadata["command"] == runner[0]["command"]
        assert candidate.properties["contig_map"] == "[20-20]"

    def test_results_are_written_where_asked(self, plugin, no_gpu, runner, tmp_path):
        target = tmp_path / "mis_resultados"
        candidate = _generate(plugin, tmp_path, output_dir=str(target))[0]
        assert Path(candidate.metadata["pdb_path"]).parent == target.resolve()

    def test_subprocess_runs_in_the_output_dir(self, plugin, no_gpu, runner, tmp_path):
        """Keeps Hydra's own run directories next to the results."""
        _generate(plugin, tmp_path)
        assert Path(runner[0]["cwd"]) == (tmp_path / "out").resolve()

    def test_cpu_run_hides_cuda_from_the_subprocess(
        self, plugin, no_gpu, runner, tmp_path
    ):
        _generate(plugin, tmp_path)
        assert runner[0]["env"]["CUDA_VISIBLE_DEVICES"] == ""
        assert runner[0]["env"]["DGLBACKEND"] == "pytorch"

    def test_binder_passes_hotspots_through(self, plugin, no_gpu, runner, tmp_path):
        target = tmp_path / "diana.pdb"
        target.write_text(_BACKBONE, encoding="utf-8")
        candidate = _generate(
            plugin,
            tmp_path,
            mode="binder",
            input_pdb=str(target),
            length=[70, 100],
            hotspots=["A59", "A83"],
        )[0]
        assert candidate.metadata["hotspot_res"] == "[A59,A83]"
        assert candidate.properties["contig_map"] == "[A1-1/0 70-100]"

    def test_missing_input_pdb_fails_before_launching(self, plugin, no_gpu, runner, tmp_path):
        with pytest.raises(ValueError, match="input_pdb does not exist"):
            _generate(
                plugin,
                tmp_path,
                mode="binder",
                input_pdb=str(tmp_path / "no_existe.pdb"),
                length=[70, 100],
            )
        assert runner == []

    @pytest.mark.parametrize("bad_count", [0, -1, 1.5, True])
    def test_count_must_be_a_positive_integer(
        self, plugin, no_gpu, runner, tmp_path, bad_count
    ):
        with pytest.raises(ValueError, match="count must be a positive integer"):
            _generate(plugin, tmp_path, count=bad_count)

    def test_an_objective_is_warned_about_not_silently_ignored(
        self, plugin, no_gpu, runner, tmp_path, caplog
    ):
        with caplog.at_level(logging.WARNING, logger=rfd.logger.name):
            _generate(plugin, tmp_path, objective={"maximize": "binding_affinity"})
        assert "does not optimise objectives" in caplog.text

    def test_a_backbone_that_never_appeared_is_an_error(
        self, plugin, no_gpu, monkeypatch, install, tmp_path
    ):
        """A silent success with no PDB must not become an empty candidate."""
        for key, value in install["env"].items():
            monkeypatch.setenv(key, value)
        monkeypatch.delenv(rfd.ENV_MODELS, raising=False)
        monkeypatch.setattr(
            RFdiffusionPlugin,
            "_run_inference",
            lambda self, command, cwd, env, log_path, timeout=None: None,
        )
        with pytest.raises(RuntimeError, match="wrote no PDB"):
            _generate(plugin, tmp_path)

    def test_wrong_entity_is_refused(self, plugin, no_gpu, runner, tmp_path):
        with pytest.raises(ValueError, match="only supports ProteinSequence"):
            plugin.generate(
                entity="DNASequence",
                objective={},
                constraints=[],
                count=1,
                mode="unconditional",
                length=20,
            )


class TestRunInference:
    """The subprocess seam itself, exercised with a real trivial process."""

    def _command(self, code):
        return [sys.executable, "-c", code]

    def test_output_is_written_to_the_log(self, plugin, tmp_path):
        log = tmp_path / "run.log"
        plugin._run_inference(
            self._command("print('hola desde el subproceso')"),
            cwd=tmp_path,
            env=dict(os.environ),
            log_path=log,
        )
        assert "hola desde el subproceso" in log.read_text(encoding="utf-8")

    def test_failure_raises_with_the_exit_code_and_the_tail(self, plugin, tmp_path):
        log = tmp_path / "run.log"
        code = "import sys; sys.stderr.write('ValueError: contig invalido\\n'); sys.exit(3)"
        with pytest.raises(RuntimeError) as excinfo:
            plugin._run_inference(
                self._command(code), cwd=tmp_path, env=dict(os.environ), log_path=log
            )
        message = str(excinfo.value)
        assert "exit code 3" in message
        assert "contig invalido" in message
        assert str(log) in message
        assert "contig invalido" in log.read_text(encoding="utf-8")

    def test_timeout_explains_that_cpu_runs_are_slow(self, plugin, tmp_path):
        with pytest.raises(RuntimeError, match="exceeded its timeout"):
            plugin._run_inference(
                self._command("import time; time.sleep(5)"),
                cwd=tmp_path,
                env=dict(os.environ),
                log_path=tmp_path / "run.log",
                timeout=0.5,
            )

    def test_an_unlaunchable_command_names_the_command(self, plugin, tmp_path):
        with pytest.raises(RuntimeError, match="could not be launched"):
            plugin._run_inference(
                [str(tmp_path / "no_such_binary")],
                cwd=tmp_path,
                env=dict(os.environ),
                log_path=tmp_path / "run.log",
            )


class TestPrepareOutputDir:
    def test_creates_the_requested_directory(self, plugin, tmp_path):
        target = plugin._prepare_output_dir(tmp_path / "a" / "b")
        assert target.is_dir()
        assert target == (tmp_path / "a" / "b").resolve()

    def test_an_existing_directory_is_reused(self, plugin, tmp_path):
        (tmp_path / "out").mkdir()
        assert plugin._prepare_output_dir(tmp_path / "out").is_dir()

    def test_each_default_run_gets_its_own_directory(self, plugin, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        target = plugin._prepare_output_dir()
        assert target.is_dir()
        assert target.parent == (tmp_path / "rfdiffusion_outputs").resolve()
