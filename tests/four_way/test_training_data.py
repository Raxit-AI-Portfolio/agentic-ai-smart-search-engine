"""Unit tests for making variant D's training data, with fake teacher and judge models."""

from pathlib import Path
from typing import cast

import pytest
from langchain_core.language_models import BaseChatModel
from pydantic import BaseModel

from experiments.finetuning.check_overlap import OverlapHit
from experiments.four_way import filter_training_data, generate_training_data
from experiments.four_way.filter_training_data import (
    VALIDATION_COUNT,
    FilterVerdict,
    build_training_example,
    drop_overlaps,
    judge_example,
    split_examples,
)
from experiments.four_way.generate_training_data import (
    GeneratedQuestion,
    RawExample,
    SourceChunk,
    TeacherReply,
    build_hidden_from_role_examples,
    generate_from_chunk,
    load_seed_examples,
    load_seen_chunks,
)
from experiments.four_way.golden import HELDOUT_DOC, GoldenItem
from experiments.four_way.prompts import build_base_messages
from experiments.four_way.schema import SourceRef, parse_answer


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


def make_raw_example(example_id: str, **changes: object) -> RawExample:
    """Return an answerable customer example, with the given fields changed."""
    fields: dict[str, object] = {
        "example_id": example_id,
        "request_id": "chunk-1",
        "kind": "answerable",
        "role": "customer",
        "question": f"How long do I have? ({example_id})",
        "answer": "15 days.",
        "category": "returns_refunds",
        "source_file": "refund_return_policy.md",
        "chunk_text": "Returns are possible within 15 days.",
    }
    return RawExample.model_validate(fields | changes)


def make_golden_item(split: str, question: str) -> GoldenItem:
    """Return an answerable customer golden item of one split."""
    return GoldenItem(
        id=f"item-{split}",
        question=question,
        role="customer",
        category="returns_refunds",
        gold_answer="15 days",
        gold_sources=[SourceRef(source_file="refund_return_policy.md")],
        abstain=False,
        slice="seen",
        split=split,
    )


def test_seeds_hold_only_train_questions() -> None:
    """A dev or test question never reaches the teacher."""
    golden_items = [make_golden_item(split, f"{split} question") for split in ("train", "dev", "test")]

    seed_examples = load_seed_examples(golden_items)

    assert "train question" in seed_examples
    assert "dev question" not in seed_examples
    assert "test question" not in seed_examples


def test_heldout_document_is_not_used(monkeypatch: pytest.MonkeyPatch) -> None:
    """The chunks for the teacher leave out the held-out document."""
    corpus_entries = [
        {
            "id": source_file,
            "text": "Some text.",
            "source_file": source_file,
            "header_path": "1",
            "chunk_index": 0,
            "allowed_roles": ["customer"],
        }
        for source_file in ("refund_return_policy.md", HELDOUT_DOC)
    ]
    monkeypatch.setattr(generate_training_data, "load_corpus", lambda: corpus_entries)

    assert [chunk.source_file for chunk in load_seen_chunks()] == ["refund_return_policy.md"]


async def test_chunk_questions_keep_their_source() -> None:
    """Every question of a chunk carries the chunk's role, file and text."""
    chunk = SourceChunk(
        id="chunk-1",
        text="Returns are possible within 15 days.",
        source_file="refund_return_policy.md",
        header_path="2.2",
        allowed_roles=["customer"],
    )
    generated_questions = [
        GeneratedQuestion(question=question, answer="15 days.", category="returns_refunds")
        for question in ("How long?", "Until when?")
    ]
    teacher = FakeModel(TeacherReply(questions=generated_questions))

    raw_examples = await generate_from_chunk(chunk, "Question: a | Answer: b", cast(BaseChatModel, teacher))

    assert [raw_example.example_id for raw_example in raw_examples] == ["chunk-1-1", "chunk-1-2"]
    for raw_example in raw_examples:
        assert raw_example.role == "customer"
        assert raw_example.source_file == chunk.source_file
        assert raw_example.chunk_text == chunk.text


