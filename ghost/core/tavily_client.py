"""Bounded basic search. Returned snippets and URLs are untrusted data."""

import time

import requests
from pydantic import BaseModel, ConfigDict, Field, HttpUrl, ValidationError, field_validator
from tavily import TavilyClient
from tavily.errors import TimeoutError as TavilyTimeout

from ghost.config import load_settings
from ghost.core.budget import LimitReached, RequestBudget, active_scope


class SearchError(RuntimeError):
    """Expose only local failure codes, never provider messages."""

    def __init__(self, code: str):
        self.code = code
        super().__init__(f"Tavily search failed ({code}).")


class _Query(BaseModel):
    model_config = ConfigDict(strict=True, str_strip_whitespace=True, hide_input_in_errors=True)
    query: str = Field(min_length=1, max_length=400)
    max_results: int = Field(ge=1, le=5)


class SearchResult(BaseModel):
    """Preserve original source URLs without following them."""

    model_config = ConfigDict(strict=True, frozen=True, hide_input_in_errors=True)
    title: str = Field(min_length=1, max_length=1024)
    url: str
    content: str = Field(min_length=1, max_length=50_000)
    score: float | None = Field(default=None, ge=0, le=1, allow_inf_nan=False)

    @field_validator("title", "content")
    @classmethod
    def nonblank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Empty field")
        return value

    @field_validator("url")
    @classmethod
    def source(cls, value: str) -> str:
        parsed = HttpUrl(value)
        if (parsed.username or parsed.password or "\\" in value
                or any(c.isspace() or not c.isprintable() for c in value)
                or not value.lower().startswith(("https://", "http://"))):
            raise ValueError("Invalid source URL")
        return value


class _Session(requests.Session):
    """Intercept responses before the SDK defaults missing results to []."""

    def __init__(self, budget: RequestBudget):
        super().__init__()
        self.budget = budget
        self.trust_env = False

    def send(self, request, **kwargs):
        kwargs["allow_redirects"] = False
        scope = active_scope.get()
        if scope:
            scope.before_request()
        if not scope or scope.budget is not self.budget:
            self.budget.charge()
        response = super().send(request, **kwargs)
        status = self.http_status = response.status_code
        if status != 200:
            codes = {
                401: "authentication", 403: "forbidden", 429: "rate_limit",
                402: "quota", 432: "quota", 433: "quota",
                408: "timeout", 504: "timeout", 500: "service",
                502: "service", 503: "service",
            }
            raise SearchError(codes.get(status, "rejected"))
        body = response.json()
        if not isinstance(body, dict) or "results" not in body:
            raise SearchError("malformed")
        return response


class TavilySearchClient:
    """Synchronous search with a finite request allowance per client."""

    def __init__(self, *, max_attempts: int = 2,
                 outbound_budget: RequestBudget | None = None):
        if type(max_attempts) is not int or not 1 <= max_attempts <= 3:
            raise ValueError("Choose one to three attempts.")
        self.last_status: str | None = None
        self._attempts = max_attempts
        self.budget = outbound_budget or RequestBudget(10)

    @staticmethod
    def is_configured() -> bool:
        key = load_settings().tavily_api_key
        return bool(key and key.get_secret_value().strip())

    def search(self, query: str, *, max_results: int = 5) -> list[SearchResult]:
        params = _Query(query=query, max_results=max_results)
        key = load_settings().tavily_api_key
        if not key or not key.get_secret_value().strip():
            self.last_status = "missing_key"
            raise SearchError("missing_key")
        with _Session(self.budget) as session:
            sdk = TavilyClient(api_key=key.get_secret_value(), session=session)
            for attempt in range(self._attempts):
                try:
                    session.http_status = None
                    body = sdk.search(
                        query=params.query, max_results=params.max_results,
                        search_depth="basic", auto_parameters=False, timeout=15,
                        include_answer=False, include_images=False,
                        include_raw_content=False,
                    )
                    rows = body["results"]
                    if not isinstance(rows, list) or len(rows) > max_results:
                        raise SearchError("malformed")
                    if not rows:
                        raise SearchError("empty")
                    results = [SearchResult.model_validate(row) for row in rows]
                    self.last_status = "success"
                    return results
                except LimitReached:
                    self.last_status = "limit"
                    raise
                except SearchError as error:
                    code = error.code
                except (TavilyTimeout, requests.Timeout):
                    code = "timeout"
                except requests.exceptions.SSLError:
                    code = "tls"
                except requests.ConnectionError:
                    code = "network"
                except (ValidationError, ValueError, RecursionError):
                    code = "malformed"
                except requests.RequestException:
                    code = "transport"
                self.last_status = "temporary_http_503" if session.http_status == 503 else code
                if (active_scope.get() or code not in {"timeout", "network", "service"}
                        or attempt + 1 == self._attempts or not self.budget.remaining):
                    raise SearchError(code)
                time.sleep(0.5 * 2**attempt)
        raise SearchError("attempt_limit")
