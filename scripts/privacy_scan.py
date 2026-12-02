"""Shared text scan for e-mail addresses and secrets.

Used by `audit_bundle.py` (anything that leaves the machine for an external auditor) and by
the private export and packaging tools. A finding is a reason to stop, never to quietly continue.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Finding:
    """One scan hit: path, rule, snippet."""

    path: str
    rule: str
    snippet: str


REDACTED_TERM = "[private-term]"
PRIVATE_TERMS_FILE = Path("state") / "private-terms"
EMAIL = re.compile(r"(?<![\\\w.+-])[A-Za-z0-9._+-]+@([A-Za-z0-9-]+\.)+[A-Za-z]{2,}")
# RFC 2606 / 6761: reserved names that can never be a real mailbox.
HARMLESS_EMAIL = re.compile(
    r"@(example\.(com|org|net)|anthropic\.com|([a-z0-9-]+\.)*(example|invalid|test|localhost))$",
    re.IGNORECASE,
)
# detect-secrets convention: a reviewed fake secret carries this on its own line.
ALLOWLIST_PRAGMA = "pragma: allowlist secret"
# A whole quoted value that only points at a variable (`"$APP_TOKEN"`, `"${APP_TOKEN:-}"`,
# `'$env:APP_TOKEN'`, `%APP_TOKEN%`) holds no secret. Case-sensitive on
# purpose: env names are upper-case, `"$ecretPassw0rd"` is a literal and stays a finding.
_VARIABLE_REFERENCE = (
    r"(?-i:\$\{?[A-Z_][A-Z0-9_]*(?::?[-=?+][^}'\"\s]*)?\}?|\$env:\w+|\{env:\w+\}|%\w+%)"
)
SECRETS = (
    re.compile(r"sk-[A-Za-z0-9_-]{20,}"),
    re.compile(r"gh[pousr]_[A-Za-z0-9]{30,}|github_pat_[A-Za-z0-9_]{30,}"),
    re.compile(r"AKIA[0-9A-Z]{16}|AIza[0-9A-Za-z_-]{30,}|xox[baprs]-[A-Za-z0-9-]{10,}"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    re.compile(
        r"""(?i)(api[_-]?key|secret|passwd|password|token)\s*[:=]\s*['"]"""
        rf"(?!{_VARIABLE_REFERENCE}['\"])"
        r"""[^'"\s]{12,}['"]"""
    ),
)


_REMOTE_PATH = re.compile(r"[~\w.-]+(?:/[~\w.-]+)+|[~\w.-]+\.git\b")


def _is_git_remote(text: str, match: re.Match[str]) -> bool:
    """`git@host:owner/repo.git` and `ssh://git@host/...` are remotes, not mailboxes.

    A colon alone is not enough (`git@host:(contact)` stays a finding): what follows must
    look like a repository path.
    """
    if not match.group(0).startswith("git@"):
        return False
    rest = text[match.end() :]
    return rest.startswith("/") or (rest.startswith(":") and bool(_REMOTE_PATH.match(rest[1:])))


def _has_real_local_part(address: str) -> bool:
    """`+@pytest.mark.x` is a decorator on an added diff line, not a mailbox."""
    return re.search(r"[A-Za-z0-9]", address.partition("@")[0]) is not None


def _allowlisted(text: str, match: re.Match[str]) -> bool:
    """The line holding the match carries the allowlist pragma."""
    start = text.rfind("\n", 0, match.start()) + 1
    end = text.find("\n", match.end())
    return ALLOWLIST_PRAGMA in text[start : end if end != -1 else len(text)]


def scan_text(path: str, text: str) -> list[Finding]:
    """E-mails (except harmless ones) and secret-looking strings in one text."""
    findings = [
        Finding(path, "e-mail address", match.group(0))
        for match in EMAIL.finditer(text)
        if not HARMLESS_EMAIL.search(match.group(0))
        and not _is_git_remote(text, match)
        and _has_real_local_part(match.group(0))
    ]
    for pattern in SECRETS:
        findings += [
            Finding(path, "secret pattern", m.group(0)[:12] + "…")
            for m in pattern.finditer(text)
            if not _allowlisted(text, m)
        ]
    return findings


# Polish letters match with and without diacritics: `zolc` also finds `żółć`.
_FOLD = {"ą": "a", "ć": "c", "ę": "e", "ł": "l", "ń": "n", "ó": "o", "ś": "s", "ź": "z", "ż": "z"}
_CLASSES = {"a": "aą", "c": "cć", "e": "eę", "l": "lł", "n": "nń", "o": "oó", "s": "sś", "z": "zźż"}


def _fold(term: str) -> str:
    parts = []
    for char in term:
        base = _FOLD.get(char.lower(), char.lower())
        parts.append(f"[{_CLASSES[base]}]" if base in _CLASSES else re.escape(char))
    return "".join(parts)


def load_private_terms(root: Path) -> re.Pattern[str] | None:
    """Pattern for the names listed in `<root>/state/private-terms`; None if there is no list.

    The list is data, never code: this module may be shared, the names must not be.
    """
    try:
        lines = (root / PRIVATE_TERMS_FILE).read_text().splitlines()
    except OSError:
        return None
    terms = [line.strip() for line in lines if line.strip() and not line.strip().startswith("#")]
    if not terms:
        return None
    return re.compile("|".join(_fold(term) for term in terms), re.IGNORECASE)


def redact_private_terms(text: str, terms: re.Pattern[str]) -> str:
    """Replace names of private projects, the owner's name and home paths."""
    return terms.sub(REDACTED_TERM, text)
