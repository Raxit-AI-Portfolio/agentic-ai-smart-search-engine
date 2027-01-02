"""Unit tests for plan validation. No model or server is called."""

import pytest

from agentic_core.services.planning_service import validate_plan
from agentic_core.state.models.plan_models import CatalogEntry, PlanStep

RESOURCE = "customer:GET /users"
CATALOG = [CatalogEntry(source="api", resource_id=RESOURCE)]


def build_step(step_id: str, depends_on: list[str] | None = None) -> PlanStep:
    """Build one API step that uses the permitted resource."""
    return PlanStep(step_id=step_id, description="d", source="api", resource=RESOURCE, depends_on=depends_on or [])


def test_chain_of_steps_is_kept() -> None:
    """Steps that can run one after the other stay, also when listed out of order."""
    planned_steps = [build_step("s2", ["s1"]), build_step("s1")]

    assert [step.step_id for step in validate_plan(planned_steps, CATALOG)] == ["s2", "s1"]


@pytest.mark.parametrize(
    "unrunnable_steps",
    [
        [build_step("s2", ["missing"])],
        [build_step("s2", ["s2"])],
        [build_step("s2", ["s3"]), build_step("s3", ["s2"])],
    ],
    ids=["missing dependency", "self-reference", "two-step loop"],
)
def test_step_that_can_never_start_is_dropped(unrunnable_steps: list[PlanStep]) -> None:
    """A step that can never start is dropped and the other steps stay."""
    valid_steps = validate_plan([build_step("s1"), *unrunnable_steps], CATALOG)

    assert [step.step_id for step in valid_steps] == ["s1"]
