"""Explicit one-shot live check: python -m scripts.test_planner."""

from ghost.core.llm_client import GeminiClient, GeminiError
from ghost.core.planner import PlanningError, TaskPlanner
from ghost.tools.builtin import build_registry

OBJECTIVE = (
    "Explain three practical applications of Agentic AI in businesses and "
    "organise the explanation into a structured report outline."
)


def main() -> int:
    client = GeminiClient(max_attempts=1)
    try:
        catalogue = build_registry(client).catalogue(category="text")
        plan = TaskPlanner(client, repair=False).create_plan(OBJECTIVE, catalogue)
        print(plan.model_dump_json(indent=2))
        return 0
    except (GeminiError, PlanningError) as error:
        print(error)
        return 1
    finally:
        if client.last_stats:
            print(client.last_stats)
        client.close()


if __name__ == "__main__":
    raise SystemExit(main())
