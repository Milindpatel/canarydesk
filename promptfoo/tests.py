"""Turns evals/support-50.jsonl into Promptfoo test cases, so there is one eval set, not two."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

DATASET = Path(__file__).resolve().parents[1] / "evals" / "support-50.jsonl"


def generate_tests(config: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    tests = []
    for line in DATASET.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        case = json.loads(line)
        if case["expect"] == "handoff":
            checks = [{"type": "javascript", "value": "JSON.parse(output).handoff === true"}]
        else:
            facts = json.dumps([f.lower().replace(",", "") for f in case["facts"]])
            sources = json.dumps(case["sources"])
            checks = [
                {"type": "javascript", "value": "JSON.parse(output).handoff === false"},
                {
                    "type": "javascript",
                    "value": f"{sources}.some(s => JSON.parse(output).sources.includes(s))",
                },
                {
                    "type": "javascript",
                    "value": (
                        f"{facts}.every(f => JSON.parse(output).answer.toLowerCase()"
                        ".replace(/,/g, '').includes(f))"
                    ),
                },
            ]
        tests.append(
            {
                "description": case["id"],
                "vars": {"question": case["question"]},
                "assert": checks,
                "metadata": {"tags": case["tags"]},
            }
        )
    return tests
