"""Unit tests for making variant D's triage training data, with fake teacher and judge models."""

from pathlib import Path
from typing import cast

import pytest
from langchain_core.language_models import BaseChatModel
from pydantic import BaseModel

from experiments.finetuning.check_overlap import OverlapHit
from experiments.triage import filter_training_data
from experiments.triage.filter_training_data import build_training_example, drop_overlaps, judge_message
from experiments.triage.generate_training_data import RawMessage, TeacherReply, WrittenMessage, write_messages
from experiments.triage.label_rules import (
    SCENARIO_GROUPS,
    EscalationSignal,
    Scenario,
    build_scenarios,
    compute_decision,
)
from experiments.triage.prompts import build_base_triage_messages, build_full_rules_messages
from experiments.triage.run_triage import MESSAGES_PATH
from experiments.triage.schema import (
    EscalationTarget,
    TicketCategory,
    TriageDecision,
    TriageMessage,
    load_triage_messages,
    parse_triage_decision,
)

# The words of TriageMessage.label_reason and the signals they stand for.
SIGNAL_BY_REASON: dict[str, EscalationSignal] = {
    "fraud": "fraud",
    "legal threat": "legal_threat",
    "product safety": "product_safety",
    "asks for a manager": "asks_for_manager",
    "third or later contact": "repeat_contact",
}
AMOUNT_BY_REASON = {"refund over $150": 151, "refund over $750": 751}


class FakeModel:
    """Stands in for the teacher or the judge and returns a prepared structured reply."""

    def __init__(self, reply: BaseModel) -> None:
        """Keep the reply, and record the messages of each call."""
        self.reply = reply
        self.received_messages: list[list[tuple[str, str]]] = []

    def with_structured_output(self, schema: type) -> "FakeModel":
        """Return itself."""
        return self

    async def ainvoke(self, messages: list[tuple[str, str]]) -> BaseModel:
        """Record the messages and return the prepared reply."""
        self.received_messages.append(messages)
        return self.reply


def make_scenario(scenario_id: str, signals: list[EscalationSignal] | None = None) -> Scenario:
    """Return an order status scenario with the given signals."""
    return Scenario(
        scenario_id=scenario_id,
        group_name="order",
        topic="order_status",
        signals=signals or [],
        refund_amount=None,
        situation="",
        style="one or two short sentences",
    )


def make_raw_message(scenario_id: str, message_text: str) -> RawMessage:
    """Return a raw message with the label of the rules."""
    return RawMessage(
        scenario=make_scenario(scenario_id),
        message_text=message_text,
        expected_decision=compute_decision("order_status", set(), None),
    )


def test_rules_agree_with_the_frozen_labels() -> None:
    """compute_decision gives the label of every dev and test message."""
    for triage_message in load_triage_messages(MESSAGES_PATH):
        reasons = triage_message.label_reason.split(" + ")
        signals = {SIGNAL_BY_REASON[reason] for reason in reasons if reason in SIGNAL_BY_REASON}
        refund_amount = next((AMOUNT_BY_REASON[reason] for reason in reasons if reason in AMOUNT_BY_REASON), None)
        topic: TicketCategory = "returns_refunds"
        if "payments and billing" in triage_message.label_reason:
            topic = "payments_billing"
        elif not signals:
            topic = triage_message.expected_decision.category

        decision = compute_decision(topic, signals, refund_amount)

        assert decision == triage_message.expected_decision, triage_message.id


@pytest.mark.parametrize(
    ("refund_amount", "expected_tier"), [(150, "tier_1"), (151, "tier_2"), (750, "tier_2"), (751, "tier_3")]
)
def test_refund_limits_stay_below_the_next_tier(refund_amount: int, expected_tier: EscalationTarget) -> None:
    """Refunds of 150, 151, 750 and 751 give tier 1, 2, 2 and 3."""
    assert compute_decision("returns_refunds", set(), refund_amount).escalate_to == expected_tier


def test_fraud_wins_over_every_other_rule() -> None:
    """Fraud with all other signals and a large refund still goes to trust and safety."""
    decision = compute_decision("returns_refunds", set(SIGNAL_BY_REASON.values()), 3100)

    assert decision == TriageDecision(category="fraud_security", escalate_to="trust_and_safety", urgency="immediate")


def test_scenarios_are_the_same_on_every_run() -> None:
    """Two calls give equal lists, with unique ids and one scenario per requested count."""
    scenarios = build_scenarios()

    assert scenarios == build_scenarios()
    assert len(scenarios) == sum(group.scenario_count for group in SCENARIO_GROUPS)
    assert len({scenario.scenario_id for scenario in scenarios}) == len(scenarios)


async def test_teacher_reply_keeps_only_known_scenarios() -> None:
    """An unknown id, a repeated id and an empty text are skipped, and the label comes from the rules."""
    scenarios = [make_scenario("legal", ["legal_threat"]), make_scenario("empty")]
    teacher = FakeModel(
        TeacherReply(
            messages=[
                WrittenMessage(scenario_id="legal", message_text="  My lawyer will contact you.  "),
                WrittenMessage(scenario_id="legal", message_text="A second text for the same scenario."),
                WrittenMessage(scenario_id="unknown", message_text="Where is my order?"),
                WrittenMessage(scenario_id="empty", message_text="   "),
            ]
        )
    )

    raw_messages = await write_messages(scenarios, cast(BaseChatModel, teacher))

    assert [raw_message.message_text for raw_message in raw_messages] == ["My lawyer will contact you."]
    assert raw_messages[0].expected_decision == compute_decision("order_status", {"legal_threat"}, None)


async def test_message_is_rejected_when_the_judge_differs() -> None:
    """One different field rejects the message, and the judge does not see the expected label."""
    raw_message = make_raw_message("order-001", "Where is my order?")
    judge_decision = raw_message.expected_decision.model_copy(update={"urgency": "immediate"})
    judge = FakeModel(judge_decision)

    judged_message = await judge_message(raw_message, cast(BaseChatModel, judge))

    assert not judged_message.is_accepted
    assert judge.received_messages == [build_full_rules_messages(raw_message.message_text)]


def test_training_example_matches_the_short_prompt() -> None:
    """The training prompt is variant A's prompt, and the answer parses to the expected decision."""
    raw_message = make_raw_message("order-001", "Where is my order?")

    training_example = build_training_example(raw_message)

    assert [training_example.system_prompt, training_example.user_message] == [
        content for _, content in build_base_triage_messages(raw_message.message_text)
    ]
    assert parse_triage_decision(training_example.expected_answer) == raw_message.expected_decision


def test_message_close_to_a_frozen_message_is_dropped(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """A message with an overlap hit does not reach the training data."""
    raw_messages = [make_raw_message("close", "Where is my order?"), make_raw_message("distinct", "Track my parcel.")]
    frozen_message = TriageMessage(
        id="triage-dev-001",
        message_text="Where is my order now?",
        split="dev",
        label_reason="no escalation rule applies",
        expected_decision=compute_decision("order_status", set(), None),
    )

    def fake_find_overlaps(training_texts: list[str], frozen_texts: list[str]) -> list[OverlapHit]:
        """Report the first training message."""
        return [
            OverlapHit(
                training_question=training_texts[0],
                test_question=frozen_texts[0],
                reason="similar_meaning",
                similarity=0.95,
            )
        ]

    monkeypatch.setattr(filter_training_data, "OVERLAPS_PATH", tmp_path / "overlaps.jsonl")
    monkeypatch.setattr(filter_training_data, "find_overlaps", fake_find_overlaps)

    assert drop_overlaps(raw_messages, [frozen_message]) == [raw_messages[1]]
