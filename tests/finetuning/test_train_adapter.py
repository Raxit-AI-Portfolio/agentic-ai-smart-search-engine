"""Tests for the parts of adapter training that need no GPU."""

from pathlib import Path

import pytest

from experiments.finetuning.train_adapter import (
    build_prompt_completion,
    check_lengths,
    check_same_config,
    check_same_data,
)
from experiments.finetuning.training_config import TrainingConfig, TrainingExample


class FakeTokenizer:
    """Stands in for the Hugging Face tokenizer and counts one token per word."""

    eos_token = "<end>"

    def __init__(self) -> None:
        """Start with no recorded template arguments."""
        self.template_arguments: dict[str, bool] = {}

    def apply_chat_template(
        self,
        messages: list[dict[str, str]],
        tokenize: bool,
        add_generation_prompt: bool,
        **template_arguments: bool,
    ) -> str:
        """Record the template arguments and join the message contents."""
        self.template_arguments = template_arguments
        return "|".join(message["content"] for message in messages) + "|assistant:"

    def __call__(self, text: str, add_special_tokens: bool) -> dict[str, list[int]]:
        """Return one number per word of the text."""
        return {"input_ids": list(range(len(text.split())))}


def build_example(example_id: str, expected_answer: str) -> TrainingExample:
    """Return a training example with fixed prompts."""
    return TrainingExample(
        example_id=example_id,
        system_prompt="Be brief.",
        user_message="Are you open today?",
        expected_answer=expected_answer,
    )


def test_prompt_and_completion_are_split_at_the_answer() -> None:
    """The prompt ends where the model starts, and the completion ends with the end token."""
    example = build_example("example-01", "Yes, until six.")
    tokenizer = FakeTokenizer()

    result = build_prompt_completion(example, tokenizer, {"enable_thinking": False})

    assert result.prompt.endswith("|assistant:")
    assert example.expected_answer not in result.prompt
    assert result.completion == example.expected_answer + "<end>"
    assert tokenizer.template_arguments == {"enable_thinking": False}


def test_too_long_example_is_reported_by_id() -> None:
    """An example above max_length stops the run and is named in the error."""
    examples = [
        build_example("short-example", "Yes."),
        build_example("long-example", "word " * 50),
    ]
    tokenizer = FakeTokenizer()
    rendered_examples = [build_prompt_completion(example, tokenizer, {}) for example in examples]

    with pytest.raises(ValueError, match="long-example") as error_info:
        check_lengths(examples, rendered_examples, tokenizer, max_length=20)

    assert "short-example" not in str(error_info.value)


def test_run_folder_with_other_settings_is_rejected(tmp_path: Path) -> None:
    """Reusing a run name with changed settings fails; the same settings are accepted."""
    config = TrainingConfig(
        run_name="test-run",
        base_model_name="example/model",
        base_model_revision="abc123",
        dataset_path=Path("dataset.jsonl"),
        output_dir=tmp_path,
    )
    check_same_config(config)
    check_same_config(config)

    with pytest.raises(ValueError, match="run_name"):
        check_same_config(config.model_copy(update={"lora_rank": 8}))


def test_changed_dataset_is_rejected(tmp_path: Path) -> None:
    """Reusing a run name with a changed dataset file fails; the same file is accepted."""
    dataset_path = tmp_path / "dataset.jsonl"
    dataset_path.write_text("first version", encoding="utf-8")
    config = TrainingConfig(
        run_name="test-run",
        base_model_name="example/model",
        base_model_revision="abc123",
        dataset_path=dataset_path,
        output_dir=tmp_path,
    )
    check_same_config(config)
    assert check_same_data(config) == check_same_data(config)

    dataset_path.write_text("second version", encoding="utf-8")

    with pytest.raises(ValueError, match="run_name"):
        check_same_data(config)
