from functools import lru_cache

from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage

from agentic_core.prompts.synthesis_prompts import SYNTHESIS_SYSTEM_PROMPT, build_synthesis_prompt
from agentic_core.services.llm_factory import create_chat_model
from agentic_core.state.models.plan_models import Branch, StepResult
from agentic_core.state.state import State


@lru_cache
def _synthesizer() -> BaseChatModel:
    """Return the cached model that writes the final answer."""
    return create_chat_model()


def _winning_results_by_branch(state: State) -> tuple[list[Branch], dict[str, list[StepResult]]]:
    """The succeeded approach's results per branch — never mixed with an
    earlier failed attempt's data. If a branch exhausted every approach
    without a success, all attempts are used: the best partial data is often
    in an earlier attempt, and the last one may hold nothing but errors.
    Branches are returned in state.branches' own order (== the plan's
    original branch order, itself following the user's question) so
    synthesis can be told to answer in that same order instead of whatever
    order the LLM feels like."""
    ordered_branches = []
    results_by_branch: dict[str, list[StepResult]] = {}

    for branch in state.branches.values():
        tried = [a for a in branch.approaches if a.status in ("succeeded", "failed")]
        if not tried:
            continue
        succeeded = next((a for a in tried if a.status == "succeeded"), None)
        chosen_ranks = {a.rank for a in ([succeeded] if succeeded else tried)}
        ordered_branches.append(branch)
        results_by_branch[branch.branch_id] = [
            result
            for result in state.step_results.values()
            if result.branch_id == branch.branch_id and result.approach_rank in chosen_ranks
        ]

    return ordered_branches, results_by_branch


async def synthesis_node(state: State) -> dict:
    """Write the final answer from the branch results and add it to the conversation."""
    branches, results_by_branch = _winning_results_by_branch(state)
    total_results = sum(len(results) for results in results_by_branch.values())
    if not branches or not total_results:
        answer = "I couldn't find anything to answer that."
        return {
            "trace": ["synthesis: no step results to synthesize"],
            "answer": answer,
            "messages": [AIMessage(content=answer)],
        }

    prompt = build_synthesis_prompt(state.query, branches, results_by_branch, state.debug)
    response = await _synthesizer().ainvoke([("system", SYNTHESIS_SYSTEM_PROMPT), ("human", prompt)])

    return {
        "trace": [f"synthesis: generated answer from {total_results} step result(s) across {len(branches)} branch(es)"],
        "answer": response.content,
        "messages": [AIMessage(content=response.content)],
    }
