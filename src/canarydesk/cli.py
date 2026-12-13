"""canarydesk command line: serve, ask, eval, smoke, rollout, rollout-demo."""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from dataclasses import replace
from pathlib import Path
from typing import Any

from canarydesk.config import Settings


def _ask_fn(args: argparse.Namespace) -> tuple[Any, str]:
    """Return (question -> payload) for an in-process bot or a running server, plus a label."""
    if args.base_url:
        import httpx

        client = httpx.Client(base_url=args.base_url, timeout=60)

        def ask_http(q: str) -> dict[str, Any]:
            r = client.post("/v1/ask", json={"question": q})
            r.raise_for_status()
            data: dict[str, Any] = r.json()
            return data

        version = client.get("/version").json()
        return ask_http, f"{version['prompt_version']} @ {args.base_url}"

    from canarydesk.bot import SupportBot

    settings = replace(Settings(), provider=args.provider, prompt_version=args.prompt_version)
    bot = SupportBot.from_settings(settings)

    def ask_local(q: str) -> dict[str, Any]:
        a = bot.answer(q)
        return {
            "answer": a.text,
            "handoff": a.handoff,
            "handoff_reason": a.handoff_reason,
            "citations": [c.__dict__ for c in a.citations],
        }

    return ask_local, f"prompt {bot.prompt.version}, provider {args.provider}"


def cmd_eval(args: argparse.Namespace) -> int:
    from canarydesk.evals.dataset import load_cases
    from canarydesk.evals.runner import apply_gate, load_thresholds, run_eval, to_markdown

    ask, label = _ask_fn(args)
    report = run_eval(load_cases(Path(args.dataset)), ask, label)
    if args.gate:
        apply_gate(report, load_thresholds(Path(args.gate)))
    md = to_markdown(report)
    print(md)
    if args.out:
        Path(args.out).parent.mkdir(parents=True, exist_ok=True)
        Path(args.out).write_text(report.to_json(), encoding="utf-8")
    if args.markdown:
        Path(args.markdown).parent.mkdir(parents=True, exist_ok=True)
        Path(args.markdown).write_text(md, encoding="utf-8")
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as f:
            f.write(md + "\n")
    return 0 if (not args.gate or report.gate_passed) else 1


def cmd_compare(args: argparse.Namespace) -> int:
    from canarydesk.evals.dataset import load_cases
    from canarydesk.evals.runner import apply_gate, load_thresholds, run_eval
    from canarydesk.prompts import list_versions

    cases = load_cases(Path(args.dataset))
    thresholds = load_thresholds(Path(args.gate))
    cols = ["pass_rate", "answer_rate", "source_hit_rate", "fact_coverage", "handoff_accuracy"]
    print("| prompt | " + " | ".join(cols) + " | gate |")
    print("|---|" + "---|" * (len(cols) + 1))
    for version in list_versions(Settings().prompts_dir):
        args.prompt_version, args.base_url = version, None
        ask, label = _ask_fn(args)
        report = apply_gate(run_eval(cases, ask, label), thresholds)
        values = " | ".join(f"{report.metrics[c]:.3f}" for c in cols)
        print(f"| {version} | {values} | {'pass' if report.gate_passed else 'FAIL'} |")
    return 0


def cmd_ask(args: argparse.Namespace) -> int:
    ask, _ = _ask_fn(args)
    print(json.dumps(ask(args.question), indent=2))
    return 0


def cmd_serve(args: argparse.Namespace) -> int:
    import uvicorn

    uvicorn.run("canarydesk.api:create_app", factory=True, host=args.host, port=args.port)
    return 0


def cmd_smoke(args: argparse.Namespace) -> int:
    from canarydesk.evals.dataset import load_cases
    from canarydesk.rollout.smoke import smoke_test

    result = smoke_test(args.base_url, load_cases(Path(args.cases)), args.expect_prompt_version)
    for c in result.checks:
        print(f"{'ok  ' if c.ok else 'FAIL'} {c.name}: {c.detail}")
    print(result.summary())
    return 0 if result.passed else 1


def _policy(args: argparse.Namespace) -> Any:
    from canarydesk.rollout.controller import RolloutPolicy

    return RolloutPolicy(
        canary_percent=args.canary_percent,
        bake_seconds=args.bake_seconds,
        max_bake_seconds=max(args.max_bake_seconds, args.bake_seconds),
        poll_seconds=args.poll_seconds,
        min_canary_requests=args.min_canary_requests,
    )


def cmd_rollout(args: argparse.Namespace) -> int:
    from canarydesk.evals.dataset import load_cases
    from canarydesk.rollout.cloudrun import CloudRunPlatform
    from canarydesk.rollout.controller import RolloutController

    env = dict(kv.split("=", 1) for kv in args.env)
    platform = CloudRunPlatform(
        args.service,
        args.region,
        args.project,
        secrets=args.secret,
        authenticated=args.authenticated,
    )
    controller = RolloutController(platform, _policy(args), load_cases(Path(args.smoke_cases)))
    result = controller.run(args.image, env, args.tag, env.get("CANARYDESK_PROMPT_VERSION"))
    md = result.to_markdown(f"Rollout of {args.image}")
    print(md)
    if args.report:
        Path(args.report).write_text(result.to_json(), encoding="utf-8")
    summary = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as f:
            f.write(md + "\n")
    return 0 if result.promoted else 1


