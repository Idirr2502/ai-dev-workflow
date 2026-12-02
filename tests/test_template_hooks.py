"""Tests for the production template's Claude Code hooks (templates/production/.claude/hooks)."""

import io
import json
import subprocess

import git_guard
import hook_common
import pytest
import ruff_on_edit
import stop_tests


def branches(count: int) -> str:
    """A function with `count` independent ifs (McCabe complexity count + 1), one return."""
    body = "".join(f'    if x.get("k{i}"):\n        result = {i}\n' for i in range(count))
    return "def f(x: dict) -> int:\n    result = 0\n" + body + "    return result\n"


COMPLEX_FUNCTION = branches(10)  # complexity 11 > 10
SIMPLE_FUNCTION = "def f(x: int) -> int:\n    return x + 1\n"


def run_main(module, payload, monkeypatch, capsys):
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(payload)))
    code = module.main()
    captured = capsys.readouterr()
    return code, captured.out.strip(), captured.err.strip()


# --- hook_common ---------------------------------------------------------------------------


def test_warn_once_true_then_false():
    assert hook_common.warn_once("s1", "k") is True
    assert hook_common.warn_once("s1", "k") is False
    assert hook_common.warn_once("s2", "k") is True  # other session
    assert hook_common.warn_once("s1", "other") is True  # other key


def test_warn_once_without_session_always_warns():
    assert hook_common.warn_once("", "k") is True
    assert hook_common.warn_once("", "k") is True


def test_additional_context_shape():
    data = json.loads(hook_common.additional_context("PostToolUse", "zażółć"))
    assert data == {
        "hookSpecificOutput": {
            "hookEventName": "PostToolUse",
            "additionalContext": "zażółć",
        }
    }


# --- git_guard -----------------------------------------------------------------------------


@pytest.mark.parametrize(
    "command",
    [
        "git push",
        "git -C . push origin main",
        "git status && git push",
        'bash -c "git push"',
        "echo $(git push)",
        "gh pr list",
        "git remote add origin git@example.com:x/y.git",
        "git remote set-url origin x",
        "git subtree push --prefix=a b c",
        "git add -A\ngit push origin main",  # multi-line script
        'bash -lc "git push"',  # shell flag clusters
        'bash -e -c "git push"',
        "bash -o pipefail -c 'git push'",  # options with a value before -c (audit 2026-12-02 #4)
        "bash --norc -c 'git push'",
        "bash -O extglob -c 'git push'",
        "sh -c -e 'git push'",
        "git --config-env alias.p=P p",
        "git --config-env=alias.p=P p",
        "git -c alias.p=push p",  # inline alias
        "git config remote.origin.url git@example.com:x/y.git",
        "git config remote.origin.pushurl x",
        "git config url.git@example.com:.insteadOf https://example.com/",
        'git push "origin',  # unbalanced quote: unparseable, git involved -> fail closed
        "gh pr 'list",
    ],
)
def test_git_guard_blocks(command):
    assert git_guard.find_violation(command) is not None


@pytest.mark.parametrize(
    "command",
    [
        "git status",
        'git commit -m "push the button"',
        "git remote -v",
        "uv run pytest",
        "ls",
        "bash -o pipefail -c 'git status'",
        "bash scripts/build.sh --push-images",
        "git --config-env core.editor=EDITOR status",
        'echo "unterminated',  # unparseable but no git/gh: fail-closed is scoped to git/gh
    ],
)
def test_git_guard_allows(command):
    assert git_guard.find_violation(command) is None


def test_git_guard_main_blocks_with_neutral_message(monkeypatch, capsys):
    payload = {"tool_name": "Bash", "tool_input": {"command": "git -C . push"}}
    code, _, err = run_main(git_guard, payload, monkeypatch, capsys)
    assert code == 2
    assert "explicit consent" in err
    assert "prywatny" not in err  # neutral wording: also valid for work repos


def test_git_guard_main_ignores_other_tools(monkeypatch, capsys):
    payload = {"tool_name": "Read", "tool_input": {"command": "git push"}}
    assert run_main(git_guard, payload, monkeypatch, capsys)[0] == 0


# --- ruff_on_edit ----------------------------------------------------------------------------


def edit_payload(path, session="s1"):
    return {"session_id": session, "tool_input": {"file_path": str(path)}}


def test_ruff_on_edit_clean_file_is_silent(project, venv, monkeypatch, capsys):
    target = project / "src" / "demo" / "mod.py"
    target.write_text(SIMPLE_FUNCTION)
    assert run_main(ruff_on_edit, edit_payload(target), monkeypatch, capsys) == (
        0,
        "",
        "",
    )


