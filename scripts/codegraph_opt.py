#!/usr/bin/env python3
"""Codegraph is opt-in: `advise` says whether it is worth it, `enable` switches it on.

    codegraph_opt.py advise <path>   # JSON: file counts, share of supported code, advice
    codegraph_opt.py enable <path>   # .mcp.json from templates/codegraph + ignore lines + index

The decision is recorded by the presence of `.mcp.json`: the production SessionStart hook
rebuilds a missing index only for projects that have it.

Language support was verified on codegraph 1.6.2 (Python and Go are indexed, shell
scripts are not); the other supported extensions follow its README.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
from pathlib import Path

from blockinfo import read_block
from scaffold_common import (
    REPO,
    Runner,
    ScaffoldError,
    append_lines,
    default_runner,
    git_exclude_path,
    no_traces,
)

SUPPORTED = frozenset(
    [
        ".py",
        ".pyi",
        ".ts",
        ".tsx",
        ".js",
        ".jsx",
        ".mjs",
        ".cjs",
        ".go",
        ".rs",
        ".java",
        ".cs",
        ".php",
        ".rb",
        ".c",
        ".h",
        ".cpp",
        ".cc",
        ".hpp",
        ".swift",
        ".kt",
        ".scala",
        ".dart",
        ".svelte",
        ".vue",
        ".lua",
        ".r",
    ]
)
UNSUPPORTED_CODE = frozenset([".sh", ".bash", ".zsh", ".ps1", ".psm1", ".bat", ".cmd"])
SKIP_DIRS = frozenset(
    [
        ".git",
        ".venv",
        "venv",
        "node_modules",
        ".codegraph",
        "dist",
        "build",
        "__pycache__",
        ".mypy_cache",
        ".pytest_cache",
        ".ruff_cache",
        "site-packages",
    ]
)
MIN_FILES = 30  # estimate: below it grep and reading are enough; calibrate with real use
MIN_SHARE = 0.7  # share of supported languages among all code files
INDEX_TIMEOUT_S = 120
TOP_EXTENSIONS = 8


def count_code_files(project: Path) -> dict[str, int]:
    """Code files per extension (supported and known-unsupported), skipping tool directories."""
    counts: dict[str, int] = {}
    for _directory, subdirs, files in os.walk(project):
        subdirs[:] = [name for name in subdirs if name not in SKIP_DIRS]
        for name in files:
            suffix = Path(name).suffix.lower()
            if suffix in SUPPORTED or suffix in UNSUPPORTED_CODE:
                counts[suffix] = counts.get(suffix, 0) + 1
    return counts


def advise(project: Path) -> dict:
    counts = count_code_files(project)
    supported = sum(n for ext, n in counts.items() if ext in SUPPORTED)
    unsupported = sum(n for ext, n in counts.items() if ext in UNSUPPORTED_CODE)
    total = supported + unsupported
    share = supported / total if total else 0.0
    if total == 0:
        recommend, reason = False, "no code yet: nothing to index (enable it later)"
    elif share < MIN_SHARE:
        recommend = False
        reason = f"only {share:.0%} of the code is in supported languages (not shell scripts)"
    elif supported < MIN_FILES:
        recommend = False
        reason = f"{supported} code files (threshold ~{MIN_FILES}): grep and targeted reads suffice"
    else:
        recommend, reason = True, f"{supported} files in supported languages ({share:.0%} of code)"
    top = sorted(counts.items(), key=lambda item: -item[1])[:TOP_EXTENSIONS]
    return {
        "supported_files": supported,
        "unsupported_code_files": unsupported,
        "share_supported": round(share, 2),
        "by_extension": dict(top),
        "recommend": recommend,
        "reason": reason,
        "judge_yourself": "is the work about existing code (refactoring, 'what changes if...')?",
    }


def _ignore_target(project: Path) -> tuple[Path, list[str]]:
    info = read_block(project)
    if info is not None and no_traces(info):
        return git_exclude_path(project), [".mcp.json", ".codegraph/"]
    return project / ".gitignore", [".codegraph/"]


def enable(project: Path, runner: Runner = default_runner) -> tuple[list[str], list[str]]:
    """Turn codegraph on for `project`; return (what was done, warnings). Never overwrites."""
    done: list[str] = []
    warnings: list[str] = []
    source = REPO / "templates" / "codegraph" / ".mcp.json"
    target = project / ".mcp.json"
    if not target.exists():
        shutil.copyfile(source, target)
        done.append(".mcp.json")
    elif target.read_text() != source.read_text():
        warnings.append(".mcp.json already exists and differs from the template; not overwriting")
    path, lines = _ignore_target(project)
    if added := append_lines(path, lines):
        done.append(f"{path.name}: " + ", ".join(added))
    if not (project / ".codegraph").exists():
        ok, detail = runner(["codegraph", "init"], project, INDEX_TIMEOUT_S)
        if ok:
            done.append(".codegraph/ index")
        else:
            warnings.append(f"`codegraph init` failed ({detail}); build the index manually")
    return done, warnings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("command", choices=("advise", "enable"))
    parser.add_argument("path", type=Path)
    args = parser.parse_args(argv)
    project = args.path.expanduser().resolve()
    try:
        if args.command == "advise":
            print(json.dumps(advise(project), ensure_ascii=False, indent=2))
        else:
            done, warnings = enable(project)
            print("Enabled: " + (", ".join(done) or "nothing to do"))
            print("".join(f"Warning: {item}\n" for item in warnings), end="")
    except ScaffoldError as error:
        print(f"Error: {error}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
