"""Build the text an external auditor may see: filtered by path, scrubbed, scanned.

Nothing here talks to a model. The bundle is the only thing that leaves the machine for an
external auditor (`scripts/audit_openai.py` re-checks it before sending).

Rules, in order:
- only git-tracked files; symlinks, binary and oversized files are skipped (and listed);
- never: secrets-like files, lockfiles, `.codegraph/`, and for the ai-os repo itself personal
  notes (`projects/ , inbox/, journal/, research/, audits/, state/`, profile, journal, handoff);
- never: markdown files whose frontmatter says `prywatnosc: praca`;
- names of *other* `praca` projects are replaced with `[praca-project]` (in paths too), and the
  free-text `odbiorcy:` value with `[redacted]`;
- the final text is scanned for e-mails and secrets; any finding aborts (no partial bundles).
"""

from __future__ import annotations

import fnmatch
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

from privacy_scan import Finding, load_private_terms, redact_private_terms, scan_text

MAX_FILE_BYTES = 200_000
CHARS_PER_TOKEN = 3.5
REDACTED_NAME = "[praca-project]"
SKIP_PREFIXES = (".git/", ".codegraph/", ".venv/", "node_modules/", "dist/")
SKIP_NAMES = (
    ".env", ".env.*", "*.key", "*.pem", "*.lock", "package-lock.json", "*.min.js",
    "settings.local.json", "CLAUDE.local.md",
)  # fmt: skip
AI_OS_PREFIXES = ("projects/", "inbox/", "journal/", "research/", "audits/", "state/")
AI_OS_FILES = ("memory/profile.md", "docs/journal.md", "docs/handoff.md", "goals.md")
FRONTMATTER = re.compile(r"\A---\n(.*?)\n---", re.DOTALL)
PRACA_FIELD = re.compile(r"^[ \t]*prywatnosc:[ \t]*[\"']?praca[\"']?[ \t]*(#.*)?$", re.MULTILINE)
# a line of a work note, also as it appears in a diff (`-prywatnosc: praca`, ` prywatnosc: praca`)
PRACA_LINE = re.compile(r"^[ \t+-]*prywatnosc:[ \t]*[\"']?praca", re.MULTILINE)
# the free-text audience may name an employer or a team; only "declared or not" may leave
AUDIENCE_LINE = re.compile(r"^([ \t+-]*odbiorcy:)[^\n]*$", re.MULTILINE)


class BundleLeakError(Exception):
    """The scrubbed text still contains an e-mail or a secret: nothing is sent."""

    def __init__(self, findings: list[Finding]) -> None:
        self.findings = findings
        listing = "; ".join(f"{f.path}: {f.rule}" for f in findings[:10])
        super().__init__(f"{len(findings)} finding(s) in the bundle: {listing}")


@dataclass(frozen=True)
class Bundle:
    """The text an external auditor may see, the files in it and the skipped ones."""

    text: str
    files: list[str]
    skipped: list[str]

    @property
    def tokens(self) -> int:
        return estimate_tokens(self.text)


def estimate_tokens(text: str) -> int:
    """Rough input-token count of a text (bytes / 3.5), the unit of the size guard."""
    return int(len(text.encode()) / CHARS_PER_TOKEN)


def has_praca_frontmatter(text: str) -> bool:
    """True for `prywatnosc: praca` in the frontmatter, whatever the editor did to the file.

    BOM, CRLF line endings, quotes and a trailing comment must not open the filter.
    """
    text = text.lstrip("\ufeff").replace("\r\n", "\n")
    match = FRONTMATTER.match(text)
    return bool(match and PRACA_FIELD.search(match.group(1)))


def praca_projects(root: Path) -> set[str]:
    """Names of ai-os projects whose README says `prywatnosc: praca`."""
    names = set()
    for readme in sorted((root / "projects").glob("*/README.md")):
        try:
            if has_praca_frontmatter(readme.read_text(errors="replace")):
                names.add(readme.parent.name)
        except OSError:
            continue
    return names


def is_excluded(path: str, *, ai_os: bool) -> bool:
    """Path rules: never secrets, lockfiles, personal notes of the ai-os repo."""
    name = path.rsplit("/", 1)[-1]
    if path.startswith(SKIP_PREFIXES) or any(fnmatch.fnmatch(name, p) for p in SKIP_NAMES):
        return True
    return ai_os and (path.startswith(AI_OS_PREFIXES) or path in AI_OS_FILES)


def redact_names(text: str, names: set[str]) -> str:
    """Replace names of other `praca` projects with `[praca-project]`."""
    for name in sorted(names, key=len, reverse=True):
        pattern = rf"(?<![A-Za-z0-9]){re.escape(name)}(?![A-Za-z0-9])"
        text = re.sub(pattern, REDACTED_NAME, text, flags=re.IGNORECASE)
    return text


