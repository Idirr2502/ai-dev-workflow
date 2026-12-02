"""The bundle an external auditor may see: what is left out, scrubbed and refused."""

import pytest
from audit_bundle import BundleLeakError, Source, build, praca_projects
from gitutil import git, make_repo, write


@pytest.fixture
def root(tmp_path):
    """An ai-os-like root that owns one `praca` and one private project."""
    return make_repo(
        tmp_path / "aios",
        {
            "scripts/tool.py": "print('tool')\n",
            "memory/lessons.md": "lesson\n",
            "memory/profile.md": "PRIVATE-PROFILE\n",
            "docs/handoff.md": "PRIVATE-HANDOFF\n",
            "docs/journal.md": "PRIVATE-JOURNAL\n",
            "goals.md": "PRIVATE-GOALS\n",
            "docs/system_map.md": "map\n",
            "projects/secretproj/README.md": "---\nprywatnosc: praca\n---\nWORK-NOTES\n",
            "projects/openproj/README.md": "---\nprywatnosc: prywatny\n---\nPRIVATE-NOTES\n",
            "inbox/n.md": "INBOX\n",
            "audits/a.md": "AUDIT\n",
            "state/x": "STATE\n",
            "state/private-terms": "# comment\nsecretword\n",
        },
    )


def bundle_of(root, repo=None, **kwargs):
    return build(Source(root=root, repo=repo or root, **kwargs))


def test_ai_os_bundle_has_code_and_config_but_no_personal_notes(root):
    result = bundle_of(root)
    assert set(result.files) == {
        "scripts/tool.py",
        "memory/lessons.md",
        "docs/system_map.md",
    }
    for secret in ("PRIVATE", "WORK-NOTES", "INBOX", "AUDIT", "STATE", "PRIVATE-GOALS"):
        assert secret not in result.text
    assert "=== FILE: scripts/tool.py ===\nprint('tool')" in result.text


def test_generic_project_skips_secrets_lockfiles_and_unreadable_files(root, tmp_path):
    outside = tmp_path / "outside-secret.txt"
    outside.write_text("OUTSIDE-SECRET\n")
    repo = make_repo(
        tmp_path / "app",
        {
            "src/app.py": "x = 1\n",
            ".env": "A=1\n",
            "uv.lock": "lock\n",
            "keys/server.key": "KEYDATA\n",
            "blob.bin": b"\0\1\2",
            "big.txt": "a" * 300_000,
        },
    )
    (repo / "link.txt").symlink_to(outside)
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "more")
    result = bundle_of(root, repo)
    assert result.files == ["src/app.py"]
    assert "OUTSIDE-SECRET" not in result.text and "KEYDATA" not in result.text
    assert {"blob.bin", "big.txt", "link.txt"} <= set(result.skipped)


def test_markdown_marked_as_work_is_left_out_everywhere(root, tmp_path):
    repo = make_repo(
        tmp_path / "app",
        {"a.py": "x\n", "docs/work.md": "---\nprywatnosc: praca\n---\nSECRET-WORK\n"},
    )
    result = bundle_of(root, repo)
    assert result.files == ["a.py"]
    assert "SECRET-WORK" not in result.text


def test_names_of_other_work_projects_are_replaced_but_the_own_name_stays(root, tmp_path):
    repo = make_repo(tmp_path / "app", {"a.md": "see SecretProj and secretproj-lab here\n"})
    result = bundle_of(root, repo)
    assert "SecretProj" not in result.text and "secretproj" not in result.text.lower()
    assert (
        "see [praca-project] and [praca-project]-lab here" in result.text
    )  # fail-safe: prefixes too
    own = bundle_of(root, repo, own_name="secretproj")
    assert "see SecretProj and secretproj-lab here" in own.text


def test_email_or_secret_aborts_the_whole_bundle_and_names_the_file(root, tmp_path):
    repo = make_repo(
        tmp_path / "app",
        {"ok.py": "mail = 'a@example.com'\n", "bad.py": "k = 'sk-" + "a" * 30 + "'\n"},
    )
    with pytest.raises(BundleLeakError, match=r"bad\.py: secret pattern") as error:
        bundle_of(root, repo)
    assert "sk-aaaa" not in str(error.value)
    assert [f.path for f in error.value.findings] == ["bad.py"]


