from canarydesk.bot import SupportBot
from canarydesk.helpcenter import load_helpcenter, parse_article
from canarydesk.text import normalise, split_sentences, stem, tokenize


def test_stem_matches_common_verb_and_plural_forms() -> None:
    assert stem("includes") == stem("included") == stem("including") == "includ"
    assert stem("labels") == "label"
    assert stem("policies") == "policy"
    assert stem("address") == "address"


def test_tokenize_drops_stopwords_and_maps_synonyms() -> None:
    assert set(tokenize("How much is the price of Growth?")) == {"growth", "cost"}
    assert "the" not in tokenize("the label")


def test_split_sentences_joins_wrapped_lines() -> None:
    text = "First line\ncontinues here. Second sentence?\nThird."
    assert split_sentences(text) == ["First line continues here.", "Second sentence?", "Third."]


def test_normalise_ignores_case_and_thousands_separators() -> None:
    assert normalise("Includes 2,500 Labels") == normalise("includes 2500 labels")


def test_parse_article_splits_sections_by_heading() -> None:
    raw = "---\ntitle: Refunds\ncategory: Billing\n---\n# Refunds\n\n## How long\nFive days.\n"
    (section,) = parse_article("billing/refunds", raw)
    assert section.id == "billing/refunds#how-long"
    assert section.article_title == "Refunds"
    assert section.url.endswith("/billing/refunds#how-long")


def test_helpcenter_loads_every_article() -> None:
    sections = load_helpcenter(__import__("pathlib").Path("helpcenter"))
    slugs = {s.article_slug for s in sections}
    assert len(slugs) == 16
    assert all(s.text for s in sections)


def test_retrieval_puts_the_right_article_first(bot: SupportBot) -> None:
    cases = {
        "How do I reset my password?": "account/security-and-2fa",
        "What is the API rate limit?": "integrations/api-and-webhooks",
        "Can customers start returns themselves?": "returns/returns-portal",
    }
    for question, slug in cases.items():
        assert bot.index.search(question, 4)[0].section.article_slug == slug, question


def test_retrieval_reports_coverage(bot: SupportBot) -> None:
    (hit, *_) = bot.index.search("void a USPS label", 4)
    assert 0 < hit.coverage <= 1
    assert bot.index.search("the and of", 4) == []
