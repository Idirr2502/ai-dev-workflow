#!/usr/bin/env python3
"""PreToolUse hook: limit subagent (Agent tool) launches per Claude Code session.

The first AGENT_BUDGET_LIMIT launches (default 3) pass with no decision,
so the normal permission flow applies. Every launch above the limit returns
permissionDecision "ask", so the user approves each extra subagent.
Counters live in AGENT_BUDGET_DIR (default ~/.claude/agent-budget), one file
per session; files older than 7 days are removed.
Stdlib only, so it runs with any python3.
"""

import fcntl
import json
import os
import re
import sys
import time
from pathlib import Path

DEFAULT_LIMIT = 3
STALE_SECONDS = 7 * 24 * 3600


def state_dir() -> Path:
    raw = os.environ.get("AGENT_BUDGET_DIR", "~/.claude/agent-budget")
    path = Path(raw).expanduser()
    path.mkdir(parents=True, exist_ok=True)
    return path


def limit() -> int:
    try:
        return max(0, int(os.environ.get("AGENT_BUDGET_LIMIT", DEFAULT_LIMIT)))
    except ValueError:
        return DEFAULT_LIMIT


def safe_name(session_id: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]", "_", session_id)[:128] or "unknown"


def cleanup(directory: Path) -> None:
    cutoff = time.time() - STALE_SECONDS
    for counter in directory.glob("*.count"):
        if counter.stat().st_mtime < cutoff:
            counter.unlink(missing_ok=True)


def increment(counter: Path) -> int:
    with counter.open("a+") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        handle.seek(0)
        content = handle.read().strip()
        count = (int(content) if content.isdigit() else 0) + 1
        handle.seek(0)
        handle.truncate()
        handle.write(str(count))
    return count


def ask(reason: str) -> None:
    print(json.dumps({
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "ask",
            "permissionDecisionReason": reason,
        }
    }))


def main() -> int:
    try:
        payload = json.load(sys.stdin)
        if payload.get("tool_name") != "Agent":
            return 0
        directory = state_dir()
        cleanup(directory)
        session = safe_name(str(payload.get("session_id", "")))
        count = increment(directory / f"{session}.count")
        budget = limit()
        if count > budget:
            ask(
                f"Subagent budget ({budget} per session) used up; "
                f"this would be subagent #{count}."
            )
    except Exception as error:  # noqa: BLE001 - fail safe: never allow silently
        ask(f"Subagent budget hook failed ({error}); confirm manually.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
