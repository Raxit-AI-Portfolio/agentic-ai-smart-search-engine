"""Train a QLoRA adapter from a config file and save everything needed to reuse it.

Run on a GPU machine: python -m experiments.finetuning.train_adapter <config.json>

Files written under config.run_dir:
  config.json       the settings of the run
  data_hashes.json  the hashes of the dataset files
  checkpoints/      saved after every epoch, used to resume
  adapter/          the final adapter, loaded by vLLM
  loss_log.json     the loss per logging step
  run_record.json   TrainingRunRecord

The GPU packages are installed on Colab only, so they are imported inside the functions that use them.
"""

# The GPU packages are missing on the laptop by design, so the editor must not report them.
# pyright: reportMissingImports=false

import argparse
import hashlib
import json
from datetime import datetime
from importlib.metadata import version
from pathlib import Path
from statistics import fmean
from typing import Any

from pydantic import BaseModel

from experiments.finetuning.training_config import (
    TrainingConfig,
    TrainingExample,
    load_training_config,
    load_training_examples,
)

RECORDED_PACKAGES = ["torch", "transformers", "peft", "trl", "bitsandbytes", "accelerate", "datasets"]


class PromptCompletion(BaseModel):
    """The exact text of one example, split where the model starts to write."""

    prompt: str
    completion: str


class DataHashes(BaseModel):
    """The SHA-256 of each dataset file of a run."""

    dataset_sha256: str
    validation_sha256: str | None


class TrainingRunRecord(BaseModel):
    """What is needed to repeat a run and to say which adapter produced a result."""

    config: TrainingConfig
    dataset_sha256: str
    validation_sha256: str | None
    example_count: int
    package_versions: dict[str, str]
    gpu_name: str
    finished_at: str
    training_loss: float
    validation_loss: float | None
    adapter_dir: str


def hash_file(path: Path) -> str:
    """Return the SHA-256 of a file, so a changed dataset is noticed."""
    return hashlib.sha256(path.read_bytes()).hexdigest()


def build_prompt_completion(
    example: TrainingExample, tokenizer: Any, chat_template_arguments: dict[str, bool]
) -> PromptCompletion:
    """Render one example exactly as the model server will render it."""
    messages = [
        {"role": "system", "content": example.system_prompt},
        {"role": "user", "content": example.user_message},
    ]
    # With thinking off, Qwen3 puts an empty think block at the end of the prompt. vLLM does the same.
    # A different prompt in training and serving would lower quality without an error.
    prompt = tokenizer.apply_chat_template(
        messages, tokenize=False, add_generation_prompt=True, **chat_template_arguments
    )
    # The end token teaches the model to stop.
    return PromptCompletion(prompt=prompt, completion=example.expected_answer + tokenizer.eos_token)


def check_lengths(
    examples: list[TrainingExample], rendered_examples: list[PromptCompletion], tokenizer: Any, max_length: int
) -> None:
    """Stop when an example is too long, because the trainer would cut off its answer without an error."""
    too_long_example_ids = []
    for example, rendered_example in zip(examples, rendered_examples, strict=True):
        full_text = rendered_example.prompt + rendered_example.completion
        token_count = len(tokenizer(full_text, add_special_tokens=False)["input_ids"])
        if token_count > max_length:
            too_long_example_ids.append(example.example_id)
    if too_long_example_ids:
        raise ValueError(f"Examples longer than max_length {max_length}: {', '.join(too_long_example_ids)}")


def check_same_config(config: TrainingConfig) -> None:
    """Save the run's settings, or stop when the run folder belongs to different settings."""
    config_path = config.run_dir / "config.json"
    if config_path.exists():
        if load_training_config(config_path) != config:
            raise ValueError(f"{config_path} belongs to a different run. Choose a new run_name to avoid mixing runs.")
        return
    config.run_dir.mkdir(parents=True, exist_ok=True)
    config_path.write_text(config.model_dump_json(indent=2), encoding="utf-8")


def check_same_data(config: TrainingConfig) -> DataHashes:
    """Save the hashes of the run's dataset files, or stop when the files changed since the run started."""
    data_hashes = DataHashes(
        dataset_sha256=hash_file(config.dataset_path),
        validation_sha256=None if config.validation_path is None else hash_file(config.validation_path),
    )
    hashes_path = config.run_dir / "data_hashes.json"
    if hashes_path.exists():
        # A resume would otherwise continue with other data, or train nothing and still record the new hash.
        if DataHashes.model_validate_json(hashes_path.read_text(encoding="utf-8")) != data_hashes:
            raise ValueError(f"The dataset files changed since {config.run_dir} was started. Choose a new run_name.")
    else:
        hashes_path.write_text(data_hashes.model_dump_json(indent=2), encoding="utf-8")
    return data_hashes


def load_quantized_model(config: TrainingConfig) -> Any:
    """Load the base model in 4-bit, ready for adapter training."""
    import torch
    from peft import prepare_model_for_kbit_training
    from transformers import AutoModelForCausalLM, BitsAndBytesConfig

    # float16, because the T4 has no native bfloat16.
    quantization_config = BitsAndBytesConfig(
        load_in_4bit=True,
        bnb_4bit_quant_type="nf4",
        bnb_4bit_use_double_quant=True,
        bnb_4bit_compute_dtype=torch.float16,
    )
    model = AutoModelForCausalLM.from_pretrained(
        config.base_model_name,
        revision=config.base_model_revision,
        quantization_config=quantization_config,
        dtype=torch.float16,
        device_map={"": 0},
    )
    return prepare_model_for_kbit_training(model)


