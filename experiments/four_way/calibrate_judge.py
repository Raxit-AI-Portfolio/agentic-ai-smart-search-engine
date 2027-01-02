"""Check the judge of answer correctness against the owner's own labels.

Run as:
  python -m experiments.four_way.calibrate_judge sample   writes 30 answers to label
  python -m experiments.four_way.calibrate_judge score    compares the labels with the judge

The label file does not show the verdict or the variant, so the owner labels without being led.
"""

import argparse
import csv
import json
import random
from pathlib import Path

from pydantic import BaseModel

from experiments.four_way.judge_answers import JudgedAnswer, JudgedRun
from experiments.four_way.variants import VariantName

JUDGED_PATH = Path("experiments/four_way/results/variants-Qwen-Qwen3-4B-judged.json")
CALIBRATION_DIR = Path("experiments/four_way/calibration")
LABELS_PATH = CALIBRATION_DIR / "labels.csv"
KEY_PATH = CALIBRATION_DIR / "key.json"
AGREEMENT_PATH = CALIBRATION_DIR / "agreement.json"

LABEL_COLUMNS = ["sample_number", "question", "gold_answer", "model_answer", "human_correct"]
# The close decisions are in these variants. Nearly all answers of A and B are plainly wrong.
SAMPLED_VARIANTS: list[VariantName] = ["C0", "C", "D"]
SAMPLES_PER_VERDICT = 15
RANDOM_SEED = 42
# Agreed before the owner labels.
REQUIRED_AGREEMENT_RATE = 0.9
# The judge was not called for these, so they say nothing about it.
REASONS_WITHOUT_JUDGE = ("not valid JSON", "abstained on an answerable question")


class SampledAnswer(BaseModel):
    """What links one row of the label file to its verdict."""

    sample_number: int
    question_id: str
    variant: VariantName
    judge_is_correct: bool
    judge_reason: str


class Disagreement(BaseModel):
    """One answer where the owner and the judge differ."""

    sample_number: int
    question_id: str
    variant: VariantName
    human_is_correct: bool
    judge_reason: str


class AgreementReport(BaseModel):
    """How far the judge agrees with the owner."""

    sample_count: int
    agreement_count: int
    agreement_rate: float
    # Agreement corrected for chance.
    cohen_kappa: float
    judge_correct_but_human_wrong: int
    judge_wrong_but_human_correct: int
    passes_bar: bool
    disagreements: list[Disagreement]


def select_answers(judged_answers: list[JudgedAnswer]) -> list[JudgedAnswer]:
    """Pick as many correct as incorrect verdicts, the same ones on each run, in mixed order."""
    candidates = [
        answer
        for answer in judged_answers
        if answer.variant in SAMPLED_VARIANTS
        and answer.is_correct is not None
        and answer.reason not in REASONS_WITHOUT_JUDGE
    ]
    random_generator = random.Random(RANDOM_SEED)
    selected_answers: list[JudgedAnswer] = []
    for verdict in (True, False):
        answers_with_verdict = [answer for answer in candidates if answer.is_correct is verdict]
        sample_size = min(SAMPLES_PER_VERDICT, len(answers_with_verdict))
        selected_answers += random_generator.sample(answers_with_verdict, sample_size)
    random_generator.shuffle(selected_answers)
    return selected_answers


def write_label_file(selected_answers: list[JudgedAnswer]) -> None:
    """Write the label file without verdicts, and the key file that holds them."""
    if LABELS_PATH.exists():
        raise SystemExit(f"{LABELS_PATH} already exists. Delete it to draw a new sample; its labels are lost.")
    CALIBRATION_DIR.mkdir(parents=True, exist_ok=True)

    sampled_answers: list[SampledAnswer] = []
    # utf-8-sig, so Excel reads the file correctly.
    with LABELS_PATH.open("w", encoding="utf-8-sig", newline="") as labels_file:
        writer = csv.DictWriter(labels_file, fieldnames=LABEL_COLUMNS)
        writer.writeheader()
        for sample_number, answer in enumerate(selected_answers, start=1):
            if answer.is_correct is None:
                raise ValueError(f"Answer {answer.question_id} has no verdict.")
            writer.writerow(
                {
                    "sample_number": sample_number,
                    "question": answer.question,
                    "gold_answer": answer.gold_answer,
                    "model_answer": answer.model_answer,
                    "human_correct": "",
                }
            )
            sampled_answers.append(
                SampledAnswer(
                    sample_number=sample_number,
                    question_id=answer.question_id,
                    variant=answer.variant,
                    judge_is_correct=answer.is_correct,
                    judge_reason=answer.reason,
                )
            )

    key_entries = [sampled.model_dump() for sampled in sampled_answers]
    KEY_PATH.write_text(json.dumps(key_entries, indent=2), encoding="utf-8")


