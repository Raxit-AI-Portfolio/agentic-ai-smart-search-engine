"""Tests for the training settings and the dataset loader."""

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from experiments.finetuning.training_config import (
    TrainingConfig,
    TrainingExample,
    load_training_config,
    load_training_examples,
)

EXAMPLE_CONFIG_PATH = Path("experiments/finetuning/example_config.json")


def test_example_files_are_valid() -> None:
    """The committed example config and dataset load without errors."""
    config = load_training_config(EXAMPLE_CONFIG_PATH)

    assert config.chat_template_arguments == {"enable_thinking": False}
    assert config.run_dir == config.output_dir / "example-run"
    assert len(load_training_examples(config.dataset_path)) == 10


def test_unknown_setting_is_rejected() -> None:
    """A misspelled setting fails instead of being ignored."""
    settings = json.loads(EXAMPLE_CONFIG_PATH.read_text(encoding="utf-8"))
    settings["lora_rnk"] = 8

    with pytest.raises(ValidationError, match="lora_rnk"):
        TrainingConfig.model_validate(settings)


def test_repeated_example_id_is_rejected(tmp_path: Path) -> None:
    """Two examples with one id fail, and the error names the line."""
    example = TrainingExample(
        example_id="example-01",
        system_prompt="Be brief.",
        user_message="Are you open today?",
        expected_answer="Yes.",
    )
    dataset_path = tmp_path / "dataset.jsonl"
    dataset_path.write_text(f"{example.model_dump_json()}\n" * 2, encoding="utf-8")

    with pytest.raises(ValueError, match="line 2"):
        load_training_examples(dataset_path)


def test_empty_dataset_is_rejected(tmp_path: Path) -> None:
    """A dataset without examples fails."""
    dataset_path = tmp_path / "dataset.jsonl"
    dataset_path.write_text("", encoding="utf-8")

    with pytest.raises(ValueError, match="no examples"):
        load_training_examples(dataset_path)
