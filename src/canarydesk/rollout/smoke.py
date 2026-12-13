"""Smoke test one revision over HTTP: readiness, identity, and a handful of golden questions."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import httpx

from canarydesk.evals.dataset import EvalCase
from canarydesk.evals.runner import grade


@dataclass
class Check:
    name: str
    ok: bool
    detail: str = ""


@dataclass
class SmokeResult:
    url: str
    checks: list[Check] = field(default_factory=list)

    @property
    def passed(self) -> bool:
        return bool(self.checks) and all(c.ok for c in self.checks)

    @property
    def failures(self) -> list[Check]:
        return [c for c in self.checks if not c.ok]

    def summary(self) -> str:
        ok = sum(c.ok for c in self.checks)
        text = f"{ok}/{len(self.checks)} checks passed"
        if self.failures:
            text += ": " + "; ".join(f"{c.name} ({c.detail})" for c in self.failures[:4])
        return text


def smoke_test(
    url: str,
    cases: list[EvalCase],
    expected_prompt_version: str | None = None,
    headers: dict[str, str] | None = None,
    timeout: float = 20.0,
    max_latency_ms: float = 5000.0,
) -> SmokeResult:
    result = SmokeResult(url)
    with httpx.Client(base_url=url, headers=headers or {}, timeout=timeout) as client:
        try:
            ready = client.get("/readyz")
            result.checks.append(
                Check("ready", ready.status_code == 200, f"HTTP {ready.status_code}")
            )
            identity: dict[str, Any] = ready.json() if ready.status_code == 200 else {}
        except httpx.HTTPError as e:
            result.checks.append(Check("ready", False, type(e).__name__))
            return result

        if expected_prompt_version:
            served = identity.get("prompt_version")
            result.checks.append(
                Check("prompt_version", served == expected_prompt_version, f"serving {served}")
            )

        for case in cases:
            try:
                r = client.post("/v1/ask", json={"question": case.question})
            except httpx.HTTPError as e:
                result.checks.append(Check(case.id, False, type(e).__name__))
                continue
            if r.status_code != 200:
                result.checks.append(Check(case.id, False, f"HTTP {r.status_code}"))
                continue
            elapsed = r.elapsed.total_seconds() * 1000
            graded = grade(case, r.json(), elapsed)
            detail = (
                "handed off"
                if graded.handoff and case.expect == "answer"
                else "answered instead of handing off"
                if case.expect == "handoff" and not graded.passed
                else f"facts {graded.facts_found}/{graded.facts_total}"
                if not graded.passed
                else f"{elapsed:.0f} ms"
            )
            ok = graded.passed and elapsed <= max_latency_ms
            if graded.passed and not ok:
                detail = f"slow: {elapsed:.0f} ms"
            result.checks.append(Check(case.id, ok, detail))
    return result