def test_ruff_on_edit_rejects_complexity_over_10(project, venv, monkeypatch, capsys):
    target = project / "src" / "demo" / "mod.py"
    target.write_text(COMPLEX_FUNCTION)
    code, _, err = run_main(ruff_on_edit, edit_payload(target), monkeypatch, capsys)
    assert code == 2
    assert "C901 complex-structure" in err


def test_ruff_on_edit_complexity_exactly_10_passes(project, venv, monkeypatch, capsys):
    target = project / "src" / "demo" / "mod.py"
    target.write_text(branches(9))  # complexity exactly 10
    assert run_main(ruff_on_edit, edit_payload(target), monkeypatch, capsys)[0] == 0


def test_ruff_on_edit_long_file_gets_non_blocking_note(project, venv, monkeypatch, capsys):
    target = project / "src" / "demo" / "big.py"
    target.write_text("X = 1\n" * 401)
    code, out, err = run_main(ruff_on_edit, edit_payload(target), monkeypatch, capsys)
    assert (code, err) == (0, "")
    context = json.loads(out)["hookSpecificOutput"]["additionalContext"]
    assert "401 lines" in context
    assert "split" in context


def test_ruff_on_edit_long_file_with_error_reports_both(project, venv, monkeypatch, capsys):
    target = project / "src" / "demo" / "big.py"
    target.write_text(COMPLEX_FUNCTION + "X = 1\n" * 400)
    code, _, err = run_main(ruff_on_edit, edit_payload(target), monkeypatch, capsys)
    assert code == 2
    assert "C901" in err
    assert "lines" in err


def test_ruff_on_edit_without_venv_warns_once_per_session(project, monkeypatch, capsys):
    target = project / "src" / "demo" / "mod.py"
    target.write_text(SIMPLE_FUNCTION)
    first = run_main(ruff_on_edit, edit_payload(target), monkeypatch, capsys)
    assert first[0] == 0
    assert "uv sync" in json.loads(first[1])["hookSpecificOutput"]["additionalContext"]
    assert run_main(ruff_on_edit, edit_payload(target), monkeypatch, capsys) == (
        0,
        "",
        "",
    )
    other = run_main(ruff_on_edit, edit_payload(target, session="s2"), monkeypatch, capsys)
    assert "uv sync" in other[1]


def test_ruff_on_edit_ignores_non_python_and_foreign_files(
    project, venv, monkeypatch, capsys, tmp_path
):
    notes = project / "notes.md"
    notes.write_text("# x\n")
    foreign = tmp_path / "elsewhere.py"
    foreign.write_text(COMPLEX_FUNCTION)
    assert run_main(ruff_on_edit, edit_payload(notes), monkeypatch, capsys)[0] == 0
    assert run_main(ruff_on_edit, edit_payload(foreign), monkeypatch, capsys)[0] == 0


def test_ruff_on_edit_autofixes_import_order(project, venv, monkeypatch, capsys):
    target = project / "src" / "demo" / "mod.py"
    target.write_text("import sys\nimport os\n\nprint(os.name, sys.argv)\n")
    assert run_main(ruff_on_edit, edit_payload(target), monkeypatch, capsys)[0] == 0
    assert target.read_text().startswith("import os\nimport sys\n")


# --- stop_tests --------------------------------------------------------------------------------


def git(project, *args):
    subprocess.run(["git", "-C", str(project), *args], check=True, capture_output=True)


@pytest.fixture
def repo(project, venv):
    git(project, "init", "-q")
    git(project, "config", "user.email", "t@example.com")
    git(project, "config", "user.name", "t")
    (project / ".gitignore").write_text(".venv/\n")
    (project / "tests" / "__init__.py").write_text("")
    git(project, "add", "-A")
    git(project, "commit", "-q", "-m", "init")
    return project


def test_decide_passed_and_failed():
    assert stop_tests.decide(True, "", False).exit_code == 0
    blocked = stop_tests.decide(False, "boom", False)
    assert blocked.exit_code == 2
    assert "boom" in blocked.stderr
    reported = stop_tests.decide(False, "boom", True)
    assert reported.exit_code == 0
    assert "systemMessage" in json.loads(reported.stdout)


