"""Synchronous, text-only Gemini Developer API access."""

import logging
import re
import time
from dataclasses import dataclass, field

import httpx
import httpx2
from google import genai
from google.genai import errors, types

from ghost.config import load_settings
from ghost.core.budget import LimitReached, RequestBudget, active_scope

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ProviderAttempt:
    model: str
    outcome: str
    fallback_reason: str | None


@dataclass
class StructuredRecovery:
    """One executor-owned structured request across permitted tool retries."""

    _pending: str | None = field(default=None, init=False, repr=False)


class GeminiError(RuntimeError):
    """A safe, actionable failure without provider payloads."""

    def __init__(self, message: str, *, code: str = "provider_error",
                 attempt_limit: int = 1) -> None:
        super().__init__(message)
        self.code = code
        self.attempt_limit = attempt_limit


@dataclass(frozen=True)
class GenerationStats:
    model: str
    latency_ms: int
    input_tokens: int | None
    output_tokens: int | None
    total_tokens: int | None


def _api_failure(error: errors.APIError) -> tuple[str, str]:
    """Return a safe message and machine-readable failure code."""
    code = error.code
    details = str(error.details).lower()
    if code == 401 or "api_key_invalid" in details or "api key not valid" in details:
        return "Invalid Gemini API key. Check GEMINI_API_KEY.", "authentication"
    if code == 403:
        return "Gemini permission denied. Check project access.", "permission_denied"
    if code == 404:
        return "Model unavailable. Check GEMINI_MODEL.", "unavailable"
    if code == 429:
        # Only explicitly short-lived limits are eligible for retry.
        daily = re.search(r"day|daily|limit: 0", details)
        temporary = re.search(r"per[ _-]?(minute|second)", details)
        if temporary and not daily:
            return "Gemini rate limit reached. Try later.", "temporary"
        return "Gemini quota exhausted. Check limits before trying again.", "quota"
    if code in (408, 504):
        return "Gemini request timed out.", "temporary"
    if code in (500, 502, 503):
        return "Gemini service temporarily unavailable.", "temporary"
    return "Gemini rejected the request. Check configuration.", "provider_error"


