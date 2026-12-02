#!/usr/bin/env python3
"""Terminal demo behind `docs/img/demo.gif`. Run from the repo root; uses /tmp/demo-app.

    asciinema rec -i 1.5 --cols 100 --rows 30 -c "python3 docs/demo/demo.py" demo.cast
    agg demo.cast docs/img/demo.gif

The hook calls feed the same JSON that Claude Code sends to PreToolUse/PostToolUse hooks.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
import time
from pathlib import Path

APP = Path("/tmp/demo-app")
HOOKS = APP / ".claude" / "hooks"
SHELL_HELPERS = f"""
pretool() {{ printf '{{"tool_name":"Bash","tool_input":{{"command":"%s"}}}}' "$1" \\
  | python3 {HOOKS}/git_guard.py; echo "-> exit $?"; }}
postedit() {{ printf '{{"tool_name":"Write","tool_input":{{"file_path":"%s"}}}}' "$1" \\
  | CLAUDE_PROJECT_DIR={APP} python3 {HOOKS}/ruff_on_edit.py; echo "-> exit $?"; }}
"""
TANGLED = '''def price(kind, qty, vip, season, coupon, region):
    total = 0
    if kind == "a":
        total = 10
    elif kind == "b":
        total = 12
    elif kind == "c":
        total = 15
    elif kind == "d":
        total = 18
    elif kind == "e":
        total = 21
    if qty > 100:
        total *= 0.8
    elif qty > 10:
        total *= 0.9
    if vip:
        total -= 1
    if season == "winter":
        total += 2
    if coupon and region == "eu":
        total -= 3
    elif coupon:
        total -= 2
    if region == "us":
        total += 1
    elif region == "uk":
        total += 0.5
    return total
'''

STEPS = (
    ("1. Scaffold a production project: hooks, pre-commit, quality gates",
     f"python3 scripts/scaffold.py new {APP} --mode produkcja --privacy prywatny | head -n 13"),
    ("2. The agent tries to publish. The PreToolUse hook blocks it",
     "pretool 'git push origin main'"),
    ("   ...also when the push hides behind an alias",
     "pretool 'git -c alias.ship=push ship'"),
    ("   ...while ordinary git keeps working",
     "pretool 'git status'"),
    ("3. The agent writes a function with too many branches. ruff runs right after the edit",
     f"postedit {APP}/src/demo_app/pricing.py"),
    ("4. Each safety control disabled in turn must turn its tests red",
     ("uv run -q --no-project --with pytest --with ruff python scripts/mutation_trial.py"
      " | tail -n 1")),
)  # fmt: skip


def typed(text: str, colour: str) -> None:
    sys.stdout.write(colour)
    for char in text:
        sys.stdout.write(char)
        sys.stdout.flush()
        time.sleep(0.015)
    sys.stdout.write("\033[0m\n")
    sys.stdout.flush()


def main() -> int:
    notes = Path("projects") / "demo-app"
    existing = [str(path) for path in (APP, notes) if path.exists()]
    if existing:  # never delete what this run did not create
        print(f"Remove these first (the demo recreates them): {', '.join(existing)}")
        return 1
    for comment, command in STEPS:
        typed(f"\n# {comment}", "\033[1;36m")
        time.sleep(0.6)
        typed(f"$ {command}", "\033[1;32m")
        if "pricing.py" in command:
            (APP / "src" / "demo_app" / "pricing.py").write_text(TANGLED)
        subprocess.run(["bash", "-c", SHELL_HELPERS + command], check=False)
        time.sleep(2.0)
    shutil.rmtree(notes, ignore_errors=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
