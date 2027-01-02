from langchain_core.language_models import BaseChatModel
from langchain_openai import ChatOpenAI

from agentic_core.configs.config import settings


def create_chat_model() -> BaseChatModel:
    """Build the chat model used by every LLM call in agentic_core."""
    return ChatOpenAI(
        model=settings.agent_model,
        base_url=settings.litellm_base_url,
        api_key=settings.litellm_master_key,
        timeout=60,
        max_retries=2,
    )
