"""Claude through the official Anthropic SDK.

Credentials come from the environment (ANTHROPIC_API_KEY, or an `ant auth login` profile). The
model, effort and token limit come from the prompt version, so a prompt release can change them
and the eval gate measures the combination that will actually ship.
"""

from __future__ import annotations

from typing import Any, cast

import anthropic
from anthropic.types.beta import BetaMessageParam, BetaOutputConfigParam, BetaTextBlock

from canarydesk.llm.base import Generation, GenerationError
from canarydesk.prompts import PromptVersion, RenderedPrompt

FALLBACK_BETA = "server-side-fallback-2026-07-01"


class ClaudeGenerator:
    name = "claude"

    def __init__(self, client: Any | None = None, timeout: float = 30.0) -> None:
        self.client = client or anthropic.Anthropic(timeout=timeout, max_retries=2)

    def generate(self, prompt: RenderedPrompt, config: PromptVersion) -> Generation:
        messages: list[BetaMessageParam] = [{"role": "user", "content": prompt.user}]
        # The prompt file's effort is validated against the API's levels when it is loaded.
        output_config = cast(BetaOutputConfigParam, {"effort": config.effort})
        try:
            response = self.client.beta.messages.create(
                model=config.model,
                max_tokens=config.max_tokens,
                system=prompt.system,
                messages=messages,
                output_config=output_config,
                # If a safety classifier declines, the API re-runs the request on a fallback
                # model inside the same call instead of returning an empty refusal.
                betas=[FALLBACK_BETA],
                fallbacks="default",
            )
        except anthropic.RateLimitError as e:
            raise GenerationError("rate limited by the Claude API") from e
        except anthropic.APIStatusError as e:
            raise GenerationError(f"Claude API error {e.status_code}") from e
        except anthropic.APIConnectionError as e:
            raise GenerationError("could not reach the Claude API") from e

        if response.stop_reason == "refusal":
            # The whole fallback chain declined: a person should take this one.
            return Generation(prompt.handoff_token, response.model)
        text = "".join(b.text for b in response.content if isinstance(b, BetaTextBlock)).strip()
        usage = response.usage
        return Generation(
            text=text or prompt.handoff_token,
            model=response.model,
            input_tokens=getattr(usage, "input_tokens", 0) or 0,
            output_tokens=getattr(usage, "output_tokens", 0) or 0,
        )
