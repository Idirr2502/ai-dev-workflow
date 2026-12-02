"""Pieces shared by `scaffold.py` (new) and `setmode.py` (prototype -> production)."""

from __future__ import annotations

import os
import shutil
import subprocess
from collections.abc import Callable
from pathlib import Path

from blockinfo import BlockInfo

REPO = Path(__file__).resolve().parent.parent
Runner = Callable[[list[str], Path, int], tuple[bool, str]]
# Claude Code settings for repos the user does not own: follow the owner's commit conventions
# (no assistant trailer, PR text or session link) unless the owner asks for them.
NO_ATTRIBUTION = {"commit": "", "pr": "", "sessionUrl": False}
PROPOSED_PATTERN = "*.ai-os-proposed"


class ScaffoldError(Exception):
    """A problem that must stop the scaffold before anything is written."""


def ai_os_root() -> Path:
    return Path(os.environ.get("AI_OS_ROOT", REPO)).expanduser().resolve()


def machine_profile(root: Path) -> str:
    """`work` when `state/machine-profile` says so (company machine), otherwise `home`."""
    try:
        value = (root / "state" / "machine-profile").read_text().strip()
    except OSError:
        return "home"
    return "work" if value == "work" else "home"


def no_traces(info: BlockInfo) -> bool:
    """Claude files stay out of git: work projects, `CLAUDE.local.md`, or a git-ignored block file.

    The last case covers private products that must look clean (block in an excluded `CLAUDE.md`).
    """
    if info.file.name == "CLAUDE.local.md" or info.privacy == "praca":
        return True
    return _git_ignored(info.file)


def _git_ignored(path: Path) -> bool:
    run = subprocess.run(
        ["git", "-C", str(path.parent), "check-ignore", "-q", path.name],
        capture_output=True, check=False,
    )  # fmt: skip
    return run.returncode == 0


def git_exclude_path(project: Path) -> Path:
    """`.git/info/exclude` of the repo that owns `project` (worktrees, monorepo subdirs)."""
    run = subprocess.run(
        ["git", "-C", str(project), "rev-parse", "--git-path", "info/exclude"],
        capture_output=True, text=True, check=False,
    )  # fmt: skip
    if run.returncode != 0 or not run.stdout.strip():
        raise ScaffoldError(f"{project} is not in a git repository (run git init before set-mode)")
    return (project / run.stdout.strip()).resolve()


def default_runner(command: list[str], cwd: Path, timeout: int) -> tuple[bool, str]:
    """Run `command` with a hard timeout; return (ok, last output line)."""
    if shutil.which(command[0]) is None:
        return False, f"command `{command[0]}` not found in PATH"
    try:
        run = subprocess.run(
            command,
            cwd=cwd,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
            env={**os.environ, "CODEGRAPH_TELEMETRY": "0"},
        )
    except subprocess.TimeoutExpired:
        return False, f"timed out after {timeout} s"
    tail = (run.stderr or run.stdout).strip().splitlines()[-1:] or [""]
    return run.returncode == 0, tail[0]


def missing_lines(path: Path, lines: list[str]) -> list[str]:
    present = path.read_text().splitlines() if path.is_file() else []
    return [line for line in lines if line not in present]


def append_lines(path: Path, lines: list[str]) -> list[str]:
    """Append the lines that are not in `path` yet (idempotent); return the added ones."""
    missing = missing_lines(path, lines)
    if missing:
        text = path.read_text() if path.is_file() else ""
        path.parent.mkdir(parents=True, exist_ok=True)
        if text and not text.endswith("\n"):
            text += "\n"
        path.write_text(text + "\n".join(missing) + "\n")
    return missing
