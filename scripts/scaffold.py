#!/usr/bin/env python3
"""Create an ai-os project from a template, or move a prototype to production.

    scaffold.py new <path> --mode produkcja|prototyp --privacy prywatny|praca [--no-ai-traces]
    scaffold.py set-mode <path> [--dry-run] [--refresh] [--update-block] [--codegraph tak|nie]

`new` never touches a non-empty directory. For work projects (and with `--no-ai-traces`) every
Claude file stays out of the repo (`CLAUDE.local.md`, `.git/info/exclude`). Environment steps
(`uv lock/sync`, `pre-commit install`, and `codegraph init` with `--codegraph tak`) go through
an injectable runner; their failures become warnings, never a half-aborted scaffold.
Set `AI_OS_ROOT` to point at another ai-os checkout (used by tests).
"""

from __future__ import annotations

import argparse
import datetime
import json
import keyword
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

import codegraph_opt
from blockinfo import MODES, PRIVACIES, format_auditors
from scaffold_common import (
    NO_ATTRIBUTION,
    PROPOSED_PATTERN,
    REPO,
    Runner,
    ScaffoldError,
    ai_os_root,
    append_lines,
    default_runner,
    machine_profile,
)
from setmode import run_set_mode
from templating import copy_template

NAME_PATTERN = re.compile(r"^[a-z][a-z0-9-]*$")

BOOTSTRAP_STEPS = (  # (label, command, timeout in seconds)
    ("uv lock", ["uv", "lock"], 300),
    ("uv sync", ["uv", "sync"], 900),
    ("pre-commit install", ["uv", "run", "--frozen", "pre-commit", "install"], 120),
)
RESERVED_PACKAGES = {"pytest", "ruff", "pyright", "pre_commit", "coverage", "hatchling", "uv"}


@dataclass
class Options:
    target: Path
    mode: str
    privacy: str
    no_traces: bool
    root: Path
    today: datetime.date
    name: str = ""
    package: str = ""
    profile: str = "home"
    codegraph: bool = False

    def __post_init__(self) -> None:
        self.name = self.target.name
        self.package = self.name.replace("-", "_")
        self.profile = machine_profile(self.root)
        self.no_traces = self.no_traces or self.privacy == "praca"

    @property
    def values(self) -> dict[str, str]:
        return {
            "name": self.name,
            "package": self.package,
            "prywatnosc": self.privacy,
            "audytorzy": format_auditors(self.mode, self.privacy, self.profile),
        }


@dataclass
class Result:
    created: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    def render(self) -> str:
        sections = [("Created", self.created), ("Warnings", self.warnings)]
        lines = [
            f"{title}:\n" + "\n".join(f"  - {item}" for item in items)
            for title, items in sections
            if items
        ]
        lines += [f"Next: {note}" for note in self.notes]
        return "\n".join(lines)


def validate(options: Options) -> list[str]:
    """Raise ScaffoldError for fatal problems; return non-fatal warnings."""
    if options.mode not in MODES or options.privacy not in PRIVACIES:
        raise ScaffoldError(f"mode must be one of {MODES}, privacy one of {PRIVACIES}")
    if not NAME_PATTERN.match(options.name) or not options.package.isidentifier():
        raise ScaffoldError(f"name `{options.name}` must match {NAME_PATTERN.pattern}")
    if keyword.iskeyword(options.package):
        raise ScaffoldError(f"`{options.package}` is a Python keyword")
    if options.package in sys.stdlib_module_names or options.package in RESERVED_PACKAGES:
        raise ScaffoldError(f"package `{options.package}` would shadow a library or tool")
    if options.target.exists() and not options.target.is_dir():
        raise ScaffoldError(f"{options.target} exists and is not a directory")
    if shutil.which("git") is None:
        raise ScaffoldError("`git` not found in PATH; scaffold needs `git init`")
    if options.target.exists() and any(options.target.iterdir()):
        raise ScaffoldError(f"{options.target} is not empty (for an existing project use set-mode)")
    if (options.root / "projects" / options.name).exists():
        raise ScaffoldError(f"projects/{options.name} already exists in ai-os")
    if str(options.target).startswith("/mnt/"):
        return ["path is on /mnt/ (Windows drive): keep production projects under ~/ (WSL ext4)"]
    return []


def untracked_claude_files(options: Options) -> list[str]:
    production = options.mode == "produkcja"
    if options.no_traces:
        base = ["CLAUDE.local.md", ".claude/", PROPOSED_PATTERN]
        return base + ([".mcp.json", ".codegraph/"] if production else [])
    return [".claude/settings.local.json", PROPOSED_PATTERN] + (
        [".codegraph/"] if production else []
    )


def hide_claude_files(options: Options) -> str:
    """Keep Claude/tool files out of git: `.git/info/exclude` (no traces) or `.gitignore`."""
    target = options.target / (".git/info/exclude" if options.no_traces else ".gitignore")
    append_lines(target, untracked_claude_files(options))
    return str(target.relative_to(options.target))


