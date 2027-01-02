"""Unit tests for the answer judge, with a fake judge model."""

from experiments.four_way.golden import GoldenItem
from experiments.four_way.judge_answers import (
    AnswerVerdict,
    JudgedAnswer,
    judge_answer,
    summarize_correctness,
)
from experiments.four_way.run_variants import QuestionScore
from experiments.four_way.schema import PolicyAnswer, SourceRef
from experiments.four_way.variants import VariantAnswer


class FakeJudgeModel:
    """Stands in for the judge model and returns, or raises, the prepared verdict."""

    def __init__(self, reply: AnswerVerdict | Exception) -> None:
        """Keep the reply and record the messages of each call."""
        self.reply = reply
        self.received_messages: list[list[tuple[str, str]]] = []

    def with_structured_output(self, schema: type) -> "FakeJudgeModel":
        """Return itself, as the reply is already typed."""
        return self

    async def ainvoke(self, messages: list[tuple[str, str]]) -> AnswerVerdict:
        """Record the messages and return, or raise, the prepared reply."""
        self.received_messages.append(messages)
        if isinstance(self.reply, Exception):
            raise self.reply
        return self.reply


def make_golden_item() -> GoldenItem:
    """Build an answerable golden question."""
    return GoldenItem(
        id="item-1",
        question="How long do I have to return headphones?",
        role="customer",
        category="returns_refunds",
        gold_answer="15 days for electronics.",
        gold_sources=[SourceRef(source_file="refund_return_policy.md", header_path="2.2")],
        abstain=False,
        slice="seen",
        split="dev",
    )


def make_question_score(parsed_answer: PolicyAnswer | None) -> QuestionScore:
    """Build the scored answer of variant C to the golden question."""
    variant_answer = VariantAnswer(
        variant="C",
        raw_output="",
        parsed_answer=parsed_answer,
        latency_seconds=1.0,
        input_tokens=10,
        output_tokens=5,
    )
    return QuestionScore(
        question_id="item-1",
        should_abstain=False,
        is_valid_json=parsed_answer is not None,
        category_correct=True,
        abstain_correct=True,
        sources_correct=True,
        variant_answer=variant_answer,
    )


def make_judged_answer(is_correct: bool | None) -> JudgedAnswer:
    """Build a verdict that differs only in its result."""
    return JudgedAnswer(
        question_id="item-1",
        variant="C",
        question="How long?",
        gold_answer="15 days",
        model_answer="15 days",
        is_correct=is_correct,
        reason="",
    )


async def test_answer_is_judged_against_the_gold_answer() -> None:
    """The judge sees the question, gold answer and model answer."""
    golden_item = make_golden_item()
    policy_answer = PolicyAnswer(category="returns_refunds", answer="You have 15 days.", sources=[], abstain=False)
    judge = FakeJudgeModel(AnswerVerdict(is_correct=True, reason="matches"))

    judged_answer = await judge_answer(golden_item, make_question_score(policy_answer), judge)

    assert judged_answer.is_correct is True
    human_message = judge.received_messages[0][1][1]
    assert golden_item.question in human_message
    assert golden_item.gold_answer in human_message
    assert policy_answer.answer in human_message


async def test_abstain_and_invalid_answers_are_wrong_without_a_judge_call() -> None:
    """Nothing to judge counts as wrong."""
    abstaining_answer = PolicyAnswer(category="returns_refunds", answer="", sources=[], abstain=True)
    judge = FakeJudgeModel(AnswerVerdict(is_correct=True, reason="must not be used"))

    for parsed_answer in (None, abstaining_answer):
        judged_answer = await judge_answer(make_golden_item(), make_question_score(parsed_answer), judge)
        assert judged_answer.is_correct is False

    assert judge.received_messages == []


async def test_failed_judge_call_is_recorded() -> None:
    """A judge failure is not counted as a wrong answer."""
    policy_answer = PolicyAnswer(category="returns_refunds", answer="You have 15 days.", sources=[], abstain=False)
    judge = FakeJudgeModel(RuntimeError("judge down"))

    judged_answer = await judge_answer(make_golden_item(), make_question_score(policy_answer), judge)

    assert judged_answer.is_correct is None
    assert "judge down" in judged_answer.reason


def test_correctness_rate_ignores_failed_judge_calls() -> None:
    """The rate is over judged answers only."""
    judged_answers = [make_judged_answer(is_correct) for is_correct in (True, False, None)]

    summary = summarize_correctness("C", judged_answers)

    assert summary.judged_count == 2
    assert summary.correct_count == 1
    assert summary.correctness_rate == 0.5
    assert summary.judge_error_count == 1
