from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

from canarydesk.api import _inject_fault, create_app
from canarydesk.bot import SupportBot
from canarydesk.config import Settings
from canarydesk.llm.base import Generation, GenerationError
from canarydesk.prompts import PromptVersion, RenderedPrompt


class ScriptedGenerator:
    name = "scripted"

    def __init__(self, text: str = "", error: bool = False) -> None:
        self.text, self.error, self.calls = text, error, 0

    def generate(self, prompt: RenderedPrompt, config: PromptVersion) -> Generation:
        self.calls += 1
        if self.error:
            raise GenerationError("boom")
        return Generation(self.text, "scripted-model")


def _bot(gen: ScriptedGenerator) -> SupportBot:
    return SupportBot.from_settings(Settings(), gen)


def test_answer_carries_citations_and_identity(bot: SupportBot) -> None:
    a = bot.answer("How do I cancel my plan?")
    assert not a.handoff
    assert a.prompt_version == "v2"
    assert all(c.url.startswith("https://help.packwise.example/") for c in a.citations)
    assert a.retrieved and a.latency_ms >= 0


@pytest.mark.parametrize(
    ("model_text", "reason"),
    [
        ("HANDOFF", "model_handoff"),
        ("You can cancel any time. [9]", "invalid_citation"),
        ("You can cancel any time.", "ungrounded_answer"),
        ("   ", "model_handoff"),
    ],
)
def test_model_output_is_checked_before_it_reaches_a_customer(model_text: str, reason: str) -> None:
    a = _bot(ScriptedGenerator(model_text)).answer("How do I cancel my plan?")
    assert a.handoff and a.handoff_reason == reason


def test_guards_and_low_confidence_skip_the_model() -> None:
    gen = ScriptedGenerator("unused [1]")
    b = _bot(gen)
    assert b.answer("Where is my order #4412?").handoff_reason == "account_specific"
    assert b.answer("What's the weather in Toronto?").handoff_reason == "low_retrieval_confidence"
    assert gen.calls == 0


def test_api_answers_and_reports_identity(settings: Settings) -> None:
    client = TestClient(create_app(settings))
    r = client.post("/v1/ask", json={"question": "How much does the Growth plan cost?"})
    assert r.status_code == 200
    body = r.json()
    assert "$49" in body["answer"] and body["revision"] == "test-rev"
    assert r.headers["X-Canarydesk-Revision"] == "test-rev"
    assert r.headers["X-Prompt-Version"] == "v2"
    version = client.get("/version").json()
    assert version["prompt_version"] == "v2" and version["image"] == "test-image"
    assert client.get("/healthz").json() == {"status": "ok"}
    assert client.get("/readyz").json()["sections"] > 40
    assert "canarydesk" in client.get("/").text


def test_api_validates_input(settings: Settings) -> None:
    client = TestClient(create_app(settings))
    assert client.post("/v1/ask", json={"question": ""}).status_code == 422
    assert client.post("/v1/ask", json={"question": "x" * 1001}).status_code == 422


def test_api_counts_requests_handoffs_and_errors(settings: Settings) -> None:
    client = TestClient(create_app(settings, ScriptedGenerator(error=True)))
    assert client.post("/v1/ask", json={"question": "How do I cancel my plan?"}).status_code == 503
    client.post("/v1/ask", json={"question": "Where is my order #1234?"})
    m = client.get("/metrics").json()
    assert m["requests"] == 2 and m["errors"] == 1 and m["handoffs"] >= 1
    assert m["error_rate"] == 0.5


def test_fault_injection_is_deterministic(settings: Settings) -> None:
    hits = [n for n in range(1, 131) if _inject_fault(n, after=30, rate=0.2)]
    assert len(hits) == 20 and min(hits) > 30
    client = TestClient(create_app(replace(settings, fault_rate=0.5, fault_after=2)))
    codes = [
        client.post("/v1/ask", json={"question": "Is there a free trial?"}).status_code
        for _ in range(6)
    ]
    assert codes == [200, 200, 200, 500, 200, 500]
