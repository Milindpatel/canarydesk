"""Okapi BM25 over help-center sections, with a query-coverage signal for the confidence gate."""

from __future__ import annotations

import math
from collections import Counter
from dataclasses import dataclass

from canarydesk.helpcenter import Section
from canarydesk.text import tokenize


@dataclass(frozen=True)
class Hit:
    section: Section
    score: float
    coverage: float  # share of distinct query terms that appear in the section


class BM25Index:
    def __init__(self, sections: list[Section], k1: float = 1.4, b: float = 0.72) -> None:
        self.sections = sections
        self.k1, self.b = k1, b
        # Index the article title and heading too: they carry a lot of the meaning.
        self._docs = [
            tokenize(f"{s.article_title} {s.heading} {s.heading} {s.text}") for s in sections
        ]
        self._tf = [Counter(d) for d in self._docs]
        self._len = [len(d) for d in self._docs]
        self._avg = sum(self._len) / len(self._len)
        df: Counter[str] = Counter()
        for d in self._docs:
            df.update(set(d))
        n = len(self._docs)
        self._idf = {t: math.log(1 + (n - c + 0.5) / (c + 0.5)) for t, c in df.items()}

    def search(self, query: str, k: int = 4) -> list[Hit]:
        terms = list(dict.fromkeys(tokenize(query)))
        if not terms:
            return []
        hits: list[Hit] = []
        for i, tf in enumerate(self._tf):
            score = 0.0
            matched = 0
            for t in terms:
                f = tf.get(t, 0)
                if not f:
                    continue
                matched += 1
                norm = (
                    f
                    * (self.k1 + 1)
                    / (f + self.k1 * (1 - self.b + self.b * self._len[i] / self._avg))
                )
                score += self._idf.get(t, 0.0) * norm
            if score > 0:
                hits.append(Hit(self.sections[i], score, matched / len(terms)))
        hits.sort(key=lambda h: -h.score)
        return hits[:k]
