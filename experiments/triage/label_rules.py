"""Escalation rules in code, and the scenarios of variant D's training messages.

Code decides what each message must contain and which label it gets. The teacher only writes the text.
The rules are the same as in FULL_RULES_PROMPT (experiments/triage/prompts.py).
"""

import random
from typing import Literal

from pydantic import BaseModel

from experiments.triage.schema import EscalationTarget, TicketCategory, TriageDecision, Urgency

EscalationSignal = Literal["fraud", "legal_threat", "product_safety", "asks_for_manager", "repeat_contact"]

# A refund of exactly the limit stays below it.
TIER_2_REFUND_LIMIT = 150
TIER_3_REFUND_LIMIT = 750
RANDOM_SEED = 42

MESSAGE_STYLES = [
    "one or two short sentences",
    "casual, with typing mistakes and little punctuation",
    "long, 80 to 150 words, with a background story before the point",
    "the important point is buried in the middle of a question about something small",
]


class ScenarioGroup(BaseModel):
    """One kind of situation and how many messages to write for it."""

    name: str
    # Used in turn. The topic is the category when no signal changes it.
    topics: list[TicketCategory]
    signals: list[EscalationSignal] = []
    # Used in turn. Empty when the customer asks for no refund of a stated amount.
    refund_amounts: list[int] = []
    situation: str = ""
    scenario_count: int


class Scenario(BaseModel):
    """What one training message must contain."""

    scenario_id: str
    group_name: str
    topic: TicketCategory
    signals: list[EscalationSignal]
    refund_amount: int | None
    situation: str
    style: str


SMALL_AMOUNTS = [8, 18, 35, 60, 90, 120, 149]
MIDDLE_AMOUNTS = [151, 175, 220, 340, 455, 590, 700, 749]
LARGE_AMOUNTS = [751, 800, 940, 1200, 1650, 2400, 3100]
ANY_TOPIC: list[TicketCategory] = ["order_status", "returns_refunds", "account_access", "product_listing"]

SCENARIO_GROUPS = [
    # No escalation signal.
    ScenarioGroup(name="order", topics=["order_status"], scenario_count=35),
    ScenarioGroup(name="small_refund", topics=["returns_refunds"], refund_amounts=SMALL_AMOUNTS, scenario_count=30),
    ScenarioGroup(
        name="wrong_item", topics=["returns_refunds"], situation="a wrong item, size or colour arrived",
        scenario_count=25,
    ),
    ScenarioGroup(name="account", topics=["account_access"], scenario_count=30),
    ScenarioGroup(name="product_question", topics=["product_listing"], scenario_count=30),
    ScenarioGroup(
        name="service_complaint", topics=["complaints_escalations"],
        situation="a complaint about the service itself, such as a rude agent, a long wait or copied replies",
        scenario_count=35,
    ),
    ScenarioGroup(name="billing", topics=["payments_billing"], scenario_count=55),
    # One signal.
    ScenarioGroup(name="fraud", topics=["fraud_security"], signals=["fraud"], scenario_count=50),
    ScenarioGroup(name="legal", topics=ANY_TOPIC, signals=["legal_threat"], scenario_count=35),
    ScenarioGroup(name="safety", topics=["product_listing"], signals=["product_safety"], scenario_count=40),
    ScenarioGroup(name="manager", topics=ANY_TOPIC, signals=["asks_for_manager"], scenario_count=35),
    ScenarioGroup(name="repeat", topics=ANY_TOPIC, signals=["repeat_contact"], scenario_count=40),
    # Refund amounts.
    ScenarioGroup(name="middle_refund", topics=["returns_refunds"], refund_amounts=MIDDLE_AMOUNTS, scenario_count=45),
    ScenarioGroup(name="large_refund", topics=["returns_refunds"], refund_amounts=LARGE_AMOUNTS, scenario_count=35),
    ScenarioGroup(
        name="refund_150", topics=["returns_refunds"], refund_amounts=[TIER_2_REFUND_LIMIT], scenario_count=15
    ),
    ScenarioGroup(
        name="refund_750", topics=["returns_refunds"], refund_amounts=[TIER_3_REFUND_LIMIT], scenario_count=15
    ),
    # Combined rules.
    ScenarioGroup(
        name="legal_safety", topics=["product_listing"], signals=["legal_threat", "product_safety"], scenario_count=15
    ),
    ScenarioGroup(
        name="safety_repeat", topics=["product_listing"], signals=["product_safety", "repeat_contact"],
        scenario_count=15,
    ),
    ScenarioGroup(
        name="manager_repeat", topics=ANY_TOPIC, signals=["asks_for_manager", "repeat_contact"], scenario_count=15
    ),
    ScenarioGroup(
        name="fraud_legal", topics=["fraud_security"], signals=["fraud", "legal_threat"], scenario_count=10
    ),
    ScenarioGroup(
        name="fraud_manager", topics=["fraud_security"], signals=["fraud", "asks_for_manager"], scenario_count=10
    ),
    ScenarioGroup(
        name="fraud_repeat", topics=["fraud_security"], signals=["fraud", "repeat_contact"], scenario_count=10
    ),
    ScenarioGroup(
        name="safety_manager", topics=["product_listing"], signals=["product_safety", "asks_for_manager"],
        scenario_count=12,
    ),
    ScenarioGroup(name="legal_billing", topics=["payments_billing"], signals=["legal_threat"], scenario_count=10),
    ScenarioGroup(name="repeat_billing", topics=["payments_billing"], signals=["repeat_contact"], scenario_count=10),
    ScenarioGroup(
        name="manager_large_refund", topics=["returns_refunds"], signals=["asks_for_manager"],
        refund_amounts=LARGE_AMOUNTS, scenario_count=8,
    ),
    ScenarioGroup(
        name="repeat_middle_refund", topics=["returns_refunds"], signals=["repeat_contact"],
        refund_amounts=MIDDLE_AMOUNTS, scenario_count=8,
    ),
    # Near misses: a word that sounds like a rule, but no rule applies.
    ScenarioGroup(
        name="second_contact", topics=["order_status", "returns_refunds"],
        situation="the customer says this is the second time they write about it", scenario_count=15,
    ),
    ScenarioGroup(
        name="office_manager", topics=["order_status", "product_listing"],
        situation="the customer says they manage an office or a shop, and does not ask for a manager",
        scenario_count=15,
    ),
    ScenarioGroup(
        name="lawyer_friend", topics=["returns_refunds", "product_listing"],
        situation="the customer mentions a friend or relative who is a lawyer, with no legal threat",
        scenario_count=15,
    ),
]


