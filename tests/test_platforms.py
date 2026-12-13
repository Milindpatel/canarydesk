from __future__ import annotations

import json
import stat
import sys
from collections import Counter
from itertools import pairwise
from pathlib import Path

import pytest

from canarydesk.evals.dataset import EvalCase
from canarydesk.rollout.cloudrun import CloudRunPlatform, GcloudError
from canarydesk.rollout.controller import RolloutController, RolloutPolicy
from canarydesk.rollout.local import LocalPlatform, WeightedRouter, load_generator
from canarydesk.rollout.platform import check_weights


def test_weights_must_add_up_to_100() -> None:
    check_weights({"a": 90, "b": 10})
    with pytest.raises(ValueError):
        check_weights({"a": 90, "b": 20})
    with pytest.raises(ValueError):
        check_weights({"a": 110, "b": -10})


def test_router_splits_exactly_90_10_and_interleaves() -> None:
    router = WeightedRouter()
    router.set({"stable": 90, "canary": 10})
    picks = [router.pick() for _ in range(1000)]
    assert Counter(picks) == {"stable": 900, "canary": 100}
    # Smooth round-robin: the canary never gets two requests in a row.
    assert all(not (a == b == "canary") for a, b in pairwise(picks))


def test_router_with_no_traffic_raises() -> None:
    with pytest.raises(LookupError):
        WeightedRouter().pick()


# --- Cloud Run, against a fake gcloud that keeps service state in a JSON file ----------------

FAKE_GCLOUD = r"""
import json, sys
from pathlib import Path
state_path = Path(__file__).with_name("state.json")
log = Path(__file__).with_name("calls.log")
args = sys.argv[1:]
with log.open("a") as f:
    f.write(json.dumps(args) + "\n")
state = json.loads(state_path.read_text())
if args[:3] == ["run", "services", "describe"]:
    print(json.dumps(state)); sys.exit(0)
if args[:2] == ["run", "deploy"]:
    tag = args[args.index("--tag") + 1]
    n = len(state["revisions"]) + 1
    name = f"bot-{n:05d}-abc"
    state["revisions"].append(name)
    state["status"]["traffic"].append(
        {"revisionName": name, "percent": 0, "tag": tag, "url": f"https://{tag}---bot.run.app"})
elif args[:3] == ["run", "services", "update-traffic"]:
    spec = args[args.index("--to-revisions") + 1]
    weights = dict(item.split("=") for item in spec.split(","))
    for t in state["status"]["traffic"]:
        t["percent"] = int(weights.get(t["revisionName"], 0))
elif args[:3] == ["run", "services", "update"]:
    pass
else:
    print("unsupported: " + " ".join(args), file=sys.stderr); sys.exit(2)
state_path.write_text(json.dumps(state))
"""


@pytest.fixture
def gcloud(tmp_path: Path) -> Path:
    script = tmp_path / "gcloud.py"
    script.write_text(FAKE_GCLOUD)
    wrapper = tmp_path / "gcloud"
    wrapper.write_text(f'#!/bin/sh\nexec {sys.executable} {script} "$@"\n')
    wrapper.chmod(wrapper.stat().st_mode | stat.S_IEXEC)
    state = {
        "revisions": ["bot-00001-abc"],
        "status": {
            "url": "https://bot.run.app",
            "traffic": [
                {
                    "revisionName": "bot-00001-abc",
                    "percent": 100,
                    "tag": "stable",
                    "url": "https://stable---bot.run.app",
                }
            ],
        },
    }
    (tmp_path / "state.json").write_text(json.dumps(state))
    return wrapper


def _calls(gcloud: Path) -> list[list[str]]:
    return [json.loads(line) for line in gcloud.with_name("calls.log").read_text().splitlines()]


def test_cloud_run_deploys_with_no_traffic_and_a_tag(gcloud: Path) -> None:
    cr = CloudRunPlatform(
        "bot", "us-central1", "proj", secrets=["ANTHROPIC_API_KEY=key:latest"], gcloud=str(gcloud)
    )
    rev = cr.deploy(
        "us-docker.pkg.dev/proj/repo/bot:abc", {"CANARYDESK_PROMPT_VERSION": "v2"}, "c-abc"
    )
    assert rev.name == "bot-00002-abc" and rev.url == "https://c-abc---bot.run.app"
    deploy = next(c for c in _calls(gcloud) if c[:2] == ["run", "deploy"])
    assert "--no-traffic" in deploy
    assert deploy[deploy.index("--tag") + 1] == "c-abc"
    assert deploy[deploy.index("--update-env-vars") + 1] == "CANARYDESK_PROMPT_VERSION=v2"
    assert deploy[deploy.index("--update-secrets") + 1] == "ANTHROPIC_API_KEY=key:latest"
    assert deploy[-5:] == ["--region", "us-central1", "--project", "proj", "--quiet"]
    assert cr.traffic() == {"bot-00001-abc": 100}


def test_cloud_run_traffic_split_and_stable(gcloud: Path) -> None:
    cr = CloudRunPlatform("bot", "us-central1", "proj", gcloud=str(gcloud))
    assert cr.stable().name == "bot-00001-abc"  # type: ignore[union-attr]
    rev = cr.deploy("img", {}, "c-1")
    cr.set_traffic({"bot-00001-abc": 90, rev.name: 10})
    assert cr.traffic() == {"bot-00001-abc": 90, "bot-00002-abc": 10}
    update = [c for c in _calls(gcloud) if c[:3] == ["run", "services", "update-traffic"]][-1]
    assert update[update.index("--to-revisions") + 1] == "bot-00001-abc=90,bot-00002-abc=10"
    assert cr.public_url() == "https://bot.run.app"


def test_cloud_run_errors_carry_gcloud_stderr(gcloud: Path) -> None:
    cr = CloudRunPlatform("bot", "us-central1", "proj", gcloud=str(gcloud))
    with pytest.raises(GcloudError, match="unsupported"):
        cr._run("run", "jobs", "list")


# --- The local platform, end to end: real uvicorn processes behind the weighted router -------


@pytest.mark.slow
def test_local_rollout_end_to_end(smoke_cases: list[EvalCase], eval_cases: list[EvalCase]) -> None:
    # Answerable questions only: this test checks the rollout steps, not the statistics. With
    # hand-off questions in the mix, a 3-second bake sees too few requests to be stable.
    questions = [c.question for c in eval_cases if c.expect == "answer"]
    with LocalPlatform(runner="process") as plat:
        start = plat.deploy("local", {"CANARYDESK_PROMPT_VERSION": "v1"}, "v1")
        plat.set_traffic({start.name: 100})
        ctrl = RolloutController(
            plat,
            RolloutPolicy(
                bake_seconds=3, max_bake_seconds=20, poll_seconds=0.5, min_canary_requests=20
            ),
            smoke_cases,
            traffic_source=lambda: load_generator(plat.public_url(), questions, rps=80),
            log=lambda _m: None,
        )
        good = ctrl.run("local", {"CANARYDESK_PROMPT_VERSION": "v2"}, "v2", "v2")
        assert good.outcome == "promoted", good.to_markdown()
        bad = ctrl.run("local", {"CANARYDESK_PROMPT_VERSION": "v3-trimmed"}, "v3", "v3-trimmed")
        assert bad.outcome == "rolled_back"
        assert plat.traffic() == {good.candidate: 100}
        assert plat.router.served[good.candidate] > 0
