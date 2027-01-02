"""Unit tests for the results file of a dev or test run."""

from pathlib import Path

import pytest

from experiments.four_way.run_variants import build_results_path


def test_dev_results_file_may_be_overwritten(tmp_path: Path) -> None:
    """A dev run gets the same file name also when the file already exists."""
    results_path = tmp_path / "variants-model.json"
    assert build_results_path(tmp_path, "variants-model", "dev", None) == results_path

    results_path.write_text("earlier run", encoding="utf-8")

    assert build_results_path(tmp_path, "variants-model", "dev", 2) == results_path


def test_first_test_run_gets_its_own_file(tmp_path: Path) -> None:
    """A test run writes to a file with the suffix -test."""
    assert build_results_path(tmp_path, "variants-model", "test", None) == tmp_path / "variants-model-test.json"


def test_second_test_run_is_refused(tmp_path: Path) -> None:
    """An existing test results file stops the run and keeps its content."""
    results_path = tmp_path / "variants-model-test.json"
    results_path.write_text("earlier run", encoding="utf-8")

    with pytest.raises(SystemExit):
        build_results_path(tmp_path, "variants-model", "test", None)

    assert results_path.read_text(encoding="utf-8") == "earlier run"


def test_partial_test_run_is_refused(tmp_path: Path) -> None:
    """A test run with a limit stops."""
    with pytest.raises(SystemExit):
        build_results_path(tmp_path, "variants-model", "test", 2)
