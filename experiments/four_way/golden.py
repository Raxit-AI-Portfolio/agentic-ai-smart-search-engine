import sys
from pathlib import Path
from typing import Literal

from pydantic import Field, model_validator

from agentic_core.models.constants import ROLE_PERMISSIONS_DELTA
from experiments.four_way.schema import Category, SourceRef, _Strict

Role = Literal["customer", "worker", "manager"]
HELDOUT_DOC = "shipping_delivery_policy.md"


class GoldenItem(_Strict):
    id: str
    question: str
    role: Role
    category: Category
    gold_answer: str
    gold_sources: list[SourceRef]
    abstain: bool
    slice: Literal["seen", "heldout", "rbac"]
    split: Literal["train", "dev", "test"]
    restricted_answer: str = ""
    restricted_sources: list[SourceRef] = Field(default_factory=list)

    @model_validator(mode="after")
    def _consistent(self) -> "GoldenItem":
        if self.abstain and (self.gold_answer or self.gold_sources):
            raise ValueError('abstain=true requires gold_answer "" and gold_sources []')
        if not self.abstain and not (self.gold_answer and self.gold_sources):
            raise ValueError(
                "abstain=false requires gold_answer and at least one gold source"
            )
        if self.category == "out_of_scope" and not self.abstain:
            raise ValueError("out_of_scope requires abstain=true")
        if self.slice == "rbac" and not self.abstain:
            raise ValueError("rbac items require abstain=true")
        if self.split == "train" and self.slice != "seen":
            raise ValueError("train items must be in the seen slice")
        gold = [s.source_file for s in self.gold_sources]
        if self.slice == "heldout" and any(name != HELDOUT_DOC for name in gold):
            raise ValueError(f"heldout gold sources must be {HELDOUT_DOC}")
        if self.slice == "seen" and HELDOUT_DOC in gold:
            raise ValueError(f"seen items must not use {HELDOUT_DOC}")
        visible = ROLE_PERMISSIONS_DELTA[self.role]["rag"]
        hidden = [name for name in gold if name.removesuffix(".md") not in visible]
        if hidden:
            raise ValueError(f"role {self.role} cannot see {', '.join(hidden)}")
        if self.slice != "rbac":
            if self.restricted_answer or self.restricted_sources:
                raise ValueError("restricted fields are only allowed on rbac items")
            return self
        if not (self.restricted_answer and self.restricted_sources):
            raise ValueError(
                "rbac items require restricted_answer and restricted_sources"
            )
        allowed = [
            s.source_file
            for s in self.restricted_sources
            if s.source_file.removesuffix(".md") in visible
        ]
        if allowed:
            raise ValueError(
                f"restricted sources are visible to role {self.role}: {', '.join(allowed)}"
            )
        return self


def load_golden(path: Path) -> list[GoldenItem]:
    items: list[GoldenItem] = []
    seen_ids: set[str] = set()
    for number, line in enumerate(
        path.read_text(encoding="utf-8").splitlines(), start=1
    ):
        if not line.strip():
            continue
        try:
            item = GoldenItem.model_validate_json(line)
        except ValueError as exc:
            raise ValueError(f"{path.name} line {number}: {exc}") from exc
        if item.id in seen_ids:
            raise ValueError(f"{path.name} line {number}: duplicate id {item.id}")
        seen_ids.add(item.id)
        items.append(item)
    return items


if __name__ == "__main__":
    print(f"{len(load_golden(Path(sys.argv[1])))} valid item(s)")
