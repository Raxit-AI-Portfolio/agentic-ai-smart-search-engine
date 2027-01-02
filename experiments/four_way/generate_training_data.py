"""Let the teacher model write training questions for variant D and save its raw output.

Run as: python -m experiments.four_way.generate_training_data [--limit N]

Results are saved after every teacher call, and a rerun skips the requests that are already saved.
Delete the raw file first when the prompts changed.
"""

import argparse
import asyncio
import random
from collections import Counter
from pathlib import Path
from typing import Literal, get_args

from langchain_core.callbacks import get_usage_metadata_callback
from langchain_core.language_models import BaseChatModel
from pydantic import BaseModel

from agentic_core.models.constants import ROLE_PERMISSIONS_DELTA
from experiments.four_way.clients import teacher_model
from experiments.four_way.golden import HELDOUT_DOC, GoldenItem, Role, load_golden
from experiments.four_way.prompts import build_teacher_messages, build_unanswerable_messages
from experiments.four_way.run_variants import GOLDEN_PATH
from experiments.four_way.schema import Category
from rag_ingestion.corpus_store import load_corpus

TRAINING_DATA_DIR = Path("experiments/four_way/training_data")
RAW_EXAMPLES_PATH = TRAINING_DATA_DIR / "raw_examples.jsonl"
DOCUMENTS_DIR = Path("documents")

QUESTIONS_PER_CHUNK = 7
# Per role: questions on the company that no document answers, and questions on other subjects.
NOT_IN_DOCUMENTS_COUNT = 10
OUT_OF_SCOPE_COUNT = 4
# Questions asked by a role that may not see the source document.
HIDDEN_FROM_ROLE_COUNT = 18
RANDOM_SEED = 42

ExampleKind = Literal["answerable", "not_in_documents", "out_of_scope", "hidden_from_role"]


class SourceChunk(BaseModel):
    """One chunk of a policy document, as stored by the ingestion."""

    id: str
    text: str
    source_file: str
    header_path: str
    allowed_roles: list[Role]


class GeneratedQuestion(BaseModel):
    """One question written by the teacher; answer is empty for an unanswerable question."""

    question: str
    answer: str
    category: Category


class TeacherReply(BaseModel):
    """The structured reply of one teacher call."""

    questions: list[GeneratedQuestion]


class RawExample(BaseModel):
    """One unfiltered training question, with what the judge needs to check it."""

    example_id: str
    # The teacher call that produced it: a chunk id, or "unanswerable-<role>".
    request_id: str
    kind: ExampleKind
    role: Role
    question: str
    # Empty when the right reply is to abstain.
    answer: str
    category: Category
    # None when the right reply is to abstain.
    source_file: str | None
    # The extract the answer must come from. Empty when the right reply is to abstain.
    chunk_text: str


def load_seen_chunks() -> list[SourceChunk]:
    """Return the chunks of the five seen documents."""
    chunks = [SourceChunk.model_validate(entry) for entry in load_corpus()]
    chunks = [chunk for chunk in chunks if chunk.source_file != HELDOUT_DOC]
    if not chunks:
        raise ValueError("No chunks found. Ingest the documents first.")
    return chunks


def load_seed_examples(golden_items: list[GoldenItem]) -> str:
    """Return the owner-checked training seeds as text that shows the teacher the wanted style."""
    # A dev or test question here would leak into the training data.
    seed_items = [item for item in golden_items if item.split == "train" and not item.abstain]
    return "\n".join(f"Question: {item.question} | Answer: {item.gold_answer}" for item in seed_items)


async def generate_from_chunk(chunk: SourceChunk, seed_examples: str, teacher: BaseChatModel) -> list[RawExample]:
    """Ask the teacher for questions that one chunk answers."""
    # Each document is visible to one role.
    role = chunk.allowed_roles[0]
    messages = build_teacher_messages(chunk.header_path, chunk.text, role, QUESTIONS_PER_CHUNK, seed_examples)
    reply = TeacherReply.model_validate(await teacher.with_structured_output(TeacherReply).ainvoke(messages))
    return [
        RawExample(
            example_id=f"{chunk.id}-{number}",
            request_id=chunk.id,
            kind="answerable",
            role=role,
            question=generated_question.question,
            answer=generated_question.answer,
            category=generated_question.category,
            source_file=chunk.source_file,
            chunk_text=chunk.text,
        )
        for number, generated_question in enumerate(reply.questions, start=1)
    ]


