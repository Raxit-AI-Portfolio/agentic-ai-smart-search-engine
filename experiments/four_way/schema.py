from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

Category = Literal[
    "returns_refunds",
    "cancellations",
    "order_fulfillment",
    "payments_disputes",
    "customer_support",
    "legal_compliance",
    "finance_accounting",
    "out_of_scope",
]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class SourceRef(_Strict):
    source_file: str = Field(pattern=r"^[a-z0-9_]+\.md$")
    header_path: str | None = None


class PolicyAnswer(_Strict):
    category: Category
    answer: str
    sources: list[SourceRef]
    abstain: bool

    @model_validator(mode="after")
    def _abstain_is_empty(self) -> "PolicyAnswer":
        if self.abstain and (self.answer or self.sources):
            raise ValueError('abstain=true requires answer "" and sources []')
        return self


def parse_answer(raw: str) -> PolicyAnswer:
    """No repair of code fences or surrounding prose: JSON validity is one of the measured metrics."""
    return PolicyAnswer.model_validate_json(raw)
