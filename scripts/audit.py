#!/usr/bin/env python3
"""Plan and prepare an audit (the `/audit` skill drives this; no model is called here).

    audit.py plan   [--project-dir DIR] [--scope auto|diff|full] [--with|--without secondary]
                    [--allow-long]
    audit.py bundle [--project-dir DIR] [--scope auto|diff|full] [--with secondary]
                    [--allow-long] --out FILE

`plan` prints JSON: project, mode, privacy, the auditors that may run (each with its own scope
and base commit: coverage is per auditor), warnings, report path and, when an external auditor is
selected, the size of its bundle.
`bundle` writes the external-safe bundle (same gate and size guard as `plan`). Exit codes:
0 ok, 2 refused or not an ai-os project, 3 the bundle still holds an e-mail or secret.
"""

from __future__ import annotations

import argparse
import datetime
import json
import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path

from audit_bundle import Bundle, BundleLeakError, Source, build, git
from audit_policy import AuditorSpec, AuditRefusedError, AuditTarget, select
from blockinfo import BlockInfo, lens, read_block
from project_name import project_name
from scaffold_common import ai_os_root, machine_profile

LONG_GUARD_TOKENS = 250_000  # OpenAI doubles the price above 272K input tokens
SCOPES = ("auto", "diff", "full")


@dataclass(frozen=True)
class Context:
    """The audited project: ai-os root, repo, name, parsed `ai-os:` block, machine profile."""

    root: Path
    repo: Path
    name: str
    block: BlockInfo
    profile: str

    @property
    def target(self) -> AuditTarget:
        return AuditTarget(self.block.mode, self.block.privacy, self.name, self.profile)


def load_context(root: Path, repo: Path) -> Context:
    """Resolve the project from its `ai-os:` block; refuse a non-ai-os directory."""
    block, name = read_block(repo), project_name(repo)
    if block is None or name is None:
        raise AuditRefusedError(
            f"{repo}: no `ai-os:` block or `autoMemoryDirectory`; this is not an ai-os project "
            "(declare the block in the project's CLAUDE.md first)"
        )
    return Context(root, repo, name, block, machine_profile(root))


def _report_meta(text: str) -> dict[str, str]:
    """Flat `key: value` lines of a report's frontmatter."""
    match = re.match(r"\A---\n(.*?)\n---", text, re.DOTALL)
    pairs = (line.partition(":") for line in (match.group(1).splitlines() if match else []))
    values = {key.strip(): re.sub(r"\s+#.*$", "", value).strip() for key, _, value in pairs}
    return {key: value for key, value in values.items() if value}


def _reports_newest_first(root: Path, project: str) -> list[dict[str, str]]:
    """Frontmatters of this project's reports, newest first (date, then same-day run number).

    The run number comes from the known project name, never from a generic pattern: for the
    projects `demo` and `demo-2`, the file `…-demo-2.md` is run 2 of one and run 1 of the other,
    and the `projekt:` field decides which.
    """
    pattern = re.compile(rf"^(\d{{4}}-\d{{2}}-\d{{2}})-{re.escape(project)}(?:-(\d+))?\.md$")
    found = []
    for path in (root / "audits").glob("*.md"):
        match = pattern.match(path.name)
        meta = _report_meta(path.read_text()) if match else {}
        if match and meta.get("projekt", project) == project:
            found.append(((match.group(1), int(match.group(2) or 1)), meta))
    return [meta for _, meta in sorted(found, key=lambda item: item[0], reverse=True)]


def last_audited_commit(root: Path, project: str, auditor: str) -> str | None:
    """The commit this auditor last finished a full review of, from the newest report that says so.

    New reports carry `commit_<auditor>: <sha>` for every auditor that finished. A legacy report
    has one `commit:` that counts for the auditors named in its `audytorzy:` line.
    """
    sha = r"[0-9a-f]{7,40}"
    for meta in _reports_newest_first(root, project):
        own = meta.get(f"commit_{auditor}", "")
        if re.fullmatch(sha, own):
            return own
        named = re.findall(r"([A-Za-z][\w-]*) \(", meta.get("audytorzy", ""))
        if auditor in named and re.fullmatch(sha, meta.get("commit", "")):
            return meta["commit"]
    return None


