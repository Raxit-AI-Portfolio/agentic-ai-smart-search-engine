"""Output and test data models of the ticket triage task.

The allowed values come from documents/customer_support_sop.md, sections 3 to 5.
"""

from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

TicketCategory = Literal[
    "order_status",
    "returns_refunds",
    "payments_billing",
    "account_access",
    "product_listing",
    "complaints_escalations",
    "fraud_security",
]
EscalationTarget = Literal["tier_1", "tier_2", "tier_3", "trust_and_safety"]
Urgency = Literal["immediate", "within_15_minutes", "within_4_hours", "standard"]


class TriageDecision(BaseModel):
    """Where one customer message goes, and how fast."""

    model_config = ConfigDict(extra="forbid", strict=True)

    category: TicketCategory
    escalate_to: EscalationTarget
    urgency: Urgency


class TriageMessage(BaseModel):
    """One customer message with its correct decision: one line of triage_messages.jsonl."""

    model_config = ConfigDict(extra="forbid", strict=True)

    id: str = Field(min_length=1)
    message_text: str = Field(min_length=1)
    split: Literal["dev", "test"]
    # The rules behind the label, for the spot-check and for reading errors. No model sees it.
    label_reason: str = Field(min_length=1)
    expected_decision: TriageDecision


def parse_triage_decision(raw_output: str) -> TriageDecision:
    """Parse a model's reply; raises ValueError when it is not exactly the expected JSON."""
    # No repair of code fences or extra text: valid JSON is a measured result.
    return TriageDecision.model_validate_json(raw_output)


def load_triage_messages(path: Path) -> list[TriageMessage]:
    """Read a JSONL file of triage messages and reject bad lines and repeated ids."""
    triage_messages: list[TriageMessage] = []
    seen_message_ids: set[str] = set()
    for line_number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            triage_message = TriageMessage.model_validate_json(line)
        except ValueError as error:
            raise ValueError(f"{path.name} line {line_number}: {error}") from error
        if triage_message.id in seen_message_ids:
            raise ValueError(f"{path.name} line {line_number}: repeated id {triage_message.id}")
        seen_message_ids.add(triage_message.id)
        triage_messages.append(triage_message)
    return triage_messages
