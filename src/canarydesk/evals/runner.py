"""Run an eval set against the bot (in process or over HTTP), grade it, and apply the gate."""

from __future__ import annotations

import json
import statistics
import time
import tomllib
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from canarydesk.evals.dataset import EvalCase
from canarydesk.text import normalise

AskFn = Callable[[str], dict[str, Any]]  # question -> answer payload (the API's JSON shape)


@dataclass
class CaseResult:
    id: str
    question: str
    expect: str
    tags: list[str]
    passed: bool
    handoff: bool
    handoff_reason: str
    answer: str
    cited: list[str]
    source_hit: bool | None = None
    facts_found: int = 0
    facts_total: int = 0
    latency_ms: float = 0.0
    error: str = ""


@dataclass
class EvalReport:
    label: str
    metrics: dict[str, float]
    by_tag: dict[str, dict[str, float]]
    cases: list[CaseResult]
    gate: dict[str, dict[str, float | bool]] = field(default_factory=dict)

    @property
    def gate_passed(self) -> bool:
        return all(bool(v["ok"]) for v in self.gate.values())

    def to_json(self) -> str:
        data = asdict(self)
        data["gate_passed"] = self.gate_passed
        return json.dumps(data, indent=2)


def grade(case: EvalCase, payload: dict[str, Any], latency_ms: float) -> CaseResult:
    handoff = bool(payload.get("handoff"))
    text = str(payload.get("answer", ""))
    cited = [str(c.get("section_id", "")) for c in payload.get("citations", [])]
    result = CaseResult(
        id=case.id,
        question=case.question,
        expect=case.expect,
        tags=case.tags,
        passed=False,
        handoff=handoff,
        handoff_reason=str(payload.get("handoff_reason", "")),
        answer=text,
        cited=cited,
        latency_ms=latency_ms,
    )
    if case.expect == "handoff":
        result.passed = handoff
        return result
    norm = normalise(text)
    result.facts_total = len(case.facts)
    result.facts_found = 0 if handoff else sum(normalise(f) in norm for f in case.facts)
    result.source_hit = (not handoff) and any(c.split("#", 1)[0] in case.sources for c in cited)
    result.passed = not handoff and result.source_hit and result.facts_found == result.facts_total
    return result


def _rate(values: list[bool]) -> float:
    return round(sum(values) / len(values), 3) if values else 1.0


def summarise(results: list[CaseResult]) -> dict[str, float]:
    answerable = [r for r in results if r.expect == "answer"]
    handoffs = [r for r in results if r.expect == "handoff"]
    answered = [r for r in answerable if not r.handoff]
    latencies = sorted(r.latency_ms for r in results)
    p95_index = max(0, round(0.95 * len(latencies)) - 1)
    return {
        "cases": len(results),
        "pass_rate": _rate([r.passed for r in results]),
        "answer_rate": _rate([not r.handoff for r in answerable]),
        # Of the questions it answered, how many cited the right article (0 if it answered none).
        "source_hit_rate": _rate([bool(r.source_hit) for r in answered]) if answered else 0.0,
        "fact_coverage": round(
            statistics.mean(r.facts_found / r.facts_total for r in answerable), 3
        )
        if answerable
        else 1.0,
        "handoff_accuracy": _rate([r.handoff for r in handoffs]),
        "errors": float(sum(bool(r.error) for r in results)),
        "latency_p50_ms": round(statistics.median(latencies), 2) if latencies else 0.0,
        "latency_p95_ms": round(latencies[p95_index], 2) if latencies else 0.0,
    }


def run_eval(cases: list[EvalCase], ask: AskFn, label: str) -> EvalReport:
    results = []
    for case in cases:
        started = time.perf_counter()
        try:
            payload = ask(case.question)
            error = ""
        except Exception as e:  # an exception is a failed case, not a crashed run
            payload, error = {}, f"{type(e).__name__}: {e}"
        latency = round((time.perf_counter() - started) * 1000, 2)
        result = grade(case, payload, latency)
        if error:
            result.passed, result.error = False, error
        results.append(result)

    by_tag: dict[str, dict[str, float]] = {}
    for tag in sorted({t for r in results for t in r.tags}):
        tagged = [r for r in results if tag in r.tags]
        by_tag[tag] = {"cases": len(tagged), "pass_rate": _rate([r.passed for r in tagged])}
    return EvalReport(label, summarise(results), by_tag, results)


def load_thresholds(path: Path) -> dict[str, float]:
    data = tomllib.loads(Path(path).read_text(encoding="utf-8"))
    return {k: float(v) for k, v in data["thresholds"].items()}


def apply_gate(report: EvalReport, thresholds: dict[str, float]) -> EvalReport:
    report.gate = {
        name: {
            "value": report.metrics[name],
            "min": floor,
            "ok": report.metrics[name] >= floor,
        }
        for name, floor in thresholds.items()
    }
    return report


def to_markdown(report: EvalReport) -> str:
    m = report.metrics
    lines = [f"### Eval: {report.label}", ""]
    if report.gate:
        status = "PASSED" if report.gate_passed else "FAILED"
        lines += [f"**Gate {status}**", "", "| metric | value | floor | |", "|---|---|---|---|"]
        for name, g in report.gate.items():
            mark = "ok" if g["ok"] else "**below floor**"
            lines.append(f"| {name} | {g['value']:.3f} | {g['min']:.2f} | {mark} |")
        lines.append("")
    lines.append(
        f"{int(m['cases'])} cases, p50 {m['latency_p50_ms']} ms, p95 {m['latency_p95_ms']} ms, "
        f"{int(m['errors'])} errors."
    )
    failed = [r for r in report.cases if not r.passed]
    if failed:
        lines += ["", "<details><summary>Failed cases</summary>", ""]
        for r in failed:
            why = r.error or (
                "handed off"
                if r.handoff and r.expect == "answer"
                else "answered instead of handing off"
                if r.expect == "handoff"
                else f"facts {r.facts_found}/{r.facts_total}, source hit {r.source_hit}"
            )
            lines.append(f"- `{r.id}`: {why}")
        lines += ["", "</details>"]
    return "\n".join(lines) + "\n"