def test_diff_bundle_has_only_changes_and_still_filters(root, tmp_path):
    repo = make_repo(
        tmp_path / "app",
        {"keep.py": "same\n", "edit.py": "old\n", "gone.py": "bye\n", ".env": "A=1\n"},
    )
    base = git(repo, "rev-parse", "HEAD")
    write(repo, {"edit.py": "new\n", "added.py": "fresh\n", ".env": "A=2\n"})
    (repo / "gone.py").unlink()
    git(repo, "add", "-A")
    result = bundle_of(root, repo, base=base)
    assert set(result.files) == {"edit.py", "added.py", "gone.py"}
    assert f"=== DIFF since {base} ===" in result.text
    assert "+new" in result.text and "deleted file mode" in result.text
    assert "-bye" not in result.text  # a deleted file costs a header, not its old text (#8)
    assert "same" not in result.text and "A=2" not in result.text


def test_token_estimate_is_bytes_over_three_and_a_half(root):
    result = bundle_of(root)
    assert result.tokens == int(len(result.text.encode()) / 3.5)


def test_ai_os_bundle_redacts_listed_private_terms_but_other_projects_keep_theirs(root, tmp_path):
    write(root, {"scripts/uses_names.py": "# the SecretWord is here\n"})
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "names")
    assert "# the [private-term] is here" in bundle_of(root).text
    other = make_repo(tmp_path / "app", {"a.py": "# the SecretWord is here\n"})
    assert "# the SecretWord is here" in bundle_of(root, other).text  # not the ai-os repo


def test_ai_os_bundle_needs_the_private_terms_list(root):
    (root / "state" / "private-terms").unlink()
    with pytest.raises(RuntimeError, match="private-terms"):
        bundle_of(root)


WORK_NOTE_VARIANTS = {
    "plain": b"---\nprywatnosc: praca\n---\nSECRET-NOTE\n",
    "crlf": b"---\r\nprywatnosc: praca\r\n---\r\nSECRET-NOTE\r\n",
    "bom": b"\xef\xbb\xbf---\nprywatnosc: praca\n---\nSECRET-NOTE\n",
    "comment": b"---\nprywatnosc: praca  # nie wysylac\n---\nSECRET-NOTE\n",
    "quoted": b'---\nprywatnosc: "praca"\n---\nSECRET-NOTE\n',
    "indented": b"---\n  prywatnosc: praca\n---\nSECRET-NOTE\n",
}


@pytest.mark.parametrize("variant", sorted(WORK_NOTE_VARIANTS))
def test_work_note_is_recognised_whatever_the_editor_did_to_the_file(root, tmp_path, variant):
    repo = make_repo(tmp_path / "app", {"a.py": "x\n", "n.md": WORK_NOTE_VARIANTS[variant]})
    result = bundle_of(root, repo)
    assert result.files == ["a.py"] and "SECRET-NOTE" not in result.text


def test_work_project_readme_with_crlf_still_counts_as_a_work_project(tmp_path):
    root = make_repo(
        tmp_path / "aios",
        {"projects/winproj/README.md": WORK_NOTE_VARIANTS["crlf"], "scripts/a.py": "x\n"},
    )
    assert praca_projects(root) == {"winproj"}


def test_diff_never_carries_the_old_text_of_a_deleted_or_edited_work_note(root, tmp_path):
    repo = make_repo(
        tmp_path / "app",
        {
            "a.py": "x\n",
            "gone.md": WORK_NOTE_VARIANTS["plain"],
            "edited.md": WORK_NOTE_VARIANTS["crlf"],
        },
    )
    base = git(repo, "rev-parse", "HEAD")
    (repo / "gone.md").unlink()
    write(repo, {"edited.md": "no frontmatter any more, SECRET-NOTE gone\n", "a.py": "y\n"})
    git(repo, "add", "-A")
    result = bundle_of(root, repo, base=base)
    assert result.files == ["a.py"]
    assert "SECRET-NOTE" not in result.text and "gone.md" in result.skipped


