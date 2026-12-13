from __future__ import annotations

import contextlib
from collections.abc import Iterator
from typing import Any

import pytest

from canarydesk.evals.dataset import EvalCase
from canarydesk.rollout import controller as controller_mod
from canarydesk.rollout.controller import RolloutController, RolloutPolicy
from canarydesk.rollout.platform import Revision
from canarydesk.rollout.smoke import Check, SmokeResult, smoke_test


def test_smoke_test_against_a_live_server(live_server: str, smoke_cases: list[EvalCase]) -> None:
    result = smoke_test(live_server, smoke_cases, expected_prompt_version="v2")
    assert result.passed, result.summary()
    assert len(result.checks) == len(smoke_cases) + 2


def test_smoke_test_flags_the_wrong_prompt_version(
    live_server: str, smoke_cases: list[EvalCase]
) -> None:
    result = smoke_test(live_server, smoke_cases[:1], expected_prompt_version="v1")
    assert not result.passed
    assert [c.name for c in result.failures] == ["prompt_version"]


def test_smoke_test_reports_an_unreachable_revision(smoke_cases: list[EvalCase]) -> None:
    result = smoke_test("http://127.0.0.1:9", smoke_cases, timeout=1)
    assert not result.passed and result.checks[0].name == "ready"


class FakePlatform:
    name = "fake"

    def __init__(self, stable: str | None = "rev-1") -> None:
        self.revisions: dict[str, Revision] = {}
        self.weights: dict[str, int] = {}
        if stable:
            self.revisions[stable] = Revision(stable, f"http://{stable}")
            self.weights = {stable: 100}
        self.history: list[dict[str, int]] = []
        self.fail_deploy = False

    def stable(self) -> Revision | None:
        return (
            self.revisions[max(self.weights, key=self.weights.__getitem__)]
            if self.weights
            else None
        )

    def deploy(self, image: str, env: dict[str, str], tag: str) -> Revision:
        if self.fail_deploy:
            raise RuntimeError("quota exceeded")
        rev = Revision(f"rev-{tag}", f"http://rev-{tag}", image, env)
        self.revisions[rev.name] = rev
        return rev

    def set_traffic(self, weights: dict[str, int]) -> None:
        self.weights = dict(weights)
        self.history.append(dict(weights))

    def traffic(self) -> dict[str, int]:
        return dict(self.weights)

    def public_url(self) -> str:
        return "http://public"

    def auth_headers(self) -> dict[str, str]:
        return {}


class Scenario:
    """Scripted smoke results and per-revision metrics, served to the controller."""

    def __init__(self, smoke: dict[str, bool], canary_rates: tuple[float, float]) -> None:
        self.smoke = smoke  # url -> passed
        self.error_rate, self.handoff_rate = canary_rates
        self.polls = 0

    def smoke_test(self, url: str, *args: Any, **kwargs: Any) -> SmokeResult:
        return SmokeResult(url, [Check("ready", self.smoke.get(url, True))])

    def metrics(self, rev: Revision) -> dict[str, Any]:
        self.polls += 1
        n = 20 * (self.polls // 2)  # requests so far, for this revision
        is_canary = rev.name != "rev-1"
        err = self.error_rate if is_canary else 0.0
        hof = self.handoff_rate if is_canary else 0.15
        return {
            "requests": n,
            "errors": round(n * err),
            "handoffs": round(n * hof),
            "latency_p95_ms": 40.0,
        }


@pytest.fixture
def run(monkeypatch: pytest.MonkeyPatch, smoke_cases: list[EvalCase]):  # type: ignore[no-untyped-def]
    def _run(platform: FakePlatform, scenario: Scenario) -> Any:
        monkeypatch.setattr(controller_mod, "smoke_test", scenario.smoke_test)
        monkeypatch.setattr(RolloutController, "_metrics", lambda _ctrl, rev: scenario.metrics(rev))
        clock = iter(range(0, 10_000, 1))
        traffic_started: list[bool] = []

        @contextlib.contextmanager
        def traffic() -> Iterator[None]:
            traffic_started.append(True)
            yield

        ctrl = RolloutController(
            platform,
            RolloutPolicy(
                bake_seconds=30, max_bake_seconds=60, poll_seconds=5, min_canary_requests=40
            ),
            smoke_cases,
            traffic_source=traffic,
            log=lambda _m: None,
            sleep=lambda _s: None,
            clock=lambda: float(next(clock)),
        )
        result = ctrl.run("img:2", {"CANARYDESK_PROMPT_VERSION": "v2"}, "c2", "v2")
        return result, traffic_started

    return _run


def test_healthy_canary_is_promoted(run: Any) -> None:
    platform = FakePlatform()
    result, traffic = run(platform, Scenario({}, (0.0, 0.16)))
    assert result.outcome == "promoted"
    assert platform.history == [{"rev-1": 90, "rev-c2": 10}, {"rev-c2": 100}]
    assert traffic == [True]
    assert [e.step for e in result.events][-1] == "smoke test (public URL, 100%)"


def test_failed_smoke_test_never_takes_traffic(run: Any) -> None:
    platform = FakePlatform()
    result, traffic = run(platform, Scenario({"http://rev-c2": False}, (0.0, 0.16)))
    assert result.outcome == "rolled_back"
    assert platform.history == [{"rev-1": 100}]
    assert traffic == []


def test_error_rate_at_canary_rolls_back(run: Any) -> None:
    platform = FakePlatform()
    result, _ = run(platform, Scenario({}, (0.10, 0.16)))
    assert result.outcome == "rolled_back"
    assert "error rate" in result.reason
    assert platform.weights == {"rev-1": 100}


def test_handoff_spike_at_canary_rolls_back(run: Any) -> None:
    result, _ = run(FakePlatform(), Scenario({}, (0.0, 0.60)))
    assert result.outcome == "rolled_back" and "hand-off rate" in result.reason


def test_failed_smoke_after_promotion_rolls_back(run: Any) -> None:
    platform = FakePlatform()
    result, _ = run(platform, Scenario({"http://public": False}, (0.0, 0.16)))
    assert result.outcome == "rolled_back"
    assert platform.weights == {"rev-1": 100}


def test_first_deploy_goes_straight_to_100(run: Any) -> None:
    platform = FakePlatform(stable=None)
    result, traffic = run(platform, Scenario({}, (0.0, 0.16)))
    assert result.outcome == "promoted" and platform.weights == {"rev-c2": 100}
    assert traffic == []


def test_deploy_failure_leaves_traffic_alone(run: Any) -> None:
    platform = FakePlatform()
    platform.fail_deploy = True
    result, _ = run(platform, Scenario({}, (0.0, 0.16)))
    assert result.outcome == "failed" and platform.history == []
