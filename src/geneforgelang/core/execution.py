"""GFL Execution Engine with proper plugin integration."""

from typing import Any

from geneforgelang.plugins.plugin_registry import PluginRegistry


class ExecutionError(Exception):
    """Exception raised during workflow execution."""


class GFLExecutionEngine:
    """Engine for executing GFL workflows."""

    def __init__(self):
        self.workflow_state = {}

    def execute_design_block(
        self, design_block: dict[str, Any], registry: PluginRegistry
        ) -> dict[str, Any]:
        """Execute a design block."""
        model_name = design_block.get("model")
        if not model_name:
            raise ExecutionError("Design block missing 'model' parameter")

        # Extract design_type-specific extra parameters (kwargs for generate())
        design_type = design_block.get("design_type", "standard")
        extra_kwargs: dict[str, Any] = {}
        if design_type == "protein_design":
            extra_kwargs = dict(design_block.get("protein_design", {}))

            # 'constraints' inside protein_design cannot be forwarded under that
            # name: generate() already takes the design block's generic
            # 'constraints' as a named argument, and passing both raises a
            # TypeError for a duplicate keyword. Its contents are therefore
            # promoted to keyword arguments of their own, so that a binder's
            # 'hotspots' actually reaches the plugin instead of being dropped.
            # A key already present at the top level of protein_design wins.
            nested_constraints = extra_kwargs.pop("constraints", None)
            if isinstance(nested_constraints, dict):
                for key, value in nested_constraints.items():
                    extra_kwargs.setdefault(key, value)

        # Only the lookup may report an unknown model. Wrapping the call to
        # generate() in the same handler used to turn every ValueError the
        # plugin raised into "model not available", which hid the plugin's own
        # diagnostics behind a message that was not merely unhelpful but
        # false: a missing RFdiffusion path was reported as
        # "Design model 'rfdiffusion' not available. Available: ['rfdiffusion']".
        try:
            generator = registry.get_generator(model_name)
        except ValueError:
            available = registry.list_generators()
            raise ExecutionError(
                f"Design model '{model_name}' not available. Available: {available}"
            ) from None

        try:
            result = generator.generate(
                entity=design_block.get("entity", "ProteinSequence"),
                objective=design_block.get("objective", {}),
                constraints=design_block.get("constraints", []),
                count=design_block.get("count", 10),
                **extra_kwargs,
            )
        except ExecutionError:
            raise
        except Exception as error:
            # The plugin's message is the diagnosis: it is carried through
            # verbatim, and the original exception stays chained for a
            # traceback that points at the real failure.
            raise ExecutionError(
                f"Design model '{model_name}' failed: {error}"
            ) from error

        # Store in workflow state if output specified
        output_var = design_block.get("output")
        if output_var:
            self.workflow_state[output_var] = result

        return result

    def execute_optimize_block(
        self, optimize_block: dict[str, Any], registry: PluginRegistry
    ) -> dict[str, Any]:
        """Execute an optimize block."""
        strategy = optimize_block.get("strategy", {})
        strategy_name = strategy.get("name") if isinstance(strategy, dict) else strategy

        if not strategy_name:
            raise ExecutionError("Optimize block missing strategy name")

        try:
            optimizer = registry.get_optimizer(strategy_name)
            params = {
                "search_space": optimize_block.get("search_space", {}),
                "objective": optimize_block.get("objective", {}),
                "budget": optimize_block.get("budget", {}),
                "max_iterations": optimize_block.get("budget", {}).get("max_experiments", 10),
            }

            result = optimizer.optimize(params)
            return result

        except ValueError as e:
            available = registry.list_optimizers()
            raise ExecutionError(
                f"Optimization strategy '{strategy_name}' not supported. Available: {available}"
            )


def execute_gfl_ast(ast: dict[str, Any], registry: PluginRegistry) -> dict[str, Any]:
    """Execute a complete GFL AST."""
    engine = GFLExecutionEngine()
    results = {}

    # Execute design blocks
    if "design" in ast:
        results["design"] = engine.execute_design_block(ast["design"], registry)

    # Execute optimize blocks
    if "optimize" in ast:
        results["optimize"] = engine.execute_optimize_block(ast["optimize"], registry)

    results["workflow_state"] = engine.workflow_state
    return results


def validate_execution_requirements(ast: dict[str, Any], registry: PluginRegistry) -> list[str]:
    """Validate that required plugins are available."""
    errors = []

    # Check design block requirements
    if "design" in ast:
        model_name = ast["design"].get("model")
        if model_name:
            available_generators = registry.list_generators()
            if model_name not in available_generators:
                errors.append(
                    f"Design model '{model_name}' not available. Available: {available_generators}"
                )

    # Check optimize block requirements
    if "optimize" in ast:
        strategy = ast["optimize"].get("strategy", {})
        strategy_name = strategy.get("name") if isinstance(strategy, dict) else strategy
        if strategy_name:
            available_optimizers = registry.list_optimizers()
            if strategy_name not in available_optimizers:
                errors.append(
                    f"Optimization strategy '{strategy_name}' not supported. Available: {available_optimizers}"
                )

    return errors