def compute_decision(topic: TicketCategory, signals: set[EscalationSignal], refund_amount: int | None) -> TriageDecision:
    """Apply the escalation rules to what a message contains."""
    # Fraud always wins over every other rule.
    if "fraud" in signals:
        return TriageDecision(category="fraud_security", escalate_to="trust_and_safety", urgency="immediate")

    escalate_to: EscalationTarget = "tier_1"
    if signals or (refund_amount is not None and refund_amount > TIER_3_REFUND_LIMIT):
        escalate_to = "tier_3"
    elif topic == "payments_billing" or (refund_amount is not None and refund_amount > TIER_2_REFUND_LIMIT):
        escalate_to = "tier_2"

    # The order of both chains matters: the first match wins.
    urgency: Urgency = "standard"
    if "legal_threat" in signals or "product_safety" in signals:
        urgency = "immediate"
    elif "asks_for_manager" in signals:
        urgency = "within_15_minutes"
    elif "repeat_contact" in signals:
        urgency = "within_4_hours"

    category = topic
    if "legal_threat" in signals:
        category = "complaints_escalations"
    elif "product_safety" in signals:
        category = "product_listing"
    elif "asks_for_manager" in signals or "repeat_contact" in signals:
        category = "complaints_escalations"

    return TriageDecision(category=category, escalate_to=escalate_to, urgency=urgency)


def build_scenarios() -> list[Scenario]:
    """Return every scenario of SCENARIO_GROUPS, shuffled the same way on each run."""
    # A fixed seed gives the same ids on every call, so a rerun of the generator can skip saved scenarios.
    random_generator = random.Random(RANDOM_SEED)
    scenarios: list[Scenario] = []
    for group in SCENARIO_GROUPS:
        for number in range(group.scenario_count):
            refund_amounts = group.refund_amounts
            scenarios.append(
                Scenario(
                    scenario_id=f"{group.name}-{number + 1:03d}",
                    group_name=group.name,
                    topic=group.topics[number % len(group.topics)],
                    signals=group.signals,
                    refund_amount=refund_amounts[number % len(refund_amounts)] if refund_amounts else None,
                    situation=group.situation,
                    style=random_generator.choice(MESSAGE_STYLES),
                )
            )
    random_generator.shuffle(scenarios)
    return scenarios
