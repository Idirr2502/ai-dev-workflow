#!/usr/bin/env python3
"""External auditor `secondary` on the OpenAI Responses API.

    audit_openai.py --project-dir DIR [--effort low|medium|high] [--with secondary]
                    [--allow-long] < bundle.txt

Contract (auditors/README.md): bundle on stdin, markdown report on stdout, usage on stderr.
Exit: 0 ok, 2 refused/misconfigured, 3 bundle failed re-check, 4 incomplete, 5 API/network.

Defence in depth: this script does not trust its caller. Before any request it re-runs the
policy gate, re-scans the bundle, refuses excluded paths and names of other `praca` projects,
refuses a bundle built for another project or commit, and refuses a key file readable by
others. The key is read here and never printed; every error text passes through `redact`.
Requests use `store: false` (no stored application state).
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import urllib.error
import urllib.request
from dataclasses import dataclass
from pathlib import Path

from audit import Context, check_size, head_commit, load_context
from audit_bundle import PRACA_LINE, estimate_tokens, is_excluded, praca_projects
from audit_policy import SECONDARY, AuditorSpec, AuditRefusedError, select
from blockinfo import lens
from privacy_scan import load_private_terms, scan_text
from scaffold_common import ai_os_root

API_URL = "https://api.openai.com/v1/responses"
EFFORTS = ("low", "medium", "high")
FILE_MARKER = re.compile(r"^=== FILE: (.+) ===$", re.MULTILINE)
DIFF_HEADER = re.compile(r"^diff --git a/(.+) b/\1$")
ORIGIN = re.compile(r"\A\s*=== BUNDLE: project (\S+) at (\S+); ")


class ExitError(Exception):
    """A refusal or failure with the exit code the caller gets (2, 3, 5)."""

    def __init__(self, code: int, message: str) -> None:
        super().__init__(message)
        self.code = code


def redact(text: str, key: str) -> str:
    """Remove the key from a text before it is shown anywhere."""
    return text.replace(key, "<key>") if key else text


def gate(root: Path, project_dir: Path, *, with_secondary: bool) -> tuple[Context, AuditorSpec]:
    """The same decision as `audit.py plan`: the approval file alone is not consent."""
    try:
        ctx = load_context(root, project_dir)
        selection = select(root, ctx.target, with_secondary=with_secondary)
    except AuditRefusedError as error:
        raise ExitError(2, str(error)) from error
    spec = next((s for s in selection.auditors if s.name == SECONDARY), None)
    if spec is None:
        raise ExitError(
            2,
            "secondary is not selected for this project; a work project needs "
            "state/approved-for-work AND --with secondary in this call",
        )
    if not spec.external:  # this script always sends to an outside service
        raise ExitError(2, "auditors/secondary.json must say `external: true` for this sender")
    return ctx, spec


def _diff_paths(text: str) -> set[str]:
    """Paths of the `diff --git` records. A header that is not `a/X b/X` (a rename, a quoted or
    odd path) cannot be verified, so the whole bundle is refused rather than half-checked."""
    paths = set()
    for line in text.splitlines():
        if line.startswith("diff --git "):
            header = DIFF_HEADER.match(line)
            if header is None:
                raise ExitError(3, "diff header cannot be verified; nothing was sent")
            paths.add(header.group(1))
    return paths


def check_origin(ctx: Context, text: str) -> None:
    """The bundle must name this project and its current HEAD (`audit.py bundle` writes both):
    a bundle of another repo, or one left over from an older commit, is not sent."""
    origin = ORIGIN.match(text)
    if origin is None:
        raise ExitError(3, "bundle has no origin line; rebuild it with `audit.py bundle`")
    wanted = (ctx.name, head_commit(ctx.repo) or "none")
    if origin.groups() != wanted:
        name, head = origin.groups()
        raise ExitError(
            3,
            f"bundle was built for {name} at {head[:12]}, not for {wanted[0]} at "
            f"{wanted[1][:12]}; rebuild it, nothing was sent",
        )


def check_bundle(root: Path, ctx: Context, text: str) -> None:
    """Re-check a bundle independently of its builder before anything is sent."""
    if not text.lstrip().startswith("=== BUNDLE:"):
        raise ExitError(3, "this is not a bundle built by `audit.py bundle`; nothing was sent")
    if PRACA_LINE.search(text):
        raise ExitError(
            3, "bundle contains a `prywatnosc: praca` line (a work note); nothing was sent"
        )
    findings = scan_text("bundle", text)
    if findings:
        raise ExitError(3, f"bundle contains {len(findings)} e-mail(s)/secret(s); nothing was sent")
    ai_os = ctx.repo.resolve() == root.resolve()
    paths = set(FILE_MARKER.findall(text)) | _diff_paths(text)
    bad = sorted(p for p in paths if is_excluded(p, ai_os=ai_os))
    if bad:
        raise ExitError(3, f"bundle contains excluded files: {', '.join(bad[:5])}")
    if ai_os:
        terms = load_private_terms(root)
        if terms is None:
            raise ExitError(2, "state/private-terms is missing; cannot check an ai-os bundle")
        if terms.search(text):
            raise ExitError(3, "bundle contains private names/paths (ai-os); nothing was sent")
    lowered = text.lower()
    names = sorted(n for n in praca_projects(root) - {ctx.name} if n.lower() in lowered)
    if names:
        raise ExitError(3, "bundle contains the name of another work project; nothing was sent")


def read_key(spec: AuditorSpec) -> str:
    """Read the API key from its 0600 file; refuse wider permissions or an empty file."""
    path = Path(spec.config.get("key_file", "~/.config/ai-os/openai.key")).expanduser()
    try:
        info = path.stat()
        key = path.read_text().strip()
    except OSError as error:
        raise ExitError(2, f"no API key in {path} (see auditors/README.md)") from error
    if info.st_mode & 0o077:
        raise ExitError(2, f"{path}: permissions too broad, 600 required")
    if not key:
        raise ExitError(2, f"{path}: empty key file")
    return key


def request_body(spec: AuditorSpec, effort: str, instructions: str, bundle: str) -> dict:
    """Responses API request: model, effort, `store: false`, output cap."""
    cfg = spec.config
    return {
        "model": cfg["model"],
        "instructions": instructions,
        "input": bundle,
        "reasoning": {"effort": effort},
        "max_output_tokens": cfg.get("max_output_tokens", 40000),
        "store": False,
    }


def post_json(url: str, key: str, body: dict, timeout: int) -> dict:
    """POST to the API; HTTP and network errors become `ExitError` with the key redacted."""
    request = urllib.request.Request(
        url,
        data=json.dumps(body).encode(),
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.load(response)
    except urllib.error.HTTPError as error:
        detail = redact(error.read(65536).decode("utf-8", "replace"), key)[:600]
        hint = {401: " (key rejected)", 429: " (rate limit or no credit)"}.get(error.code, "")
        raise ExitError(5, f"API HTTP {error.code}{hint}: {detail}") from None
    except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError) as error:
        raise ExitError(5, f"network or response error: {redact(str(error), key)}") from None


@dataclass(frozen=True)
class Answer:
    """A parsed API answer: text, completeness, reason, usage."""

    text: str
    complete: bool
    reason: str | None
    usage: dict


def parse_response(data: dict) -> Answer:
    """Extract the report text and usage from a Responses API result."""
    parts = [
        part.get("text", "")
        for item in data.get("output", [])
        if item.get("type") == "message"
        for part in item.get("content", [])
        if part.get("type") == "output_text"
    ]
    reason = (data.get("incomplete_details") or {}).get("reason")
    complete = data.get("status") == "completed"
    return Answer("\n".join(parts).strip(), complete, reason or data.get("status"), data["usage"])


def cost_usd(usage: dict, config: dict) -> float:
    """Estimated cost from usage and the price table, with the long-context multipliers."""
    price = config["price_per_mtok"]
    cached = usage.get("input_tokens_details", {}).get("cached_tokens", 0)
    fresh = usage["input_tokens"] - cached
    mult = config.get("long_context_multipliers", {"input": 1.0, "output": 1.0})
    long_request = usage["input_tokens"] > config.get("long_context_tokens", float("inf"))
    mult_in, mult_out = (mult["input"], mult["output"]) if long_request else (1.0, 1.0)
    return (
        (fresh * price["input"] + cached * price["cached_input"]) * mult_in
        + usage["output_tokens"] * price["output"] * mult_out
    ) / 1_000_000


def usage_line(answer: Answer, config: dict) -> str:
    """The `usage:` line printed on stderr (tokens, reasoning, estimated cost)."""
    usage = answer.usage
    reasoning = usage.get("output_tokens_details", {}).get("reasoning_tokens", 0)
    cached = usage.get("input_tokens_details", {}).get("cached_tokens", 0)
    return (
        f"usage: input={usage['input_tokens']} (cached {cached}) "
        f"output={usage['output_tokens']} (reasoning {reasoning}) "
        f"≈ ${cost_usd(usage, config):.4f}"
    )


@dataclass(frozen=True)
class SendOptions:
    """The command-line switches of the sender."""

    effort: str | None = None
    with_secondary: bool = False
    allow_long: bool = False


def run(
    root: Path, project_dir: Path, bundle: str, options: SendOptions | None = None
) -> tuple[str, str, int]:
    """(report, stderr line, exit code). Everything that can refuse happens before the request."""
    options = options or SendOptions()
    ctx, spec = gate(root, project_dir, with_secondary=options.with_secondary)
    check_bundle(root, ctx, bundle)
    check_origin(ctx, bundle)
    try:
        check_size(estimate_tokens(bundle), allow_long=options.allow_long)
    except AuditRefusedError as error:
        raise ExitError(2, f"{error}; nothing was sent") from error
    try:
        rubric = (root / "auditors" / "rubric.md").read_text()
    except OSError as error:
        raise ExitError(2, "auditors/rubric.md is missing; nothing was sent") from error
    key = read_key(spec)
    chosen = options.effort or spec.config.get("effort", "high")
    if chosen not in EFFORTS:
        raise ExitError(2, f"effort `{chosen}` is not one of {EFFORTS}")
    # The free-text `odbiorcy` stays local: it may name people or an employer.
    audience = "yes" if ctx.block.audience else "no"
    level = lens(ctx.block.mode, ctx.block.privacy, ctx.block.audience)
    preface = (
        f"Project: {ctx.name} (mode: {ctx.block.mode}, lens: {level}, audience declared: "
        f"{audience}). You see only this bundle. "
        "Placeholders such as [praca-project] and [private-term] are redactions, not bugs.\n\n"
    )
    body = request_body(spec, chosen, rubric, preface + bundle)
    try:
        data = post_json(API_URL, key, body, int(spec.config.get("timeout_s", 900)))
        answer = parse_response(data)
    except (KeyError, TypeError) as error:
        raise ExitError(5, f"unexpected API response shape: {error!r}") from None
    line = usage_line(answer, spec.config)
    if answer.complete and not answer.text:
        raise ExitError(5, "API returned an empty response (refusal or no output_text)")
    if not answer.complete:
        return answer.text, f"{line}\nINCOMPLETE: {answer.reason}", 4
    return answer.text, line, 0


def main(argv: list[str] | None = None, root: Path | None = None) -> int:
    """Entry point of the `secondary` auditor: bundle on stdin, report on stdout."""
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--project-dir", type=Path, required=True)
    parser.add_argument("--effort", choices=EFFORTS)
    parser.add_argument("--with", dest="with_role", choices=["secondary"])
    parser.add_argument("--allow-long", action="store_true")
    args = parser.parse_args(argv)
    try:
        options = SendOptions(args.effort, args.with_role == "secondary", args.allow_long)
        report, line, code = run(
            root or ai_os_root(), args.project_dir.resolve(), sys.stdin.read(), options
        )
    except ExitError as error:
        print(f"audit_openai: {error}", file=sys.stderr)
        return error.code
    print(report)
    print(line, file=sys.stderr)
    return code


if __name__ == "__main__":
    sys.exit(main())
