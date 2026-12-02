"""Tests for scripts/scaffold.py `new` and the helper modules (project_name, blockinfo)."""

import ast
import datetime
import json
import subprocess
import tomllib
from pathlib import Path

import pytest
import scaffold
from blockinfo import auditors, read_block
from project_name import project_name
from scaffold_common import ScaffoldError, append_lines


class FakeRunner:
    """Records environment commands; `fail` holds the first two words of commands to fail."""

    def __init__(self, fail=()):
        self.calls: list[list[str]] = []
        self.fail = set(fail)

    def __call__(self, command, cwd, timeout):
        self.calls.append(command)
        if " ".join(command[:2]) in self.fail:
            return False, "boom"
        if command[0] == "codegraph":
            (cwd / ".codegraph").mkdir()
        return True, ""

    def labels(self):
        return [" ".join(c[:2]) for c in self.calls]


@pytest.fixture
def aios(tmp_path, monkeypatch):
    root = tmp_path / "ai-os"
    root.mkdir()
    monkeypatch.setenv("AI_OS_ROOT", str(root))
    return root


@pytest.fixture
def work(tmp_path):
    directory = tmp_path / "work"
    directory.mkdir()
    return directory


def create(work, name, mode, privacy, *extra, runner=None):
    runner = runner or FakeRunner()
    code = scaffold.main(
        ["new", str(work / name), "--mode", mode, "--privacy", privacy, *extra], runner
    )
    return code, runner


def git_status(project: Path) -> str:
    run = subprocess.run(
        ["git", "-C", str(project), "status", "--porcelain", "-uall"],
        capture_output=True, text=True, check=True,
    )  # fmt: skip
    return run.stdout


# --- new: production / private ---------------------------------------------------------------


def test_new_production_private(aios, work, capsys):
    code, runner = create(work, "demo-app", "produkcja", "prywatny")
    project = work / "demo-app"
    assert code == 0
    assert "Created" in capsys.readouterr().out
    assert (project / "src" / "demo_app" / "__init__.py").is_file()
    assert (project / ".claude" / "hooks" / "ruff_on_edit.py").is_file()
    block = read_block(project)
    assert (block.mode, block.privacy, block.file.name) == (
        "produkcja",
        "prywatny",
        "CLAUDE.md",
    )
    assert "audytorzy: [claude-fresh, secondary]" in (project / "CLAUDE.md").read_text()
    assert runner.labels() == ["uv lock", "uv sync", "uv run"]  # codegraph is opt-in
    assert not (project / ".mcp.json").exists()
    gitignore = (project / ".gitignore").read_text()
    assert ".codegraph/" in gitignore
    assert ".claude/settings.local.json" in gitignore
    assert (project / ".git").is_dir()


def test_new_renders_valid_files_without_placeholders(aios, work):
    create(work, "demo-app", "produkcja", "prywatny")
    project = work / "demo-app"
    for path in project.rglob("*"):
        if path.is_file() and ".git" not in path.parts:
            assert "{{" not in path.read_text(), path
            if path.suffix == ".py":
                ast.parse(path.read_text())
    config = tomllib.loads((project / "pyproject.toml").read_text())
    assert config["project"]["name"] == "demo-app"
    assert config["tool"]["hatch"]["build"]["targets"]["wheel"]["packages"] == ["src/demo_app"]
    json.loads((project / ".claude" / "settings.json").read_text())


def test_new_writes_memory_pointer_and_ai_os_notes(aios, work):
    create(work, "demo-app", "produkcja", "prywatny")
    project = work / "demo-app"
    pointer = json.loads((project / ".claude" / "settings.local.json").read_text())
    assert pointer["autoMemoryDirectory"].endswith("projects/demo-app/memory")
    assert project_name(project) == "demo-app"
    readme = (aios / "projects" / "demo-app" / "README.md").read_text()
    assert readme.startswith("---\nprojekt: demo-app\ntyp: projekt\n")
    assert "prywatnosc: prywatny" in readme
    assert (aios / "projects" / "demo-app" / "memory").is_dir()


# --- new: work project (assistant config stays local) ---------------------------------------


