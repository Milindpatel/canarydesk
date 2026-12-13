from pathlib import Path

import pytest

from canarydesk.bot import SupportBot
from canarydesk.prompts import PromptError, active_version, list_versions, load_prompt

PROMPTS = Path("prompts/support")


def test_every_prompt_version_loads_and_validates() -> None:
    versions = list_versions(PROMPTS)
    assert versions == ["v1", "v2", "v3-trimmed"]
    for version in versions:
        p = load_prompt(PROMPTS, version)
        assert p.version == version
        assert len(p.sha256) == 64


def test_active_version_is_served_by_default() -> None:
    assert active_version(PROMPTS) == "v2"
    assert load_prompt(PROMPTS).version == "v2"


def test_unknown_version_lists_the_available_ones() -> None:
    with pytest.raises(PromptError, match="available: v1, v2, v3-trimmed"):
        load_prompt(PROMPTS, "v9")


@pytest.mark.parametrize(
    ("field", "value", "message"),
    [
        ("user_template", "no placeholders", "must contain"),
        ("article_template", "<article>{body}</article>", "must contain"),
        ("effort", "extreme", "effort must be"),
        ("version", "v7", "file name must match"),
    ],
)
def test_validation_rejects_broken_prompt_files(
    tmp_path: Path, field: str, value: str, message: str
) -> None:
    text = (PROMPTS / "v2.toml").read_text()
    import tomllib

    data = tomllib.loads(text)
    data[field] = value
    lines = [f"{k} = {_toml(v)}" for k, v in data.items()]
    (tmp_path / "v2.toml").write_text("\n".join(lines))
    with pytest.raises(PromptError, match=message):
        load_prompt(tmp_path, "v2")


def _toml(value: object) -> str:
    if isinstance(value, int):
        return str(value)
    return '"""' + str(value).replace("\\", "\\\\") + '"""'


def test_render_numbers_articles_and_keeps_the_mapping(bot: SupportBot) -> None:
    hits = bot.index.search("How do I void a label?", 3)
    rendered = load_prompt(PROMPTS, "v2").render("How do I void a label?", hits)
    assert '<article id="1"' in rendered.user
    assert "How do I void a label?" in rendered.user
    assert rendered.sources[1] is hits[0]
    assert set(rendered.sources) == {1, 2, 3}


def test_v3_trimmed_is_valid_but_drops_article_bodies(bot: SupportBot) -> None:
    """The known-bad prompt passes static checks; only evals and smoke tests catch it."""
    hits = bot.index.search("void a label", 2)
    rendered = load_prompt(PROMPTS, "v3-trimmed").render("void a label", hits)
    assert hits[0].section.text.split(".")[0] not in rendered.user