def commit_exists(repo: Path, commit: str) -> bool:
    """True if the commit exists in the repo."""
    try:
        git(repo, "cat-file", "-e", f"{commit}^{{commit}}")
    except RuntimeError:
        return False
    return True


def resolve_scope(
    repo: Path, requested: str, base: str | None, auditor: str
) -> tuple[str, str | None]:
    """Choose `diff` (from the auditor's base) or `full`; forced diff needs coverage."""
    usable = base if base and commit_exists(repo, base) else None
    if requested == "full":
        return "full", None
    if requested == "diff" and usable is None:
        raise AuditRefusedError(
            f"--scope diff: `{auditor}` has no previous report with its own `commit_{auditor}:` "
            "(use full)"
        )
    return ("diff", usable) if usable else ("full", None)


def report_path(root: Path, project: str, today: datetime.date) -> Path:
    """Next free `audits/YYYY-MM-DD-<project>[-N].md` path (never overwrites)."""
    stem = f"{today.isoformat()}-{project}"
    path = root / "audits" / f"{stem}.md"
    number = 2
    while path.exists():
        path = root / "audits" / f"{stem}-{number}.md"
        number += 1
    return path


def head_commit(repo: Path) -> str | None:
    """HEAD of the audited repo, or None."""
    try:
        return git(repo, "rev-parse", "HEAD").strip()
    except RuntimeError:
        return None


DIRTY_WARNING = (
    "uncommitted changes in tracked files: the auditors read them, but the report's "
    "commit lines name HEAD; commit first so the next diff audit starts from what was read"
)


def _dirty_warning(repo: Path) -> list[str]:
    """Bundles read tracked files as they are on disk, while `head` names the last commit."""
    try:
        dirty = git(repo, "status", "--porcelain", "--untracked-files=no").strip()
    except RuntimeError:
        return []
    if not dirty:
        return []
    return [DIRTY_WARNING]


def external_bundle(ctx: Context, scope: str, base: str | None) -> Bundle:
    """Build the filtered bundle for the external auditor from its own scope and base."""
    return build(Source(ctx.root, ctx.repo, ctx.name, base if scope == "diff" else None))


def describe(spec: AuditorSpec, scope: str, base: str | None) -> dict:
    """One auditor's entry in the `plan` JSON (name, kind, external, model, scope, base)."""
    keys = ("model", "effort", "script")
    return (
        {"name": spec.name, "kind": spec.kind, "external": spec.external}
        | {k: spec.config[k] for k in keys if k in spec.config}
        | {"scope": scope, "base": base}
    )


@dataclass(frozen=True)
class PlanRequest:
    """Options of `plan`: scope, `--with`/`--without secondary`, `--allow-long`, date."""

    scope: str = "auto"
    with_secondary: bool = False
    without_secondary: bool = False
    allow_long: bool = False
    today: datetime.date | None = None


def plan(ctx: Context, request: PlanRequest) -> dict:
    """Each auditor gets its own scope: coverage is per auditor, not per report."""
    selection = select(
        ctx.root,
        ctx.target,
        with_secondary=request.with_secondary,
        without_secondary=request.without_secondary,
    )
    entries = []
    for spec in selection.auditors:
        base = last_audited_commit(ctx.root, ctx.name, spec.name)
        scope, used = resolve_scope(ctx.repo, request.scope, base, spec.name)
        entries.append(describe(spec, scope, used))
    result = {
        "project": ctx.name,
        "mode": ctx.block.mode,
        "privacy": ctx.block.privacy,
        "lens": lens(ctx.block.mode, ctx.block.privacy, ctx.block.audience),
        "audience": ctx.block.audience,
        "machine_profile": ctx.profile,
        "auditors": entries,
        "warnings": list(selection.warnings) + _dirty_warning(ctx.repo),
        "head": head_commit(ctx.repo),
        "report": str(report_path(ctx.root, ctx.name, request.today or datetime.date.today())),
    }
    external = next((entry for entry in entries if entry["external"]), None)
    if external:  # one external auditor today; a second one would need its own bundle
        bundle = external_bundle(ctx, external["scope"], external["base"])
        result["bundle"] = {
            "files": len(bundle.files),
            "omitted": len(bundle.skipped),
            "tokens_estimate": bundle.tokens,
        }
        check_size(bundle.tokens, allow_long=request.allow_long)
        if external["scope"] == "diff" and not bundle.files:
            result["warnings"].append(f"no changes since the last `{external['name']}` audit")
    return result


