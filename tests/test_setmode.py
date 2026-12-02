"""Tests for scripts/setmode.py: prototype -> production without overwriting anything."""

import json
from pathlib import Path

import pytest
import scaffold
import setmode
from scaffold_common import REPO, ScaffoldError
from test_scaffold import FakeRunner, aios, create, work  # noqa: F401  (shared fixtures)

TEMPLATE_SETTINGS = json.loads((REPO / "templates/production/.claude/settings.json").read_text())


def snapshot(project: Path) -> dict[str, bytes]:
    return {
        str(p.relative_to(project)): p.read_bytes()
        for p in project.rglob("*")
        if p.is_file() and ".git" not in p.relative_to(project).parts
    }


def set_mode(project, *flags, runner=None):
    runner = runner or FakeRunner()
    return scaffold.main(["set-mode", str(project), *flags], runner), runner


@pytest.fixture
def proto(aios, work):  # noqa: F811
    create(work, "sketch", "prototyp", "prywatny")
    return work / "sketch"


def test_dry_run_writes_nothing(proto, capsys):
    before = snapshot(proto)
    code, runner = set_mode(proto, "--dry-run")
    out = capsys.readouterr().out
    assert code == 0
    assert snapshot(proto) == before
    assert runner.calls == []
    assert out.startswith("DRY-RUN")
    assert "create: .claude/hooks/ruff_on_edit.py" in out
    assert "block: CLAUDE.md" in out


def test_apply_creates_missing_and_never_touches_existing(proto):
    pyproject_before = (proto / "pyproject.toml").read_bytes()
    block_before = (proto / "CLAUDE.md").read_bytes()
    code, runner = set_mode(proto)
    assert code == 0
    for relative in (".pre-commit-config.yaml", ".claude/hooks/session_start.py",
                     ".claude/hooks/hook_common.py", ".claude/settings.json"):  # fmt: skip
        assert (proto / relative).is_file(), relative
    assert (proto / "pyproject.toml").read_bytes() == pyproject_before
    assert (proto / "CLAUDE.md").read_bytes() == block_before  # block only with --update-block
    snippet = (proto / "pyproject.toml.ai-os-proposed").read_text()
    assert "[tool.ruff.lint]" in snippet
    assert "[project]" not in snippet  # fragment only, never a whole replacement
    assert "max-complexity = 10" in snippet
    assert runner.labels() == []  # codegraph is opt-in
    assert not (proto / ".mcp.json").exists()


def test_update_block_switches_mode_and_adds_import(proto):
    set_mode(proto, "--update-block")
    text = (proto / "CLAUDE.md").read_text()
    assert "tryb: produkcja" in text
    assert "audytorzy: [claude-fresh, secondary]" in text
    assert text.count("@~/ai-os/standards/production.md") == 1
    assert "## Project" in text  # rest of the file preserved


def test_conflicting_file_becomes_proposal(proto):
    (proto / ".pre-commit-config.yaml").write_text("repos: []\n")
    (proto / ".claude").mkdir(exist_ok=True)
    set_mode(proto)
    assert (proto / ".pre-commit-config.yaml").read_text() == "repos: []\n"
    proposed = (proto / ".pre-commit-config.yaml.ai-os-proposed").read_text()
    assert "uv run --frozen ruff check" in proposed


def test_dry_run_shows_diff_for_conflicts(proto, capsys):
    (proto / ".pre-commit-config.yaml").write_text("repos: []\n")
    set_mode(proto, "--dry-run")
    out = capsys.readouterr().out
    assert "propose: .pre-commit-config.yaml" in out
    assert "+++ b/.pre-commit-config.yaml" in out


def test_private_project_ignores_go_to_gitignore(proto):
    set_mode(proto)
    lines = (proto / ".gitignore").read_text().splitlines()
    assert ".codegraph/" in lines
    assert lines.count(".claude/settings.local.json") == 1  # already there: not duplicated


