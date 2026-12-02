"""Codegraph opt-in: advice from file counts, and enabling without overwriting anything."""

import json
import subprocess

import codegraph_opt
import pytest
from codegraph_opt import MIN_FILES, advise, enable
from scaffold_common import ScaffoldError
from test_scaffold import FakeRunner


def write_files(root, suffix, count, directory="src"):
    (root / directory).mkdir(parents=True, exist_ok=True)
    for index in range(count):
        (root / directory / f"f{index}{suffix}").write_text("x\n")


def test_big_python_project_is_recommended(tmp_path):
    write_files(tmp_path, ".py", MIN_FILES + 5)
    result = advise(tmp_path)
    assert result["recommend"] is True
    assert result["supported_files"] == MIN_FILES + 5


def test_small_project_is_not_recommended_yet(tmp_path):
    write_files(tmp_path, ".py", MIN_FILES - 1)
    result = advise(tmp_path)
    assert result["recommend"] is False
    assert "grep" in result["reason"]


def test_shell_heavy_project_is_not_recommended(tmp_path):
    write_files(tmp_path, ".py", 40)
    write_files(tmp_path, ".sh", 40, "scripts")
    result = advise(tmp_path)
    assert result["recommend"] is False
    assert result["share_supported"] == 0.5
    assert "shell scripts" in result["reason"]


def test_empty_project_has_nothing_to_index(tmp_path):
    result = advise(tmp_path)
    assert result["recommend"] is False
    assert result["supported_files"] == 0
    assert "no code yet" in result["reason"]


def test_tool_directories_and_docs_are_not_counted(tmp_path):
    write_files(tmp_path, ".py", 50, ".venv/lib")
    write_files(tmp_path, ".py", 50, "node_modules/pkg")
    write_files(tmp_path, ".md", 50, "docs")
    assert advise(tmp_path)["supported_files"] == 0


def init_repo(path):
    subprocess.run(["git", "init", "-q"], cwd=path, check=True)


def test_enable_creates_mcp_json_ignore_line_and_index(tmp_path):
    init_repo(tmp_path)
    runner = FakeRunner()
    done, warnings = enable(tmp_path, runner)
    assert warnings == []
    assert json.loads((tmp_path / ".mcp.json").read_text())["mcpServers"]["codegraph"]
    assert ".codegraph/" in (tmp_path / ".gitignore").read_text().splitlines()
    assert runner.labels() == ["codegraph init"]
    assert ".mcp.json" in done


def test_enable_is_idempotent_and_skips_an_existing_index(tmp_path):
    init_repo(tmp_path)
    enable(tmp_path, FakeRunner())
    runner = FakeRunner()
    done, warnings = enable(tmp_path, runner)
    assert (done, warnings, runner.calls) == ([], [], [])


def test_enable_never_overwrites_a_different_mcp_json(tmp_path):
    init_repo(tmp_path)
    (tmp_path / ".mcp.json").write_text('{"mcpServers": {}}\n')
    _, warnings = enable(tmp_path, FakeRunner())
    assert (tmp_path / ".mcp.json").read_text() == '{"mcpServers": {}}\n'
    assert any("not overwriting" in item for item in warnings)


def test_enable_hides_files_in_work_projects(tmp_path):
    init_repo(tmp_path)
    (tmp_path / "CLAUDE.local.md").write_text(
        "```yaml\nai-os:\n  tryb: produkcja\n  prywatnosc: praca\n```\n"
    )
    enable(tmp_path, FakeRunner())
    exclude = (tmp_path / ".git" / "info" / "exclude").read_text().splitlines()
    assert {".mcp.json", ".codegraph/"} <= set(exclude)
    assert not (tmp_path / ".gitignore").exists()


def test_enable_hides_files_when_the_claude_file_is_git_ignored(tmp_path):
    init_repo(tmp_path)
    (tmp_path / "CLAUDE.md").write_text(
        "```yaml\nai-os:\n  tryb: produkcja\n  prywatnosc: prywatny\n```\n"
    )
    exclude_path = tmp_path / ".git" / "info" / "exclude"
    exclude_path.write_text(exclude_path.read_text() + "CLAUDE.md\n")
    (tmp_path / ".gitignore").write_text("dist/\n")
    enable(tmp_path, FakeRunner())
    assert {".mcp.json", ".codegraph/"} <= set(exclude_path.read_text().splitlines())
    assert (tmp_path / ".gitignore").read_text() == "dist/\n"


def test_enable_uses_gitignore_when_the_claude_file_is_tracked(tmp_path):
    init_repo(tmp_path)
    (tmp_path / "CLAUDE.md").write_text(
        "```yaml\nai-os:\n  tryb: produkcja\n  prywatnosc: prywatny\n```\n"
    )
    enable(tmp_path, FakeRunner())
    assert ".codegraph/" in (tmp_path / ".gitignore").read_text().splitlines()


def test_enable_reports_a_failed_index_build(tmp_path):
    init_repo(tmp_path)
    done, warnings = enable(tmp_path, FakeRunner(fail={"codegraph init"}))
    assert ".mcp.json" in done
    assert any("failed" in item for item in warnings)


def test_cli_advise_prints_json(tmp_path, capsys):
    write_files(tmp_path, ".py", 3)
    assert codegraph_opt.main(["advise", str(tmp_path)]) == 0
    assert json.loads(capsys.readouterr().out)["supported_files"] == 3


def test_cli_enable_outside_git_for_a_hidden_project_is_a_clean_error(tmp_path, capsys):
    (tmp_path / "CLAUDE.local.md").write_text(
        "```yaml\nai-os:\n  tryb: produkcja\n  prywatnosc: praca\n```\n"
    )
    with pytest.raises(ScaffoldError):
        enable(tmp_path, FakeRunner())
    assert codegraph_opt.main(["enable", str(tmp_path)]) == 2
    assert "Error" in capsys.readouterr().err