def check_size(tokens: int, *, allow_long: bool) -> None:
    """The long-context guard; `plan`, `bundle` and the sender all apply it."""
    if tokens > LONG_GUARD_TOKENS and not allow_long:
        raise AuditRefusedError(
            f"bundle ≈ {tokens} tokens > {LONG_GUARD_TOKENS}: above 272k tokens "
            "OpenAI bills 2× input and 1.5× output; use --scope diff or --allow-long"
        )


@dataclass(frozen=True)
class BundleRequest:
    """Options of `bundle`: scope, `--with secondary`, `--allow-long`."""

    scope: str = "auto"
    with_secondary: bool = False
    allow_long: bool = False


def write_bundle(ctx: Context, out: Path, request: BundleRequest) -> Bundle:
    """Write the external-safe bundle to a 0600 file after the same gate and size guard as
    `plan`; a refused bundle writes nothing."""
    selection = select(ctx.root, ctx.target, with_secondary=request.with_secondary)
    external = next((spec for spec in selection.auditors if spec.external), None)
    if external is None:
        raise AuditRefusedError("no external auditor selected; a bundle is not needed")
    base = last_audited_commit(ctx.root, ctx.name, external.name)
    scope, base = resolve_scope(ctx.repo, request.scope, base, external.name)
    bundle = external_bundle(ctx, scope, base)
    check_size(bundle.tokens, allow_long=request.allow_long)
    out.parent.mkdir(parents=True, exist_ok=True)
    descriptor = os.open(out, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    os.fchmod(descriptor, 0o600)  # an existing file keeps its mode through O_CREAT
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        handle.write(bundle.text)
    return bundle


def build_parser() -> argparse.ArgumentParser:
    """Command line of `audit.py` (`plan`, `bundle`)."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("plan", "bundle"):
        cmd = sub.add_parser(name)
        cmd.add_argument("--project-dir", type=Path, default=Path.cwd())
        cmd.add_argument("--scope", choices=SCOPES, default="auto")
    for name in ("plan", "bundle"):
        sub.choices[name].add_argument("--with", dest="with_role", choices=["secondary"])
    sub.choices["plan"].add_argument("--without", dest="without_role", choices=["secondary"])
    for name in ("plan", "bundle"):
        sub.choices[name].add_argument("--allow-long", action="store_true")
    sub.choices["bundle"].add_argument("--out", type=Path, required=True)
    return parser


def main(
    argv: list[str] | None = None,
    root: Path | None = None,
    today: datetime.date | None = None,
) -> int:
    """Entry point: exit 0 ok, 2 refused or not an ai-os project, 3 bundle failed its scan."""
    args = build_parser().parse_args(argv)
    try:
        ctx = load_context(root or ai_os_root(), args.project_dir.resolve())
        if args.command == "plan":
            request = PlanRequest(
                scope=args.scope,
                with_secondary=args.with_role == "secondary",
                without_secondary=args.without_role == "secondary",
                allow_long=args.allow_long,
                today=today,
            )
            print(json.dumps(plan(ctx, request), indent=2, ensure_ascii=False))
        else:
            request = BundleRequest(args.scope, args.with_role == "secondary", args.allow_long)
            bundle = write_bundle(ctx, args.out, request)
            print(f"{args.out}: {len(bundle.files)} files, ≈ {bundle.tokens} tokens")
    except (AuditRefusedError, RuntimeError) as error:
        print(f"audit: refused: {error}", file=sys.stderr)
        return 2
    except BundleLeakError as error:
        print(f"audit: bundle blocked: {error}", file=sys.stderr)
        return 3
    return 0


if __name__ == "__main__":
    sys.exit(main())