def test_work_project_ignores_go_to_exclude(aios, work):  # noqa: F811
    create(work, "plant", "prototyp", "praca")
    project = work / "plant"
    set_mode(project, "--update-block")
    exclude = (project / ".git" / "info" / "exclude").read_text().splitlines()
    assert {".claude/", ".mcp.json", ".codegraph/"} <= set(exclude)
    assert ".codegraph" not in (project / ".gitignore").read_text()
    local = (project / "CLAUDE.local.md").read_text()
    assert "tryb: produkcja" in local
    assert "audytorzy: [claude-fresh]" in local  # still no external auditor for work projects


def test_second_run_refuses_because_mode_changed(proto):
    set_mode(proto, "--update-block")
    code, _ = set_mode(proto)
    assert code == 2


def test_requires_block(tmp_path, capsys):
    code, _ = set_mode(tmp_path)
    assert code == 2
    assert "no `ai-os:` block" in capsys.readouterr().err


def test_codegraph_flag_enables_it(proto):
    _, runner = set_mode(proto, "--codegraph", "tak")
    assert (proto / ".mcp.json").is_file()
    assert runner.labels() == ["codegraph init"]


def test_codegraph_init_skipped_when_index_exists(proto):
    (proto / ".codegraph").mkdir()
    _, runner = set_mode(proto, "--codegraph", "tak")
    assert runner.calls == []
    assert (proto / ".mcp.json").is_file()


def test_codegraph_failure_is_reported_not_raised(proto, capsys):
    code, _ = set_mode(proto, "--codegraph", "tak", runner=FakeRunner(fail={"codegraph init"}))
    assert code == 0
    assert "codegraph: `codegraph init` failed" in capsys.readouterr().out


def test_dry_run_mentions_codegraph_only_when_asked(proto, capsys):
    set_mode(proto, "--dry-run")
    assert "codegraph: will enable" not in capsys.readouterr().out
    set_mode(proto, "--dry-run", "--codegraph", "tak")
    assert "codegraph: will enable" in capsys.readouterr().out


# --- settings merge -------------------------------------------------------------------------------


def test_merge_keeps_existing_and_adds_template_entries():
    existing = {
        "permissions": {"deny": ["Edit(/data/raw/**)", "Bash(git push)"]},
        "env": {"DISABLE_TELEMETRY": "0", "MY_VAR": "1"},
        "hooks": {"PreToolUse": [{"matcher": "Edit", "hooks": [{"type": "command", "command": "mine"}]}]},
    }  # fmt: skip
    merged = setmode.merge_settings(existing, TEMPLATE_SETTINGS)
    assert merged["permissions"]["deny"][:2] == existing["permissions"]["deny"]
    assert "Bash(gh *)" in merged["permissions"]["deny"]
    assert merged["env"]["DISABLE_TELEMETRY"] == "0"  # the project's own value wins
    assert merged["env"]["MY_VAR"] == "1"
    commands = [h["command"] for g in merged["hooks"]["PreToolUse"] for h in g["hooks"]]
    assert commands[0] == "mine"
    assert any("git_guard" in c for c in commands)
    assert {"PostToolUse", "Stop", "SessionStart"} <= set(merged["hooks"])


def test_merge_is_idempotent():
    once = setmode.merge_settings({}, TEMPLATE_SETTINGS)
    assert setmode.merge_settings(once, TEMPLATE_SETTINGS) == once


def test_existing_settings_json_becomes_merged_proposal(proto):
    (proto / ".claude").mkdir(exist_ok=True)
    original = '{"permissions": {"deny": ["Edit(/data/raw/**)"]}}\n'
    (proto / ".claude" / "settings.json").write_text(original)
    set_mode(proto)
    assert (proto / ".claude" / "settings.json").read_text() == original
    proposed = json.loads((proto / ".claude" / "settings.json.ai-os-proposed").read_text())
    assert "Edit(/data/raw/**)" in proposed["permissions"]["deny"]
    assert "Bash(git push)" in proposed["permissions"]["deny"]
    assert "SessionStart" in proposed["hooks"]


# --- refresh ----------------------------------------------------------------------------------------