def test_stop_tests_without_tests_dir_is_silent(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("CLAUDE_PROJECT_DIR", str(tmp_path))
    assert run_main(stop_tests, {}, monkeypatch, capsys) == (0, "", "")


def test_stop_tests_without_venv_warns_once(project, monkeypatch, capsys):
    first = run_main(stop_tests, {"session_id": "s1"}, monkeypatch, capsys)
    assert first[0] == 0
    assert "uv sync" in json.loads(first[1])["systemMessage"]
    assert run_main(stop_tests, {"session_id": "s1"}, monkeypatch, capsys) == (
        0,
        "",
        "",
    )


def test_stop_tests_blocks_once_on_red_then_reports(repo, monkeypatch, capsys):
    (repo / "tests" / "test_red.py").write_text("def test_red():\n    assert False\n")
    code, _, err = run_main(stop_tests, {}, monkeypatch, capsys)
    assert code == 2
    assert "test_red" in err
    code, out, _ = run_main(stop_tests, {"stop_hook_active": True}, monkeypatch, capsys)
    assert code == 0
    assert "still fail" in json.loads(out)["systemMessage"]


def test_stop_tests_skips_slow_marked_tests(repo, monkeypatch, capsys):
    (repo / "tests" / "test_slow.py").write_text(
        "import pytest\n\n\n@pytest.mark.slow\ndef test_slow():\n    assert False\n"
    )
    assert run_main(stop_tests, {}, monkeypatch, capsys)[0] == 0


def test_stop_tests_skips_run_when_nothing_changed(repo, monkeypatch, capsys):
    # Clean tree: even a failing committed test is not re-run (the commit hook covered it).
    (repo / "tests" / "test_red.py").write_text("def test_red():\n    assert False\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "red")
    assert run_main(stop_tests, {}, monkeypatch, capsys) == (0, "", "")


def test_stop_tests_skips_after_green_run_until_file_changes(repo, monkeypatch, capsys):
    test_file = repo / "tests" / "test_green.py"
    test_file.write_text("def test_green():\n    assert True\n")
    assert run_main(stop_tests, {}, monkeypatch, capsys)[0] == 0
    files = stop_tests.changed_python_files(repo)
    assert stop_tests.nothing_changed(repo, files) is True
    test_file.write_text("def test_green():\n    assert False\n")
    assert stop_tests.nothing_changed(repo, stop_tests.changed_python_files(repo)) is False
    assert run_main(stop_tests, {}, monkeypatch, capsys)[0] == 2


def test_stop_tests_rerun_when_the_commit_under_a_dirty_file_changes(repo, monkeypatch, capsys):
    """Same dirty file, new HEAD (branch switch, commit): the green result is stale (audit #11)."""
    (repo / "tests" / "test_green.py").write_text("def test_green():\n    assert True\n")
    assert run_main(stop_tests, {}, monkeypatch, capsys)[0] == 0
    (repo / "src_other.txt").write_text("x\n")
    git(repo, "add", "src_other.txt")
    git(repo, "commit", "-q", "-m", "other")
    assert stop_tests.nothing_changed(repo, stop_tests.changed_python_files(repo)) is False


def test_changed_python_files_none_outside_git(tmp_path):
    assert stop_tests.changed_python_files(tmp_path) is None
    assert stop_tests.nothing_changed(tmp_path, None) is False


def test_stop_tests_rerun_when_pyproject_changes(repo, monkeypatch, capsys):
    (repo / "tests" / "test_green.py").write_text("def test_green():\n    assert True\n")
    assert run_main(stop_tests, {}, monkeypatch, capsys)[0] == 0
    assert stop_tests.nothing_changed(repo, stop_tests.changed_python_files(repo)) is True
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", "green")
    pyproject = repo / "pyproject.toml"
    pyproject.write_text(pyproject.read_text() + "\n# changed pytest config\n")
    files = stop_tests.changed_python_files(repo)
    assert pyproject in files
    assert stop_tests.nothing_changed(repo, files) is False


def test_stop_tests_sees_a_change_that_is_only_staged(repo, monkeypatch, capsys):
    (repo / "tests" / "test_red.py").write_text("def test_red():\n    assert False\n")
    git(repo, "add", "-A")  # staged, not committed: pre-commit has not run yet
    assert stop_tests.changed_python_files(repo) == [repo / "tests" / "test_red.py"]
    assert run_main(stop_tests, {}, monkeypatch, capsys)[0] == 2


def test_stop_tests_handles_non_ascii_file_names(repo):
    (repo / "tests" / "test_zażółć.py").write_text("def test_ok():\n    assert True\n")
    assert stop_tests.changed_python_files(repo) == [repo / "tests" / "test_zażółć.py"]
