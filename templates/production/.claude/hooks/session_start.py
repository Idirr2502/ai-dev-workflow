#!/usr/bin/env python3
"""SessionStart hook: rebuild a missing codegraph index in a production project that enabled it.

Reads `tryb:` from the `ai-os:` block in CLAUDE.md or CLAUDE.local.md (work projects keep it
in the local file), with the same rules as ai-os `scripts/blockinfo.py` (a contract test keeps
the two in step): only lines inside a block count, and blocks that disagree mean no mode.
Only `tryb: produkcja` with an `.mcp.json` (the opt-in marker) triggers `codegraph init`.
Every outcome that the user or the model should know about (missing binary, failed or slow
init, fresh index) is returned as additionalContext; a healthy project with an index prints
nothing.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

from hook_common import additional_context, project_dir

INIT_TIMEOUT_S = 90
MODE_FILES = ("CLAUDE.md", "CLAUDE.local.md")
HEADER = re.compile(r"^[ \t]*ai-os:[ \t]*$")
COMMENT = re.compile(r"\s+#.*$")


def _value(body: str, name: str, rest: str = r"(\S+)") -> str | None:
    match = re.search(rf"^[ \t]*{name}:[ \t]*{rest}", body, re.MULTILINE)
    return match.group(1) if match else None


def _bodies(text: str) -> list[str]:
    """The indented bodies of every `ai-os:` block."""
    lines, bodies, index = text.splitlines(), [], 0
    while index < len(lines):
        if not HEADER.match(lines[index]):
            index += 1
            continue
        indent = len(lines[index]) - len(lines[index].lstrip())
        start = index = index + 1
        while index < len(lines) and (
            not lines[index].strip() or len(lines[index]) - len(lines[index].lstrip()) > indent
        ):
            index += 1
        bodies.append("\n".join(lines[start:index]))
    return bodies


def read_mode(project: Path) -> str | None:
    """The declared `tryb:`, or None when no block declares it or the blocks disagree."""
    declared = set()
    for name in MODE_FILES:
        path = project / name
        if not path.is_file():
            continue
        for body in _bodies(path.read_text(errors="replace")):
            mode, privacy = _value(body, "tryb"), _value(body, "prywatnosc")
            if mode and privacy:
                audience = _value(body, "odbiorcy", r"(.*)$") or ""
                audience = COMMENT.sub("", audience).strip().strip("\"'").strip()
                declared.add((mode, privacy, audience or None))
    return next(iter(declared))[0] if len(declared) == 1 else None


def init_index(project: Path, binary: str) -> str:
    """Run `codegraph init`; return a one-line factual note about the outcome."""
    try:
        run = subprocess.run(
            [binary, "init"],
            cwd=project,
            capture_output=True,
            text=True,
            timeout=INIT_TIMEOUT_S,
            check=False,
            env={**os.environ, "CODEGRAPH_TELEMETRY": "0"},
        )
    except subprocess.TimeoutExpired:
        return (
            f"codegraph initialisation exceeded {INIT_TIMEOUT_S} s and was stopped; "
            "codegraph_* tools may have no index. You can run `codegraph init` manually."
        )
    if run.returncode != 0:
        detail = (run.stderr or run.stdout).strip().splitlines()[-1:] or ["no details"]
        return f"`codegraph init` failed (exit code {run.returncode}): {detail[0]}"
    return "Built the codegraph index in `.codegraph/`; codegraph_* tools are ready."


def main() -> int:
    project = project_dir()
    if read_mode(project) != "produkcja" or not (project / ".mcp.json").is_file():
        return 0  # codegraph is opt-in: `.mcp.json` records the decision
    if (project / ".codegraph").is_dir():
        return 0
    binary = shutil.which("codegraph")
    if binary is None:
        note = (
            "The project is in production mode, but the `codegraph` command is not in PATH "
            "(install: `npm install -g --ignore-scripts @colbymchenry/codegraph@1.6.2`; "
            "the binary lives in the bin directory of the active nvm Node version). "
            "No index was built."
        )
    else:
        note = init_index(project, binary)
    print(additional_context("SessionStart", note))
    return 0


if __name__ == "__main__":
    sys.exit(main())
