"""Run selected eval cases and save the trace and step results that run_eval drops.
Needs the same live stack as tests/eval. Run from the repo root:

    python -m scripts.diagnose_eval_case m3_revenue_by_customer c2_order1_status_payment
"""

import argparse
import asyncio
import json
from pathlib import Path

from agentic_core.graph import graph
from agentic_core.services.auth_service import build_initial_state
from agentic_core.state.state import RunContext, State
from tests.eval.run_eval import HERE, login_all

OUTPUT = Path("diagnose_output.json")


async def main(case_ids: list[str]) -> None:
    cases = {case["id"]: case for case in json.loads((HERE / "cases.json").read_text(encoding="utf-8"))}
    tokens = login_all()
    records = []
    for case_id in case_ids:
        case = cases[case_id]
        state = build_initial_state(
            query=case["query"], authorization_header=f"Bearer {tokens[case['role']]}", debug=False
        )
        context = RunContext(authorization_header=f"Bearer {tokens[case['role']]}")
        final = State(**await graph.ainvoke(state, context=context))
        records.append(
            {"case_id": case_id} | final.model_dump(mode="json", include={"answer", "trace", "branches", "step_results"})
        )
    OUTPUT.write_text(json.dumps(records, indent=2), encoding="utf-8")
    print(f"wrote {OUTPUT}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("case_ids", nargs="+")
    asyncio.run(main(parser.parse_args().case_ids))