class GeminiClient:
    """Reuse one SDK client per caller. Close it when finished."""

    REQUEST_TIMEOUT_MS = 20_000

    def __init__(
        self, *, max_attempts: int = 3, outbound_budget: RequestBudget | None = None
    ) -> None:
        if type(max_attempts) is not int or not 1 <= max_attempts <= 3:
            raise ValueError("Choose one to three attempts.")
        self._attempts = max_attempts
        self._outbound_budget = outbound_budget
        self._client: genai.Client | None = None
        self._model = ""
        self._fallback: str | None = None
        self.attempt_log: list[ProviderAttempt] = []
        self.reported_tokens: dict[str, int] = {}
        self.last_stats: GenerationStats | None = None
        self.last_error: str | None = None

    @staticmethod
    def _configuration() -> tuple[str, str, str | None]:
        settings = load_settings()
        model = settings.gemini_model
        if not model or not re.fullmatch(r"gemini-[a-z0-9.-]{1,64}", model):
            raise GeminiError("Set GEMINI_MODEL to a valid Gemini model ID.")
        if not settings.gemini_api_key:
            raise GeminiError("Set GEMINI_API_KEY.", code="authentication")
        key = settings.gemini_api_key.get_secret_value()
        if not key.isascii() or not key.isprintable() or " " in key or key in model:
            raise GeminiError("Check GEMINI_API_KEY.", code="authentication")
        fallback = settings.gemini_fallback_model
        if fallback and (not re.fullmatch(r"gemini-[a-z0-9.-]{1,64}", fallback)
                         or key in fallback):
            raise GeminiError("Check GEMINI_FALLBACK_MODEL.")
        return model, key, fallback if fallback != model else None

    def is_configured(self) -> bool:
        """Check local configuration without opening a connection."""
        if self._client is not None:
            return True
        try:
            self._configuration()
        except (RuntimeError, ValueError):
            return False
        return True

    def _connect(self) -> genai.Client:
        if self._client is None:
            model, key, self._fallback = self._configuration()
            self._model = model
            budget = self._outbound_budget

            def count_request(request) -> None:
                # The transport calls this before sending, even on unsuccessful attempts.
                scope = active_scope.get()
                if budget is not None and (scope is None or scope.budget is not budget):
                    budget.charge()

            self._client = genai.Client(
                vertexai=False,
                api_key=key,
                http_options=types.HttpOptions(
                    base_url="https://generativelanguage.googleapis.com",
                    timeout=self.REQUEST_TIMEOUT_MS,
                    client_args={
                        "follow_redirects": False,
                        "event_hooks": {"request": [count_request]},
                    },
                    retry_options=types.HttpRetryOptions(attempts=1),
                ),
            )
        return self._client

    def close(self) -> None:
        """Release HTTP connections without opening a new client."""
        if self._client is not None:
            self._client.close()
            self._client = None

    def generate_text(self, prompt: str, system_instruction: str | None = None) -> str:
        """Return completed text or raise ValueError or a sanitised GeminiError."""
        return self._generate(prompt, system_instruction, None, self._attempts)

    @property
    def request_available(self) -> bool:
        return self._outbound_budget is None or self._outbound_budget.remaining > 0

    def generate_json(
        self, prompt: str, system_instruction: str, schema: dict, *,
        retry_temporary: bool = False, recovery: StructuredRecovery | None = None,
    ) -> str:
        """Retry transport/provider failures only on explicit opt-in. Never repair JSON."""
        if not schema:
            raise ValueError("A response schema is required.")
        # Executor recovery owns backoff and dispatch. Never nest client retries.
        attempts = self._attempts if retry_temporary is True and recovery is None else 1
        return self._generate(prompt, system_instruction, schema, attempts, recovery)

    def _generate(
        self, prompt: str, system_instruction: str | None,
        schema: dict | None, attempts: int, recovery: StructuredRecovery | None = None,
    ) -> str:
        self.last_stats = None
        self.last_error = None
        inputs = [prompt]
        if system_instruction is not None:
            inputs.append(system_instruction)
        for value in inputs:
            if not isinstance(value, str) or not value.strip():
                raise ValueError("Provide non-empty text.")

        started = time.monotonic()
        scope = active_scope.get()
        if scope and scope.single:
            attempts = 1
        fallback_reason = None
        if recovery is not None and scope and not scope.single:
            fallback_reason, recovery._pending = recovery._pending, None
        budget = self._outbound_budget
        for attempt in range(1, attempts + 1):
            model = ""
            before = budget.used if budget else 0
            retry = False
            code = "provider_error"
            self.last_error = None
            status = "failed"
            try:
                client = self._connect()
                if fallback_reason and not self._fallback:
                    raise GeminiError("Fallback configuration unavailable.")
                model = self._fallback if fallback_reason else self._model
                if budget and not budget.remaining:
                    raise LimitReached("Request limit reached.")
                if scope:
                    scope.before_request()
                response = client.models.generate_content(
                    model=model,
                    contents=prompt,
                    config=types.GenerateContentConfig(
                        system_instruction=system_instruction,
                        max_output_tokens=4096 if schema else 256,
                        response_mime_type="application/json" if schema else None,
                        response_json_schema=schema,
                        automatic_function_calling=types.AutomaticFunctionCallingConfig(
                            disable=True
                        ),
                    ),
                )
                usage = getattr(response, "usage_metadata", None)
                if usage:
                    for label, field in (("Input", "prompt_token_count"),
                                         ("Output", "candidates_token_count"),
                                         ("Total", "total_token_count")):
                        value = getattr(usage, field, None)
                        if type(value) is int and value >= 0:
                            self.reported_tokens[label] = self.reported_tokens.get(label, 0) + value
                text = self._read_text(response)
                self.last_stats = GenerationStats(
                    model,
                    round((time.monotonic() - started) * 1000),
                    usage.prompt_token_count if usage else None,
                    usage.candidates_token_count if usage else None,
                    usage.total_token_count if usage else None,
                )
                self.last_error = None
                status = "success"
                return text
            except LimitReached:
                self.last_error = "limit"
                raise
            except errors.APIError as exc:
                message, code = _api_failure(exc)
                retry = code == "temporary"
                self.last_error = (
                    f"temporary_http_{exc.code}" if retry else code
                )
                if exc.code == 400 and code == "provider_error":
                    details = str(exc.details).lower()
                    self.last_error = "bad_request"
                    for marker in (
                        "too many states", "complexity", "anyof", "maxitems",
                        "schema", "invalid argument",
                    ):
                        if marker in details:
                            self.last_error = "bad_request_" + marker.replace(" ", "_")
                            break
            except (httpx.TimeoutException, httpx2.TimeoutException, TimeoutError):
                message, retry = "Gemini request timed out.", True
            except (httpx.TransportError, httpx2.TransportError, ConnectionError):
                message, retry = "Gemini network error. Check connectivity.", True
            except GeminiError as exc:
                self.last_error = exc.code
                raise
            except (ValueError, RuntimeError, KeyError, TypeError):
                message = "Check Gemini configuration and SDK response format."
            finally:
                if status == "failed" and not self.last_error:
                    self.last_error = "temporary" if retry else code
                # Only record transport charges, including unsuccessful HTTP responses.
                if budget and budget.used > before:
                    self.attempt_log.append(ProviderAttempt(
                        model, self.last_error or status, fallback_reason,
                    ))
                logger.info(
                    "Gemini model=%s attempt=%d status=%s elapsed_ms=%d",
                    model or "unset", attempt, status,
                    round((time.monotonic() - started) * 1000),
                )
            eligible = (
                retry and schema is not None and self._fallback and not fallback_reason
                and self._attempts > 1 and not (scope and scope.single)
                and self.last_error in {
                    "temporary_http_500", "temporary_http_502",
                    "temporary_http_503", "temporary_http_504",
                }
            )
            if recovery is not None and scope and eligible:
                recovery._pending = self.last_error
            if not retry or attempt == attempts or fallback_reason:
                exhausted = recovery is not None and (fallback_reason or not self.request_available)
                raise GeminiError(
                    message, code="temporary" if retry else code,
                    attempt_limit=1 if exhausted else self._attempts,
                )
            if eligible:
                fallback_reason = self.last_error
            time.sleep(2 ** (attempt - 1))
        raise AssertionError("Invalid attempt budget")

    @staticmethod
    def _read_text(response: types.GenerateContentResponse) -> str:
        feedback = response.prompt_feedback
        if feedback and feedback.block_reason:
            raise GeminiError("Gemini blocked the prompt.")
        if not response.candidates:
            raise GeminiError("Gemini returned no text.", code="empty_output")
        candidate = response.candidates[0]
        if candidate.finish_reason != types.FinishReason.STOP:
            raise GeminiError("Gemini response blocked or incomplete.")
        parts = candidate.content.parts if candidate.content else None
        text = "".join(p.text for p in parts or [] if p.text and not p.thought)
        if not text.strip():
            raise GeminiError("Gemini returned no text.", code="empty_output")
        return text.strip()
