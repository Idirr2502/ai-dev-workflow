#!/usr/bin/env python3
"""SessionStart hook: rebuild a missing codegraph index in a production project that enabled it.

Reads `tryb:` from the `ai-os:` block in CLAUDE.md or CLAUDE.local.md (work projects keep it
in the local file). Only `tryb: produkcja` with an `.mcp.json` (the opt-in marker) triggers
`codegraph init`. Every outcome that the user or the model should know about (missing binary,
failed or slow init, fresh index) is returned as additionalContext; a healthy project with an
index prints nothing.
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
MODE_PATTERN = re.compile(r"^[ \t]*tryb:[ \t]*(\S+)", re.MULTILINE)


def read_mode(project: Path) -> str | None:
    """Return the `tryb:` value from the first project file that has one."""
    for name in MODE_FILES:
        path = project / name
        if path.is_file():
            match = MODE_PATTERN.search(path.read_text(errors="replace"))
            if match:
                return match.group(1)
    return None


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
