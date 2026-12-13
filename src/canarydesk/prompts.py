"""Versioned prompts: one TOML file per version, selected by name at deploy time."""

from __future__ import annotations

import hashlib
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from canarydesk.retrieval import Hit

REQUIRED_USER_FIELDS = ("{articles}", "{question}")
REQUIRED_ARTICLE_FIELDS = ("{marker}",)


class PromptError(ValueError):
    pass


@dataclass(frozen=True)
class RenderedPrompt:
    system: str
    user: str
    question: str
    sources: dict[int, Hit] = field(default_factory=dict)  # citation marker -> retrieved section
    handoff_token: str = "HANDOFF"


@dataclass(frozen=True)
class PromptVersion:
    version: str
    description: str
    model: str
    effort: str
    max_tokens: int
    handoff_token: str
    system: str
    article_template: str
    user_template: str
    sha256: str

    @property
    def short_hash(self) -> str:
        return self.sha256[:12]

    def render(self, question: str, hits: list[Hit]) -> RenderedPrompt:
        sources = {i: h for i, h in enumerate(hits, start=1)}
        articles = "\n\n".join(
            self.article_template.format(
                marker=i,
                title=h.section.article_title,
                heading=h.section.heading,
                body=h.section.text,
            )
            for i, h in sources.items()
        )
        user = self.user_template.format(articles=articles, question=question.strip())
        return RenderedPrompt(self.system.strip(), user, question, sources, self.handoff_token)


def validate(data: dict[str, object], path: Path) -> None:
    for key in ("version", "model", "system", "article_template", "user_template"):
        if not isinstance(data.get(key), str) or not str(data[key]).strip():
            raise PromptError(f"{path}: missing or empty '{key}'")
    for placeholder in REQUIRED_USER_FIELDS:
        if placeholder not in str(data["user_template"]):
            raise PromptError(f"{path}: user_template must contain {placeholder}")
    for placeholder in REQUIRED_ARTICLE_FIELDS:
        if placeholder not in str(data["article_template"]):
            raise PromptError(f"{path}: article_template must contain {placeholder}")
    if data.get("effort", "low") not in ("low", "medium", "high", "xhigh", "max"):
        raise PromptError(f"{path}: effort must be low, medium, high, xhigh or max")
    if path.stem != data["version"]:
        raise PromptError(f"{path}: file name must match version '{data['version']}'")


def load_prompt(prompts_dir: Path, version: str | None = None) -> PromptVersion:
    prompts_dir = Path(prompts_dir)
    if version is None:
        version = active_version(prompts_dir)
    path = prompts_dir / f"{version}.toml"
    if not path.is_file():
        known = ", ".join(list_versions(prompts_dir)) or "none"
        raise PromptError(f"unknown prompt version '{version}' (available: {known})")
    raw = path.read_bytes()
    data = tomllib.loads(raw.decode("utf-8"))
    validate(data, path)
    return PromptVersion(
        version=str(data["version"]),
        description=str(data.get("description", "")),
        model=str(data["model"]),
        effort=str(data.get("effort", "low")),
        max_tokens=int(data.get("max_tokens", 1024)),
        handoff_token=str(data.get("handoff_token", "HANDOFF")),
        system=str(data["system"]),
        article_template=str(data["article_template"]),
        user_template=str(data["user_template"]),
        sha256=hashlib.sha256(raw).hexdigest(),
    )


def active_version(prompts_dir: Path) -> str:
    marker = Path(prompts_dir) / "ACTIVE"
    if not marker.is_file():
        raise PromptError(f"{marker} not found: it names the prompt version to serve")
    return marker.read_text(encoding="utf-8").strip()


def list_versions(prompts_dir: Path) -> list[str]:
    return sorted(p.stem for p in Path(prompts_dir).glob("*.toml"))
