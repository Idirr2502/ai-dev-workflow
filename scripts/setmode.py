"""`set-mode`: move an existing prototype project to production without overwriting files.

Every template file falls in one of four classes:
- create-if-missing: hooks, `.pre-commit-config.yaml`, a missing `settings.json`;
- append-idempotent: `.gitignore` / `.git/info/exclude` lines;
- propose: when the file exists and differs, `<file>.ai-os-proposed` is written next to it
  (`pyproject.toml` gets only the `[tool.*]` snippet, `settings.json` a merged JSON);
  an existing proposal with other content (a merge in progress) is kept, never overwritten;
- block edit: `tryb: prototyp` -> `produkcja` plus the standards import, only with
  `--update-block` (the caller shows the diff and waits for the user's OK first).
`--dry-run` writes nothing and prints the plan. Codegraph is opt-in (`--codegraph tak`).
"""

from __future__ import annotations

import difflib
import json
import re
from dataclasses import dataclass
from pathlib import Path

import codegraph_opt
from blockinfo import BLOCK_FILES, BlockInfo, block_spans, declares, format_auditors, read_block
from scaffold_common import (
    NO_ATTRIBUTION,
    PROPOSED_PATTERN,
    REPO,
    Runner,
    ScaffoldError,
    append_lines,
    git_exclude_path,
    machine_profile,
    missing_lines,
    no_traces,
)

PROPOSED = ".ai-os-proposed"
STANDARDS_IMPORT = "@~/ai-os/standards/production.md"
SNIPPET_START = "[tool.pytest.ini_options]"
MAX_DIFF_LINES = 40
TRYB_LINE = re.compile(r"^([ \t]*tryb:[ \t]*)\S+", re.MULTILINE)
AUDITORS_LINE = re.compile(r"^([ \t]*audytorzy:).*$", re.MULTILINE)


@dataclass
class Action:
    kind: str  # create | propose | keep | append | block
    path: Path  # relative to the project
    content: str = ""
    diff: str = ""
    lines: tuple[str, ...] = ()
    mode: int | None = None


def unified_diff(old: str, new: str, name: str) -> str:
    diff = difflib.unified_diff(
        old.splitlines(keepends=True), new.splitlines(keepends=True), f"a/{name}", f"b/{name}"
    )
    return "".join(list(diff)[:MAX_DIFF_LINES])


def managed_files(template: Path) -> list[Path]:
    """Template files handled as create-if-missing / propose (settings.json is merged)."""
    return sorted(
        path.relative_to(template)
        for path in template.rglob("*")
        if path.is_file()
        and "__pycache__" not in path.parts
        and (
            ".claude/hooks" in path.as_posix()
            or path.name in {".pre-commit-config.yaml", ".mcp.json"}
        )
    )


def file_actions(project: Path, template: Path) -> list[Action]:
    actions = []
    for relative in managed_files(template):
        source = template / relative
        wanted, target = source.read_text(), project / relative
        mode = source.stat().st_mode & 0o777
        if not target.exists():
            actions.append(Action("create", relative, wanted, mode=mode))
        elif target.read_text() != wanted:
            actions.append(
                Action(
                    "propose",
                    relative,
                    wanted,
                    unified_diff(target.read_text(), wanted, str(relative)),
                )
            )
    return actions


def merge_settings(existing: dict, wanted: dict) -> dict:
    """Merge template settings into existing ones: union of deny rules, new hook groups, env."""
    merged = json.loads(json.dumps(existing))
    deny = merged.setdefault("permissions", {}).setdefault("deny", [])
    deny += [rule for rule in wanted.get("permissions", {}).get("deny", []) if rule not in deny]
    for key, value in wanted.get("env", {}).items():
        merged.setdefault("env", {}).setdefault(key, value)
    for event, groups in wanted.get("hooks", {}).items():
        have = merged.setdefault("hooks", {}).setdefault(event, [])
        known = {hook.get("command") for group in have for hook in group.get("hooks", [])}
        have += [g for g in groups if not known & {h.get("command") for h in g.get("hooks", [])}]
    return merged


