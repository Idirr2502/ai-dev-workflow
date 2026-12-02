#!/usr/bin/env python3
"""Stop hook: run the quick test suite before Claude hands work back.

Failing tests block the stop once (exit 2, output sent to the model). If the hook
already blocked in this turn (`stop_hook_active`), it only reports the failure to
the user instead of blocking again, to avoid a loop.

The run is skipped when no `.py` file, `pyproject.toml` or `tests/` data changed since the last
green run (or the working tree has no such modified, untracked or staged files), so
planning-only turns cost nothing.
Without `.venv` the hook tells the user once per session instead of staying silent.
Silent no-op when `tests/` does not exist yet.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

from hook_common import project_dir, system_message, venv_bin, warn_once

TAIL_LINES = 30
TIMEOUT_S = 120
PYTEST_ARGS = [
    "-m", "pytest", "-x", "-q", "-m", "not slow", "--no-header", "-p", "no:cacheprovider",
]  # fmt: skip
WATCHED = ("*.py", "pyproject.toml", "tests/*")  # git pathspecs whose changes re-trigger the tests
INACTIVE_NOTE = (
    "The Stop hook (fast tests) is inactive: the project has no `.venv`. "
    "It starts working after `uv sync`."
)


@dataclass(frozen=True)
class Decision:
    exit_code: int
    stdout: str = ""
    stderr: str = ""


def _tail(output: str) -> str:
    return "\n".join(output.strip().splitlines()[-TAIL_LINES:])


def decide(passed: bool, output: str, stop_hook_active: bool) -> Decision:
    if passed:
        return Decision(0)
    tail = _tail(output)
    if stop_hook_active:
        message = f"Fast tests still fail (the hook has already blocked once):\n{tail}"
        return Decision(0, stdout=system_message(message))
    message = f"Fast tests fail; fix them before handing the work back:\n{tail}"
    return Decision(2, stderr=message)


def _git_names(project: Path, *args: str) -> list[str] | None:
    """NUL-separated names from a git command (git quotes non-ASCII names otherwise)."""
    run = subprocess.run(
        ["git", "-C", str(project), *args], capture_output=True, text=True, check=False
    )
    return None if run.returncode != 0 else [name for name in run.stdout.split("\0") if name]


def changed_python_files(project: Path) -> list[Path] | None:
    """Files that can change test results: modified, untracked and staged but not yet committed.

    None outside a git repo. A change that is only in the index (after `git add`) counts too:
    pre-commit has not run on it yet.
    """
    unstaged = _git_names(
        project, "ls-files", "-z", "-m", "-o", "--exclude-standard", "--", *WATCHED
    )
    if unstaged is None:
        return None
    staged = _git_names(project, "diff", "--cached", "--name-only", "-z", "--", *WATCHED) or []
    paths = (project / name for name in dict.fromkeys([*unstaged, *staged]))
    return [path for path in paths if "__pycache__" not in path.parts and path.suffix != ".pyc"]


def _head(project: Path) -> str:
    """The commit under the dirty files: a branch switch or a new commit makes a green run stale."""
    command = ["git", "-C", str(project), "rev-parse", "HEAD"]
    run = subprocess.run(command, capture_output=True, text=True, check=False)
    return run.stdout.strip() if run.returncode == 0 else ""


def fingerprint(files: list[Path], head: str = "") -> str:
    parts = [f"HEAD:{head}"]
    for path in sorted(files):
        try:
            stat = path.stat()
            parts.append(f"{path}:{stat.st_mtime_ns}:{stat.st_size}")
        except OSError:
            parts.append(f"{path}:gone")
    return hashlib.sha256("\n".join(parts).encode()).hexdigest()


def _state_file(project: Path) -> Path:
    digest = hashlib.sha1(str(project).encode()).hexdigest()[:16]  # noqa: S324
    return Path(tempfile.gettempdir()) / f"ai-os-stop-tests-{digest}"


def nothing_changed(project: Path, files: list[Path] | None) -> bool:
    if files is None:
        return False
    if not files:
        return True
    state = _state_file(project)
    return state.is_file() and state.read_text() == fingerprint(files, _head(project))


def run_quick_tests(project: Path, python: Path) -> tuple[bool, str]:
    """Run the fast suite; return (passed, output). Exit code 5 (no tests collected) passes."""
    try:
        run = subprocess.run(
            [str(python), *PYTEST_ARGS],
            cwd=project,
            capture_output=True,
            text=True,
            timeout=TIMEOUT_S,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return False, f"Fast tests exceeded the {TIMEOUT_S} s limit."
    return run.returncode in (0, 5), run.stdout + run.stderr


def remember_green(project: Path, files: list[Path] | None) -> None:
    if files:
        with contextlib.suppress(OSError):
            _state_file(project).write_text(fingerprint(files, _head(project)))


def main() -> int:
    try:
        payload = json.load(sys.stdin)
    except json.JSONDecodeError:
        payload = {}
    project = project_dir()
    if not (project / "tests").is_dir():
        return 0
    python = venv_bin(project, "python")
    if not python.is_file():
        if warn_once(str(payload.get("session_id") or ""), "stop-inactive"):
            print(system_message(INACTIVE_NOTE))
        return 0

    files = changed_python_files(project)
    if nothing_changed(project, files):
        return 0

    passed, output = run_quick_tests(project, python)
    if passed:
        remember_green(project, files)
    decision = decide(passed, output, bool(payload.get("stop_hook_active")))
    if decision.stdout:
        print(decision.stdout)
    if decision.stderr:
        print(decision.stderr, file=sys.stderr)
    return decision.exit_code


if __name__ == "__main__":
    sys.exit(main())
