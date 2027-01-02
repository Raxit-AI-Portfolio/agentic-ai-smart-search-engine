"""Model clients for the offline comparison."""

from langchain_core.language_models import BaseChatModel
from langchain_openai import ChatOpenAI
from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

from agentic_core.configs.config import settings
from agentic_core.services.llm_factory import create_chat_model

TEACHER_MODEL_NAME = "gpt-6-luna"


def grader_model() -> BaseChatModel:
    """Return the model that grades retrieved chunks for variant C."""
    # C uses the agent's model until the open base model is chosen in step 2e,
    # so its numbers are provisional.
    return create_chat_model()


class VariantModelSettings(BaseSettings):
    """Where the base model of variants A, B, C0 and C is served."""

    model_config = SettingsConfigDict(env_prefix="VARIANT_MODEL_")

    # The defaults point at Ollama on the laptop, for trial runs.
    base_url: str = "http://localhost:11434/v1"
    name: str = "qwen2.5:3b"
    api_key: SecretStr = SecretStr("not-needed")
    # The name that the adapter of variant D is served under: run_name of its training config.
    adapter_name: str = ""


variant_model_settings = VariantModelSettings()


def _served_model(model_name: str) -> BaseChatModel:
    """Return a client for one model on the variant model server."""
    return ChatOpenAI(
        model=model_name,
        base_url=variant_model_settings.base_url,
        api_key=variant_model_settings.api_key,
        temperature=0,
        # Agreed exception to the 60 second rule: the laptop trial model runs on CPU.
        timeout=300,
        max_retries=2,
        # Stops a small model from rambling until the timeout. Sent in the body because
        # ChatOpenAI renames its own max_tokens to a field that not every server reads.
        extra_body={"max_tokens": 512},
    )


def variant_model() -> BaseChatModel:
    """Return the base model that answers in variants A, B, C0 and C."""
    return _served_model(variant_model_settings.name)


def judge_model() -> BaseChatModel:
    """Return the model that judges whether an answer is correct."""
    # Goes through the LiteLLM proxy like the agent's model, but under the judge model name.
    # No temperature: LiteLLM rejects that parameter for the Gemini judge model.
    return ChatOpenAI(
        model=settings.judge_model,
        base_url=settings.litellm_base_url,
        api_key=settings.litellm_master_key,
        timeout=60,
        max_retries=2,
    )


def adapter_model() -> BaseChatModel:
    """Return the fine-tuned model that answers in variant D."""
    # Without this check, D could run on the base model without anyone noticing.
    if not variant_model_settings.adapter_name:
        raise ValueError("Set VARIANT_MODEL_ADAPTER_NAME to the name that the adapter of variant D is served under.")
    return _served_model(variant_model_settings.adapter_name)


def teacher_model() -> BaseChatModel:
    """Return the model that writes the training questions of variant D."""
    return ChatOpenAI(
        model=TEACHER_MODEL_NAME,
        base_url=settings.litellm_base_url,
        api_key=settings.litellm_master_key,
        timeout=60,
        max_retries=2,
    )
