"""Input models for adapter training: the run settings and the training examples.

This folder must stay reusable: import nothing from agentic_core or experiments/four_way.
"""

from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field


class TrainingConfig(BaseModel):
    """Settings of one training run, read from a JSON file."""

    model_config = ConfigDict(extra="forbid")

    run_name: str
    base_model_name: str
    # Commit hash. Serving must use the same one, or the adapter does not match its base model.
    base_model_revision: str
    dataset_path: Path
    output_dir: Path
    validation_path: Path | None = None
    # Qwen3 needs {"enable_thinking": false}.
    chat_template_arguments: dict[str, bool] = Field(default_factory=dict)
    lora_rank: int = Field(default=16, gt=0)
    lora_alpha: int = Field(default=16, gt=0)
    lora_dropout: float = Field(default=0.0, ge=0, lt=1)
    learning_rate: float = Field(default=2e-4, gt=0)
    epoch_count: int = Field(default=3, gt=0)
    batch_size: int = Field(default=2, gt=0)
    gradient_accumulation_steps: int = Field(default=4, gt=0)
    # Longest prompt plus answer, in tokens.
    max_length: int = Field(default=1024, gt=0)
    seed: int = 42

    @property
    def run_dir(self) -> Path:
        """Return the output folder of this run."""
        return self.output_dir / self.run_name


class TrainingExample(BaseModel):
    """One prompt and the exact answer the model should learn to give."""

    model_config = ConfigDict(extra="forbid")

    example_id: str = Field(min_length=1)
    # Both prompts must match the text used later in serving exactly.
    system_prompt: str = Field(min_length=1)
    user_message: str = Field(min_length=1)
    expected_answer: str = Field(min_length=1)


def load_training_config(path: Path) -> TrainingConfig:
    """Read and check the settings of one training run."""
    return TrainingConfig.model_validate_json(path.read_text(encoding="utf-8"))


def load_training_examples(path: Path) -> list[TrainingExample]:
    """Read a JSONL file of training examples and reject bad lines, repeated ids and empty files."""
    training_examples: list[TrainingExample] = []
    seen_example_ids: set[str] = set()
    for line_number, line in enumerate(
        path.read_text(encoding="utf-8").splitlines(), start=1
    ):
        if not line.strip():
            continue
        try:
            example = TrainingExample.model_validate_json(line)
        except ValueError as error:
            raise ValueError(f"{path.name} line {line_number}: {error}") from error
        if example.example_id in seen_example_ids:
            raise ValueError(
                f"{path.name} line {line_number}: repeated example_id {example.example_id}"
            )
        seen_example_ids.add(example.example_id)
        training_examples.append(example)
    if not training_examples:
        raise ValueError(f"{path.name} has no examples")
    return training_examples
