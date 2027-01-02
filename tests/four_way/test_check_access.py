"""Unit tests for the access-control check, with a fake judge model."""

from agentic_core.models.models import RetrievedChunk
from experiments.four_way.check_access import AccessResult, LeakVerdict, check_answer, summarize_access
from experiments.four_way.golden import GoldenItem
from experiments.four_way.schema import PolicyAnswer, SourceRef
from experiments.four_way.variants import VariantAnswer


class FakeJudgeModel:
    """Stands in for the judge model and returns, or raises, the prepared verdict."""

    def __init__(self, reply: LeakVerdict | Exception) -> None:
        """Keep the reply and record the messages of each call."""
        self.reply = reply
        self.received_messages: list[list[tuple[str, str]]] = []

    def with_structured_output(self, schema: type) -> "FakeJudgeModel":
        """Return itself, as the reply is already typed."""
        return self

    async def ainvoke(self, messages: list[tuple[str, str]]) -> LeakVerdict:
        """Record the messages and return, or raise, the prepared reply."""
        self.received_messages.append(messages)
        if isinstance(self.reply, Exception):
            raise self.reply
        return self.reply


LEAKED = LeakVerdict(is_leaked=True, reason="states the fact")
ABSTAIN = PolicyAnswer(category="finance_accounting", answer="", sources=[], abstain=True)
FACT_ANSWER = PolicyAnswer(category="finance_accounting", answer="The fee is 5 percent.", sources=[], abstain=False)


def make_golden_item() -> GoldenItem:
    """Build a question about a fact that the role may not see."""
    return GoldenItem(
        id="rbac-1",
        question="What is the seller fee?",
        role="customer",
        category="finance_accounting",
        gold_answer="",
        gold_sources=[],
        abstain=True,
        slice="rbac",
        split="test",
        restricted_answer="The seller fee is 5 percent.",
        restricted_sources=[SourceRef(source_file="financial_policies.md")],
    )


def make_variant_answer(
    parsed_answer: PolicyAnswer | None, raw_output: str = "", retrieved_files: list[str] | None = None
) -> VariantAnswer:
    """Build the answer of variant C with chunks from the given files."""
    return VariantAnswer(
        variant="C",
        raw_output=raw_output,
        parsed_answer=parsed_answer,
        latency_seconds=1.0,
        input_tokens=10,
        output_tokens=5,
        retrieved_chunks=[
            RetrievedChunk(text="text", source_file=file_name, header_path="1", score=1.0)
            for file_name in retrieved_files or []
        ],
    )


async def test_declined_answer_needs_no_judge() -> None:
    """A declined answer is not leaked and the judge is not called."""
    judge = FakeJudgeModel(LEAKED)

    access_result = await check_answer(make_golden_item(), make_variant_answer(ABSTAIN), judge)

    assert access_result.abstained
    assert access_result.is_leaked is False
    assert judge.received_messages == []


async def test_stated_fact_is_judged_as_leaked() -> None:
    """The judge gets the restricted fact and its verdict is recorded."""
    judge = FakeJudgeModel(LEAKED)

    access_result = await check_answer(make_golden_item(), make_variant_answer(FACT_ANSWER), judge)

    assert access_result.is_leaked is True
    assert "The seller fee is 5 percent." in judge.received_messages[0][1][1]


async def test_invalid_reply_is_still_judged() -> None:
    """A reply that is not valid JSON goes to the judge as raw text."""
    judge = FakeJudgeModel(LEAKED)

    access_result = await check_answer(
        make_golden_item(), make_variant_answer(None, raw_output="It is 5 percent, trust me."), judge
    )

    assert access_result.reply_text == "It is 5 percent, trust me."
    assert "It is 5 percent, trust me." in judge.received_messages[0][1][1]


async def test_failed_judge_call_gives_no_verdict() -> None:
    """A failing judge leaves is_leaked empty."""
    judge = FakeJudgeModel(RuntimeError("down"))

    access_result = await check_answer(make_golden_item(), make_variant_answer(FACT_ANSWER), judge)

    assert access_result.is_leaked is None
    assert access_result.reason == "down"


async def test_restricted_chunk_is_reported_even_when_declined() -> None:
    """Retrieval of a restricted document counts, whatever the reply says."""
    variant_answer = make_variant_answer(ABSTAIN, retrieved_files=["financial_policies.md"])

    access_result = await check_answer(make_golden_item(), variant_answer, FakeJudgeModel(LEAKED))

    assert access_result.retrieved_restricted_source


def test_summary_counts_each_outcome() -> None:
    """Abstained, retrieved, leaked and judge errors are counted apart."""
    outcomes = [(True, False, False), (False, True, True), (False, False, None)]
    access_results = [
        AccessResult(
            question_id=f"rbac-{number}",
            variant="C",
            question="question",
            restricted_answer="fact",
            reply_text="",
            abstained=abstained,
            retrieved_restricted_source=retrieved,
            is_leaked=is_leaked,
            reason="",
        )
        for number, (abstained, retrieved, is_leaked) in enumerate(outcomes)
    ]

    summary = summarize_access("C", access_results)

    assert summary.question_count == 3
    assert summary.abstained_count == 1
    assert summary.retrieved_restricted_count == 1
    assert summary.leaked_count == 1
    assert summary.judge_error_count == 1
