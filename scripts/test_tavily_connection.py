"""Explicit live smoke test. Print only validated source hostnames."""

from urllib.parse import urlsplit

from ghost.core.budget import RequestBudget
from ghost.core.tavily_client import SearchError, TavilySearchClient


def main() -> int:
    budget = RequestBudget(1)
    client = TavilySearchClient(max_attempts=1, outbound_budget=budget)
    try:
        results = client.search("Python 3.12 official documentation pathlib examples")
    except SearchError as error:
        print(error.code, "requests", budget.used)
        return 1
    print("requests", budget.used, "results", len(results))
    for result in results:
        print(urlsplit(result.url).hostname, "score", result.score)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