def settings_action(project: Path, template: Path) -> Action | None:
    relative = Path(".claude/settings.json")
    wanted_text = (template / relative).read_text()
    target = project / relative
    if not target.exists():
        return Action("create", relative, wanted_text)
    try:
        existing = json.loads(target.read_text())
    except json.JSONDecodeError as error:
        raise ScaffoldError(f"{target} is not valid JSON: {error}") from error
    merged = merge_settings(existing, json.loads(wanted_text))
    if merged == existing:
        return None
    new_text = json.dumps(merged, indent=2, ensure_ascii=False) + "\n"
    return Action(
        "propose", relative, new_text, unified_diff(target.read_text(), new_text, str(relative))
    )


def pyproject_action(project: Path, template: Path) -> Action:
    text = (template / "pyproject.toml").read_text()
    snippet = (
        "# Proposed by ai-os set-mode: merge the sections below into pyproject.toml by hand.\n"
        "# Also add to [dependency-groups] dev: pytest-cov, pyright, pre-commit.\n\n"
        + text[text.index(SNIPPET_START) :]
    )
    return Action(
        "propose", Path("pyproject.toml"), snippet, "(new [tool.*] snippet; no TOML merge)"
    )


def ignore_action(project: Path, info: BlockInfo) -> Action | None:
    if no_traces(info):
        target = git_exclude_path(project)
        lines = [".claude/", ".mcp.json", ".codegraph/", "CLAUDE.local.md", PROPOSED_PATTERN]
    else:
        target = Path(".gitignore")
        lines = [".codegraph/", ".claude/settings.local.json", PROPOSED_PATTERN]
    missing = missing_lines(project / target, lines)
    return Action("append", target, lines=tuple(missing)) if missing else None


def attribution_action(project: Path, info: BlockInfo) -> Action | None:
    """Work repos: no `Co-Authored-By` trailer (in the excluded `settings.local.json`)."""
    if not no_traces(info):
        return None
    relative = Path(".claude/settings.local.json")
    target = project / relative
    try:
        existing = json.loads(target.read_text()) if target.exists() else {}
    except json.JSONDecodeError as error:
        raise ScaffoldError(f"{target} is not valid JSON: {error}") from error
    if "attribution" in existing:
        return None
    new_text = json.dumps({**existing, "attribution": NO_ATTRIBUTION}, indent=2) + "\n"
    if not target.exists():
        return Action("create", relative, new_text)
    return Action(
        "propose", relative, new_text, unified_diff(target.read_text(), new_text, str(relative))
    )


def _switch_blocks(text: str, auditors: str) -> str:
    """Set `tryb: produkcja` and the auditors inside every declaring block, nowhere else."""
    lines = text.splitlines(keepends=True)
    for start, end in block_spans([line.rstrip("\r\n") for line in lines]):
        body = "".join(lines[start:end])
        if not declares(body):
            continue
        body = TRYB_LINE.sub(r"\1produkcja", body, count=1)
        body = AUDITORS_LINE.sub(lambda m: f"{m.group(1)} {auditors}", body, count=1)
        lines[start:end] = body.splitlines(keepends=True)
    return "".join(lines)


def block_actions(project: Path, info: BlockInfo, profile: str = "home") -> list[Action]:
    """One edit per block file that declares; the standards import goes to `info.file` only.

    Every agreeing block changes together, so the declaration never splits into two.
    """
    auditors = format_auditors("produkcja", info.privacy, profile)
    actions = []
    for name in BLOCK_FILES:
        path = project / name
        if not path.is_file():
            continue
        old = path.read_text()
        new = _switch_blocks(old, auditors)
        if path == info.file and STANDARDS_IMPORT not in new:
            new = new.rstrip("\n") + f"\n\n{STANDARDS_IMPORT}\n"
        if new != old:
            actions.append(Action("block", Path(name), new, unified_diff(old, new, name)))
    return actions


