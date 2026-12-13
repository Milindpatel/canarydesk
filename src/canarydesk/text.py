"""Tokenising helpers shared by retrieval, the offline answerer and the eval graders."""

from __future__ import annotations

import re

_WORD = re.compile(r"[a-z0-9]+(?:[.'][a-z0-9]+)*")
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9])")

STOPWORDS = frozenset(
    [
        "a",
        "about",
        "after",
        "all",
        "also",
        "am",
        "an",
        "and",
        "any",
        "are",
        "as",
        "at",
        "be",
        "been",
        "before",
        "being",
        "both",
        "but",
        "by",
        "can",
        "could",
        "did",
        "do",
        "does",
        "doing",
        "for",
        "from",
        "had",
        "has",
        "have",
        "having",
        "he",
        "her",
        "here",
        "hers",
        "him",
        "his",
        "how",
        "i",
        "if",
        "in",
        "into",
        "is",
        "it",
        "its",
        "itself",
        "just",
        "me",
        "more",
        "most",
        "my",
        "no",
        "nor",
        "not",
        "of",
        "off",
        "on",
        "once",
        "only",
        "or",
        "other",
        "our",
        "ours",
        "out",
        "over",
        "own",
        "same",
        "she",
        "should",
        "so",
        "some",
        "such",
        "than",
        "that",
        "the",
        "their",
        "them",
        "then",
        "there",
        "these",
        "they",
        "this",
        "those",
        "through",
        "to",
        "too",
        "under",
        "until",
        "up",
        "very",
        "was",
        "we",
        "were",
        "what",
        "when",
        "where",
        "which",
        "while",
        "who",
        "whom",
        "why",
        "will",
        "with",
        "would",
        "you",
        "your",
        "yours",
        "yourself",
        "yourselves",
        "get",
        "got",
        "let",
        "lets",
        "please",
        "much",
        "many",
        "long",
        "often",
        "one",
    ]
)

# A handful of synonyms that bridge everyday customer words and help-center wording.
SYNONYMS: dict[str, str] = {
    "price": "cost",
    "pricing": "cost",
    "fee": "cost",
    "charge": "cost",
    "charged": "cost",
    "pay": "cost",
    "money": "refund",
    "teammate": "member",
    "colleague": "member",
    "staff": "member",
    "employee": "member",
    "login": "sign",
    "logged": "sign",
    "shop": "store",
    "shops": "store",
    "cancellation": "cancel",
    "quit": "cancel",
    "postage": "label",
}


def stem(token: str) -> str:
    """A deliberately small suffix stripper: enough to match plurals and simple verb forms.

    A final "e" is dropped too, so "includes", "included" and "including" all become "includ".
    """
    for suffix, keep in (("ies", "y"), ("ing", ""), ("ed", ""), ("es", ""), ("s", "")):
        if token.endswith(suffix) and len(token) - len(suffix) >= 3:
            if suffix == "es" and not token.endswith(("ses", "xes", "zes", "ches", "shes")):
                continue
            if suffix == "s" and token.endswith("ss"):
                continue
            token = token[: -len(suffix)] + keep
            break
    if token.endswith("e") and len(token) > 4:
        token = token[:-1]
    return token


def tokenize(text: str) -> list[str]:
    tokens = []
    for raw in _WORD.findall(text.lower()):
        if raw in STOPWORDS:
            continue
        word = SYNONYMS.get(raw, raw)
        tokens.append(stem(word))
    return tokens


def split_sentences(text: str) -> list[str]:
    flat = " ".join(line.strip() for line in text.strip().splitlines() if line.strip())
    return [s.strip() for s in _SENTENCE_END.split(flat) if s.strip()]


def normalise(text: str) -> str:
    """Lower-case and collapse whitespace and thousands separators, for fact matching."""
    text = text.lower().replace(",", "")
    return re.sub(r"\s+", " ", text)
