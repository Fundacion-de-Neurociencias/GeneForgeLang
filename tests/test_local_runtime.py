#!/usr/bin/env python3
"""Unit tests for geneforgelang.semantic.runtime."""

import pytest

from geneforgelang.semantic.runtime import BeliefState, Epistemic, SemanticRuntime


# ---------------------------------------------------------------------------
# BeliefState
# ---------------------------------------------------------------------------
class TestBeliefState:
    def test_new_belief_state_has_empty_statuses(self):
        state = BeliefState()
        assert state.statuses == {}
        assert isinstance(state.statuses, dict)

    def test_set_and_read_status(self):
        state = BeliefState()
        state.statuses["gene_a"] = "active"
        assert state.statuses["gene_a"] == "active"

    def test_multiple_statuses_coexist(self):
        state = BeliefState()
        state.statuses["gene_a"] = "active"
        state.statuses["gene_b"] = "dormant"
        state.statuses["gene_c"] = "mutated"
        assert state.statuses == {
            "gene_a": "active",
            "gene_b": "dormant",
            "gene_c": "mutated",
        }

    def test_status_can_be_overwritten(self):
        state = BeliefState()
        state.statuses["gene_a"] = "active"
        state.statuses["gene_a"] = "dormant"
        assert state.statuses["gene_a"] == "dormant"
        assert len(state.statuses) == 1

    def test_missing_status_raises_key_error(self):
        state = BeliefState()
        with pytest.raises(KeyError):
            state.statuses["does_not_exist"]

    def test_instances_do_not_share_statuses(self):
        first = BeliefState()
        second = BeliefState()
        first.statuses["gene_a"] = "active"
        assert second.statuses == {}
        assert first.statuses is not second.statuses

    def test_statuses_accept_arbitrary_values(self):
        state = BeliefState()
        state.statuses["counter"] = 3
        state.statuses["flag"] = False
        state.statuses["nested"] = {"deep": [1, 2]}
        assert state.statuses["counter"] == 3
        assert state.statuses["flag"] is False
        assert state.statuses["nested"] == {"deep": [1, 2]}

    def test_clearing_statuses(self):
        state = BeliefState()
        state.statuses["gene_a"] = "active"
        state.statuses.clear()
        assert state.statuses == {}


# ---------------------------------------------------------------------------
# Epistemic
# ---------------------------------------------------------------------------
class TestEpistemic:
    def test_new_epistemic_has_belief_state(self):
        epistemic = Epistemic()
        assert isinstance(epistemic.belief_state, BeliefState)

    def test_belief_state_starts_empty(self):
        epistemic = Epistemic()
        assert epistemic.belief_state.statuses == {}

    def test_belief_state_is_mutable_through_epistemic(self):
        epistemic = Epistemic()
        epistemic.belief_state.statuses["gene_a"] = "active"
        assert epistemic.belief_state.statuses["gene_a"] == "active"

    def test_belief_state_can_be_replaced(self):
        epistemic = Epistemic()
        replacement = BeliefState()
        replacement.statuses["gene_b"] = "dormant"
        epistemic.belief_state = replacement
        assert epistemic.belief_state is replacement
        assert epistemic.belief_state.statuses == {"gene_b": "dormant"}

    def test_instances_do_not_share_belief_state(self):
        first = Epistemic()
        second = Epistemic()
        first.belief_state.statuses["gene_a"] = "active"
        assert second.belief_state.statuses == {}
        assert first.belief_state is not second.belief_state


# ---------------------------------------------------------------------------
# SemanticRuntime
# ---------------------------------------------------------------------------
class TestSemanticRuntime:
    def test_new_runtime_has_epistemic(self):
        runtime = SemanticRuntime()
        assert isinstance(runtime.epistemic, Epistemic)

    def test_runtime_belief_state_starts_empty(self):
        runtime = SemanticRuntime()
        assert runtime.epistemic.belief_state.statuses == {}

    def test_runtime_exposes_full_epistemic_chain(self):
        runtime = SemanticRuntime()
        runtime.epistemic.belief_state.statuses["gene_a"] = "active"
        assert runtime.epistemic.belief_state.statuses["gene_a"] == "active"
        assert isinstance(runtime.epistemic.belief_state, BeliefState)

    def test_runtime_can_swap_epistemic(self):
        runtime = SemanticRuntime()
        replacement = Epistemic()
        replacement.belief_state.statuses["gene_b"] = "dormant"
        runtime.epistemic = replacement
        assert runtime.epistemic is replacement
        assert runtime.epistemic.belief_state.statuses == {"gene_b": "dormant"}

    def test_instances_do_not_share_epistemic(self):
        first = SemanticRuntime()
        second = SemanticRuntime()
        first.epistemic.belief_state.statuses["gene_a"] = "active"
        assert second.epistemic.belief_state.statuses == {}
        assert first.epistemic is not second.epistemic

    def test_multiple_runtimes_track_independent_beliefs(self):
        runtimes = [SemanticRuntime() for _ in range(3)]
        for index, runtime in enumerate(runtimes):
            runtime.epistemic.belief_state.statuses[f"gene_{index}"] = "active"

        for index, runtime in enumerate(runtimes):
            assert runtime.epistemic.belief_state.statuses == {
                f"gene_{index}": "active"
            }

    def test_runtime_survives_repeated_status_updates(self):
        runtime = SemanticRuntime()
        for step in range(5):
            runtime.epistemic.belief_state.statuses["gene_a"] = f"step_{step}"
        assert runtime.epistemic.belief_state.statuses["gene_a"] == "step_4"
        assert len(runtime.epistemic.belief_state.statuses) == 1
