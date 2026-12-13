from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    from canarydesk.prompts import PromptVersion, RenderedPrompt


class GenerationError(RuntimeError):
    """The model could not produce an answer (network, rate limit, refusal chain...)."""


@dataclass(frozen=True)
class Generation:
    text: str
    model: str
    input_tokens: int = 0
    output_tokens: int = 0


class Generator(Protocol):
    name: str

    def generate(self, prompt: RenderedPrompt, config: PromptVersion) -> Generation: ...
