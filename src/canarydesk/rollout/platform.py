"""The small surface a rollout needs from a serving platform.

Two implementations: Cloud Run (gcloud) for production, and a local platform that runs real
revisions (processes or containers) behind a weighted router, so the same controller can be
exercised end to end on a laptop or in CI without a cloud account.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol


@dataclass(frozen=True)
class Revision:
    name: str
    url: str  # address that reaches only this revision (Cloud Run tag URL, or a local port)
    image: str = ""
    env: dict[str, str] = field(default_factory=dict)


class Platform(Protocol):
    name: str

    def stable(self) -> Revision | None:
        """The revision currently taking most of the traffic, if any."""
        ...

    def deploy(self, image: str, env: dict[str, str], tag: str) -> Revision:
        """Start a new revision that receives no traffic yet but is reachable at its own URL."""
        ...

    def set_traffic(self, weights: dict[str, int]) -> None:
        """Split traffic between revisions by percent. Weights must add up to 100."""
        ...

    def traffic(self) -> dict[str, int]: ...

    def public_url(self) -> str: ...

    def auth_headers(self) -> dict[str, str]:
        """Headers needed to call a revision URL directly (empty for public services)."""
        ...


def check_weights(weights: dict[str, int]) -> None:
    if sum(weights.values()) != 100 or any(w < 0 for w in weights.values()):
        raise ValueError(f"traffic weights must be non-negative and add up to 100: {weights}")
