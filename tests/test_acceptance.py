"""Acceptance tests (Q12a): a project scaffolded from the production template enforces the standard.

They use the real `uv`, `pre-commit`, `git` and `codegraph` (network for `uv sync` on a cold cache).
Run with:  uv run --no-project --with pytest --with ruff python -m pytest tests --run-slow
"""

import json
import os
import shutil
import subprocess

import pytest
import scaffold
from test_template_hooks import branches

pytestmark = pytest.mark.slow
GIT = ["git", "-c", "user.name=t", "-c", "user.email=t@example.com"]


def sh(command, cwd, timeout=600, **extra_env):
    env = {k: v for k, v in os.environ.items() if k != "VIRTUAL_ENV"}
    env.update(extra_env)
    return subprocess.run(
        command,
        cwd=cwd,
        capture_output=True,
        text=True,
        timeout=timeout,
        env=env,
        check=False,
    )


def commit(project, message="change"):
    sh(["git", "add", "-A"], project)
    return sh([*GIT, "commit", "-m", message], project)


@pytest.fixture
def make_project(tmp_path, monkeypatch, capsys):
    root = tmp_path / "ai-os"
    root.mkdir()
    monkeypatch.setenv("AI_OS_ROOT", str(root))

    def build(name="acc-demo", privacy="prywatny", mode="produkcja", codegraph=False):
        argv = ["new", str(tmp_path / name), "--mode", mode, "--privacy", privacy]
        argv += ["--codegraph", "tak" if codegraph else "nie"]
        assert scaffold.main(argv) == 0
        out = capsys.readouterr().out
        assert "Warnings" not in out, out  # real uv/pre-commit/codegraph all worked
        return tmp_path / name

    return build


def test_first_commit_passes_all_gates(make_project):
    project = make_project(codegraph=True)
    assert (project / ".venv" / "bin" / "ruff").is_file()
    assert (project / "uv.lock").is_file()
    assert (project / ".codegraph").is_dir()
    assert (project / ".git" / "hooks" / "pre-commit").is_file()
    run = commit(project, "init")
    assert run.returncode == 0, run.stdout + run.stderr
    assert "pytest (fast tests, coverage >= 80%)" in run.stdout + run.stderr


def test_complexity_over_10_is_rejected_by_commit_and_by_edit_hook(make_project):
    project = make_project()
    module = project / "src" / "acc_demo" / "complex_mod.py"
    module.write_text(branches(10))  # McCabe 11
    run = commit(project)
    assert run.returncode != 0
    assert "complex-structure" in run.stdout + run.stderr
    assert "11 > 10" in run.stdout + run.stderr
    payload = json.dumps({"session_id": "s", "tool_input": {"file_path": str(module)}})
    hook = project / ".claude" / "hooks" / "ruff_on_edit.py"
    edit = subprocess.run(
        ["python3", str(hook)], input=payload, capture_output=True, text=True, check=False,
        env={**os.environ, "CLAUDE_PROJECT_DIR": str(project)},
    )  # fmt: skip
    assert edit.returncode == 2
    assert "C901" in edit.stderr


def test_complexity_exactly_10_is_accepted(make_project):
    project = make_project()
    (project / "src" / "acc_demo" / "ok_mod.py").write_text(branches(9))
    (project / "tests" / "test_ok.py").write_text(
        "from acc_demo.ok_mod import f\n\n\ndef test_f():\n"
        "    assert f({}) == 0\n"
        '    assert f({f"k{i}": 1 for i in range(9)}) == 8\n'
    )
    run = commit(project)
    assert run.returncode == 0, run.stdout + run.stderr


def test_coverage_below_80_fails_commit_and_plain_pytest(make_project):
    project = make_project()
    functions = "".join(f"def f{i}() -> int:\n    return {i}\n\n\n" for i in range(20))
    (project / "src" / "acc_demo" / "untested.py").write_text(functions.rstrip("\n") + "\n")
    run = commit(project)
    assert run.returncode != 0
    assert "Required test coverage of 80.0% not reached" in run.stdout + run.stderr
    plain = sh(["uv", "run", "--frozen", "pytest", "--cov", "-q"], project)
    assert plain.returncode != 0  # fail_under lives in pyproject.toml, not only in pre-commit


def test_code_covered_only_by_slow_tests_needs_the_full_run(make_project):
    project = make_project()
    functions = "".join(f"def f{i}() -> int:\n    return {i}\n\n\n" for i in range(20))
    (project / "src" / "acc_demo" / "heavy.py").write_text(functions.rstrip("\n") + "\n")
    (project / "tests" / "test_heavy_slow.py").write_text(
        "import pytest\n\nfrom acc_demo import heavy\n\n\n@pytest.mark.slow\n"
        "def test_all():\n    assert sum(getattr(heavy, f'f{i}')() for i in range(20)) == 190\n"
    )
    assert commit(project).returncode != 0  # fast run: slow test skipped, coverage 50%
    full = sh(["uv", "run", "--frozen", "pytest", "--cov", "-q"], project)
    assert full.returncode == 0, full.stdout + full.stderr
    assert "100.00%" in full.stdout


