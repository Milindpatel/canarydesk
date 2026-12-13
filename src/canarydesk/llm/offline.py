"""Deterministic stand-in for the model, so tests, evals, CI and the rollout demo need no key.

It is *prompt-faithful*: it reads the articles out of the rendered user message, exactly as the
model would receive them, instead of looking at the retrieved sections directly. A prompt change
that drops or mangles the context therefore breaks the offline answers the same way it would break
Claude's, and the eval gate sees it without an API call.

Answering is extractive: score each sentence by IDF-weighted overlap with the question, return
the best one or two sentences from the best article with their [n] marker, or the prompt's
hand-off token when nothing covers enough of the question.
"""

from __future__ import annotations

import math
import re

from canarydesk.llm.base import Generation
from canarydesk.prompts import PromptVersion, RenderedPrompt
from canarydesk.text import split_sentences, tokenize

# Questions that ask for an amount, a duration or a time want the sentence that has the number.
_QUANTITY = re.compile(
    r"^\s*(how (many|much|often|long|soon|fast)|what time|when)\b|\bhours\b", re.IGNORECASE
)
_DIGIT = re.compile(r"\d")

_ARTICLE = re.compile(
    r'<article id="(\d+)"(?:\s+title="([^"]*)")?(?:\s+\w+="[^"]*")*\s*>(.*?)</article>', re.DOTALL
)


class OfflineGenerator:
    name = "offline"

    def __init__(self, min_coverage: float = 0.34, max_sentences: int = 2) -> None:
        self.min_coverage = min_coverage
        self.max_sentences = max_sentences

    def generate(self, prompt: RenderedPrompt, config: PromptVersion) -> Generation:
        text = self._answer(prompt)
        return Generation(text=text, model="offline-extractive")

    def _answer(self, prompt: RenderedPrompt) -> str:
        handoff = prompt.handoff_token
        q_terms = set(tokenize(prompt.question))
        wants_number = bool(_QUANTITY.search(prompt.question))
        candidates: list[tuple[int, int, str, set[str], set[str]]] = []
        for match in _ARTICLE.finditer(prompt.user):
            marker = int(match.group(1))
            title_terms = set(tokenize(match.group(2) or ""))
            for sentence in split_sentences(match.group(3)):
                toks = set(tokenize(sentence))
                candidates.append((marker, len(candidates), sentence, toks, title_terms))
        if not q_terms or not candidates:
            return handoff

        n = len(candidates)
        df = {t: sum(1 for c in candidates if t in c[3]) for t in q_terms}
        weight = {t: math.log(1 + n / (1 + df[t])) + 0.1 for t in q_terms}
        total = sum(weight.values())

        scored: list[tuple[float, int, int, str]] = []
        for marker, order, sentence, toks, title_terms in candidates:
            covered = sum(weight[t] for t in q_terms & toks)
            if covered <= 0:
                continue
            # The article title says what a sentence is about ("Refunds"), so it counts a bit
            # more than half.
            covered += 0.6 * sum(weight[t] for t in (q_terms & title_terms) - toks)
            rank_bonus = 1.0 / (1 + 0.1 * (marker - 1))
            if wants_number and _DIGIT.search(sentence):
                covered *= 1.25
            scored.append((covered / total * rank_bonus, order, marker, sentence))
        if not scored:
            return handoff
        scored.sort(key=lambda s: (-s[0], s[1]))
        if wants_number and not _DIGIT.search(scored[0][3]):
            # "How many labels per batch?" is answered by the sentence with the number in it,
            # as long as that sentence is nearly as relevant as the best one.
            numeric = [s for s in scored if _DIGIT.search(s[3]) and s[0] >= scored[0][0] * 0.6]
            if numeric:
                scored.remove(numeric[0])
                scored.insert(0, numeric[0])
        best_score, _, best_marker, _ = scored[0]
        if best_score < self.min_coverage:
            return handoff
        # Supporting sentences come from the same article: mixing articles is where extractive
        # answers start stitching unrelated facts together.
        picked = [scored[0]] + [
            s for s in scored[1:] if s[2] == best_marker and s[0] >= best_score * 0.6
        ]
        picked = sorted(picked[: self.max_sentences], key=lambda s: s[1])
        return " ".join(f"{sentence} [{marker}]" for _, _, marker, sentence in picked)