def memory_dir_setting(root: Path, name: str) -> str:
    path = root / "projects" / name / "memory"
    try:
        return "~/" + str(path.relative_to(Path.home()))
    except ValueError:
        return str(path)


def write_memory_pointer(options: Options) -> None:
    """`.claude/settings.local.json`: memory redirect (+ no commit attribution for work repos)."""
    claude_dir = options.target / ".claude"
    claude_dir.mkdir(exist_ok=True)
    data: dict = {"autoMemoryDirectory": memory_dir_setting(options.root, options.name)}
    if options.no_traces:
        data["attribution"] = NO_ATTRIBUTION
    (claude_dir / "settings.local.json").write_text(json.dumps(data, indent=2) + "\n")


def write_ai_os_notes(options: Options) -> str:
    """Create `projects/<name>/` in ai-os: README with frontmatter and the memory directory."""
    project_dir = options.root / "projects" / options.name
    (project_dir / "memory").mkdir(parents=True)
    (project_dir / "memory" / ".gitkeep").write_text("")
    (project_dir / "README.md").write_text(
        f"---\nprojekt: {options.name}\ntyp: projekt\nstatus: aktywny\n"
        f"data: {options.today.isoformat()}\nprywatnosc: {options.privacy}\n---\n\n"
        f"# {options.name}\n\nMode: {options.mode}, privacy: {options.privacy}.\n"
        "Goal and status: (fill in).\n"
    )
    return f"projects/{options.name}/ (in ai-os)"


def bootstrap_environment(options: Options, runner: Runner, result: Result) -> bool:
    """uv lock/sync and pre-commit install; failures become warnings. True if all succeeded."""
    for label, command, timeout in BOOTSTRAP_STEPS:
        ok, detail = runner(command, options.target, timeout)
        if not ok:
            result.warnings.append(f"{label} failed ({detail}); quality hooks are inactive")
            return False
    return True


def new_project(options: Options, runner: Runner = default_runner) -> Result:
    result = Result(warnings=validate(options))
    options.target.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q"], cwd=options.target, check=True)
    template = REPO / "templates" / ("production" if options.mode == "produkcja" else "prototype")
    result.created += [str(p) for p in copy_template(template, options.target, options.values)]
    if options.no_traces:
        (options.target / "CLAUDE.md").rename(options.target / "CLAUDE.local.md")
    result.created.append(f"{hide_claude_files(options)} (entries that hide Claude files)")
    write_memory_pointer(options)
    result.created.append(write_ai_os_notes(options))
    gates_ready = options.mode == "produkcja" and bootstrap_environment(options, runner, result)
    if options.codegraph:
        done, warnings = codegraph_opt.enable(options.target, runner)
        result.created += [f"codegraph: {item}" for item in done]
        result.warnings += [f"codegraph: {item}" for item in warnings]
    if options.mode != "produkcja":
        notes = "prototype: run `uv sync` when you need the environment"
    elif gates_ready:
        notes = "the first commit will run pre-commit"
    else:
        notes = "commit gates are inactive until `uv sync` and `pre-commit install` succeed"
    if options.codegraph:
        notes += "; approve the codegraph server from .mcp.json in the first session"
    result.notes.append(notes)
    return result


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    new = sub.add_parser("new", help="create a project from a template")
    new.add_argument("path", type=Path)
    new.add_argument("--mode", choices=MODES, required=True)
    new.add_argument("--privacy", choices=PRIVACIES, required=True)
    new.add_argument("--no-ai-traces", action="store_true", help="keep Claude files out of git")
    new.add_argument("--codegraph", choices=("tak", "nie"), default="nie", help="enable codegraph")
    sub.add_parser("profile", help="print the machine profile: home or work")
    move = sub.add_parser("set-mode", help="move a prototype to production (never overwrites)")
    move.add_argument("path", type=Path)
    move.add_argument("--dry-run", action="store_true")
    move.add_argument("--refresh", action="store_true", help="propose updated template hooks")
    move.add_argument("--update-block", action="store_true", help="switch `tryb:` in the block")
    move.add_argument("--codegraph", choices=("tak", "nie"), default="nie", help="enable codegraph")
    return parser


def main(argv: list[str] | None = None, runner: Runner = default_runner) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.command == "new":
            options = Options(
                args.path.expanduser().resolve(),
                args.mode,
                args.privacy,
                args.no_ai_traces,
                ai_os_root(),
                datetime.date.today(),
                codegraph=args.codegraph == "tak",
            )
            print(new_project(options, runner).render())
        elif args.command == "profile":
            print(machine_profile(ai_os_root()))
        else:
            print(run_set_mode(args, ai_os_root(), runner))
    except ScaffoldError as error:
        print(f"Error: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