def test_hidden_examples_change_the_role_and_abstain() -> None:
    """A question given to another role has no answer and no source."""
    answerable_example = make_raw_example("chunk-1-1")

    [hidden_example] = build_hidden_from_role_examples([answerable_example])

    assert hidden_example.role != "customer"
    assert hidden_example.answer == ""
    assert hidden_example.source_file is None
    assert hidden_example.question == answerable_example.question


async def test_abstain_questions_are_judged_against_the_visible_documents(monkeypatch: pytest.MonkeyPatch) -> None:
    """The judge sees the role's documents, and not a chunk, for a question to abstain on."""
    monkeypatch.setattr(filter_training_data, "load_visible_documents", lambda role: "VISIBLE DOCUMENTS")
    judge = FakeModel(FilterVerdict(is_acceptable=True, reason="not answered"))
    raw_example = make_raw_example("abstain-1", kind="not_in_documents", answer="", source_file=None, chunk_text="")

    await judge_example(raw_example, cast(BaseChatModel, judge))

    assert "VISIBLE DOCUMENTS" in judge.received_messages[0][1][1]


def test_training_example_matches_variant_a_prompt() -> None:
    """The prompt equals variant A's prompt, and the reply passes the strict schema."""
    answerable_example = make_raw_example("chunk-1-1")
    abstain_example = make_raw_example("hidden-1", kind="hidden_from_role", answer="", source_file=None, chunk_text="")

    for raw_example in (answerable_example, abstain_example):
        training_example = build_training_example(raw_example)
        messages = build_base_messages(raw_example.question, raw_example.role)
        assert training_example.system_prompt == messages[0][1]
        assert training_example.user_message == messages[1][1]

    answerable_reply = parse_answer(build_training_example(answerable_example).expected_answer)
    abstain_reply = parse_answer(build_training_example(abstain_example).expected_answer)
    assert answerable_reply.abstain is False
    assert answerable_reply.sources == [SourceRef(source_file="refund_return_policy.md")]
    assert abstain_reply.abstain is True
    assert abstain_reply.sources == []


def test_overlapping_question_is_dropped(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    """A question close to a dev or test question is removed; train seeds are not compared."""
    raw_examples = [make_raw_example("close"), make_raw_example("distinct")]
    compared_questions: list[str] = []

    def fake_find_overlaps(training_questions: list[str], test_questions: list[str]) -> list[OverlapHit]:
        """Record the test questions and report the first training question."""
        compared_questions.extend(test_questions)
        return [
            OverlapHit(
                training_question=training_questions[0],
                test_question=test_questions[0],
                reason="similar_meaning",
                similarity=0.95,
            )
        ]

    monkeypatch.setattr(filter_training_data, "OVERLAPS_PATH", tmp_path / "overlaps.jsonl")
    monkeypatch.setattr(filter_training_data, "find_overlaps", fake_find_overlaps)
    golden_items = [make_golden_item(split, f"{split} question") for split in ("train", "dev", "test")]

    remaining_examples = drop_overlaps(raw_examples, golden_items)

    assert remaining_examples == [raw_examples[1]]
    assert compared_questions == ["dev question", "test question"]


def test_split_has_no_repeated_questions() -> None:
    """Training and validation share no question of the same role, and validation has the fixed size."""
    raw_examples = [make_raw_example(f"example-{number}") for number in range(60)]
    repeated_example = raw_examples[0].model_copy(update={"example_id": "repeat"})

    training_part, validation_part = split_examples([*raw_examples, repeated_example])

    assert len(validation_part) == VALIDATION_COUNT
    assert len(training_part) == 60 - VALIDATION_COUNT
    training_questions = {raw_example.question for raw_example in training_part}
    assert training_questions.isdisjoint(raw_example.question for raw_example in validation_part)