def test_non_ascii_file_names_are_bundled_in_both_scopes(root, tmp_path):
    repo = make_repo(tmp_path / "app", {"zażółć.md": "tekst\n", "a.py": "x\n"})
    assert "zażółć.md" in bundle_of(root, repo).files
    base = git(repo, "rev-parse", "HEAD")
    write(repo, {"zażółć.md": "nowy tekst\n"})
    git(repo, "add", "-A")
    changed = bundle_of(root, repo, base=base)
    assert changed.files == ["zażółć.md"] and "+nowy tekst" in changed.text


def test_a_deleted_binary_file_does_not_crash_a_diff_bundle(root, tmp_path):
    repo = make_repo(tmp_path / "app", {"a.py": "x\n", "img.png": b"\x89PNG\r\n\x1a\n\x00\x01"})
    base = git(repo, "rev-parse", "HEAD")
    (repo / "img.png").unlink()
    write(repo, {"a.py": "y\n"})
    git(repo, "add", "-A")
    result = bundle_of(root, repo, base=base)
    assert "img.png" in result.files and "+y" in result.text


def test_private_terms_in_diff_headers_are_redacted_not_hidden_behind_git_escapes(root):
    write(root, {"scripts/secretwórd.py": "x = 1\n"})
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "accented name")
    base = git(root, "rev-parse", "HEAD")
    write(root, {"scripts/secretwórd.py": "x = 2\n"})
    git(root, "add", "-A")
    text = bundle_of(root, base=base).text
    assert "diff --git a/scripts/[private-term].py b/scripts/[private-term].py" in text
    assert "\\305" not in text and "secretw" not in text


def test_glob_characters_in_a_file_name_do_not_pull_in_other_changed_files(root, tmp_path):
    repo = make_repo(
        tmp_path / "app",
        {"n[1].md": "one\n", "n1.md": WORK_NOTE_VARIANTS["plain"], "a.py": "x\n"},
    )
    base = git(repo, "rev-parse", "HEAD")
    write(repo, {"n[1].md": "two\n", "n1.md": WORK_NOTE_VARIANTS["plain"] + b"more\n"})
    git(repo, "add", "-A")
    result = bundle_of(root, repo, base=base)
    assert result.files == ["n[1].md"] and "SECRET-NOTE" not in result.text
    assert "diff --git a/n1.md" not in result.text


def test_a_rename_shows_up_as_delete_and_add_with_plain_headers(root, tmp_path):
    repo = make_repo(tmp_path / "app", {"old.py": "same\n", "a.py": "x\n"})
    base = git(repo, "rev-parse", "HEAD")
    git(repo, "mv", "old.py", "new.py")
    result = bundle_of(root, repo, base=base)
    assert set(result.files) == {"old.py", "new.py"}
    assert "rename from" not in result.text and "diff --git a/old.py b/old.py" in result.text


def test_free_text_audience_never_leaves_in_either_scope(root, tmp_path):
    """`odbiorcy:` may name an employer or a team (audit 2026-12-02 #15)."""
    block = "ai-os:\n  tryb: prototyp\n  prywatnosc: prywatny\n  odbiorcy: {}\n"
    repo = make_repo(tmp_path / "app", {"CLAUDE.md": block.format("Team Falcon at Acme")})
    full = bundle_of(root, repo)
    assert "Falcon" not in full.text and "odbiorcy: [redacted]" in full.text
    base = git(repo, "rev-parse", "HEAD").strip()
    write(repo, {"CLAUDE.md": block.format("Team Heron at Acme")})
    git(repo, "commit", "-qam", "change")
    diff = bundle_of(root, repo, base=base)
    assert "Falcon" not in diff.text and "Heron" not in diff.text


def test_file_names_are_scrubbed_like_file_bodies(root, tmp_path):
    """The `=== FILE:` header is part of what leaves (audit 2026-12-02 #16)."""
    repo = make_repo(tmp_path / "app", {"notes/secretproj-plan.md": "plain\n"})
    assert "secretproj" not in bundle_of(root, repo).text.lower()