def test_refresh_proposes_updated_hooks_and_leaves_originals(aios, work):  # noqa: F811
    create(work, "prod", "produkcja", "prywatny")
    project = work / "prod"
    hook = project / ".claude" / "hooks" / "git_guard.py"
    hook.write_text(hook.read_text() + "# local edit\n")
    edited = hook.read_text()
    code, runner = set_mode(project, "--refresh")
    assert code == 0
    assert hook.read_text() == edited
    assert (project / ".claude" / "hooks" / "git_guard.py.ai-os-proposed").is_file()
    assert not (project / ".claude" / "hooks" / "ruff_on_edit.py.ai-os-proposed").exists()
    assert runner.calls == []


def test_refresh_dry_run_reports_clean_project(aios, work, capsys):  # noqa: F811
    create(work, "prod", "produkcja", "prywatny")
    set_mode(work / "prod", "--refresh", "--dry-run")
    assert "nothing to do" in capsys.readouterr().out


def test_refresh_refuses_prototype(proto):
    assert set_mode(proto, "--refresh")[0] == 2


def test_plan_rejects_wrong_mode_directly(proto):
    with pytest.raises(ScaffoldError):
        setmode.plan_set_mode(proto, refresh=True)


# --- audit fixes ---------------------------------------------------------------------------------

import subprocess

from test_scaffold import git_status

WORK_BLOCK = (
    "```yaml\nai-os:\n  tryb: prototyp\n  prywatnosc: praca\n  audytorzy: [claude-fresh]\n```\n"
)
GIT = ["git", "-c", "user.name=t", "-c", "user.email=t@example.com"]


def init_repo(path):
    path.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q"], cwd=path, check=True)


def test_work_project_with_block_in_tracked_claude_md_is_refused(tmp_path, capsys):
    project = tmp_path / "plant"
    init_repo(project)
    (project / "CLAUDE.md").write_text(WORK_BLOCK)
    before = snapshot(project)
    code, _ = set_mode(project, "--update-block")
    assert code == 2
    assert "CLAUDE.local.md" in capsys.readouterr().err
    assert snapshot(project) == before  # nothing half-migrated


def test_outside_git_nothing_is_written_and_block_is_untouched(tmp_path, capsys):
    project = tmp_path / "nogit"
    project.mkdir()
    (project / "CLAUDE.local.md").write_text(WORK_BLOCK)
    before = snapshot(project)
    code, runner = set_mode(project, "--update-block")
    assert code == 2
    assert "not in a git repository" in capsys.readouterr().err
    assert snapshot(project) == before
    assert not (project / ".git").exists()
    assert runner.calls == []


def test_block_edit_is_the_last_planned_action(proto):
    assert setmode.plan_set_mode(proto, refresh=False)[-1].kind == "block"


def test_exclude_path_of_a_worktree_is_the_shared_one(tmp_path):
    main = tmp_path / "main"
    init_repo(main)
    subprocess.run([*GIT, "commit", "-q", "--allow-empty", "-m", "i"], cwd=main, check=True)
    subprocess.run(["git", "worktree", "add", "-q", str(tmp_path / "wt")], cwd=main, check=True)
    worktree = tmp_path / "wt"
    assert (worktree / ".git").is_file()  # a file, not a directory
    (worktree / "CLAUDE.local.md").write_text(WORK_BLOCK)
    assert setmode.git_exclude_path(worktree) == (main / ".git" / "info" / "exclude").resolve()
    assert set_mode(worktree, "--update-block")[0] == 0
    assert ".claude/" in (main / ".git" / "info" / "exclude").read_text()
    assert "tryb: produkcja" in (worktree / "CLAUDE.local.md").read_text()


def test_subdirectory_of_a_larger_repo_uses_the_repo_exclude(tmp_path):
    root = tmp_path / "monorepo"
    init_repo(root)
    service = root / "svc"
    service.mkdir()
    (service / "CLAUDE.local.md").write_text(WORK_BLOCK)
    assert set_mode(service, "--update-block")[0] == 0
    assert ".claude/" in (root / ".git" / "info" / "exclude").read_text()
    assert not (service / ".git").exists()


