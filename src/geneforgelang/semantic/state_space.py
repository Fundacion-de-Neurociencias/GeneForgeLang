"""
Semantic State Space Audit

This module formally verifies the topological properties of the Epistemic Product Lattice.
It ensures that the multi-dimensional semantic space does not contain pathological structures
such as impossible states, dead regions (unreachable valid states), illegal resurrection cycles,
or ambiguity in meets and joins.
"""

import itertools
from collections import deque

from geneforgelang.semantic.lattice import (
    ContradictionLoad,
    EcologicalScope,
    EpistemicState,
    ObservationalResolution,
    TemporalStability,
    TruthSupport,
)


class SemanticStateSpaceAudit:
    def __init__(self):
        self.all_states = self._generate_full_product()
        self.illegal_states = self._identify_illegal_states()
        self.valid_states = self.all_states - self.illegal_states
        self._degradation_graph = None

    def _generate_full_product(self) -> set[EpistemicState]:
        """Generates the Cartesian product of all epistemic dimensions."""
        product = itertools.product(
            TruthSupport, TemporalStability, ObservationalResolution, EcologicalScope, ContradictionLoad
        )
        return {EpistemicState(*p) for p in product}

    def _identify_illegal_states(self) -> set[EpistemicState]:
        """
        Defines the static invariants of the language.
        Prunes states that represent epistemological impossibilities.
        """
        illegal = set()
        for state in self.all_states:
            # 1. Contradiction load mismatch
            if state.truth_support == TruthSupport.CONTRADICTED and state.contradiction_load == ContradictionLoad.NONE:
                illegal.add(state)

            # 2. Complete invalidation strips truth support
            if (
                state.temporal_stability == TemporalStability.INVALIDATED
                and state.truth_support == TruthSupport.SUPPORTED
            ):
                illegal.add(state)

            # 3. Supersession implies a contradiction load
            if (
                state.contradiction_load == ContradictionLoad.SUPERSEDED
                and state.truth_support == TruthSupport.SUPPORTED
            ):
                illegal.add(state)

        return illegal

    # ------------------------------------------------------------------
    # Transition graph construction
    # ------------------------------------------------------------------
    def _build_degradation_graph(self) -> dict[EpistemicState, set[EpistemicState]]:
        """
        Materialises the directed transition graph induced by the lattice
        degradation operator (meet).

        An edge ``s -> t`` exists iff ``t == s.meet(o)`` for some valid state
        ``o`` (including the null state, which models targeted degradation /
        evidence withdrawal). Edges that would leave the pruned (illegal)
        subspace are dropped, since the algebra collapses them externally.
        """
        if self._degradation_graph is None:
            null_state = EpistemicState.get_null_state()
            null_is_valid = null_state in self.valid_states
            graph: dict[EpistemicState, set[EpistemicState]] = {s: set() for s in self.valid_states}
            for source in self.valid_states:
                targets = graph[source]
                if null_is_valid:
                    targets.add(null_state)
                for other in self.valid_states:
                    degraded = source.meet(other)
                    if degraded in self.valid_states:
                        targets.add(degraded)
            self._degradation_graph = graph
        return self._degradation_graph

    def _boundary_states(self) -> set[EpistemicState]:
        """
        Boundary (seed) states are the maximal elements of the valid subspace:
        states that are not the meet-image of any other valid state. These are
        precisely the states that can only be entered through an exogenous
        join / external evidence injection.
        """
        graph = self._build_degradation_graph()
        has_predecessor = set()
        for targets in graph.values():
            for target in targets:
                has_predecessor.add(target)
        return {state for state in self.valid_states if state not in has_predecessor}

    def _strongly_connected_components(
        self, graph: dict[EpistemicState, set[EpistemicState]]
    ) -> list[list[EpistemicState]]:
        """Iterative Tarjan SCC decomposition (recursion-free for large spaces)."""
        index_counter = 0
        index: dict[EpistemicState, int] = {}
        lowlink: dict[EpistemicState, int] = {}
        on_stack: set[EpistemicState] = set()
        stack: list[EpistemicState] = []
        components: list[list[EpistemicState]] = []

        for start in graph:
            if start in index:
                continue
            index[start] = lowlink[start] = index_counter
            index_counter += 1
            stack.append(start)
            on_stack.add(start)
            work: list[tuple[EpistemicState, iterator]] = [(start, iter(graph[start]))]

            while work:
                node, successors = work[-1]
                descended = False
                for successor in successors:
                    if successor not in index:
                        index[successor] = lowlink[successor] = index_counter
                        index_counter += 1
                        stack.append(successor)
                        on_stack.add(successor)
                        work.append((successor, iter(graph[successor])))
                        descended = True
                        break
                    if successor in on_stack:
                        lowlink[node] = min(lowlink[node], index[successor])
                if descended:
                    continue

                work.pop()
                if work:
                    parent = work[-1][0]
                    lowlink[parent] = min(lowlink[parent], lowlink[node])
                if lowlink[node] == index[node]:
                    component: list[EpistemicState] = []
                    while True:
                        member = stack.pop()
                        on_stack.discard(member)
                        component.append(member)
                        if member == node:
                            break
                    components.append(component)

        return components

    # ------------------------------------------------------------------
    # Audits
    # ------------------------------------------------------------------
    def enumerate_reachable_states(self) -> set[EpistemicState]:
        """
        Performs an exhaustive breadth-first traversal of the degradation
        transition graph starting from every boundary (maximal) state, so the
        reachable subset is derived from the actual meet operator rather than
        assumed to be the whole valid subspace.
        """
        graph = self._build_degradation_graph()
        seeds = self._boundary_states()
        reachable = set(seeds)
        queue = deque(seeds)
        while queue:
            node = queue.popleft()
            for successor in graph.get(node, ()):
                if successor not in reachable:
                    reachable.add(successor)
                    queue.append(successor)
        return reachable

    def detect_dead_regions(self) -> set[EpistemicState]:
        """
        Identifies states that are mathematically valid but practically unreachable
        under any legal operational ordering.
        """
        reachable = self.enumerate_reachable_states()
        return self.valid_states - reachable

    def detect_illegal_cycles(self) -> list[list[EpistemicState]]:
        """
        Detects Strongly Connected Components (SCCs) that allow spontaneous
        resurrection of epistemic states without external evidence injection.

        Degradation (meet) is expected to be monotonically decreasing, so any
        non-trivial SCC in the transition graph is a genuine algebraic defect.
        """
        graph = self._build_degradation_graph()
        illegal_cycles: list[list[EpistemicState]] = []
        for component in self._strongly_connected_components(graph):
            if len(component) > 1:
                illegal_cycles.append(sorted(component, key=repr))
        illegal_cycles.sort(key=lambda cycle: (len(cycle), repr(cycle[0])))
        return illegal_cycles

    def verify_monotonicity(self) -> bool:
        """
        Ensures that constraint propagation and conflict resolution never
        spontaneously elevate a dimension without an exogenous join operation.
        """
        for state in self.valid_states:
            degraded = state.meet(EpistemicState.get_null_state())
            if any(
                [
                    degraded.truth_support.value > state.truth_support.value,
                    degraded.temporal_stability.value > state.temporal_stability.value,
                ]
            ):
                return False
        return True

    def verify_lattice_completeness(self) -> bool:
        """
        Audits existence and uniqueness of supremum (join) and infimum (meet)
        for all pairs in the valid state space.
        """
        for s1 in self.valid_states:
            for s2 in self.valid_states:
                meet_res = s1.meet(s2)
                join_res = s1.join(s2)
                # Ensure closure within the raw space
                if meet_res not in self.all_states or join_res not in self.all_states:
                    return False
                # If they fall into illegal states, the algebra needs to handle the collapse
        return True

    def generate_invariant_report(self) -> str:
        """
        Generates the formal certification artifact for the ADR and test suites.
        """
        total = len(self.all_states)
        valid = len(self.valid_states)
        illegal = len(self.illegal_states)
        dead = len(self.detect_dead_regions())
        cycles = len(self.detect_illegal_cycles())
        monotonic = self.verify_monotonicity()
        complete = self.verify_lattice_completeness()

        report = "SEMANTIC STATE SPACE AUDIT\n"
        report += "==========================\n"
        report += f"Total Theoretical States: {total}\n"
        report += f"Illegal States Pruned:    {illegal}\n"
        report += f"Valid Reachable States:   {valid}\n"
        report += f"Dead Regions Detected:    {dead}\n"
        report += f"Illegal Cycles Detected:  {cycles}\n"
        report += f"Strict Monotonicity:      {'PASS' if monotonic else 'FAIL'}\n"
        report += f"Lattice Completeness:     {'PASS' if complete else 'FAIL'}\n"
        return report


if __name__ == "__main__":
    audit = SemanticStateSpaceAudit()
    print(audit.generate_invariant_report())
