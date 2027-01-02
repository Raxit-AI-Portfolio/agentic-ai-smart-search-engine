"""Unit tests for variant D, the fine-tuned model."""

from typing import cast

import pytest
from langchain_core.language_models import BaseChatModel

from agentic_core.services import rag_service
from experiments.four_way.clients import adapter_model, variant_model_settings
from experiments.four_way.prompts import build_base_messages
from experiments.four_way.variants import run_variant
from tests.four_way.test_variants import ROLE_DOCUMENTS, VALID_REPLY, FakeVariantModel


async def test_variant_d_gets_variant_a_prompt_without_search(monkeypatch: pytest.MonkeyPatch) -> None:
    """D receives exactly A's messages and never searches."""

    async def failing_call_tool(server: str, tool: str, arguments: dict) -> None:
        """Fail on any search."""
        raise AssertionError("variant D must not search")

    monkeypatch.setattr(rag_service, "call_tool", failing_call_tool)
    model = FakeVariantModel(VALID_REPLY)

    variant_answer = await run_variant("D", "How long?", "customer", cast(BaseChatModel, model), ROLE_DOCUMENTS)

    assert variant_answer.error_message == ""
    assert model.received_messages == [build_base_messages("How long?", "customer")]


def test_adapter_name_is_required(monkeypatch: pytest.MonkeyPatch) -> None:
    """Without an adapter name, D stops instead of silently using the base model."""
    monkeypatch.setattr(variant_model_settings, "adapter_name", "")

    with pytest.raises(ValueError, match="VARIANT_MODEL_ADAPTER_NAME"):
        adapter_model()