def git(repo: Path, *args: str, literal: bool = False) -> str:
    """Run git; paths come out as UTF-8 (not octal escapes) and `literal` stops glob expansion."""
    command = ["git", "-C", str(repo), "-c", "core.quotepath=false"]
    if literal:
        command.append("--literal-pathspecs")
    run = subprocess.run([*command, *args], capture_output=True, text=True, check=False)
    if run.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)}: {run.stderr.strip()}")
    return run.stdout


def _read_text(repo: Path, relative: str) -> str | None:
    """File content as text, or None for symlinks, outside-repo paths, binary and huge files."""
    path = repo / relative
    if path.is_symlink() or not path.is_file():
        return None
    if not path.resolve().is_relative_to(repo.resolve()) or path.stat().st_size > MAX_FILE_BYTES:
        return None
    try:
        data = path.read_bytes()
        return None if b"\0" in data else data.decode()
    except (OSError, UnicodeDecodeError):
        return None


@dataclass(frozen=True)
class Source:
    """What to bundle: the audited repo, the ai-os root (for `praca` names), how and since when."""

    root: Path
    repo: Path
    own_name: str | None = None
    base: str | None = None  # None = full contents; a commit = diff since it


def _candidate_files(source: Source) -> list[str]:
    ai_os = source.repo.resolve() == source.root.resolve()
    if source.base:
        listing = git(source.repo, "diff", "--name-only", "--no-renames", "-z", source.base)
    else:
        listing = git(source.repo, "ls-files", "-z")
    # NUL-separated: git quotes non-ASCII names ("za\305\274...") in the line-based output
    return [n for n in listing.split("\0") if n and not is_excluded(n, ai_os=ai_os)]


def _base_text(source: Source, relative: str) -> str | None:
    """The file as it was at the diff base (None if it did not exist there).

    Read as bytes: a deleted binary file must not crash the build, it is simply not a note.
    """
    run = subprocess.run(
        ["git", "-C", str(source.repo), "show", f"{source.base}:{relative}"],
        capture_output=True,
        check=False,
    )
    return run.stdout.decode(errors="replace") if run.returncode == 0 else None


def _head(repo: Path) -> str:
    """HEAD of the bundled repo: with the project name it tells the sender where a bundle came
    from, so a bundle of another repo or an older commit is not sent by mistake."""
    try:
        return git(repo, "rev-parse", "HEAD").strip()
    except RuntimeError:
        return "none"


def build(source: Source) -> Bundle:
    """Build the filtered, scrubbed, scanned bundle (full or diff); a leak aborts it."""
    scrub = praca_projects(source.root) - {source.own_name}
    ai_os = source.repo.resolve() == source.root.resolve()
    terms = load_private_terms(source.root) if ai_os else None
    if ai_os and terms is None:
        raise RuntimeError(
            "state/private-terms is missing: an ai-os bundle needs the list of private names"
        )

    def clean(text: str) -> str:
        text = AUDIENCE_LINE.sub(r"\1 [redacted]", redact_names(text, scrub))
        return redact_private_terms(text, terms) if terms else text

    files, skipped, parts, findings = [], [], [], []
    for relative in _candidate_files(source):
        text = _read_text(source.repo, relative)
        deleted = source.base and not (source.repo / relative).exists()
        if text is None and not deleted:
            skipped.append(relative)
            continue
        was_work_note = source.base and has_praca_frontmatter(_base_text(source, relative) or "")
        if (text and has_praca_frontmatter(text)) or was_work_note:
            skipped.append(relative)  # a diff would carry the old text of a work note
            continue
        files.append(relative)
        if not source.base:
            part = clean(f"=== FILE: {relative} ===\n{text or ''}")
            findings += scan_text(relative, part)
            parts.append(part)
    if source.base and files:
        patch = git(
            source.repo,
            "diff",
            "-U20",
            "--no-renames",
            "--irreversible-delete",  # a deleted file costs its header, not its old text
            source.base,
            "--",
            *files,
            literal=True,
        )
        diff = clean(patch)
        findings += scan_text("diff", diff)
        parts.append(f"=== DIFF since {source.base} ===\n{diff}")
    if findings:
        raise BundleLeakError(findings)
    header = (
        f"=== BUNDLE: project {source.own_name or '-'} at {_head(source.repo)}; "
        f"{len(files)} file(s); "
        f"omitted (symlink/binary/large/private): {len(skipped)} ==="
    )
    return Bundle("\n\n".join([header, *parts]) + "\n", files, skipped)