def test_stop_hook_blocks_on_failing_fast_test(make_project):
    project = make_project()
    assert commit(project, "init").returncode == 0
    (project / "tests" / "test_red.py").write_text("def test_red():\n    assert False\n")
    hook = project / ".claude" / "hooks" / "stop_tests.py"
    run = subprocess.run(
        ["python3", str(hook)], input="{}", capture_output=True, text=True, check=False,
        env={**os.environ, "CLAUDE_PROJECT_DIR": str(project)},
    )  # fmt: skip
    assert run.returncode == 2
    assert "test_red" in run.stderr


def test_session_start_rebuilds_a_missing_codegraph_index(make_project):
    project = make_project(codegraph=True)
    shutil.rmtree(project / ".codegraph")
    hook = project / ".claude" / "hooks" / "session_start.py"
    run = subprocess.run(
        ["python3", str(hook)], input="{}", capture_output=True, text=True, check=False,
        env={**os.environ, "CLAUDE_PROJECT_DIR": str(project)},
    )  # fmt: skip
    assert run.returncode == 0
    context = json.loads(run.stdout)["hookSpecificOutput"]["additionalContext"]
    assert "Built the codegraph index" in context
    assert (project / ".codegraph").is_dir()
    status = sh(["codegraph", "status"], project)
    assert "Files:" in status.stdout


def test_work_project_commits_without_any_claude_file(make_project):
    project = make_project("plant-x", privacy="praca", codegraph=True)
    run = commit(project, "init")
    assert run.returncode == 0, run.stdout + run.stderr
    tracked = sh(["git", "ls-files"], project).stdout.split()
    assert "pyproject.toml" in tracked
    assert ".pre-commit-config.yaml" in tracked
    leaked = [
        f for f in tracked if f.startswith((".claude", ".mcp", ".codegraph")) or "CLAUDE" in f
    ]
    assert leaked == []


def test_prototype_to_production_with_real_tools(make_project, capsys):
    project = make_project("sketch", mode="prototyp")
    argv = ["set-mode", str(project), "--update-block", "--codegraph", "tak"]
    assert scaffold.main(argv) == 0
    out = capsys.readouterr().out
    assert "codegraph: .codegraph/ index" in out
    assert (project / ".mcp.json").is_file()
    assert "tryb: produkcja" in (project / "CLAUDE.md").read_text()
    assert (project / ".claude" / "hooks" / "stop_tests.py").is_file()
    assert (project / "pyproject.toml.ai-os-proposed").is_file()
    assert "Applied" in out


def test_production_without_codegraph_has_no_mcp_json_and_hook_stays_silent(make_project):
    project = make_project()  # default: codegraph = nie
    assert not (project / ".mcp.json").exists()
    assert not (project / ".codegraph").exists()
    hook = project / ".claude" / "hooks" / "session_start.py"
    run = subprocess.run(
        ["python3", str(hook)], input="{}", capture_output=True, text=True, check=False,
        env={**os.environ, "CLAUDE_PROJECT_DIR": str(project)},
    )  # fmt: skip
    assert (run.returncode, run.stdout.strip()) == (0, "")
    assert not (project / ".codegraph").exists()


@pytest.mark.skipif(shutil.which("gitleaks") is None, reason="gitleaks not installed")
def test_a_staged_secret_blocks_the_commit(make_project):
    project = make_project()
    assert commit(project, "init").returncode == 0
    token = (
        "ghp_" + "aB3dE6gH9jK2mN5pQ8sT1vW4yZ7cF0hJ3lO6"
    )  # split: not a literal secret in the repo
    (project / "leak.txt").write_text(f"token = {token}\n")
    blocked = commit(project, "add leak")
    assert blocked.returncode != 0
    assert "gitleaks" in blocked.stdout + blocked.stderr
    assert token not in blocked.stdout + blocked.stderr  # --redact
    (project / "leak.txt").unlink()
    (project / "notes.txt").write_text("nothing secret here\n")
    assert commit(project, "clean").returncode == 0


@pytest.mark.skipif(shutil.which("pip-audit") is None, reason="pip-audit not installed")
def test_a_vulnerable_locked_dependency_blocks_the_commit(make_project):
    project = make_project()
    assert commit(project, "init").returncode == 0  # an empty dependency list passes
    pyproject = project / "pyproject.toml"
    old, new = "dependencies = []", 'dependencies = ["urllib3==1.24.2"]'  # known CVEs, wheels exist
    pyproject.write_text(pyproject.read_text().replace(old, new))
    assert sh(["uv", "lock"], project).returncode == 0
    blocked = commit(project, "vulnerable dependency")
    assert blocked.returncode != 0
    output = blocked.stdout + blocked.stderr
    assert "pip-audit" in output
    assert "urllib3" in output
