from collections import Counter
from pathlib import Path

import pytest

from canarydesk.bot import SupportBot
from canarydesk.config import Settings
from canarydesk.evals.dataset import EvalCase, load_cases
from canarydesk.evals.runner import apply_gate, load_thresholds, run_eval, to_markdown

GATE = load_thresholds(Path("evals/gate.toml"))


def _ask(version: str):  # type: ignore[no-untyped-def]
    bot = SupportBot.from_settings(Settings(prompt_version=version))

    def ask(q: str) -> dict[str, object]:
        a = bot.answer(q)
        return {
            "answer": a.text,
            "handoff": a.handoff,
            "handoff_reason": a.handoff_reason,
            "citations": [c.__dict__ for c in a.citations],
        }

    return ask


def test_eval_set_shape(eval_cases: list[EvalCase]) -> None:
    assert len(eval_cases) == 50
    assert Counter(c.expect for c in eval_cases) == {"answer": 40, "handoff": 10}
    articles = {s for c in eval_cases for s in c.sources}
    assert len(articles) == 16  # every article is asked about at least once
    for c in eval_cases:
        for slug in c.sources:
            assert Path(f"helpcenter/{slug}.md").is_file(), c.id


def test_smoke_cases_are_a_subset_of_the_eval_set(
    eval_cases: list[EvalCase], smoke_cases: list[EvalCase]
) -> None:
    by_id = {c.id: c for c in eval_cases}
    assert all(by_id[c.id] == c for c in smoke_cases)


def test_dataset_validation(tmp_path: Path) -> None:
    bad = tmp_path / "bad.jsonl"
    bad.write_text('{"id": "a", "question": "q", "expect": "answer"}\n')
    with pytest.raises(ValueError, match="need sources and facts"):
        load_cases(bad)
    bad.write_text('{"id": "a", "question": "q", "expect": "maybe"}\n')
    with pytest.raises(ValueError, match="expect must be"):
        load_cases(bad)


def test_current_prompt_passes_the_release_gate(eval_cases: list[EvalCase]) -> None:
    report = apply_gate(run_eval(eval_cases, _ask("v2"), "v2"), GATE)
    assert report.gate_passed, report.gate
    assert report.metrics["pass_rate"] >= 0.9


def test_gate_blocks_the_known_bad_prompt(eval_cases: list[EvalCase]) -> None:
    report = apply_gate(run_eval(eval_cases, _ask("v3-trimmed"), "v3"), GATE)
    assert not report.gate_passed
    assert report.metrics["answer_rate"] == 0.0
    assert "Gate FAILED" in to_markdown(report)


def test_an_exception_fails_one_case_not_the_run(eval_cases: list[EvalCase]) -> None:
    def flaky(q: str) -> dict[str, object]:
        raise RuntimeError("timeout")

    report = run_eval(eval_cases[:3], flaky, "flaky")
    assert report.metrics["pass_rate"] == 0.0
    assert all("RuntimeError" in r.error for r in report.cases)
