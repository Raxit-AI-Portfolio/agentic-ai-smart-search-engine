"""Tests for the check between training and test questions."""

from collections.abc import Callable

from experiments.finetuning.check_overlap import find_overlaps, word_sequences


def build_fake_embed(
    vectors_by_text: dict[str, list[float]],
) -> Callable[[list[str]], list[list[float]]]:
    """Return an embed function that looks each text up in a dictionary of vectors."""
    return lambda texts: [vectors_by_text[text] for text in texts]


def test_shared_words_are_found_despite_case_and_punctuation() -> None:
    """Eight equal words in a row count as overlap even when the vectors differ."""
    training_question = "How many days do I have to return, please?"
    test_question = "HOW MANY DAYS, do I have to return shoes?"
    fake_embed = build_fake_embed({training_question: [1.0, 0.0], test_question: [0.0, 1.0]})

    overlaps = find_overlaps([training_question], [test_question], embed=fake_embed)

    assert [overlap.reason for overlap in overlaps] == ["shared_words"]


def test_similar_meaning_is_found_at_the_limit() -> None:
    """A similarity above the limit is reported and one below it is not."""
    test_question = "When do you open?"
    close_question = "What are your opening hours?"
    distant_question = "Where is the shop?"
    fake_embed = build_fake_embed(
        {
            test_question: [1.0, 0.0],
            close_question: [0.95, 0.3122],
            distant_question: [0.8, 0.6],
        }
    )

    overlaps = find_overlaps([close_question, distant_question], [test_question], embed=fake_embed)

    assert [(overlap.training_question, overlap.reason) for overlap in overlaps] == [
        (close_question, "similar_meaning")
    ]


def test_short_question_has_no_word_sequences() -> None:
    """A question with fewer than eight words gives no word sequences."""
    assert word_sequences("How long do I have?") == set()
