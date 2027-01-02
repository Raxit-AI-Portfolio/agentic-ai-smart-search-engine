from agentic_core.services.planning_service import decompose_query, refine_approach, validate_plan
from agentic_core.state.state import State


async def planning_node(state: State) -> dict:
    """Split the question into branches and check the steps of each first approach."""
    # A branch with zero approaches has nothing for orchestrator_node/
    # branch_node to dispatch (approaches[0] would just IndexError) — drop it
    # rather than pass it through.
    branches = [branch for branch in await decompose_query(state.query, state.catalog) if branch.approaches]

    trace = [f"planning: {len(branches)} branch(es)"]
    for branch in branches:
        rank1 = branch.approaches[0]
        valid_steps = validate_plan(rank1.steps, state.catalog)
        if not valid_steps or len(valid_steps) < len(rank1.steps):
            # The planner sometimes misspells a resource id (e.g. "rag/x.md"
            # for "x.md"). Redo the steps once instead of losing its best
            # approach to a typo.
            rejected = ", ".join(step.resource for step in rank1.steps if step not in valid_steps) or "(no steps given)"
            trace.append(f"branch {branch.branch_id}: redoing rank {rank1.rank} steps, invalid: {rejected}")
            valid_steps = await refine_approach(
                branch,
                rank1.rank,
                f"These steps were rejected: {rejected}. Copy each resource id exactly as the catalog lists it. "
                "depends_on may list only the step_id of another step in this list, without loops; "
                "leave depends_on empty for a single step.",
                state.catalog,
            )
        rank1.steps = valid_steps
        trace.append(
            f"branch {branch.branch_id} ({branch.sub_query}): {len(branch.approaches)} approach(es), "
            f"trying rank {rank1.rank} [{rank1.strategy}] (confidence {rank1.confidence:.2f})"
        )
        trace += [
            f"  step {step.step_id} -> [{step.source}] {step.resource}"
            + (f" (depends on {', '.join(step.depends_on)})" if step.depends_on else "")
            for step in rank1.steps
        ]

    return {"branches": {branch.branch_id: branch for branch in branches}, "trace": trace}
