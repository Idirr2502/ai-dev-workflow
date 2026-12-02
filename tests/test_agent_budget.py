"""Tests for hooks/agent-budget.py (PreToolUse hook: subagent budget per session)."""

import importlib.util
import io
import json
import os
import time
from pathlib import Path

import pytest

HOOK_PATH = Path(__file__).resolve().parent.parent / "hooks" / "agent-budget.py"


def load_hook():
    spec = importlib.util.spec_from_file_location("agent_budget", HOOK_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def hook(tmp_path, monkeypatch):
    monkeypatch.setenv("AGENT_BUDGET_DIR", str(tmp_path))
    monkeypatch.delenv("AGENT_BUDGET_LIMIT", raising=False)
    return load_hook()


def run(hook, payload, monkeypatch, capsys):
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(payload)))
    exit_code = hook.main()
    out = capsys.readouterr().out.strip()
    return exit_code, (json.loads(out) if out else None)


def event(session="s1", tool="Agent"):
    return {"session_id": session, "tool_name": tool, "hook_event_name": "PreToolUse"}


def test_first_three_launches_make_no_decision(hook, monkeypatch, capsys):
    for _ in range(3):
        code, out = run(hook, event(), monkeypatch, capsys)
        assert code == 0
        assert out is None


def test_fourth_launch_asks_with_reason(hook, monkeypatch, capsys):
    for _ in range(3):
        run(hook, event(), monkeypatch, capsys)
    code, out = run(hook, event(), monkeypatch, capsys)
    assert code == 0
    decision = out["hookSpecificOutput"]
    assert decision["hookEventName"] == "PreToolUse"
    assert decision["permissionDecision"] == "ask"
    assert "3" in decision["permissionDecisionReason"]
    assert "4" in decision["permissionDecisionReason"]


def test_sessions_are_counted_separately(hook, monkeypatch, capsys):
    for _ in range(3):
        run(hook, event("a"), monkeypatch, capsys)
    _, out = run(hook, event("b"), monkeypatch, capsys)
    assert out is None


def test_limit_from_env(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("AGENT_BUDGET_DIR", str(tmp_path))
    monkeypatch.setenv("AGENT_BUDGET_LIMIT", "1")
    hook = load_hook()
    _, first = run(hook, event(), monkeypatch, capsys)
    _, second = run(hook, event(), monkeypatch, capsys)
    assert first is None
    assert second["hookSpecificOutput"]["permissionDecision"] == "ask"


def test_other_tools_are_ignored(hook, monkeypatch, capsys):
    for _ in range(5):
        _, out = run(hook, event(tool="Bash"), monkeypatch, capsys)
        assert out is None


def test_malicious_session_id_stays_in_dir(hook, tmp_path, monkeypatch, capsys):
    run(hook, event(session="../../escape"), monkeypatch, capsys)
    files = list(tmp_path.iterdir())
    assert len(files) == 1
    assert files[0].parent == tmp_path


def test_invalid_input_fails_safe_with_ask(hook, monkeypatch, capsys):
    monkeypatch.setattr("sys.stdin", io.StringIO("not json"))
    code = hook.main()
    out = json.loads(capsys.readouterr().out)
    assert code == 0
    assert out["hookSpecificOutput"]["permissionDecision"] == "ask"


def test_old_counter_files_are_cleaned_up(hook, tmp_path, monkeypatch, capsys):
    stale = tmp_path / "old-session.count"
    stale.write_text("2")
    week_ago = time.time() - 8 * 24 * 3600
    os.utime(stale, (week_ago, week_ago))
    run(hook, event(), monkeypatch, capsys)
    assert not stale.exists()
