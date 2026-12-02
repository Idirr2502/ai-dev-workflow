#!/usr/bin/env python3
"""PostToolUse hook: format and lint every Python file Claude writes or edits.

Runs `ruff check --fix-only`, then `ruff format` with the project's config. Errors that
remain after auto-fixes are sent back to the model (exit 2) so it fixes them.
Files above LONG_FILE_LINES get a non-blocking note (additionalContext) suggesting a split.
When the project environment is missing (no `.venv` with ruff) the hook says so once per
session instead of staying silent.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from hook_common import additional_context, project_dir, venv_bin, warn_once

LONG_FILE_LINES = 400
INACTIVE_NOTE = (
    "The quality hook (ruff after edit) is inactive: the project has no `.venv` with ruff. "
    "It starts working after `uv sync`."
)


def format_diagnostics(raw_json: str, fallback: str) -> str:
    """One `path:row:col: CODE name: message` line per diagnostic.

    Ruff >= 0.17 prints only rule names in text formats, but standards and `# noqa` use codes.
    """
    try:
        items = json.loads(raw_json)
    except json.JSONDecodeError:
        return fallback.strip()
    lines = []
    for item in items:
        where = f"{item['filename']}:{item['location']['row']}:{item['location']['column']}"
        lines.append(f"{where}: {item['code']} {item.get('name', '')}: {item['message']}")
    return "\n".join(lines)


def lint(ruff: Path, config: Path, path: Path) -> str:
    """Fix and format `path`; return the diagnostics that remain (empty string if clean)."""
    base = [str(ruff)]
    opts = ["--config", str(config)]
    # Fix first (may remove lines), then format, then report what is left.
    subprocess.run(
        [*base, "check", *opts, "--fix-only", "--quiet", str(path)],
        capture_output=True,
        check=False,
    )
    subprocess.run([*base, "format", *opts, "--quiet", str(path)], capture_output=True, check=False)
    check = subprocess.run(
        [*base, "check", *opts, "--quiet", "--output-format=json", str(path)],
        capture_output=True,
        text=True,
        check=False,
    )
    if check.returncode == 0:
        return ""
    return format_diagnostics(check.stdout, check.stdout + check.stderr)


def long_file_note(path: Path) -> str | None:
    lines = len(path.read_text(errors="replace").splitlines())
    if lines <= LONG_FILE_LINES:
        return None
    return (
        f"File {path.name} has {lines} lines, more than the guideline limit of {LONG_FILE_LINES} "
        "(standards/production.md). Per the standard, propose to the user a split "
        "into single-responsibility modules before the file grows further."
    )


def main() -> int:
    try:
        payload = json.load(sys.stdin)
    except json.JSONDecodeError:
        return 0
    path = Path((payload.get("tool_input") or {}).get("file_path") or "")
    project = project_dir()
    if path.suffix != ".py" or not path.is_file() or project not in path.resolve().parents:
        return 0

    notes: list[str] = []
    ruff, config = venv_bin(project, "ruff"), project / "pyproject.toml"
    remaining = ""
    if ruff.is_file() and config.is_file():
        remaining = lint(ruff, config, path)
    elif warn_once(str(payload.get("session_id") or ""), "ruff-inactive"):
        notes.append(INACTIVE_NOTE)
    long_note = long_file_note(path)
    if long_note:
        notes.append(long_note)

    if remaining:
        message = f"ruff: errors remain after auto-fixes in {path}:\n{remaining}"
        print("\n".join([message, *notes]), file=sys.stderr)
        return 2
    if notes:
        print(additional_context("PostToolUse", "\n".join(notes)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
