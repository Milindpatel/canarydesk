from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path


def _env(name: str, default: str) -> str:
    return os.environ.get(f"CANARYDESK_{name}", default)


@dataclass(frozen=True)
class Settings:
    helpcenter_dir: Path = field(default_factory=lambda: Path(_env("HELPCENTER_DIR", "helpcenter")))
    prompts_dir: Path = field(default_factory=lambda: Path(_env("PROMPTS_DIR", "prompts/support")))
    # Empty means "whatever prompts/support/ACTIVE names".
    prompt_version: str | None = field(default_factory=lambda: _env("PROMPT_VERSION", "") or None)
    provider: str = field(default_factory=lambda: _env("PROVIDER", "offline"))
    top_k: int = field(default_factory=lambda: int(_env("TOP_K", "4")))
    # Hand off without calling the model when the best section covers less of the question.
    min_retrieval_coverage: float = field(
        default_factory=lambda: float(_env("MIN_RETRIEVAL_COVERAGE", "0.4"))
    )
    # Identity of the running build, reported by /version and in response headers.
    revision: str = field(
        default_factory=lambda: os.environ.get("K_REVISION", _env("REVISION", "local"))
    )
    image: str = field(default_factory=lambda: _env("IMAGE", "dev"))
    # Fault injection for the canary-analysis demo: after FAULT_AFTER requests, this share of
    # /v1/ask requests returns 500. Deterministic, so the demo behaves the same on every run.
    fault_rate: float = field(default_factory=lambda: float(_env("FAULT_RATE", "0")))
    fault_after: int = field(default_factory=lambda: int(_env("FAULT_AFTER", "0")))
