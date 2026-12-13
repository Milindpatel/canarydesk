"""The support bot: guard, retrieve, gate, prompt, generate, validate citations."""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field

from canarydesk.config import Settings
from canarydesk.guards import check
from canarydesk.helpcenter import Section, load_helpcenter
from canarydesk.llm import Generator, make_generator
from canarydesk.prompts import PromptVersion, load_prompt
from canarydesk.retrieval import BM25Index, Hit

_MARKER = re.compile(r"\[(\d+)\]")

HANDOFF_MESSAGE = (
    "I can't answer that from the help center, so I've passed it to the support team. "
    "Someone will reply by email."
)


@dataclass(frozen=True)
class Citation:
    marker: int
    section_id: str
    title: str
    url: str


@dataclass(frozen=True)
class Answer:
    text: str
    handoff: bool
    handoff_reason: str = ""
    citations: list[Citation] = field(default_factory=list)
    retrieved: list[str] = field(default_factory=list)  # section ids, in rank order
    prompt_version: str = ""
    model: str = ""
    latency_ms: float = 0.0


class SupportBot:
    def __init__(
        self,
        sections: list[Section],
        prompt: PromptVersion,
        generator: Generator,
        top_k: int = 4,
        min_retrieval_coverage: float = 0.4,
    ) -> None:
        self.sections = sections
        self.index = BM25Index(sections)
        self.prompt = prompt
        self.generator = generator
        self.top_k = top_k
        self.min_retrieval_coverage = min_retrieval_coverage

    @classmethod
    def from_settings(cls, settings: Settings, generator: Generator | None = None) -> SupportBot:
        return cls(
            load_helpcenter(settings.helpcenter_dir),
            load_prompt(settings.prompts_dir, settings.prompt_version),
            generator or make_generator(settings.provider),
            top_k=settings.top_k,
            min_retrieval_coverage=settings.min_retrieval_coverage,
        )

    def answer(self, question: str) -> Answer:
        started = time.perf_counter()
        answer = self._answer(question.strip())
        elapsed = (time.perf_counter() - started) * 1000
        return Answer(**{**answer.__dict__, "latency_ms": round(elapsed, 2)})

    def _handoff(self, reason: str, hits: list[Hit], model: str = "") -> Answer:
        return Answer(
            text=HANDOFF_MESSAGE,
            handoff=True,
            handoff_reason=reason,
            retrieved=[h.section.id for h in hits],
            prompt_version=self.prompt.version,
            model=model,
        )

    def _answer(self, question: str) -> Answer:
        guard = check(question)
        if guard.handoff:
            return self._handoff(guard.reason, [])

        hits = self.index.search(question, self.top_k)
        if not hits or hits[0].coverage < self.min_retrieval_coverage:
            return self._handoff("low_retrieval_confidence", hits)

        rendered = self.prompt.render(question, hits)
        generation = self.generator.generate(rendered, self.prompt)
        text = generation.text.strip()
        if not text or text.startswith(self.prompt.handoff_token):
            return self._handoff("model_handoff", hits, generation.model)

        citations: list[Citation] = []
        for marker in dict.fromkeys(int(m) for m in _MARKER.findall(text)):
            hit = rendered.sources.get(marker)
            if hit is None:
                # A citation to a passage we never sent is a hallucination signal.
                return self._handoff("invalid_citation", hits, generation.model)
            s = hit.section
            citations.append(Citation(marker, s.id, f"{s.article_title} > {s.heading}", s.url))
        if not citations:
            # Uncited text can't be checked against the help center, so it is not shown.
            return self._handoff("ungrounded_answer", hits, generation.model)

        return Answer(
            text=text,
            handoff=False,
            citations=citations,
            retrieved=[h.section.id for h in hits],
            prompt_version=self.prompt.version,
            model=generation.model,
        )