def test_new_work_project_keeps_claude_files_out_of_git(aios, work):
    code, runner = create(work, "plant-x", "produkcja", "praca")
    project = work / "plant-x"
    assert code == 0
    assert not (project / "CLAUDE.md").exists()
    local = (project / "CLAUDE.local.md").read_text()
    assert "prywatnosc: praca" in local
    assert "audytorzy: [claude-fresh]" in local
    assert "@~/ai-os/standards/production.md" in local
    exclude = (project / ".git" / "info" / "exclude").read_text().splitlines()
    assert {"CLAUDE.local.md", ".claude/", ".mcp.json", ".codegraph/"} <= set(exclude)
    assert ".codegraph" not in (project / ".gitignore").read_text()
    (project / ".codegraph").mkdir(exist_ok=True)
    status = git_status(project)
    for hidden in ("CLAUDE.local.md", ".claude", ".mcp.json", ".codegraph"):
        assert hidden not in status
    assert "pyproject.toml" in status  # quality files are ordinary engineering: committed
    assert "prywatnosc: praca" in (aios / "projects" / "plant-x" / "README.md").read_text()
    assert "codegraph init" not in runner.labels()


def test_no_ai_traces_flag_on_private_project(aios, work):
    create(work, "shop", "produkcja", "prywatny", "--no-ai-traces")
    project = work / "shop"
    assert (project / "CLAUDE.local.md").is_file()
    assert not (project / "CLAUDE.md").exists()
    assert "CLAUDE.local.md" in (project / ".git" / "info" / "exclude").read_text()
    assert read_block(project).privacy == "prywatny"


# --- new: codegraph is opt-in -------------------------------------------------------------------


def test_new_with_codegraph_enables_it(aios, work):
    code, runner = create(work, "demo-app", "produkcja", "prywatny", "--codegraph", "tak")
    project = work / "demo-app"
    assert code == 0
    assert json.loads((project / ".mcp.json").read_text())["mcpServers"]["codegraph"]
    assert runner.labels()[-1] == "codegraph init"
    assert ".codegraph/" in (project / ".gitignore").read_text()


def test_new_work_project_with_codegraph_keeps_mcp_json_out_of_git(aios, work):
    create(work, "plant-x", "produkcja", "praca", "--codegraph", "tak")
    project = work / "plant-x"
    assert (project / ".mcp.json").is_file()
    assert ".mcp.json" not in git_status(project)
    assert ".mcp.json" in (project / ".git" / "info" / "exclude").read_text().splitlines()


def test_codegraph_failure_is_a_warning(aios, work, capsys):
    runner = FakeRunner(fail={"codegraph init"})
    code, _ = create(work, "demo-app", "produkcja", "prywatny", "--codegraph", "tak", runner=runner)
    assert code == 0
    assert "codegraph: `codegraph init` failed" in capsys.readouterr().out


def test_failed_bootstrap_does_not_promise_active_commit_gates(aios, work, capsys):
    """A warning plus "the first commit will run pre-commit" contradicted each other (#19)."""
    runner = FakeRunner(fail={"uv run"})
    code, _ = create(work, "demo-app", "produkcja", "prywatny", runner=runner)
    out = capsys.readouterr().out
    assert code == 0 and "pre-commit install failed" in out
    assert "the first commit will run pre-commit" not in out
    assert "commit gates are inactive" in out


def test_new_prototype_can_also_enable_codegraph(aios, work):
    create(work, "sketch", "prototyp", "prywatny", "--codegraph", "tak")
    assert (work / "sketch" / ".mcp.json").is_file()


# --- new: prototype --------------------------------------------------------------------------------


def test_new_prototype_is_light(aios, work):
    code, runner = create(work, "sketch", "prototyp", "prywatny")
    project = work / "sketch"
    assert code == 0
    assert runner.calls == []  # no uv, pre-commit or codegraph
    assert not (project / ".claude" / "hooks").exists()
    assert not (project / ".pre-commit-config.yaml").exists()
    assert not (project / ".mcp.json").exists()
    config = tomllib.loads((project / "pyproject.toml").read_text())
    assert config["tool"]["ruff"]["lint"]["select"] == ["E", "F", "I", "B"]
    assert "audytorzy: [claude-fresh]" in (project / "CLAUDE.md").read_text()
    assert ".codegraph/" not in (project / ".gitignore").read_text()
    assert ".claude/settings.local.json" in (project / ".gitignore").read_text()


