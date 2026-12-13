"""Load the help center: Markdown articles split into self-contained sections."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

_FRONT_MATTER = re.compile(r"^---\n(.*?)\n---\n", re.DOTALL)
_HEADING = re.compile(r"^##\s+(.+)$", re.MULTILINE)

BASE_URL = "https://help.packwise.example"


@dataclass(frozen=True)
class Section:
    article_slug: str  # e.g. "billing/plans-and-pricing"
    article_title: str
    heading: str
    anchor: str
    text: str

    @property
    def id(self) -> str:
        return f"{self.article_slug}#{self.anchor}"

    @property
    def url(self) -> str:
        return f"{BASE_URL}/{self.article_slug}#{self.anchor}"


def slugify(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


def parse_article(slug: str, raw: str) -> list[Section]:
    meta: dict[str, str] = {}
    match = _FRONT_MATTER.match(raw)
    if match:
        for line in match.group(1).splitlines():
            key, _, value = line.partition(":")
            meta[key.strip()] = value.strip()
        raw = raw[match.end() :]
    title = meta.get("title") or slug.rsplit("/", 1)[-1].replace("-", " ").capitalize()

    sections: list[Section] = []
    headings = list(_HEADING.finditer(raw))
    for i, h in enumerate(headings):
        end = headings[i + 1].start() if i + 1 < len(headings) else len(raw)
        body = raw[h.end() : end].strip()
        if body:
            heading = h.group(1).strip()
            sections.append(Section(slug, title, heading, slugify(heading), body))
    return sections


def load_helpcenter(root: Path) -> list[Section]:
    root = Path(root)
    sections: list[Section] = []
    for path in sorted(root.rglob("*.md")):
        if path.name.lower() == "readme.md":
            continue
        slug = path.relative_to(root).with_suffix("").as_posix()
        sections.extend(parse_article(slug, path.read_text(encoding="utf-8")))
    if not sections:
        raise ValueError(f"no help-center sections found under {root}")
    return sections
