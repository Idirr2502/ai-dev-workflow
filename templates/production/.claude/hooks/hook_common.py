"""Shared helpers for the project hooks (standard library only).

The hooks run before the project environment exists, so they must not import
anything that lives in the project's `.venv`.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import tempfile
from pathlib import Path


def project_dir() -> Path:
    return Path(os.environ.get("CLAUDE_PROJECT_DIR", ".")).resolve()


def venv_bin(project: Path, name: str) -> Path:
    return project / ".venv" / "bin" / name


def _marker(key: str) -> Path:
    digest = hashlib.sha1(key.encode()).hexdigest()[:16]  # noqa: S324 - not a security use
    return Path(tempfile.gettempdir()) / f"ai-os-hook-{digest}"


def warn_once(session_id: str, key: str) -> bool:
    """Return True the first time `(session_id, key)` is seen, False afterwards.

    Without a session id every call counts as the first one (better a repeated
    warning than a silent hook).
    """
    if not session_id:
        return True
    marker = _marker(f"{session_id}:{key}")
    if marker.exists():
        return False
    with contextlib.suppress(OSError):
        marker.touch()
    return True


def additional_context(event: str, text: str) -> str:
    """JSON for stdout (exit 0): text added to the model's context, not shown as chat."""
    payload = {"hookSpecificOutput": {"hookEventName": event, "additionalContext": text}}
    return json.dumps(payload, ensure_ascii=False)


def system_message(text: str) -> str:
    """JSON for stdout (exit 0): one line shown to the user."""
    return json.dumps({"systemMessage": text}, ensure_ascii=False)