# --- new: failures and refusals ------------------------------------------------------------------


def test_environment_failure_becomes_warning_not_abort(aios, work, capsys):
    runner = FakeRunner(fail={"uv lock"})
    code, _ = create(work, "demo-app", "produkcja", "prywatny", runner=runner)
    out = capsys.readouterr().out
    assert code == 0
    assert "uv lock failed" in out
    assert runner.labels() == ["uv lock"]  # the chain stops at the first failure


def test_refuses_non_empty_directory(aios, work, capsys):
    (work / "taken").mkdir()
    (work / "taken" / "file.txt").write_text("x")
    code, _ = create(work, "taken", "prototyp", "prywatny")
    assert code == 2
    assert "is not empty" in capsys.readouterr().err
    assert (work / "taken" / "file.txt").read_text() == "x"
    assert not (aios / "projects").exists()


def test_accepts_existing_empty_directory(aios, work):
    (work / "empty").mkdir()
    assert create(work, "empty", "prototyp", "prywatny")[0] == 0


@pytest.mark.parametrize("name", ["Bad_Name", "1abc", "has space", "class"])
def test_refuses_invalid_names(aios, work, name, capsys):
    assert create(work, name, "prototyp", "prywatny")[0] == 2
    assert "Error" in capsys.readouterr().err


def test_refuses_name_already_in_ai_os(aios, work, capsys):
    (aios / "projects" / "demo-app").mkdir(parents=True)
    assert create(work, "demo-app", "prototyp", "prywatny")[0] == 2
    assert "already exists in ai-os" in capsys.readouterr().err
    assert not (work / "demo-app").exists()


def test_warns_about_windows_drive():
    options = scaffold.Options(
        Path("/mnt/d/x/demo"), "produkcja", "prywatny", False, Path("/nonexistent-ai-os"),
        datetime.date(2026, 11, 24),
    )  # fmt: skip
    assert any("/mnt/" in warning for warning in scaffold.validate(options))


# --- helpers --------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("mode", "privacy", "expected"),
    [
        ("prototyp", "prywatny", ["claude-fresh"]),
        ("prototyp", "praca", ["claude-fresh"]),
        ("produkcja", "prywatny", ["claude-fresh", "secondary"]),
        ("produkcja", "praca", ["claude-fresh"]),
    ],
)
def test_audit_matrix(mode, privacy, expected):
    assert auditors(mode, privacy) == expected


def test_work_projects_never_get_secondary():
    for mode in ("prototyp", "produkcja"):
        assert "secondary" not in auditors(mode, "praca")


def test_project_name_comes_from_memory_setting_not_directory(tmp_path):
    project = tmp_path / "app"
    (project / ".claude").mkdir(parents=True)
    (project / ".claude" / "settings.local.json").write_text(
        '{"autoMemoryDirectory": "~/ai-os/projects/demo-lab/memory"}'
    )
    assert project_name(project) == "demo-lab"


@pytest.mark.parametrize("content", [None, "not json", "{}", '{"autoMemoryDirectory": "/x/y"}'])
def test_project_name_none_when_unknown(tmp_path, content):
    (tmp_path / ".claude").mkdir()
    if content is not None:
        (tmp_path / ".claude" / "settings.local.json").write_text(content)
    assert project_name(tmp_path) is None


def test_append_lines_is_idempotent(tmp_path):
    target = tmp_path / "ignore"
    target.write_text("a\nb")  # no trailing newline
    assert append_lines(target, ["b", "c"]) == ["c"]
    assert target.read_text() == "a\nb\nc\n"
    assert append_lines(target, ["a", "c"]) == []
    assert append_lines(tmp_path / "new" / "file", ["x"]) == ["x"]


def test_memory_dir_setting_uses_tilde_under_home(tmp_path, monkeypatch):
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    assert scaffold.memory_dir_setting(tmp_path / "ai-os", "p") == "~/ai-os/projects/p/memory"
    assert scaffold.memory_dir_setting(Path("/elsewhere"), "p") == "/elsewhere/projects/p/memory"


def test_read_block_requires_both_fields(tmp_path):
    (tmp_path / "CLAUDE.md").write_text("ai-os:\n  tryb: produkcja\n")
    assert read_block(tmp_path) is None


