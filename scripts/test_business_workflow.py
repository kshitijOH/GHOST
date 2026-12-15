"""Explicit live Gemini workflow. Sends the public example only, no supplied plan."""

import argparse
import json
from time import monotonic

from ghost.core.budget import RequestBudget
from ghost.core.executor import ExecutionPolicy
from ghost.core.llm_client import GeminiClient
from ghost.core.planner import TaskPlanner
from ghost.core.workflow import GhostWorkflow
from ghost.tools.builtin import build_registry

OBJECTIVE = (
    "A business sells 120 products at INR 850 each. The cost of each product is "
    "INR 540, and fixed operating expenses are INR 12,000. Calculate total "
    "revenue, total expenses, net profit and net profit margin. Prepare a "
    "concise business performance summary."
)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--max-requests", required=True, type=int, choices=range(1, 9))
    limit = parser.parse_args().max_requests
    meter = RequestBudget(limit)
    client = GeminiClient(outbound_budget=meter)
    started = monotonic()
    try:
        if not client.is_configured():
            print("Missing or invalid Gemini configuration.")
            return 1
        workflow = GhostWorkflow(
            build_registry(client), planner=TaskPlanner(client),
            policy=ExecutionPolicy(max_api_requests=limit),
        )
        result = workflow.run(OBJECTIVE)
        elapsed = monotonic() - started
        print(result)
        if client.last_error:
            print("Provider category", client.last_error)
        if result.summary:
            for task in result.state.plan.tasks:
                print(json.dumps(task.model_dump(mode="json", exclude={"checks"})))
                outcome = result.summary.results.get(task.id)
                if outcome and outcome.output:
                    print(outcome.output.model_dump_json())
            for event in result.events:
                print(event.model_dump_json())
        print(f"duration_seconds={elapsed:.3f}")
        if meter.used != result.api_requests:
            print("Transport count differs from workflow reservations.")
            return 1
        return 0 if result.status == "completed" and result.plan_source == "planner" else 1
    finally:
        client.close()
        print(f"outbound_attempts={meter.used}")


if __name__ == "__main__":
    raise SystemExit(main())
