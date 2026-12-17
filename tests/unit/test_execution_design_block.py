"""Tests for how the execution engine forwards a design block to a plugin."""

import pytest

from geneforgelang.core.execution import ExecutionError, GFLExecutionEngine


class SpyGenerator:
    """Records exactly what generate() was called with."""

    def __init__(self):
        self.calls = []

    def generate(self, entity, objective, constraints, count, **kwargs):
        self.calls.append(
            {
                "entity": entity,
                "objective": objective,
                "constraints": constraints,
                "count": count,
                "kwargs": kwargs,
            }
        )
        return ["candidate"]


class StubRegistry:
    """Minimal stand-in for PluginRegistry."""

    def __init__(self, generator=None):
        self._generator = generator

    def get_generator(self, name):
        if self._generator is None:
            raise ValueError(f"no generator named {name}")
        return self._generator

    def list_generators(self):
        return ["rfdiffusion"]


@pytest.fixture
def engine():
    return GFLExecutionEngine()


@pytest.fixture
def spy():
    return SpyGenerator()


def _binder_block():
    """A binder design block as the validator accepts it."""
    return {
        "design_type": "protein_design",
        "entity": "ProteinSequence",
        "model": "rfdiffusion",
        "objective": {"maximize": "binding_affinity"},
        "count": 3,
        "output": "candidatos",
        "protein_design": {
            "mode": "binder",
            "input_pdb": "/ruta/diana.pdb",
            "device": "cpu",
            "constraints": {"hotspots": ["A59", "A83", "A91"]},
        },
    }


class TestProteinDesignForwarding:
    def test_hotspots_reach_the_plugin(self, engine, spy):
        """The whole point of binder mode: without hotspots the plugin is blind."""
        engine.execute_design_block(_binder_block(), StubRegistry(spy))

        kwargs = spy.calls[0]["kwargs"]
        assert kwargs["hotspots"] == ["A59", "A83", "A91"]

    def test_nested_constraints_key_is_not_forwarded_verbatim(self, engine, spy):
        """Forwarding it under its own name would collide with the generic one."""
        engine.execute_design_block(_binder_block(), StubRegistry(spy))

        assert "constraints" not in spy.calls[0]["kwargs"]

    def test_generic_constraints_still_arrive_as_the_named_argument(self, engine, spy):
        block = _binder_block()
        block["constraints"] = ["length < 120"]

        engine.execute_design_block(block, StubRegistry(spy))

        assert spy.calls[0]["constraints"] == ["length < 120"]

    def test_protein_design_fields_are_forwarded(self, engine, spy):
        engine.execute_design_block(_binder_block(), StubRegistry(spy))

        kwargs = spy.calls[0]["kwargs"]
        assert kwargs["mode"] == "binder"
        assert kwargs["input_pdb"] == "/ruta/diana.pdb"
        assert kwargs["device"] == "cpu"

    def test_top_level_key_wins_over_nested_one(self, engine, spy):
        """A nested constraint must not silently shadow an explicit field."""
        block = _binder_block()
        block["protein_design"]["length"] = 80
        block["protein_design"]["constraints"]["length"] = 999

        engine.execute_design_block(block, StubRegistry(spy))

        assert spy.calls[0]["kwargs"]["length"] == 80

    def test_block_without_nested_constraints_still_works(self, engine, spy):
        block = _binder_block()
        del block["protein_design"]["constraints"]

        engine.execute_design_block(block, StubRegistry(spy))

        assert "hotspots" not in spy.calls[0]["kwargs"]
        assert spy.calls[0]["kwargs"]["mode"] == "binder"


class TestEngineBasics:
    def test_result_is_stored_under_the_output_name(self, engine, spy):
        engine.execute_design_block(_binder_block(), StubRegistry(spy))

        assert engine.workflow_state["candidatos"] == ["candidate"]

    def test_missing_model_is_an_error(self, engine, spy):
        with pytest.raises(ExecutionError, match="missing 'model'"):
            engine.execute_design_block({"entity": "ProteinSequence"}, StubRegistry(spy))

    def test_unknown_model_is_an_error(self, engine):
        with pytest.raises(ExecutionError, match="not available"):
            engine.execute_design_block(_binder_block(), StubRegistry(None))

    def test_standard_design_forwards_no_protein_kwargs(self, engine, spy):
        block = {
            "entity": "ProteinSequence",
            "model": "otro_plugin",
            "objective": {},
            "count": 2,
            "protein_design": {"mode": "binder"},
        }

        engine.execute_design_block(block, StubRegistry(spy))

        assert spy.calls[0]["kwargs"] == {}


class TestPluginErrorsReachTheUser:
    """A plugin's own diagnosis must survive the execution engine.

    These errors are the only guidance a user gets when RFdiffusion is not
    configured, so they must not be replaced by a generic message.
    """

    class _FailingGenerator:
        def __init__(self, error):
            self._error = error

        def generate(self, **kwargs):
            raise self._error

    def _registry_raising(self, error):
        generator = self._FailingGenerator(error)

        class Registry:
            def get_generator(self, name):
                return generator

            def list_generators(self):
                return ["rfdiffusion"]

        return Registry()

    def _block(self):
        return {
            "design_type": "protein_design",
            "model": "rfdiffusion",
            "entity": "ProteinSequence",
            "count": 1,
            "protein_design": {"mode": "unconditional", "length": 20},
        }

    def test_a_configuration_error_is_not_reported_as_a_missing_model(self, engine):
        message = "the environment variable GFL_RFDIFFUSION_HOME is not set"
        registry = self._registry_raising(ValueError(message))
        with pytest.raises(ExecutionError) as excinfo:
            engine.execute_design_block(self._block(), registry)
        assert message in str(excinfo.value)
        assert "not available" not in str(excinfo.value)

    def test_the_original_exception_stays_chained(self, engine):
        original = ValueError("input_pdb does not exist: /ruta/mala.pdb")
        registry = self._registry_raising(original)
        with pytest.raises(ExecutionError) as excinfo:
            engine.execute_design_block(self._block(), registry)
        assert excinfo.value.__cause__ is original

    def test_a_runtime_failure_is_also_carried_through(self, engine):
        """RFdiffusion exiting non-zero raises RuntimeError, not ValueError."""
        registry = self._registry_raising(RuntimeError("exit code 3"))
        with pytest.raises(ExecutionError, match="exit code 3"):
            engine.execute_design_block(self._block(), registry)

    def test_an_unknown_model_still_says_so(self, engine):
        class Registry:
            def get_generator(self, name):
                raise ValueError(f"unknown generator: {name}")

            def list_generators(self):
                return ["otro"]

        with pytest.raises(ExecutionError, match="not available"):
            engine.execute_design_block(self._block(), Registry())
