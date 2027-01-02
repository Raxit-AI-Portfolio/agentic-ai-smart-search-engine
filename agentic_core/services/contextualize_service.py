"""Rewrites a follow-up question into a standalone one, using the earlier conversation."""

from functools import lru_cache
from typing import cast

from langchain_core.language_models import LanguageModelInput
from langchain_core.messages import AnyMessage
from langchain_core.runnables import Runnable
from pydantic import BaseModel

from agentic_core.prompts.contextualize_prompts import CONTEXTUALIZE_SYSTEM_PROMPT, build_contextualize_prompt
from agentic_core.services.llm_factory import create_chat_model


class StandaloneQuestion(BaseModel):
    """The latest user message, rewritten so that it needs no earlier conversation."""

    question: str


@lru_cache
def _rewriter() -> Runnable[LanguageModelInput, StandaloneQuestion]:
    """Return the cached model that rewrites a follow-up question."""
    llm = create_chat_model()
    return cast("Runnable[LanguageModelInput, StandaloneQuestion]", llm.with_structured_output(StandaloneQuestion))


async def rewrite_question(question: str, earlier_messages: list[AnyMessage]) -> str:
    """Return the question rewritten to stand on its own."""
    human_prompt = build_contextualize_prompt(question, earlier_messages)
    standalone = await _rewriter().ainvoke([("system", CONTEXTUALIZE_SYSTEM_PROMPT), ("human", human_prompt)])
    return standalone.question.strip() or question
