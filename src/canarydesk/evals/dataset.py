from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path


@dataclass(frozen=True)
class EvalCase:
    id: str
    question: str
    expect: str  # "answer" or "handoff"
    sources: list[str] = field(default_factory=list)  # acceptable article slugs
    facts: list[str] = field(default_factory=list)  # strings the answer must contain
    tags: list[str] = field(default_factory=list)


def load_cases(path: Path) -> list[EvalCase]:
    cases = []
    for n, line in enumerate(Path(path).read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        row = json.loads(line)
        if row.get("expect") not in ("answer", "handoff"):
            raise ValueError(f"{path}:{n}: expect must be 'answer' or 'handoff'")
        if row["expect"] == "answer" and not (row.get("sources") and row.get("facts")):
            raise ValueError(f"{path}:{n}: answerable cases need sources and facts")
        cases.append(EvalCase(**row))
    ids = [c.id for c in cases]
    if len(ids) != len(set(ids)):
        raise ValueError(f"{path}: duplicate case ids")
    return cases
