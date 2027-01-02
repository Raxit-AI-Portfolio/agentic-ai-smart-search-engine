"""Unit tests for the calibration of the judge. No model is called."""

import csv
from pathlib import Path

import pytest

from experiments.four_way import calibrate_judge
from experiments.four_way.calibrate_judge import (
    LABEL_COLUMNS,
    SampledAnswer,
    build_report,
    read_labels,
    select_answers,
    write_label_file,
)
from experiments.four_way.judge_answers import JudgedAnswer
from experiments.four_way.variants import VariantName


def _judged_answer(
    question_id: str, variant: VariantName, is_correct: bool | None, reason: str = "judge reason"
) -> JudgedAnswer:
    """Return one judged answer with made-up texts."""
    return JudgedAnswer(
        question_id=question_id,
        variant=variant,
        question=f"question {question_id}",
        gold_answer="gold",
        model_answer="model",
        is_correct=is_correct,
        reason=reason,
    )


@pytest.fixture
def labels_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Point the calibration files at a temporary folder and return the label file path."""
    monkeypatch.setattr(calibrate_judge, "CALIBRATION_DIR", tmp_path)
    monkeypatch.setattr(calibrate_judge, "LABELS_PATH", tmp_path / "labels.csv")
    monkeypatch.setattr(calibrate_judge, "KEY_PATH", tmp_path / "key.json")
    return tmp_path / "labels.csv"


def test_sample_is_balanced_stable_and_only_judged_answers() -> None:
    """Equal counts of both verdicts, same answers on each call, no unjudged answer and no A or B."""
    usable_answers = [_judged_answer(f"usable-{number}", "C0", number % 2 == 0) for number in range(40)]
    unusable_answers = [
        _judged_answer("variant-a", "A", True),
        _judged_answer("variant-b", "B", False),
        _judged_answer("judge-failed", "C", None),
        _judged_answer("bad-json", "D", False, "not valid JSON"),
        _judged_answer("abstained", "D", False, "abstained on an answerable question"),
    ]

    selected_answers = select_answers(usable_answers + unusable_answers)

    assert sum(answer.is_correct is True for answer in selected_answers) == 15
    assert sum(answer.is_correct is False for answer in selected_answers) == 15
    assert all(answer.question_id.startswith("usable-") for answer in selected_answers)
    assert select_answers(usable_answers + unusable_answers) == selected_answers


def test_label_file_hides_verdict_and_variant(labels_path: Path) -> None:
    """The columns are LABEL_COLUMNS and human_correct is empty."""
    write_label_file([_judged_answer("first", "C0", True), _judged_answer("second", "D", False)])

    with labels_path.open(encoding="utf-8-sig", newline="") as labels_file:
        reader = csv.DictReader(labels_file)
        rows = list(reader)

    assert reader.fieldnames == LABEL_COLUMNS
    assert [row["sample_number"] for row in rows] == ["1", "2"]
    assert all(row["human_correct"] == "" for row in rows)


def test_existing_label_file_is_not_overwritten(labels_path: Path) -> None:
    """A second sample run stops."""
    write_label_file([_judged_answer("first", "C0", True)])
    first_content = labels_path.read_bytes()

    with pytest.raises(SystemExit):
        write_label_file([_judged_answer("second", "D", False)])

    assert labels_path.read_bytes() == first_content


def test_empty_label_is_rejected(labels_path: Path) -> None:
    """A row without yes or no raises ValueError."""
    write_label_file([_judged_answer("first", "C0", True)])

    with pytest.raises(ValueError, match="Sample 1"):
        read_labels(labels_path)


def test_report_counts_both_kinds_of_disagreement() -> None:
    """Agreement rate, kappa and the two disagreement counts match a small hand-made case."""
    sampled_answers = [
        SampledAnswer(
            sample_number=sample_number,
            question_id=f"question-{sample_number}",
            variant="C0",
            judge_is_correct=judge_is_correct,
            judge_reason="judge reason",
        )
        for sample_number, judge_is_correct in enumerate([True, True, False, False], start=1)
    ]

    report = build_report(sampled_answers, {1: True, 2: False, 3: True, 4: False})

    assert report.agreement_rate == 0.5
    assert report.cohen_kappa == 0.0
    assert report.judge_correct_but_human_wrong == 1
    assert report.judge_wrong_but_human_correct == 1
    assert not report.passes_bar
    assert [disagreement.sample_number for disagreement in report.disagreements] == [2, 3]
