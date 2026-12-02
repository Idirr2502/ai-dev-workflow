"""Read and render the `ai-os:` block that declares a project's mode and privacy."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

BLOCK_FILES = ("CLAUDE.md", "CLAUDE.local.md")
MODES = ("prototyp", "produkcja")
PRIVACIES = ("prywatny", "praca")
_FIELD = r"^[ \t]*{name}:[ \t]*(\S+)"
_AUDIENCE = r"^[ \t]*odbiorcy:[ \t]*(.*)$"
_COMMENT = re.compile(r"\s+#.*$")


@dataclass(frozen=True)
class BlockInfo:
    file: Path
    mode: str
    privacy: str
    audience: str | None = None  # optional free text: who will run it ("other users")


def auditors(mode: str, privacy: str, profile: str = "home") -> list[str]:
    """Audit matrix from the global rules: roles, not models (`auditors/<role>.json` maps them).

    `secondary` (second model family, external) only for private production. On a `work`
    machine, or for a `praca` project, it is off by default; `audit_policy` can unlock it.
    """
    if profile != "work" and mode == "produkcja" and privacy == "prywatny":
        return ["claude-fresh", "secondary"]
    return ["claude-fresh"]


def lens(mode: str, privacy: str, audience: str | None) -> str:
    """How wide an audit looks: `full` adds the maintainability lens (see auditors/rubric.md).

    `full` for production, for work projects and for anything with a declared audience (others
    will run it). `basic` only for a private experiment nobody else runs.
    """
    if mode == "produkcja" or privacy == "praca" or audience:
        return "full"
    return "basic"


def format_auditors(mode: str, privacy: str, profile: str = "home") -> str:
    return "[" + ", ".join(auditors(mode, privacy, profile)) + "]"


def _field(text: str, name: str) -> str | None:
    match = re.search(_FIELD.format(name=name), text, re.MULTILINE)
    return match.group(1) if match else None


def _audience(body: str) -> str | None:
    match = re.search(_AUDIENCE, body, re.MULTILINE)
    if not match:
        return None
    value = _COMMENT.sub("", match.group(1)).strip().strip("\"'").strip()
    return value or None


def block_spans(lines: list[str]) -> list[tuple[int, int]]:
    """`[start, end)` line ranges of the indented body of every `ai-os:` block."""
    spans, index = [], 0
    while index < len(lines):
        header = lines[index]
        if not re.match(r"^[ \t]*ai-os:[ \t]*$", header):
            index += 1
            continue
        indent = len(header) - len(header.lstrip())
        start = index = index + 1
        while index < len(lines) and (
            not lines[index].strip() or len(lines[index]) - len(lines[index].lstrip()) > indent
        ):
            index += 1
        spans.append((start, index))
    return spans


def declares(body: str) -> bool:
    """A block body counts as a declaration when it has both `tryb` and `prywatnosc`."""
    return bool(_field(body, "tryb") and _field(body, "prywatnosc"))


def _block_bodies(text: str) -> list[str]:
    """The indented bodies of every `ai-os:` block, so an example elsewhere is never read."""
    lines = text.splitlines()
    return ["\n".join(lines[start:end]) for start, end in block_spans(lines)]


def read_block(project: Path) -> BlockInfo | None:
    """The project's declaration from the complete `ai-os:` blocks of all its block files.

    Only the lines inside an `ai-os:` block count. Two blocks that disagree (an example above
    the real declaration, or a tracked `CLAUDE.md` against a local `praca` one) are ambiguous,
    and an ambiguous declaration is no declaration: callers then ask instead of guessing a
    privacy level. `file` is the first file that declares it.
    """
    declared: dict[tuple[str, str, str | None], Path] = {}
    for name in BLOCK_FILES:
        path = project / name
        if not path.is_file():
            continue
        for body in _block_bodies(path.read_text(errors="replace")):
            if (mode := _field(body, "tryb")) and (privacy := _field(body, "prywatnosc")):
                declared.setdefault((mode, privacy, _audience(body)), path)
    if len(declared) != 1:
        return None
    (mode, privacy, audience), path = declared.popitem()
    return BlockInfo(path, mode, privacy, audience)