def read_labels(path: Path) -> dict[int, bool]:
    """Read the owner's labels as sample number to True (correct) or False."""
    labels_by_text = {"yes": True, "y": True, "no": False, "n": False}
    human_labels: dict[int, bool] = {}
    with path.open(encoding="utf-8-sig", newline="") as labels_file:
        for row in csv.DictReader(labels_file):
            sample_number = int(row["sample_number"])
            label_text = (row["human_correct"] or "").strip().lower()
            if label_text not in labels_by_text:
                raise ValueError(f"Sample {sample_number}: human_correct must be yes or no, not {label_text!r}.")
            human_labels[sample_number] = labels_by_text[label_text]
    return human_labels


def refresh_verdicts(
    sampled_answers: list[SampledAnswer], judged_answers: list[JudgedAnswer]
) -> list[SampledAnswer]:
    """Take the verdicts from the current judged file, so a changed judge is scored on the same sample."""
    judged_by_key = {(answer.question_id, answer.variant): answer for answer in judged_answers}
    refreshed_answers: list[SampledAnswer] = []
    for sampled in sampled_answers:
        judged = judged_by_key.get((sampled.question_id, sampled.variant))
        if judged is None or judged.is_correct is None:
            raise SystemExit(f"No verdict for {sampled.question_id} of variant {sampled.variant} in {JUDGED_PATH}.")
        refreshed_answers.append(
            sampled.model_copy(update={"judge_is_correct": judged.is_correct, "judge_reason": judged.reason})
        )
    return refreshed_answers


def build_report(sampled_answers: list[SampledAnswer], human_labels: dict[int, bool]) -> AgreementReport:
    """Compare the judge's verdicts with the owner's labels."""
    if set(human_labels) != {sampled.sample_number for sampled in sampled_answers}:
        raise ValueError("The label file and the key file do not hold the same sample numbers.")

    disagreements = [
        Disagreement(
            sample_number=sampled.sample_number,
            question_id=sampled.question_id,
            variant=sampled.variant,
            human_is_correct=human_labels[sampled.sample_number],
            judge_reason=sampled.judge_reason,
        )
        for sampled in sampled_answers
        if human_labels[sampled.sample_number] != sampled.judge_is_correct
    ]
    sample_count = len(sampled_answers)
    agreement_count = sample_count - len(disagreements)
    agreement_rate = agreement_count / sample_count

    human_correct_share = sum(human_labels.values()) / sample_count
    judge_correct_share = sum(sampled.judge_is_correct for sampled in sampled_answers) / sample_count
    chance = human_correct_share * judge_correct_share + (1 - human_correct_share) * (1 - judge_correct_share)
    cohen_kappa = 1.0 if chance == 1 else (agreement_rate - chance) / (1 - chance)

    return AgreementReport(
        sample_count=sample_count,
        agreement_count=agreement_count,
        agreement_rate=agreement_rate,
        cohen_kappa=cohen_kappa,
        judge_correct_but_human_wrong=sum(not disagreement.human_is_correct for disagreement in disagreements),
        judge_wrong_but_human_correct=sum(disagreement.human_is_correct for disagreement in disagreements),
        passes_bar=agreement_rate >= REQUIRED_AGREEMENT_RATE,
        disagreements=disagreements,
    )


def main() -> None:
    """Run the sample or the score command."""
    parser = argparse.ArgumentParser(description="Check the judge against the owner's labels.")
    parser.add_argument("command", choices=["sample", "score"])

    if parser.parse_args().command == "sample":
        judged_run = JudgedRun.model_validate_json(JUDGED_PATH.read_text(encoding="utf-8"))
        write_label_file(select_answers(judged_run.judged_answers))
        print(f"{LABELS_PATH}: write yes or no in the column human_correct of each row.")
        return

    key_entries = json.loads(KEY_PATH.read_text(encoding="utf-8"))
    sampled_answers = [SampledAnswer.model_validate(entry) for entry in key_entries]
    judged_run = JudgedRun.model_validate_json(JUDGED_PATH.read_text(encoding="utf-8"))
    sampled_answers = refresh_verdicts(sampled_answers, judged_run.judged_answers)
    report = build_report(sampled_answers, read_labels(LABELS_PATH))
    AGREEMENT_PATH.write_text(report.model_dump_json(indent=2), encoding="utf-8")

    for field_name, value in report.model_dump(exclude={"disagreements"}).items():
        print(f"{field_name}: {value}")
    for disagreement in report.disagreements:
        print(disagreement)


if __name__ == "__main__":
    main()
