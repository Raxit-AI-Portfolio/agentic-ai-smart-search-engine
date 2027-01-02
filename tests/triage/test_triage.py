"""Unit tests for the ticket triage task, with a fake model and a fake RAG server."""

from collections import Counter
from pathlib import Path
from typing import cast

import pytest
from langchain_core.language_models import BaseChatModel

from agentic_core.services import rag_service
from experiments.triage.prompts import build_base_triage_messages, build_full_rules_messages
from experiments.triage.run_triage import (
    MESSAGES_PATH,
    TriageAnswer,
    TriageVariantName,
    answer_message,
    score_decision,
    summarize_scores,
)
from experiments.triage.schema import (
    TriageDecision,
    TriageMessage,
    load_triage_messages,
    parse_triage_decision,
)
from tests.four_way.test_variants import FakeVariantModel

VALID_REPLY = '{"category": "returns_refunds", "escalate_to": "tier_2", "urgency": "standard"}'
TRIAGE_MESSAGE = TriageMessage(
    id="triage-dev-999",
    message_text="Refund my $200 lamp.",
    split="dev",
    label_reason="refund over $150",
    expected_decision=TriageDecision(category="returns_refunds", escalate_to="tier_2", urgency="standard"),
)
SOP_CHUNK_TEXT = "Tier 1 approves refunds up to $150."


def _answer(decision: TriageDecision | None, latency_seconds: float = 1.0) -> TriageAnswer:
    """Build an answer with the given decision and latency."""
    return TriageAnswer(
        raw_output="", decision=decision, latency_seconds=latency_seconds, input_tokens=100, output_tokens=20
    )


@pytest.fixture
def search_calls(monkeypatch: pytest.MonkeyPatch) -> list[dict]:
    """Replace the MCP call with a fake and return the arguments of each search."""
    recorded_arguments: list[dict] = []

    async def fake_call_tool(server: str, tool: str, arguments: dict) -> list[dict]:
        """Record the search arguments and return one SOP chunk."""
        recorded_arguments.append(arguments)
        return [
            {"text": SOP_CHUNK_TEXT, "source_file": "customer_support_sop.md", "header_path": "4. Tiers", "score": 0.5}
        ]

    monkeypatch.setattr(rag_service, "call_tool", fake_call_tool)
    return recorded_arguments


def test_message_file_is_valid() -> None:
    """The message file loads and holds 20 dev and 60 test messages."""
    triage_messages = load_triage_messages(MESSAGES_PATH)

    assert Counter(triage_message.split for triage_message in triage_messages) == {"dev": 20, "test": 60}


def test_repeated_message_id_is_rejected(tmp_path: Path) -> None:
    """Two lines with the same id stop the loader."""
    messages_path = tmp_path / "messages.jsonl"
    messages_path.write_text((TRIAGE_MESSAGE.model_dump_json() + "\n") * 2, encoding="utf-8")

    with pytest.raises(ValueError, match="line 2: repeated id"):
        load_triage_messages(messages_path)


def test_valid_reply_is_parsed() -> None:
    """A reply with exactly the expected JSON becomes a decision."""
    assert parse_triage_decision(VALID_REPLY) == TRIAGE_MESSAGE.expected_decision


@pytest.mark.parametrize(
    "raw_output",
    [
        '```json\n{"category": "order_status", "escalate_to": "tier_1", "urgency": "standard"}\n```',
        '{"category": "delivery", "escalate_to": "tier_1", "urgency": "standard"}',
        '{"category": "order_status", "escalate_to": "tier_1"}',
    ],
    ids=["code fence", "unknown category", "missing key"],
)
def test_wrong_output_format_is_rejected(raw_output: str) -> None:
    """A reply that is not exactly the expected JSON is not repaired."""
    with pytest.raises(ValueError):
        parse_triage_decision(raw_output)


def test_one_wrong_field_fails_the_message() -> None:
    """all_correct needs all three fields."""
    wrong_urgency = TRIAGE_MESSAGE.expected_decision.model_copy(update={"urgency": "immediate"})

    score = score_decision("A", TRIAGE_MESSAGE, _answer(wrong_urgency))

    assert score.category_correct
    assert score.escalate_to_correct
    assert not score.urgency_correct
    assert not score.all_correct


def test_invalid_reply_has_no_correct_field() -> None:
    """A reply without a decision scores zero on every field."""
    score = score_decision("A", TRIAGE_MESSAGE, _answer(None))

    assert not any([score.category_correct, score.escalate_to_correct, score.urgency_correct, score.all_correct])


@pytest.mark.parametrize(
    ("correct_count", "latency_seconds", "expected_passes_bar"),
    [(9, 2.9, True), (8, 2.9, False), (10, 3.0, False)],
    ids=["passes", "too many errors", "too slow"],
)
def test_pass_bar_needs_accuracy_and_speed(
    correct_count: int, latency_seconds: float, expected_passes_bar: bool
) -> None:
    """A variant passes only with at least 90% fully correct and a p95 under 3 seconds."""
    decisions = [TRIAGE_MESSAGE.expected_decision] * correct_count + [None] * (10 - correct_count)
    scores = [score_decision("A", TRIAGE_MESSAGE, _answer(decision, latency_seconds)) for decision in decisions]

    assert summarize_scores("A", scores).passes_bar is expected_passes_bar


@pytest.mark.parametrize("variant", ["A", "B", "D"])
async def test_variants_without_retrieval_never_search(variant: TriageVariantName, search_calls: list[dict]) -> None:
    """A, B and D answer without a search."""
    model = FakeVariantModel(VALID_REPLY)

    triage_answer = await answer_message(variant, TRIAGE_MESSAGE.message_text, cast(BaseChatModel, model))

    assert triage_answer.error_message == ""
    assert triage_answer.decision == TRIAGE_MESSAGE.expected_decision
    assert search_calls == []


async def test_c0_searches_the_sop_as_a_worker(search_calls: list[dict]) -> None:
    """C0 searches only the SOP and sends the extract to the model."""
    model = FakeVariantModel(VALID_REPLY)

    triage_answer = await answer_message("C0", TRIAGE_MESSAGE.message_text, cast(BaseChatModel, model))

    assert triage_answer.error_message == ""
    assert len(search_calls) == 1
    assert search_calls[0]["role"] == "worker"
    assert search_calls[0]["source_file"] == "customer_support_sop.md"
    human_message_text = model.received_messages[0][1][1]
    assert SOP_CHUNK_TEXT in human_message_text


async def test_variant_d_gets_variant_a_prompt() -> None:
    """D receives exactly A's messages."""
    model = FakeVariantModel(VALID_REPLY)

    await answer_message("D", TRIAGE_MESSAGE.message_text, cast(BaseChatModel, model))

    assert model.received_messages == [build_base_triage_messages(TRIAGE_MESSAGE.message_text)]


def test_short_prompt_does_not_explain_the_rules() -> None:
    """The rules belong only in the full prompt, or D's training would not be what is measured."""
    assert "$750" not in build_base_triage_messages("Hello")[0][1]
    assert "$750" in build_full_rules_messages("Hello")[0][1]
