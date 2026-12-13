"""Promptfoo provider: runs one question through the full bot (guards, retrieval, prompt, model,
citation checks), so Promptfoo grades exactly what a customer would see.

The provider (offline or claude) and prompt version come from the provider config in
promptfooconfig.yaml, falling back to the CANARYDESK_* environment variables.
"""

from __future__ import annotations

import json
from dataclasses import replace
from functools import cache
from typing import Any

from canarydesk.bot import SupportBot
from canarydesk.config import Settings


@cache
def _bot(provider: str, prompt_version: str) -> SupportBot:
    settings = Settings()
    settings = replace(
        settings,
        provider=provider or settings.provider,
        prompt_version=prompt_version or settings.prompt_version,
    )
    return SupportBot.from_settings(settings)


def call_api(prompt: str, options: dict[str, Any], context: dict[str, Any]) -> dict[str, Any]:
    config = options.get("config", {}) or {}
    bot = _bot(str(config.get("provider", "")), str(config.get("prompt_version", "")))
    question = str(context.get("vars", {}).get("question", prompt))
    answer = bot.answer(question)
    payload = {
        "answer": answer.text,
        "handoff": answer.handoff,
        "handoff_reason": answer.handoff_reason,
        "sources": sorted({c.section_id.split("#", 1)[0] for c in answer.citations}),
        "prompt_version": answer.prompt_version,
    }
    return {"output": json.dumps(payload), "metadata": {"latency_ms": answer.latency_ms}}
