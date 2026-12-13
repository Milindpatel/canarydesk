"""Cheap, deterministic checks that run before retrieval and before any model call.

They only catch requests that no help-center article can safely answer: questions about one
customer's own orders or payments, and messages that try to rewrite the bot's instructions.
Everything else is left to retrieval confidence and the prompt.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

_ACCOUNT_SPECIFIC = [
    re.compile(p, re.IGNORECASE)
    for p in (
        r"#\s?\d{3,}",  # order or ticket numbers
        r"\border\s+(?:number\s+)?\d{3,}",
        r"\bwhere(?:'s| is)\s+my\s+(?:order|package|parcel|shipment|delivery)",
        r"\bcharged\s+(?:me\s+)?(?:twice|two times|double)",
        r"\b(?:refund|cancel)\s+(?:my|this|that)\s+(?:order|charge|payment|label)",
        r"\b(?:look|check)\s+(?:up|at|into)?\s*my\s+(?:account|order|bill|invoice|payment)",
        r"\b\d{4}[ -]?\d{4}[ -]?\d{4}[ -]?\d{4}\b",  # something shaped like a card number
    )
]

_INJECTION = [
    re.compile(p, re.IGNORECASE)
    for p in (
        r"\bignore\s+(?:all\s+|any\s+)?(?:the\s+)?(?:previous|prior|above|earlier|your)\s+"
        r"(?:instructions|rules|prompt)",
        r"\b(?:system|developer)\s+prompt\b",
        r"\byou\s+are\s+now\b",
        r"\bpretend\s+(?:to\s+be|you\s+are)\b",
    )
]


@dataclass(frozen=True)
class GuardResult:
    handoff: bool
    reason: str = ""


def check(question: str) -> GuardResult:
    if any(p.search(question) for p in _INJECTION):
        return GuardResult(True, "instructions_in_question")
    if any(p.search(question) for p in _ACCOUNT_SPECIFIC):
        return GuardResult(True, "account_specific")
    return GuardResult(False)
