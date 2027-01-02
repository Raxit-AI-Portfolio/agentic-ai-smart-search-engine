import json
from pathlib import Path

import pytest

from experiments.four_way.golden import GoldenItem, load_golden
from experiments.four_way.schema import parse_answer

EXAMPLES = Path(__file__).resolve().parents[2] / "experiments" / "four_way" / "golden_examples.jsonl"

VALID = {"category": "cancellations", "answer": "Yes.", "sources": [{"source_file": "x.md"}], "abstain": False}


def test_valid_answer_parses():
    assert parse_answer(json.dumps(VALID)).sources[0].source_file == "x.md"


@pytest.mark.parametrize(
    "change",
    [{"category": "shipping"}, {"abstain": "false"}, {"abstain": True}, {"extra": 1}],
)
def test_invalid_answer_is_rejected(change):
    with pytest.raises(ValueError):
        parse_answer(json.dumps(VALID | change))


def test_fenced_json_is_rejected():
    with pytest.raises(ValueError):
        parse_answer(f"```json\n{json.dumps(VALID)}\n```")


def test_examples_cover_each_slice():
    assert {item.slice for item in load_golden(EXAMPLES)} == {"seen", "heldout", "rbac"}


def test_source_outside_role_is_rejected():
    item = load_golden(EXAMPLES)[0].model_dump()
    item["gold_sources"] = [{"source_file": "legal_policies.md"}]
    with pytest.raises(ValueError, match="cannot see"):
        GoldenItem.model_validate(item)


def _example(slice_name: str) -> dict:
    return next(item for item in load_golden(EXAMPLES) if item.slice == slice_name).model_dump()


@pytest.mark.parametrize(
    "slice_name, change, message",
    [
        ("rbac", {"restricted_answer": "", "restricted_sources": []}, "require restricted_answer"),
        ("rbac", {"restricted_sources": [{"source_file": "refund_return_policy.md"}]}, "visible to role"),
        ("seen", {"restricted_answer": "x"}, "only allowed on rbac"),
        ("heldout", {"gold_sources": [{"source_file": "refund_return_policy.md"}]}, "heldout gold sources"),
        ("seen", {"gold_sources": [{"source_file": "shipping_delivery_policy.md"}]}, "seen items must not"),
    ],
)
def test_slice_rules_are_enforced(slice_name, change, message):
    with pytest.raises(ValueError, match=message):
        GoldenItem.model_validate(_example(slice_name) | change)