def train_adapter(config: TrainingConfig) -> TrainingRunRecord:
    """Train the adapter, resuming from the last checkpoint, and save the adapter and its records."""
    import torch
    from datasets import Dataset
    from peft import LoraConfig
    from transformers import AutoTokenizer
    from transformers.trainer_utils import get_last_checkpoint
    from trl import SFTConfig, SFTTrainer

    check_same_config(config)
    data_hashes = check_same_data(config)
    tokenizer = AutoTokenizer.from_pretrained(config.base_model_name, revision=config.base_model_revision)

    def build_dataset(examples: list[TrainingExample]) -> Dataset:
        """Render and check the examples; the trainer computes the loss on the completion only."""
        rendered_examples = [
            build_prompt_completion(example, tokenizer, config.chat_template_arguments) for example in examples
        ]
        check_lengths(examples, rendered_examples, tokenizer, config.max_length)
        return Dataset.from_list([rendered_example.model_dump() for rendered_example in rendered_examples])

    # Built before the model is loaded, so data errors show early.
    training_examples = load_training_examples(config.dataset_path)
    training_dataset = build_dataset(training_examples)
    validation_dataset = None
    if config.validation_path is not None:
        validation_dataset = build_dataset(load_training_examples(config.validation_path))

    lora_config = LoraConfig(
        r=config.lora_rank,
        lora_alpha=config.lora_alpha,
        lora_dropout=config.lora_dropout,
        target_modules="all-linear",
        task_type="CAUSAL_LM",
    )
    checkpoint_dir = config.run_dir / "checkpoints"
    training_arguments = SFTConfig(
        output_dir=str(checkpoint_dir),
        num_train_epochs=config.epoch_count,
        learning_rate=config.learning_rate,
        per_device_train_batch_size=config.batch_size,
        per_device_eval_batch_size=config.batch_size,
        gradient_accumulation_steps=config.gradient_accumulation_steps,
        max_length=config.max_length,
        completion_only_loss=True,
        packing=False,
        # TRL turns bf16 on by default; the T4 has no native bf16.
        fp16=True,
        bf16=False,
        gradient_checkpointing=True,
        # Every step, so the recorded training loss is the mean over the whole run.
        logging_steps=1,
        save_strategy="epoch",
        save_total_limit=2,
        eval_strategy="no" if validation_dataset is None else "epoch",
        seed=config.seed,
        report_to="none",
    )
    trainer = SFTTrainer(
        model=load_quantized_model(config),
        args=training_arguments,
        train_dataset=training_dataset,
        eval_dataset=validation_dataset,
        processing_class=tokenizer,
        peft_config=lora_config,
    )
    # TRL may cast the adapter to bf16, and fp16 loss scaling does not support bf16 gradients.
    for parameter in trainer.model.parameters():
        if parameter.requires_grad:
            parameter.data = parameter.data.to(torch.float32)

    last_checkpoint = get_last_checkpoint(str(checkpoint_dir)) if checkpoint_dir.exists() else None
    trainer.train(resume_from_checkpoint=last_checkpoint)
    # The loss returned by train() is too low after a resume. The log history also covers the earlier steps.
    training_loss = fmean(log_entry["loss"] for log_entry in trainer.state.log_history if "loss" in log_entry)
    validation_loss = None if validation_dataset is None else trainer.evaluate()["eval_loss"]

    # Writes only the adapter, not the base model.
    adapter_dir = config.run_dir / "adapter"
    trainer.model.save_pretrained(str(adapter_dir))
    (config.run_dir / "loss_log.json").write_text(json.dumps(trainer.state.log_history, indent=2), encoding="utf-8")

    record = TrainingRunRecord(
        config=config,
        dataset_sha256=data_hashes.dataset_sha256,
        validation_sha256=data_hashes.validation_sha256,
        example_count=len(training_examples),
        package_versions={package_name: version(package_name) for package_name in RECORDED_PACKAGES},
        gpu_name=torch.cuda.get_device_name(0),
        finished_at=datetime.now().isoformat(),
        training_loss=training_loss,
        validation_loss=validation_loss,
        adapter_dir=str(adapter_dir),
    )
    (config.run_dir / "run_record.json").write_text(record.model_dump_json(indent=2), encoding="utf-8")
    return record


def main() -> None:
    """Train one adapter from the config file named on the command line."""
    parser = argparse.ArgumentParser(description="Train a QLoRA adapter from a config file.")
    parser.add_argument("config_path", type=Path, help="JSON file with the settings of the run")
    arguments = parser.parse_args()
    record = train_adapter(load_training_config(arguments.config_path))
    print(f"Training loss: {record.training_loss}")
    print(f"Validation loss: {record.validation_loss}")
    print(f"Adapter saved to: {record.adapter_dir}")


if __name__ == "__main__":
    main()