async def generate_unanswerable(role: Role, documents_text: str, teacher: BaseChatModel) -> list[RawExample]:
    """Ask the teacher for questions of one role that the right reply does not answer."""
    messages = build_unanswerable_messages(role, documents_text, NOT_IN_DOCUMENTS_COUNT, OUT_OF_SCOPE_COUNT)
    reply = TeacherReply.model_validate(await teacher.with_structured_output(TeacherReply).ainvoke(messages))
    return [
        RawExample(
            example_id=f"unanswerable-{role}-{number}",
            request_id=f"unanswerable-{role}",
            kind="out_of_scope" if generated_question.category == "out_of_scope" else "not_in_documents",
            role=role,
            question=generated_question.question,
            answer="",
            category=generated_question.category,
            source_file=None,
            chunk_text="",
        )
        for number, generated_question in enumerate(reply.questions, start=1)
    ]


def build_hidden_from_role_examples(answerable_examples: list[RawExample]) -> list[RawExample]:
    """Give some answerable questions to a role that may not see the source, so the right reply is to abstain."""
    random_generator = random.Random(RANDOM_SEED)
    chosen_examples = random_generator.sample(
        answerable_examples, min(HIDDEN_FROM_ROLE_COUNT, len(answerable_examples))
    )
    hidden_examples = []
    for chosen_example in chosen_examples:
        other_role = random_generator.choice([role for role in get_args(Role) if role != chosen_example.role])
        hidden_example = chosen_example.model_copy(
            update={
                "example_id": f"hidden-{chosen_example.example_id}",
                "request_id": "hidden",
                "kind": "hidden_from_role",
                "role": other_role,
                "answer": "",
                "source_file": None,
                "chunk_text": "",
            }
        )
        hidden_examples.append(hidden_example)
    return hidden_examples


def read_raw_examples(path: Path) -> list[RawExample]:
    """Read the raw examples saved so far; a missing file gives an empty list."""
    if not path.exists():
        return []
    return [
        RawExample.model_validate_json(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()
    ]


def append_raw_examples(path: Path, raw_examples: list[RawExample]) -> None:
    """Add examples to the raw file, so a later failure loses no paid output."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open(mode="a", encoding="utf-8") as raw_file:
        for raw_example in raw_examples:
            raw_file.write(raw_example.model_dump_json() + "\n")


async def generate(limit: int | None) -> None:
    """Run all teacher requests that are not saved yet."""
    chunks = load_seen_chunks()[:limit]
    saved_request_ids = {raw_example.request_id for raw_example in read_raw_examples(RAW_EXAMPLES_PATH)}
    seed_examples = load_seed_examples(load_golden(GOLDEN_PATH))
    teacher = teacher_model()

    failed_request_count = 0
    with get_usage_metadata_callback() as usage_callback:
        for chunk in chunks:
            if chunk.id in saved_request_ids:
                continue
            try:
                raw_examples = await generate_from_chunk(chunk, seed_examples, teacher)
                append_raw_examples(RAW_EXAMPLES_PATH, raw_examples)
            except Exception as error:  # noqa: BLE001 - one failed request must not stop the run
                print(f"Error generating from chunk {chunk.id}: {error}")
                failed_request_count += 1

        if limit is None:
            for role in get_args(Role):
                if f"unanswerable-{role}" in saved_request_ids:
                    continue
                # The teacher must never see the held-out document.
                documents_text = "\n\n".join(
                    (DOCUMENTS_DIR / f"{document_name}.md").read_text(encoding="utf-8")
                    for document_name in ROLE_PERMISSIONS_DELTA[role]["rag"]
                    if f"{document_name}.md" != HELDOUT_DOC
                )
                try:
                    raw_examples = await generate_unanswerable(role, documents_text, teacher)
                    append_raw_examples(RAW_EXAMPLES_PATH, raw_examples)
                except Exception as error:  # noqa: BLE001 - one failed request must not stop the run
                    print(f"Error generating unanswerable for role {role}: {error}")
                    failed_request_count += 1

            if "hidden" not in saved_request_ids and failed_request_count == 0:
                answerable_examples = [
                    raw_example
                    for raw_example in read_raw_examples(RAW_EXAMPLES_PATH)
                    if raw_example.kind == "answerable"
                ]
                append_raw_examples(RAW_EXAMPLES_PATH, build_hidden_from_role_examples(answerable_examples))

    example_counts = Counter(raw_example.kind for raw_example in read_raw_examples(RAW_EXAMPLES_PATH))
    print(f"Saved examples per kind: {dict(example_counts)}")
    print(f"Failed requests: {failed_request_count}")
    print(f"Token usage: {usage_callback.usage_metadata}")


def main() -> None:
    """Read the arguments and run the teacher."""
    parser = argparse.ArgumentParser(description="Let the teacher model write training questions for variant D.")
    parser.add_argument("--limit", type=int, default=None, help="use only the first N chunks")
    arguments = parser.parse_args()
    asyncio.run(generate(arguments.limit))


if __name__ == "__main__":
    main()