def test_invalid_settings_json_is_a_clean_error(proto, capsys):
    (proto / ".claude").mkdir(exist_ok=True)
    (proto / ".claude" / "settings.json").write_text("{bad")
    assert set_mode(proto)[0] == 2
    assert "is not valid JSON" in capsys.readouterr().err


def test_merge_tolerates_hooks_without_a_command_field():
    existing = {"hooks": {"PreToolUse": [{"hooks": [{"type": "prompt", "prompt": "check"}]}]}}
    merged = setmode.merge_settings(existing, TEMPLATE_SETTINGS)
    assert merged["hooks"]["PreToolUse"][0] == existing["hooks"]["PreToolUse"][0]
    assert len(merged["hooks"]["PreToolUse"]) == 2


def test_work_project_without_attribution_setting_gets_a_proposal(tmp_path):
    project = tmp_path / "plant"
    init_repo(project)
    (project / "CLAUDE.local.md").write_text(WORK_BLOCK)
    (project / ".claude").mkdir()
    original = '{"autoMemoryDirectory": "~/ai-os/projects/plant/memory"}\n'
    (project / ".claude" / "settings.local.json").write_text(original)
    set_mode(project)
    assert (project / ".claude" / "settings.local.json").read_text() == original
    proposed = json.loads((project / ".claude" / "settings.local.json.ai-os-proposed").read_text())
    assert proposed["attribution"]["commit"] == ""
    assert proposed["autoMemoryDirectory"].endswith("plant/memory")  # existing keys kept


def test_work_project_that_already_has_attribution_setting_is_left_alone(aios, work):  # noqa: F811
    create(work, "plant", "prototyp", "praca")
    project = work / "plant"
    set_mode(project, "--update-block")
    assert not (project / ".claude" / "settings.local.json.ai-os-proposed").exists()


def test_private_project_gets_no_attribution_action(proto):
    set_mode(proto)
    assert not (proto / ".claude" / "settings.local.json.ai-os-proposed").exists()


@pytest.mark.parametrize("privacy", ["prywatny", "praca"])
def test_proposal_files_never_show_up_in_git(aios, work, privacy):  # noqa: F811
    create(work, "proj", "prototyp", privacy)
    project = work / "proj"
    (project / ".pre-commit-config.yaml").write_text("repos: []\n")
    set_mode(project)
    assert (project / ".pre-commit-config.yaml.ai-os-proposed").is_file()
    assert "ai-os-proposed" not in git_status(project)


def test_update_block_edits_only_inside_the_block(proto):
    """A `tryb:` line outside the block (an example above it) must stay as it is (audit #2)."""
    claude = proto / "CLAUDE.md"
    example = "Settings example:\n\n    tryb: prototyp\n    audytorzy: [claude-fresh]\n\n"
    claude.write_text(example + claude.read_text())
    set_mode(proto, "--update-block")
    text = claude.read_text()
    assert text.startswith(example)
    info = setmode.read_block(proto)
    assert info is not None and info.mode == "produkcja"


def test_update_block_switches_every_agreeing_block(proto):
    """Two agreeing blocks (CLAUDE.md and CLAUDE.local.md) must not end up disagreeing."""
    local = proto / "CLAUDE.local.md"
    local.write_text("ai-os:\n  tryb: prototyp\n  prywatnosc: prywatny\n  audytorzy: [claude-fresh]\n")
    set_mode(proto, "--update-block")
    info = setmode.read_block(proto)
    assert info is not None and info.mode == "produkcja"
    assert "audytorzy: [claude-fresh, secondary]" in local.read_text()
    assert "@~/ai-os/standards/production.md" not in local.read_text()  # import once, CLAUDE.md


def test_rerun_keeps_a_proposal_edited_by_hand(proto, capsys):
    """A second set-mode must not overwrite a merged-by-hand `*.ai-os-proposed` (audit #12)."""
    set_mode(proto)
    proposal = proto / "pyproject.toml.ai-os-proposed"
    proposal.write_text("# my half-merged notes\n")
    capsys.readouterr()
    code, _ = set_mode(proto)
    assert code == 0
    assert proposal.read_text() == "# my half-merged notes\n"
    assert "keep: pyproject.toml" in capsys.readouterr().out
