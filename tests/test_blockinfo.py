"""Reading the `ai-os:` block: only real blocks count, ambiguity is no declaration."""

import pytest
from blockinfo import lens, read_block


def block(mode, privacy, indent="  "):
    return f"ai-os:\n{indent}tryb: {mode}\n{indent}prywatnosc: {privacy}\n"


def read(tmp_path, text, name="CLAUDE.md"):
    (tmp_path / name).write_text(text)
    return read_block(tmp_path)


def test_a_plain_block_is_read(tmp_path):
    info = read(tmp_path, "# Project\n\n```yaml\n" + block("produkcja", "praca") + "```\n")
    assert (info.mode, info.privacy) == ("produkcja", "praca")


def test_trailing_comments_after_values_are_ignored(tmp_path):
    text = "ai-os:\n  tryb: prototyp        # prototyp | produkcja\n  prywatnosc: praca  # x\n"
    assert read(tmp_path, text).privacy == "praca"


def test_an_example_above_the_real_block_makes_the_declaration_ambiguous(tmp_path):
    text = "Example:\n" + block("produkcja", "prywatny") + "\nReal:\n" + block("produkcja", "praca")
    assert read(tmp_path, text) is None


def test_the_same_block_twice_is_not_a_conflict(tmp_path):
    text = block("produkcja", "praca") + "\nagain:\n" + block("produkcja", "praca")
    assert read(tmp_path, text).privacy == "praca"


@pytest.mark.parametrize(
    "text",
    [
        "tryb: produkcja\nprywatnosc: prywatny\n",  # fields outside any `ai-os:` block
        "ai-os:\n  tryb: produkcja\n",  # incomplete block
        "text only\n",
    ],
)
def test_fields_outside_a_complete_block_are_no_declaration(tmp_path, text):
    assert read(tmp_path, text) is None


def test_fields_after_the_block_do_not_leak_into_it(tmp_path):
    text = "ai-os:\n  tryb: prototyp\nprywatnosc: praca\n"
    assert read(tmp_path, text) is None


def test_the_local_file_is_used_when_the_main_one_has_no_block(tmp_path):
    (tmp_path / "CLAUDE.md").write_text("# nothing here\n")
    assert read(tmp_path, block("prototyp", "praca"), "CLAUDE.local.md").mode == "prototyp"


def with_audience(audience, mode="prototyp", privacy="prywatny"):
    return block(mode, privacy) + f"  odbiorcy: {audience}\n"


def test_files_that_disagree_are_no_declaration(tmp_path):
    """A tracked `CLAUDE.md` must not override a local `praca` declaration (audit 2026-12-02 #1)."""
    (tmp_path / "CLAUDE.local.md").write_text(block("produkcja", "praca"))
    assert read(tmp_path, block("produkcja", "prywatny")) is None


def test_files_that_agree_are_one_declaration(tmp_path):
    (tmp_path / "CLAUDE.local.md").write_text(block("produkcja", "praca"))
    info = read(tmp_path, block("produkcja", "praca"))
    assert (info.file.name, info.privacy) == ("CLAUDE.md", "praca")


def test_audience_is_free_text_up_to_the_end_of_the_line(tmp_path):
    info = read(tmp_path, with_audience("other users, API keys"))
    assert info.audience == "other users, API keys"


def test_audience_drops_a_trailing_comment_and_quotes(tmp_path):
    assert read(tmp_path, with_audience('"the team"  # who will run it')).audience == (
        "the team"
    )


@pytest.mark.parametrize("text", [block("prototyp", "prywatny"), with_audience("")])
def test_audience_is_optional(tmp_path, text):
    assert read(tmp_path, text).audience is None


def test_an_audience_line_outside_the_block_is_ignored(tmp_path):
    text = block("prototyp", "prywatny") + "odbiorcy: wszyscy\n"
    assert read(tmp_path, text).audience is None


@pytest.mark.parametrize(
    ("mode", "privacy", "audience", "expected"),
    [
        ("prototyp", "prywatny", None, "basic"),  # a private experiment for oneself
        ("prototyp", "prywatny", "others", "full"),  # others will run it
        ("prototyp", "praca", None, "full"),  # work projects always get the full lens
        ("produkcja", "prywatny", None, "full"),
        ("produkcja", "praca", None, "full"),
    ],
)
def test_lens_is_full_when_others_will_run_it_or_it_is_production(
    mode, privacy, audience, expected
):
    assert lens(mode, privacy, audience) == expected