def keep_edited_proposal(project: Path, action: Action) -> Action:
    """A proposal that already exists with other content may hold the user's half-done merge:
    it is kept, and the report says how to regenerate it."""
    if action.kind != "propose":
        return action
    existing = project / action.path.with_name(action.path.name + PROPOSED)
    if existing.is_file() and existing.read_text() != action.content:
        return Action("keep", action.path)
    return action


def plan_set_mode(project: Path, refresh: bool, profile: str = "home") -> list[Action]:
    """The ordered action list; the block edit is always last, so a failure never half-migrates."""
    return [
        keep_edited_proposal(project, action)
        for action in _planned_actions(project, refresh, profile)
    ]


def _planned_actions(project: Path, refresh: bool, profile: str) -> list[Action]:
    info = read_block(project)
    if info is None:
        raise ScaffoldError(
            "no `ai-os:` block (tryb + prywatnosc) in CLAUDE.md or CLAUDE.local.md"
        )
    wanted_mode = "produkcja" if refresh else "prototyp"
    if info.mode != wanted_mode:
        raise ScaffoldError(f"project mode is `{info.mode}`; expected `{wanted_mode}`")
    if not refresh and info.privacy == "praca" and info.file.name == "CLAUDE.md":
        raise ScaffoldError(
            "a `praca` (work) project has its block in CLAUDE.md (tracked in git): move it to "
            "CLAUDE.local.md, add CLAUDE.local.md to .git/info/exclude, then rerun set-mode"
        )
    template = REPO / "templates" / "production"
    actions = file_actions(project, template)
    if settings := settings_action(project, template):
        actions.append(settings)
    if refresh:
        return actions
    optional = [attribution_action(project, info), ignore_action(project, info)]
    return [
        *actions,
        pyproject_action(project, template),
        *filter(None, optional),
        *block_actions(project, info, profile),
    ]


def describe(action: Action, update_block: bool) -> str:
    verbs = {
        "create": "will create",
        "propose": f"will write a proposal next to the existing file ({PROPOSED})",
        "keep": f"its {PROPOSED} differs from a fresh one (edited by hand?) and is left as "
        "it is; delete it to regenerate",
        "append": "will append lines: " + ", ".join(action.lines),
        "block": "will change the block tryb→produkcja (mode→production)"
        + ("" if update_block else " (only with --update-block)"),
    }
    text = f"- {action.kind}: {action.path} — {verbs[action.kind]}"
    return text + (f"\n{action.diff}" if action.diff else "")


def apply_action(project: Path, action: Action, update_block: bool) -> None:
    target = project / action.path
    if action.kind == "create":
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(action.content)
        if action.mode:
            target.chmod(action.mode)
    elif action.kind == "propose":
        target.with_name(target.name + PROPOSED).write_text(action.content)
    elif action.kind == "append":
        append_lines(target, list(action.lines))
    elif action.kind == "block" and update_block:
        target.write_text(action.content)


def run_set_mode(args, root: Path, runner: Runner) -> str:
    project = args.path.expanduser().resolve()
    actions = plan_set_mode(project, args.refresh, machine_profile(root))
    report = [describe(a, args.update_block) for a in actions] or ["- nothing to do"]
    if args.codegraph == "tak":
        report.append("- codegraph: will enable (.mcp.json, ignore entries, index)")
    if args.dry_run:
        return "DRY-RUN (nothing written):\n" + "\n".join(report)
    for action in actions:
        apply_action(project, action, args.update_block)
    notes = ["Applied:\n" + "\n".join(report)]
    if args.codegraph == "tak":
        done, warnings = codegraph_opt.enable(project, runner)
        notes += [f"codegraph: {item}" for item in [*done, *warnings]]
    if not args.refresh:
        notes.append(
            "Next: merge `pyproject.toml.ai-os-proposed` and other `*.ai-os-proposed` "
            "(after the user's OK), then `uv sync` and `uv run pre-commit install`."
        )
    return "\n".join(notes)
