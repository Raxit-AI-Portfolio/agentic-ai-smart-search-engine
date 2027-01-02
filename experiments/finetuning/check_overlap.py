"""Find training questions that are too close to test questions.

Run: python -m experiments.finetuning.check_overlap <training.jsonl> <test.jsonl>

Compare bare questions. A field that repeats the same text in every line, such as a user message with
a fixed "Role:" line, makes all pairs look similar.
"""

import argparse
import json
import re
from collections.abc import Callable
from pathlib import Path
from typing import Literal

import numpy as np
from pydantic import BaseModel

SIMILARITY_LIMIT = 0.9
SHARED_WORD_COUNT = 8
EMBEDDING_MODEL_NAME = "BAAI/bge-small-en-v1.5"


class OverlapHit(BaseModel):
    """One training question that must be rewritten or removed."""

    training_question: str
    test_question: str
    reason: Literal["similar_meaning", "shared_words"]
    similarity: float


def read_questions(path: Path, field_name: str) -> list[str]:
    """Read one text field from every line of a JSONL file."""
    lines = path.read_text(encoding="utf-8").splitlines()
    return [json.loads(line)[field_name] for line in lines if line.strip()]


def word_sequences(text: str) -> set[tuple[str, ...]]:
    """Return every run of SHARED_WORD_COUNT words in the text, ignoring case and punctuation."""
    words = re.findall(r"\w+", text.lower())
    return {tuple(words[start : start + SHARED_WORD_COUNT]) for start in range(len(words) - SHARED_WORD_COUNT + 1)}


def embed_texts(texts: list[str]) -> list[list[float]]:
    """Embed texts with the small local embedding model."""
    # Imported here because loading it is slow and the tests do not need it.
    from fastembed import TextEmbedding

    return [vector.tolist() for vector in TextEmbedding(model_name=EMBEDDING_MODEL_NAME).embed(texts)]


def find_overlaps(
    training_questions: list[str],
    test_questions: list[str],
    embed: Callable[[list[str]], list[list[float]]] = embed_texts,
) -> list[OverlapHit]:
    """Return every pair of training and test questions that share words or meaning."""
    if not training_questions or not test_questions:
        return []

    training_matrix = np.array(embed(training_questions))
    test_matrix = np.array(embed(test_questions))
    training_matrix = training_matrix / np.linalg.norm(training_matrix, axis=1, keepdims=True)
    test_matrix = test_matrix / np.linalg.norm(test_matrix, axis=1, keepdims=True)
    similarities = training_matrix @ test_matrix.T

    test_word_sequences = [word_sequences(test_question) for test_question in test_questions]
    overlaps: list[OverlapHit] = []
    for training_index, training_question in enumerate(training_questions):
        training_word_sequences = word_sequences(training_question)
        for test_index, test_question in enumerate(test_questions):
            similarity = float(similarities[training_index][test_index])
            reason: Literal["similar_meaning", "shared_words"]
            if training_word_sequences & test_word_sequences[test_index]:
                reason = "shared_words"
            elif similarity >= SIMILARITY_LIMIT:
                reason = "similar_meaning"
            else:
                continue
            overlaps.append(
                OverlapHit(
                    training_question=training_question,
                    test_question=test_question,
                    reason=reason,
                    similarity=similarity,
                )
            )
    return overlaps


def main() -> None:
    """Print the overlaps between a training file and a test file, and fail when there are any."""
    parser = argparse.ArgumentParser(description="Find training questions that are too close to test questions.")
    parser.add_argument("training_path", type=Path, help="JSONL file with the training questions")
    parser.add_argument("test_path", type=Path, help="JSONL file with the test questions")
    parser.add_argument("--training-field", default="question", help="field that holds the training question")
    parser.add_argument("--test-field", default="question", help="field that holds the test question")
    arguments = parser.parse_args()

    overlaps = find_overlaps(
        read_questions(arguments.training_path, arguments.training_field),
        read_questions(arguments.test_path, arguments.test_field),
    )
    for overlap in overlaps:
        print(f"{overlap.reason} {overlap.similarity:.2f} | {overlap.training_question} | {overlap.test_question}")
    print(f"{len(overlaps)} overlap(s) found")
    if overlaps:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
