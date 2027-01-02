"""Prompts for the ticket triage variants."""

from agentic_core.models.models import RetrievedChunk

# Variant A, and later the fine-tuned variant D. It names the keys and values only because the strict
# schema rejects any other name. It must not explain the rules: D has to learn them from examples.
BASE_TRIAGE_PROMPT = """Sort the customer message for the support team. Reply with one JSON object on one line, \
with these keys:
category, escalate_to, urgency.
category is one of: order_status, returns_refunds, payments_billing, account_access, product_listing,
complaints_escalations, fraud_security.
escalate_to is one of: tier_1, tier_2, tier_3, trust_and_safety.
urgency is one of: immediate, within_15_minutes, within_4_hours, standard.
"""

# The examples are invented. Never use a message from triage_messages.jsonl here.
FULL_RULES_PROMPT = """You sort customer messages for the support team of an online marketplace.

Reply with one JSON object on one line and nothing else: no code fence and no text around it. Its keys are \
"category", "escalate_to" and "urgency".

Escalation rules:
- Suspected fraud, account takeover, phishing, or an order or payment the customer did not make: \
trust_and_safety, immediate
- Legal action, a lawyer or a regulator: tier_3, immediate
- A safety problem with a product: tier_3, immediate
- The customer asks for a manager, supervisor or team leader: tier_3, within_15_minutes
- Third or later contact about the same unresolved issue: tier_3, within_4_hours
- Refund of more than $750: tier_3, standard
- Refund of more than $150, up to and including $750: tier_2, standard
- Payments and billing, including invoice and receipt requests: tier_2, standard
- Everything else: tier_1, standard

When several rules match:
- Fraud always wins: trust_and_safety, immediate.
- Otherwise take the highest tier and the fastest urgency of all matching rules.

Category: take the first line that matches.
- fraud_security: any fraud case from the first rule
- complaints_escalations: legal action, a lawyer or a regulator
- product_listing: a safety problem with a product
- complaints_escalations: asks for a manager, or third or later contact
- Otherwise the topic of the message:
  - order_status: where an order is, delivery estimates, tracking
  - returns_refunds: returns, refunds, damaged or wrong items
  - payments_billing: failed or double charges, invoices, chargebacks
  - account_access: login, password, account recovery
  - product_listing: product questions, availability, questions for a seller
  - complaints_escalations: complaints about the service itself

Examples (invented):
Message: My garden gnome came without its hat. Can I return it? It was $30.
{"category": "returns_refunds", "escalate_to": "tier_1", "urgency": "standard"}
Message: The $500 telescope is scratched, and I want your supervisor to sort out my refund.
{"category": "complaints_escalations", "escalate_to": "tier_3", "urgency": "within_15_minutes"}
Message: A stranger keeps buying rugs with my saved card, and my lawyer is going to hear about this.
{"category": "fraud_security", "escalate_to": "trust_and_safety", "urgency": "immediate"}
Message: The blade flew off my new hand mixer. I want your team leader on this.
{"category": "product_listing", "escalate_to": "tier_3", "urgency": "immediate"}
Message: This is my fourth email about the extra fee on my bill and it is still there.
{"category": "complaints_escalations", "escalate_to": "tier_3", "urgency": "within_4_hours"}
"""


def build_base_triage_messages(message_text: str) -> list[tuple[str, str]]:
    """Build the messages for variants A and D."""
    return [("system", BASE_TRIAGE_PROMPT), ("human", f"Message: {message_text}")]


def build_full_rules_messages(message_text: str, chunks: list[RetrievedChunk] | None = None) -> list[tuple[str, str]]:
    """Build the messages for variants B and C0; chunks is None when the variant does not search."""
    sections: list[str] = []
    if chunks is not None:
        chunks_text = "\n\n".join(f"[{chunk.header_path}]\n{chunk.text}" for chunk in chunks)
        sections.append(f"Extracts of the support procedure:\n{chunks_text or '(no extracts found)'}")
    sections.append(f"Message: {message_text}")
    return [("system", FULL_RULES_PROMPT), ("human", "\n\n".join(sections))]