def cmd_rollback(args: argparse.Namespace) -> int:
    from canarydesk.rollout.cloudrun import CloudRunPlatform

    platform = CloudRunPlatform(args.service, args.region, args.project)
    platform.set_traffic({args.to_revision: 100})
    print(f"{args.to_revision} now serves 100% of {args.service}")
    return 0


def cmd_demo(args: argparse.Namespace) -> int:
    from canarydesk.rollout.demo import run_demo

    return run_demo(args)


def _rollout_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("--canary-percent", type=int, default=10)
    p.add_argument("--bake-seconds", type=float, default=300)
    p.add_argument("--max-bake-seconds", type=float, default=900)
    p.add_argument("--poll-seconds", type=float, default=15)
    p.add_argument("--min-canary-requests", type=int, default=50)
    p.add_argument("--smoke-cases", default="evals/smoke.jsonl")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="canarydesk")
    sub = parser.add_subparsers(dest="command", required=True)

    def target(p: argparse.ArgumentParser) -> None:
        p.add_argument(
            "--provider",
            default=os.environ.get("CANARYDESK_PROVIDER", "offline"),
            choices=["offline", "claude"],
        )
        p.add_argument(
            "--prompt-version", default=os.environ.get("CANARYDESK_PROMPT_VERSION") or None
        )
        p.add_argument("--base-url", help="evaluate a running server instead of the local bot")

    p = sub.add_parser("serve", help="run the HTTP API")
    p.add_argument("--host", default="127.0.0.1")
    p.add_argument("--port", type=int, default=8000)
    p.set_defaults(func=cmd_serve)

    p = sub.add_parser("ask", help="answer one question")
    p.add_argument("question")
    target(p)
    p.set_defaults(func=cmd_ask)

    p = sub.add_parser("eval", help="run the eval set, optionally enforcing the release gate")
    p.add_argument("--dataset", default="evals/support-50.jsonl")
    p.add_argument("--gate", help="thresholds file, e.g. evals/gate.toml; exit 1 if below")
    p.add_argument("--out", help="write the full JSON report here")
    p.add_argument("--markdown", help="write the Markdown summary here")
    target(p)
    p.set_defaults(func=cmd_eval)

    p = sub.add_parser("compare-prompts", help="eval every prompt version side by side")
    p.add_argument("--dataset", default="evals/support-50.jsonl")
    p.add_argument("--gate", default="evals/gate.toml")
    p.add_argument("--provider", default="offline", choices=["offline", "claude"])
    p.set_defaults(func=cmd_compare)

    p = sub.add_parser("smoke", help="smoke test a running revision")
    p.add_argument("--base-url", required=True)
    p.add_argument("--cases", default="evals/smoke.jsonl")
    p.add_argument("--expect-prompt-version")
    p.set_defaults(func=cmd_smoke)

    p = sub.add_parser("rollout", help="canary-deploy an image to Cloud Run")
    p.add_argument("--service", required=True)
    p.add_argument("--region", required=True)
    p.add_argument("--project", required=True)
    p.add_argument("--image", required=True)
    p.add_argument("--tag", required=True, help="revision tag, e.g. c-<short sha>")
    p.add_argument("--env", action="append", default=[], help="KEY=VALUE, repeatable")
    p.add_argument("--secret", action="append", default=[], help="ENV=secret:version, repeatable")
    p.add_argument("--authenticated", action="store_true", help="service requires an ID token")
    p.add_argument("--report", help="write the rollout result as JSON here")
    _rollout_args(p)
    p.set_defaults(func=cmd_rollout)

    p = sub.add_parser("rollback", help="send 100%% of Cloud Run traffic to one revision")
    p.add_argument("--service", required=True)
    p.add_argument("--region", required=True)
    p.add_argument("--project", required=True)
    p.add_argument("--to-revision", required=True)
    p.set_defaults(func=cmd_rollback)

    p = sub.add_parser("rollout-demo", help="run the three rollout scenarios on the local platform")
    p.add_argument("--runner", choices=["process", "docker"], default="process")
    p.add_argument("--image", default="canarydesk:local")
    p.add_argument("--out", default="docs/rollout-demo.md")
    p.add_argument("--rps", type=float, default=40)
    _rollout_args(p)
    p.set_defaults(
        func=cmd_demo, bake_seconds=20, max_bake_seconds=60, poll_seconds=4, min_canary_requests=40
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    started = time.perf_counter()
    code: int = args.func(args)
    if args.command in ("eval", "compare-prompts", "rollout-demo"):
        print(f"({time.perf_counter() - started:.1f}s)", file=sys.stderr)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
