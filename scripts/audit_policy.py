"""Which auditors may run for a project, and the hard gate for external ones.

Auditors are roles (`claude-fresh`, `secondary`); `auditors/<role>.json` maps a role to an
implementation and declares whether the data leaves Anthropic (`external`). The gate is
fail-closed: a spec without an `external` field counts as external.

An external auditor may see a project only if it is private on a home machine, or if the user
listed the project in `state/approved-for-work` (a file only the user creates and edits).
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

from blockinfo import auditors

CLAUDE = "claude-fresh"
SECONDARY = "secondary"
APPROVAL_FILE = Path("state") / "approved-for-work"
NO_SECOND_FAMILY = "no second model family (audit by Anthropic models only)"


class AuditRefusedError(Exception):
    """The audit must not run as requested; the message says why and how to proceed."""


@dataclass(frozen=True)
class AuditorSpec:
    """One `auditors/<role>.json`: kind, `external` (missing = true), raw config."""

    name: str
    kind: str  # "agent" (Claude subagent) or "command" (script: bundle on stdin -> report)
    external: bool
    config: dict = field(default_factory=dict, compare=False)


@dataclass(frozen=True)
class Selection:
    """Result of `select`: the auditors that may run and the warnings."""

    auditors: list[AuditorSpec]
    warnings: list[str]


def load_spec(root: Path, name: str) -> AuditorSpec | None:
    """Read an auditor spec; None if the file is missing."""
    path = root / "auditors" / f"{name}.json"
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text())
    except (OSError, json.JSONDecodeError) as error:
        raise AuditRefusedError(f"{path}: unreadable auditor spec ({error})") from error
    return AuditorSpec(
        name=name,
        kind=str(data.get("kind", "command")),
        external=data.get("external", True) is not False,
        config=data,
    )


def approved_projects(root: Path) -> set[str]:
    """Names listed in `state/approved-for-work` (user-owned file)."""
    try:
        lines = (root / APPROVAL_FILE).read_text().splitlines()
    except OSError:
        return set()
    return {line.strip() for line in lines if line.strip() and not line.strip().startswith("#")}


def is_approved(root: Path, project: str | None) -> bool:
    """True if the project is listed in `state/approved-for-work`."""
    return project is not None and project in approved_projects(root)


def external_allowed(root: Path, privacy: str, project: str | None, profile: str) -> bool:
    """May an external auditor see this project? Private on a home machine, or approved."""
    private_at_home = privacy == "prywatny" and profile != "work"
    return private_at_home or is_approved(root, project)


@dataclass(frozen=True)
class AuditTarget:
    """What is being audited: from the project's `ai-os:` block and the machine profile."""

    mode: str
    privacy: str
    project: str | None
    profile: str


def select(
    root: Path,
    target: AuditTarget,
    *,
    with_secondary: bool = False,
    without_secondary: bool = False,
) -> Selection:
    """The audit matrix plus the hard gate for external auditors (`--with`/`--without`)."""
    if with_secondary and without_secondary:
        raise AuditRefusedError("--with secondary and --without secondary are mutually exclusive")
    mode, privacy, project, profile = target.mode, target.privacy, target.project, target.profile
    names = list(auditors(mode, privacy, profile))
    if with_secondary and SECONDARY not in names:
        names.append(SECONDARY)
    skipped = without_secondary and SECONDARY in names
    names = [name for name in names if not (without_secondary and name == SECONDARY)]
    allowed = external_allowed(root, privacy, project, profile)
    chosen: list[AuditorSpec] = []
    warnings: list[str] = []
    if skipped:
        warnings.append(f"secondary skipped on request; {NO_SECOND_FAMILY}")
    for name in names:
        spec = load_spec(root, name)
        if spec is None:
            if name == CLAUDE or with_secondary:
                raise AuditRefusedError(
                    f"auditors/{name}.json is missing; auditor `{name}` is not configured"
                )
            warnings.append(f"{name}: auditors/{name}.json is missing; {NO_SECOND_FAMILY}")
            continue
        if spec.external and not allowed:
            raise AuditRefusedError(
                f"external auditor `{name}` may not see project `{project}` "
                f"(prywatnosc: {privacy}, machine profile: {profile}); to unlock: "
                f"add the project to state/approved-for-work (user only), pass --with {SECONDARY}"
            )
        if spec.external and (privacy == "praca" or profile == "work"):
            warnings.append(
                f"{name} (external) sees the code of project `{project}`; approved "
                "in state/approved-for-work (praca project / work machine)"
            )
        chosen.append(spec)
    if SECONDARY not in [spec.name for spec in chosen] and not warnings_mention_second(warnings):
        warnings.append(NO_SECOND_FAMILY)
    return Selection(chosen, warnings)


def warnings_mention_second(warnings: list[str]) -> bool:
    """True if a warning already says there is no second model family."""
    return any(NO_SECOND_FAMILY in warning for warning in warnings)
