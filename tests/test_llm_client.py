"""Offline Gemini tests. All SDK calls use mocks and synthetic data."""

from unittest.mock import Mock

import httpx
import httpx2
import pytest
from google.genai import errors, types
from pydantic import SecretStr

from ghost.config import Settings
from ghost.core import llm_client as llm
from scripts import test_gemini_connection as smoke


@pytest.fixture
def sdk(monkeypatch):
    settings = Settings(SecretStr("fake-key"), "gemini-test", None, None, None)
    monkeypatch.setattr(llm, "load_settings", Mock(return_value=settings))
    constructor = Mock()
    monkeypatch.setattr(llm.genai, "Client", constructor)
    monkeypatch.setattr(llm, "time", Mock(monotonic=Mock(return_value=1.0)))
    return constructor.return_value.models.generate_content


def response(text="private-answer", reason="STOP"):
    return types.GenerateContentResponse(
        candidates=[dict(content=dict(parts=[dict(text=text)]), finish_reason=reason)],
        usage_metadata=dict(
            prompt_token_count=4, candidates_token_count=2, total_token_count=6
        ),
    )


def test_success(sdk, caplog):
    caplog.set_level("INFO")
    client = llm.GeminiClient()
    llm.load_settings.assert_not_called()
    sdk.return_value = response()
    assert client.generate_text("private-prompt", "private-system") == "private-answer"
    args = sdk.call_args.kwargs
    assert args["contents"] == "private-prompt"
    assert args["config"].system_instruction == "private-system"
    assert args["config"].max_output_tokens == 256
    assert args["config"].automatic_function_calling.disable
    assert args["model"] == "gemini-test"
    assert client.last_stats.total_tokens == 6
    client.generate_text("again")
    llm.genai.Client.assert_called_once()
    options = llm.genai.Client.call_args.kwargs
    assert options["vertexai"] is False
    assert options["http_options"].retry_options.attempts == 1
    assert options["http_options"].timeout == 20000
    client.close()
    llm.genai.Client.return_value.close.assert_called_once()
    assert "private-" not in caplog.text and "fake-key" not in caplog.text
    assert "status=success" in caplog.text and "elapsed_ms=" in caplog.text


@pytest.mark.parametrize("args", [("",), ("  ",), (None,), (42,), ("ok", " ")])
def test_invalid_input(sdk, args):
    with pytest.raises(ValueError):
        llm.GeminiClient().generate_text(*args)
    llm.load_settings.assert_not_called()


@pytest.mark.parametrize("count", [0, 4, True, 1.5])
def test_invalid_budget(count):
    with pytest.raises(ValueError):
        llm.GeminiClient(max_attempts=count)


@pytest.mark.parametrize("key, model", [(None, "gemini-test"), ("fake", None),
                                        ("fake", "bad\nmodel")])
def test_configuration(sdk, key, model):
    llm.load_settings.return_value = Settings(
        SecretStr(key) if key else None, model, None, None, None
    )
    with pytest.raises(llm.GeminiError, match="GEMINI_"):
        llm.GeminiClient().generate_text("hello")
    llm.genai.Client.assert_not_called()


@pytest.mark.parametrize("code, detail, expected", [
    (400, "API_KEY_INVALID", "Invalid"),
    (401, "", "Invalid"),
    (403, "", "permission"),
    (404, "", "unavailable"),
    (429, "RequestsPerDay RATE_LIMIT_EXCEEDED", "quota"),
    (429, "", "quota"),
    (400, "", "rejected"),
])
def test_no_retry_or_leak(sdk, caplog, code, detail, expected):
    caplog.set_level("INFO")
    sdk.side_effect = errors.APIError(code, {"message": detail + " fake-key private"})
    with pytest.raises(llm.GeminiError, match=expected) as caught:
        llm.GeminiClient().generate_text("private")
    assert caught.value.__context__ is None
    for value in ("fake-key", "private"):
        assert value not in str(caught.value) + caplog.text
    sdk.assert_called_once()
    llm.time.sleep.assert_not_called()


@pytest.mark.parametrize("failure", [
    httpx.ReadTimeout("private"), httpx2.ConnectError("private"),
    errors.APIError(503, {}), errors.APIError(429, {"message": "RequestsPerMinute"}),
])
def test_retry_limit(sdk, failure):
    sdk.side_effect = failure
    with pytest.raises(llm.GeminiError):
        llm.GeminiClient().generate_text("hello")
    assert sdk.call_count == 3
    assert [call.args for call in llm.time.sleep.call_args_list] == [(1,), (2,)]


def test_recovers(sdk):
    sdk.side_effect = [httpx.ConnectError("offline"), response()]
    assert llm.GeminiClient().generate_text("hello") == "private-answer"
    assert sdk.call_count == 2


@pytest.mark.parametrize("result", [
    response(" "), response(reason="SAFETY"), response(reason="MAX_TOKENS"),
    types.GenerateContentResponse(),
    types.GenerateContentResponse(prompt_feedback=dict(block_reason="SAFETY")),
])
def test_no_usable_text(sdk, result):
    sdk.return_value = result
    with pytest.raises(llm.GeminiError):
        llm.GeminiClient().generate_text("hello")
    sdk.assert_called_once()


def test_smoke_one_attempt(sdk, capsys):
    sdk.side_effect = httpx.ReadTimeout("private")
    assert smoke.main() == 1
    sdk.assert_called_once()
    assert "private" not in capsys.readouterr().out
