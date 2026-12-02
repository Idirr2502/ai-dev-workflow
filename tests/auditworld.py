"""A fake ai-os root and fake audited projects for the audit tests."""

import json

from gitutil import make_repo, write


def block(mode="produkcja", privacy="prywatny", audience=None):
    extra = f"  odbiorcy: {audience}\n" if audience else ""
    return f"```yaml\nai-os:\n  tryb: {mode}\n  prywatnosc: {privacy}\n{extra}```\n"


def make_aios(tmp_path, *, key_file=None):
    """Root with both auditor specs, a rubric and one `praca` project (`secretproj`)."""
    root = tmp_path / "aios"
    secondary = {"kind": "command", "external": True, "model": "m", "effort": "high"}
    secondary |= {
        "price_per_mtok": {"input": 2.0, "cached_input": 0.1, "output": 10.0},
        "long_context_tokens": 272000,
        "long_context_multipliers": {"input": 2.0, "output": 1.5},
    }
    if key_file:
        secondary["key_file"] = str(key_file)
    write(
        root,
        {
            "auditors/claude-fresh.json": json.dumps({"kind": "agent", "external": False}),
            "auditors/secondary.json": json.dumps(secondary),
            "auditors/rubric.md": "RUBRIC\n",
            "state/private-terms": "# test list\nsecretword\n",
            "projects/secretproj/README.md": "---\nprywatnosc: praca\n---\nx\n",
        },
    )
    return root


def make_project(
    tmp_path, name="demo", *, mode="produkcja", privacy="prywatny", audience=None, files=None
):
    repo = make_repo(
        tmp_path / name,
        {"src/a.py": "x = 1\n", "CLAUDE.md": block(mode, privacy, audience)} | (files or {}),
    )
    write(
        repo,
        {
            ".claude/settings.local.json": json.dumps(
                {"autoMemoryDirectory": f"/x/ai-os/projects/{name}/memory"}
            )
        },
    )
    return repo
