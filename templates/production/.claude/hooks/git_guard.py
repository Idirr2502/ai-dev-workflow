#!/usr/bin/env python3
"""PreToolUse hook: block anything that could send the repository off this machine.

Blocks `git push`, `git remote add|set-url`, `git subtree push` and any `gh` call,
regardless of git global options (`git -C . push`), chaining (`&&`, `;`, `|`),
command substitution (`$(...)`, backticks) or `bash -c "..."` wrappers.
Exit code 2 blocks the tool call; stderr is shown to the model.
Standard library only: runs before the project environment exists.

This is a safety net against accidents, not a barrier against a deliberate bypass (a script file,
an exotic alias, another tool). `permissions.deny` in settings.json is the first line of defence.
"""

from __future__ import annotations

import json
import os
import re
import shlex
import sys

MESSAGE = (
    "Blocked: {reason}. Push, remote changes and `gh` require the user's "
    "explicit consent (privacy rules). Ask for consent instead of "
    "working around the block."
)

SHELLS = {"bash", "sh", "zsh", "dash"}
GIT_OPTS_WITH_VALUE = {
    "-C",
    "-c",
    "--git-dir",
    "--work-tree",
    "--namespace",
    "--super-prefix",
    "--config-env",
    "--exec-path",
}
SEPARATOR = re.compile(r"^[;&|()<>]+$")
MENTIONS_GIT_OR_GH = re.compile(r"\b(git|gh)\b")


def _tokenize(command: str) -> list[str]:
    # Backticks are command substitution; treat them as segment boundaries.
    separated = command.replace("`", " ; ").replace("\n", " ; ")
    lexer = shlex.shlex(separated, posix=True, punctuation_chars=True)
    lexer.whitespace_split = True
    return list(lexer)


def _segments(tokens: list[str]) -> list[list[str]]:
    segments: list[list[str]] = [[]]
    for token in tokens:
        if SEPARATOR.match(token):
            segments.append([])
        else:
            segments[-1].append(token)
    return [s for s in segments if s]


REMOTE_URL_KEY = re.compile(r"^(remote\..+\.(push)?url|url\..+\.(push)?insteadof)$", re.IGNORECASE)


def _check_subcommand(name: str, rest: list[str]) -> str | None:
    if name == "push":
        return "git push"
    if name == "remote":
        action = next((a for a in rest if not a.startswith("-")), None)
        return f"git remote {action}" if action in {"add", "set-url"} else None
    if name == "subtree" and "push" in rest:
        return "git subtree push"
    if name == "config" and any(REMOTE_URL_KEY.match(a) for a in rest):
        return "git config (remote repository address)"
    return None


def _check_git(args: list[str]) -> str | None:
    i = 0
    while i < len(args):
        arg = args[i]
        if _defines_alias(arg, args[i + 1 : i + 2]):
            return f"git {arg.split('=', 1)[0]} alias.* (an alias may hide a push)"
        if arg in GIT_OPTS_WITH_VALUE:
            i += 2
            continue
        if arg.startswith("-"):
            i += 1
            continue
        return _check_subcommand(arg, args[i + 1 :])
    return None


def _defines_alias(arg: str, value: list[str]) -> bool:
    """`-c alias.x=...`, `--config-env alias.x=VAR` or `--config-env=alias.x=VAR`."""
    if arg.startswith("--config-env="):
        value = [arg.split("=", 1)[1]]
    elif arg not in {"-c", "--config-env"}:
        return False
    return bool(value) and value[0].lower().startswith("alias.")


def _shell_scripts(tokens: list[str], index: int) -> list[str]:
    """Every argument of a shell call, each treated as a possible `-c` script.

    Parsing the shell's own options (`-o pipefail`, `--norc`, `-O extglob`, `-c` before or after
    other flags) is where wrappers slipped through; checking every argument fails closed.
    """
    if os.path.basename(tokens[index]) not in SHELLS:
        return []
    return tokens[index + 1 :]


def _check_segment(tokens: list[str]) -> str | None:
    for i, token in enumerate(tokens):
        name = os.path.basename(token)
        if name == "gh":
            return "GitHub CLI (gh)"
        if name == "git":
            return _check_git(tokens[i + 1 :])
        for script in _shell_scripts(tokens, i):
            reason = find_violation(script)
            if reason:
                return reason
        if name == "eval":
            return find_violation(" ".join(tokens[i + 1 :]))
    return None


def find_violation(command: str) -> str | None:
    """Return a human-readable reason if `command` would publish the repo, else None."""
    try:
        tokens = _tokenize(command)
    except ValueError:
        # Unparseable (e.g. unbalanced quotes): fail closed only if git/gh is involved.
        if MENTIONS_GIT_OR_GH.search(command):
            return "a git/gh command that cannot be parsed unambiguously"
        return None
    for segment in _segments(tokens):
        reason = _check_segment(segment)
        if reason:
            return reason
    return None


def main() -> int:
    try:
        payload = json.load(sys.stdin)
    except json.JSONDecodeError:
        return 0
    if payload.get("tool_name") != "Bash":
        return 0
    command = (payload.get("tool_input") or {}).get("command") or ""
    reason = find_violation(command)
    if reason:
        print(MESSAGE.format(reason=reason), file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
