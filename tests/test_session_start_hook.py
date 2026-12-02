"""Tests for the production template's SessionStart hook (codegraph index bootstrap)."""

import io
import json
import stat

import pytest
import session_start


def run_main(monkeypatch, capsys):
    monkeypatch.setattr("sys.stdin", io.StringIO("{}"))
    code = session_start.main()
    out = capsys.readouterr().out.strip()
    return code, (json.loads(out)["hookSpecificOutput"] if out else None)


def block(mode: str) -> str:
    return f"# p\n\n```yaml\nai-os:\n  tryb: {mode}\n  prywatnosc: prywatny\n```\n"


def fake_codegraph(directory, body: str):
    directory.mkdir(exist_ok=True)
    script = directory / "codegraph"
    script.write_text("#!/bin/sh\n" + body)
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    return script


@pytest.fixture
def bin_dir(tmp_path, monkeypatch):
    directory = tmp_path / "bin"
    monkeypatch.setenv("PATH", f"{directory}:/usr/bin:/bin")
    return directory


@pytest.mark.parametrize(
    ("filename", "mode"),
    [
        ("CLAUDE.md", "produkcja"),
        ("CLAUDE.local.md", "prototyp"),
        ("README.md", "produkcja"),
    ],
)
def test_read_mode(project, filename, mode):
    (project / filename).write_text(block(mode))
    expected = None if filename == "README.md" else mode
    assert session_start.read_mode(project) == expected


def test_read_mode_finds_block_in_local_file_when_claude_md_has_none(project):
    (project / "CLAUDE.md").write_text("# no block here\n")
    (project / "CLAUDE.local.md").write_text(block("produkcja"))
    assert session_start.read_mode(project) == "produkcja"


def test_silent_when_not_production(project, monkeypatch, capsys):
    (project / "CLAUDE.md").write_text(block("prototyp"))
    assert run_main(monkeypatch, capsys) == (0, None)


def test_silent_when_codegraph_not_enabled(project, bin_dir, monkeypatch, capsys):
    (project / "CLAUDE.md").write_text(block("produkcja"))  # no .mcp.json: the user said no
    fake_codegraph(bin_dir, "mkdir -p .codegraph\n")
    assert run_main(monkeypatch, capsys) == (0, None)
    assert not (project / ".codegraph").exists()


def test_silent_when_no_block(project, monkeypatch, capsys):
    assert run_main(monkeypatch, capsys) == (0, None)


def test_silent_when_index_exists(project, bin_dir, monkeypatch, capsys):
    (project / "CLAUDE.md").write_text(block("produkcja"))
    (project / ".codegraph").mkdir()
    assert run_main(monkeypatch, capsys) == (0, None)


def test_missing_binary_is_reported(project, bin_dir, monkeypatch, capsys):
    (project / "CLAUDE.local.md").write_text(block("produkcja"))
    (project / ".mcp.json").write_text("{}")  # codegraph enabled
    code, output = run_main(monkeypatch, capsys)
    assert code == 0
    assert "is not in PATH" in output["additionalContext"]
    assert output["hookEventName"] == "SessionStart"
    assert not (project / ".codegraph").exists()


def test_init_builds_index(project, bin_dir, monkeypatch, capsys):
    (project / "CLAUDE.md").write_text(block("produkcja"))
    (project / ".mcp.json").write_text("{}")  # codegraph enabled
    fake_codegraph(
        bin_dir,
        'mkdir -p .codegraph\necho "telemetry=$CODEGRAPH_TELEMETRY" > .codegraph/env\n',
    )
    _, output = run_main(monkeypatch, capsys)
    assert "Built the codegraph index" in output["additionalContext"]
    assert (project / ".codegraph" / "env").read_text().strip() == "telemetry=0"


def test_failed_init_reports_last_line(project, bin_dir, monkeypatch, capsys):
    (project / "CLAUDE.md").write_text(block("produkcja"))
    (project / ".mcp.json").write_text("{}")  # codegraph enabled
    fake_codegraph(bin_dir, 'echo "first" >&2\necho "boom" >&2\nexit 3\n')
    _, output = run_main(monkeypatch, capsys)
    assert "exit code 3" in output["additionalContext"]
    assert "boom" in output["additionalContext"]


def test_slow_init_times_out(project, bin_dir, monkeypatch, capsys):
    (project / "CLAUDE.md").write_text(block("produkcja"))
    (project / ".mcp.json").write_text("{}")  # codegraph enabled
    fake_codegraph(bin_dir, "sleep 5\n")
    monkeypatch.setattr(session_start, "INIT_TIMEOUT_S", 1)
    _, output = run_main(monkeypatch, capsys)
    assert "exceeded 1 s" in output["additionalContext"]


def test_empty_tryb_does_not_borrow_the_next_line(project):
    (project / "CLAUDE.md").write_text("ai-os:\n  tryb:\n  prywatnosc: produkcja\n")
    assert session_start.read_mode(project) is None


BLOCK = "ai-os:\n  tryb: {mode}\n  prywatnosc: {privacy}\n"
LAYOUTS = {
    "example line above the block": "note:\n  tryb: produkcja\n\n" + BLOCK,
    "two disagreeing blocks": BLOCK + "\n" + BLOCK.replace("{mode}", "produkcja"),
    "blocks differing in audience": BLOCK + "\n" + BLOCK + "  odbiorcy: zespol  # note\n",
    "block without privacy": "ai-os:\n  tryb: produkcja\n",
    "nested block with a comment": "x:\n  ai-os:\n    tryb: {mode}  # c\n    prywatnosc: {privacy}\n",
    "plain block": BLOCK,
}


@pytest.mark.parametrize("layout", sorted(LAYOUTS))
@pytest.mark.parametrize("local", ["", "ai-os:\n  tryb: produkcja\n  prywatnosc: praca\n"])
def test_read_mode_agrees_with_blockinfo(project, layout, local):
    """Contract: the template hook reads the same declaration as scripts/blockinfo.py."""
    import blockinfo

    text = LAYOUTS[layout].format(mode="prototyp", privacy="prywatny")
    (project / "CLAUDE.md").write_text(text)
    if local:
        (project / "CLAUDE.local.md").write_text(local)
    info = blockinfo.read_block(project)
    assert session_start.read_mode(project) == (info.mode if info else None)
