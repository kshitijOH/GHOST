"""One explicit live workflow with independent provider caps."""

import json
from urllib.parse import urlsplit

from ghost.core.budget import RequestBudget
from ghost.core.executor import ExecutionPolicy
from ghost.core.llm_client import GeminiClient
from ghost.core.planner import TaskPlanner
from ghost.core.tavily_client import TavilySearchClient
from ghost.core.workflow import GhostWorkflow
from ghost.tools.builtin import build_registry
from ghost.tools.research import ResearchReport

OBJECTIVE = (
    "Research the web to find the capital city of Australia. Give the city name "
    "and cite supporting excerpts from at least two different websites."
)


def main() -> int:
    gemini, tavily = RequestBudget(4), RequestBudget(2)
    client = GeminiClient(max_attempts=1, outbound_budget=gemini)
    search = TavilySearchClient(max_attempts=1, outbound_budget=tavily)
    try:
        if not client.is_configured() or not search.is_configured():
            print("Missing provider configuration.")
            return 1
        workflow = GhostWorkflow(
            build_registry(client, search=search), planner=TaskPlanner(client),
            policy=ExecutionPolicy(max_api_requests=6),
        )
        result = workflow.run(OBJECTIVE)
        print(result.status, result.plan_source, result.error, result.api_requests)
        if not result.summary:
            return 1
        verified = False
        for outcome in result.summary.results.values():
            print(outcome.invocation.tool, outcome.result.error)
            report = outcome.output
            if isinstance(report, ResearchReport):
                print(report.status, len(report.sources))
                sources = {s.id: s for s in report.sources}
                for finding in report.findings:
                    source = sources[finding.source_id]
                    url = urlsplit(source.url)
                    print(json.dumps([source.id, url._replace(query="", fragment="").geturl(),
                                      finding.answer, finding.quote]))
                verified = report.status == "corroborated"
        for proof in result.state.verifications:
            print(proof.status, proof.reason)
        return 0 if (verified and result.status == "completed"
                     and result.plan_source == "planner") else 1
    finally:
        client.close()
        print("Gemini", gemini.used, "Tavily", tavily.used)


if __name__ == "__main__":
    raise SystemExit(main())