def test_default_runner_reports_missing_command_and_timeout(tmp_path):
    from scaffold_common import default_runner

    assert default_runner(["definitely-not-a-command-xyz"], tmp_path, 5)[0] is False
    ok, detail = default_runner(["sleep", "5"], tmp_path, 1)
    assert (ok, "timed out" in detail) == (False, True)
    assert default_runner(["echo", "hi"], tmp_path, 5) == (True, "hi")


def test_scaffold_error_is_exported():
    assert issubclass(ScaffoldError, Exception)


# --- audit fixes: names, targets, git, attribution, proposal files ----------------------------


@pytest.mark.parametrize("name", ["pytest", "json", "typing"])
def test_refuses_names_that_shadow_libraries(aios, work, name, capsys):
    assert create(work, name, "prototyp", "prywatny")[0] == 2
    assert "would shadow" in capsys.readouterr().err
    assert not (work / name).exists()


def test_refuses_target_that_is_a_file(aios, work, capsys):
    (work / "afile").write_text("x")
    assert create(work, "afile", "prototyp", "prywatny")[0] == 2
    assert "is not a directory" in capsys.readouterr().err


def test_refuses_without_git(aios, work, monkeypatch, capsys):
    monkeypatch.setattr(scaffold.shutil, "which", lambda name: None)
    assert create(work, "demo-app", "prototyp", "prywatny")[0] == 2
    assert "git" in capsys.readouterr().err
    assert not (work / "demo-app").exists()


def test_work_project_has_commit_attribution_switched_off(aios, work):
    create(work, "plant-x", "prototyp", "praca")
    create(work, "shop", "prototyp", "prywatny")
    work_settings = json.loads((work / "plant-x" / ".claude" / "settings.local.json").read_text())
    assert work_settings["attribution"] == {"commit": "", "pr": "", "sessionUrl": False}
    private = json.loads((work / "shop" / ".claude" / "settings.local.json").read_text())
    assert "attribution" not in private


def test_proposal_files_are_hidden_from_git(aios, work):
    create(work, "plant-x", "produkcja", "praca")
    create(work, "shop", "produkcja", "prywatny")
    assert "*.ai-os-proposed" in (work / "plant-x" / ".git" / "info" / "exclude").read_text()
    assert "*.ai-os-proposed" in (work / "shop" / ".gitignore").read_text()


# --- machine profile (work machine: never a second model family) -----------------------------------


def set_profile(root, value):
    (root / "state").mkdir(exist_ok=True)
    (root / "state" / "machine-profile").write_text(value + "\n")


def test_machine_profile_defaults_to_home(aios, capsys):
    from scaffold_common import machine_profile

    assert machine_profile(aios) == "home"
    set_profile(aios, "garbage")
    assert machine_profile(aios) == "home"
    assert scaffold.main(["profile"]) == 0
    assert capsys.readouterr().out.strip() == "home"


@pytest.mark.parametrize(
    ("profile", "expected"),
    [("home", "[claude-fresh, secondary]"), ("work", "[claude-fresh]")],
)
def test_private_production_project_follows_machine_profile(aios, work, profile, expected):
    set_profile(aios, profile)
    create(work, "demo-app", "produkcja", "prywatny")
    assert f"audytorzy: {expected}" in (work / "demo-app" / "CLAUDE.md").read_text()


def test_work_profile_is_reported_by_the_cli(aios, capsys):
    set_profile(aios, "work")
    assert scaffold.main(["profile"]) == 0
    assert capsys.readouterr().out.strip() == "work"


def test_work_profile_applies_to_set_mode_too(aios, work):
    set_profile(aios, "work")
    create(work, "sketch", "prototyp", "prywatny")
    scaffold.main(["set-mode", str(work / "sketch"), "--update-block"], FakeRunner())
    assert "audytorzy: [claude-fresh]" in (work / "sketch" / "CLAUDE.md").read_text()
    assert "secondary" not in (work / "sketch" / "CLAUDE.md").read_text()


@pytest.mark.parametrize("mode", ["prototyp", "produkcja"])
@pytest.mark.parametrize("privacy", ["prywatny", "praca"])
def test_work_profile_never_returns_a_second_family(mode, privacy):
    from blockinfo import auditors

    assert auditors(mode, privacy, "work") == ["claude-fresh"]
