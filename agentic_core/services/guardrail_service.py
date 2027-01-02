from functools import lru_cache
from typing import cast

from langchain_core.language_models import LanguageModelInput
from langchain_core.runnables import Runnable
from pydantic import BaseModel

from agentic_core.prompts.guardrail_prompts import GUARDRAIL_SYSTEM_PROMPT, build_guardrail_prompt
from agentic_core.services.llm_factory import create_chat_model


class GuardrailVerdict(BaseModel):
    allowed: bool
    reason: str | None = None


@lru_cache
def _guardrail() -> Runnable[LanguageModelInput, GuardrailVerdict]:
    """Return the cached model that allows or blocks a user query."""
    llm = create_chat_model()
    return cast("Runnable[LanguageModelInput, GuardrailVerdict]", llm.with_structured_output(GuardrailVerdict))


async def check_query(query: str) -> GuardrailVerdict:
    if not query or not query.strip():
        return GuardrailVerdict(allowed=False, reason="Please enter a question.")
    prompt = build_guardrail_prompt(query)
    return await _guardrail().ainvoke([("system", GUARDRAIL_SYSTEM_PROMPT), ("human", prompt)])
