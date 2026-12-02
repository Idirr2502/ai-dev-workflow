"""Resolve the ai-os project name of a repo directory.

The directory name is not reliable (`~/code/app` may have its memory in
`projects/demo-lab`), so the name comes from `autoMemoryDirectory` in the project's
`.claude/settings.local.json`.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

MEMORY_PATH = re.compile(r"(?:^|/)projects/([^/]+)/memory/?$")


def project_name(project_dir: Path) -> str | None:
    settings = project_dir / ".claude" / "settings.local.json"
    try:
        data = json.loads(settings.read_text())
    except (OSError, json.JSONDecodeError):
        return None
    match = MEMORY_PATH.search(str(data.get("autoMemoryDirectory", "")))
    return match.group(1) if match else None


if __name__ == "__main__":
    import sys

    found = project_name(Path(sys.argv[1] if len(sys.argv) > 1 else ".").resolve())
    print(found or "")
    sys.exit(0 if found else 1)
