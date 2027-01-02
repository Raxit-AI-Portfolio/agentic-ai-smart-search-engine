"""Prompt for the teacher that writes variant D's training messages.

It is separate from prompts.py, which holds what the scored variants see.
"""

from experiments.triage.label_rules import EscalationSignal, Scenario

TEACHER_PROMPT = """You write messages that customers send to the support team of an online marketplace.

You get a list of scenarios. Write one message for each, in the words of a customer, and return it with its \
scenario_id.

Rules:
- The message shows everything the scenario lists, clearly enough for a careful reader.
- Every "must show" line is required. State it in the customer's own words, even in a short message. The \
topic alone is never enough.
- Add nothing the scenario does not list: no hint of fraud, no legal threat, no dangerous product, no request \
for a manager, no mention of earlier contacts, no payment problem and no refund amount.
- When the scenario has a refund amount, ask for a refund and write that amount with a $ sign.
- Follow the style of the scenario.
- Vary the products, openings and wording. No two messages may sound alike.
- Invent all names and order numbers.
"""

SIGNAL_DESCRIPTIONS: dict[EscalationSignal, str] = {
    "fraud": "something suggests fraud: an order or payment the customer did not make, a taken-over account "
    "or a phishing message",
    "legal_threat": "the customer threatens legal action, a lawyer or a regulator",
    "product_safety": "a product is dangerous or has hurt someone",
    "asks_for_manager": "the customer asks for a manager, supervisor or team leader",
    "repeat_contact": "the customer says this is at least the third contact about the same unsolved problem",
}


def build_teacher_messages(scenarios: list[Scenario]) -> list[tuple[str, str]]:
    """Build the messages of one teacher call for a batch of scenarios."""
    blocks: list[str] = []
    for scenario in scenarios:
        lines = [f"scenario_id: {scenario.scenario_id}", f"topic: {scenario.topic}", f"style: {scenario.style}"]
        if scenario.situation:
            lines.append(f"situation: {scenario.situation}")
        lines.extend(f"must show: {SIGNAL_DESCRIPTIONS[signal]}" for signal in scenario.signals)
        if scenario.refund_amount is not None:
            lines.append(f"refund amount: ${scenario.refund_amount}")
        blocks.append("\n".join(lines))
    return [("system", TEACHER_PROMPT), ("human", "\n\n".join(blocks))]
