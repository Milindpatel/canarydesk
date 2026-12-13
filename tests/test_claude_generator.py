"""The Claude path, with a stand-in client: no key and no network in CI."""

from types import SimpleNamespace
from typing import Any

import anthropic
import httpx
import pytest
from anthropic.types.beta import BetaTextBlock

from canarydesk.bot import SupportBot
from canarydesk.config import Settings
from canarydesk.llm.base import GenerationError
from canarydesk.llm.claude import FALLBACK_BETA, ClaudeGenerator


class FakeMessages:
    def __init__(self, response: Any = None, error: Exception | None = None) -> None:
        self.response, self.error = response, error
        self.kwargs: dict[str, Any] = {}

    def create(self, **kwargs: Any) -> Any:
        self.kwargs = kwargs
        if self.error:
            raise self.error
        return self.response


def _client(messages: FakeMessages) -> Any:
    return SimpleNamespace(beta=SimpleNamespace(messages=messages))


def _response(text: str, stop_reason: str = "end_turn") -> Any:
    return SimpleNamespace(
        stop_reason=stop_reason,
        model="claude-sonnet-5-5",
        content=[BetaTextBlock(type="text", text=text)] if text else [],
        usage=SimpleNamespace(input_tokens=812, output_tokens=40),
    )


def _bot(messages: FakeMessages) -> SupportBot:
    return SupportBot.from_settings(Settings(), ClaudeGenerator(client=_client(messages)))


def test_request_uses_the_prompt_version_settings_and_fallbacks() -> None:
    messages = FakeMessages(_response("Growth costs $49 per month. [1]"))
    answer = _bot(messages).answer("How much is Growth?")
    kw = messages.kwargs
    assert kw["model"] == "claude-sonnet-5-5"
    assert kw["output_config"] == {"effort": "low"}
    assert kw["betas"] == [FALLBACK_BETA] and kw["fallbacks"] == "default"
    assert "<articles>" in kw["messages"][0]["content"]
    assert "thinking" not in kw
    assert not answer.handoff and answer.citations[0].marker == 1


def test_refusal_becomes_a_handoff() -> None:
    answer = _bot(FakeMessages(_response("", stop_reason="refusal"))).answer("How much is Growth?")
    assert answer.handoff and answer.handoff_reason == "model_handoff"


@pytest.mark.parametrize(
    "error",
    [
        anthropic.APIConnectionError(request=httpx.Request("POST", "https://api.example")),
        anthropic.RateLimitError(
            "slow down",
            response=httpx.Response(429, request=httpx.Request("POST", "https://api.example")),
            body=None,
        ),
    ],
)
def test_api_errors_become_generation_errors(error: Exception) -> None:
    with pytest.raises(GenerationError):
        _bot(FakeMessages(error=error)).answer("How much is Growth?")
