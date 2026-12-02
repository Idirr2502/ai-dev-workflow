#!/usr/bin/env python3
"""Mutation trial for the safety controls: disable one control, its tests must turn red.

    mutation_trial.py [--only CONTROL]

Each mutant replaces one exact code fragment (it must occur exactly once, so a refactor that
moves the code makes the mutant stale instead of silently testing nothing). For every mutant
the repo is copied to a temporary directory, the fragment is replaced and the control's tests
run there. A mutant is **killed** when the tests fail, **survived** when they pass (a control
with no guarding test), **error** when the tests could not run. Exit code: 0 all killed,
1 a mutant survived, 2 a stale mutant, a failing baseline or an error.
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
COPY = ("scripts", "hooks", "templates", "tests", "ruff.toml")
IGNORE = shutil.ignore_patterns("__pycache__", ".pytest_cache", ".ruff_cache", ".venv")
GUARD = "templates/production/.claude/hooks/git_guard.py"
STOP = "templates/production/.claude/hooks/stop_tests.py"
HOOK_TESTS = "tests/test_template_hooks.py"


@dataclass(frozen=True)
class Mutant:
    """One disabled control: where, what is replaced, which tests must notice."""

    control: str
    what: str
    path: str
    old: str
    new: str
    tests: str


MUTANTS = (
    Mutant("privacy scan", "secret patterns ignored", "scripts/privacy_scan.py",
           "    for pattern in SECRETS:", "    for pattern in ():", "tests/test_privacy_scan.py"),
    Mutant("privacy scan", "e-mail addresses ignored", "scripts/privacy_scan.py",
           "if not HARMLESS_EMAIL.search(match.group(0))", "if False",
           "tests/test_privacy_scan.py"),
    Mutant("auditor gate", "external auditor always allowed", "scripts/audit_policy.py",
           "if spec.external and not allowed:", "if False:", "tests/test_audit_policy.py"),
    Mutant("auditor gate", "work projects treated as private", "scripts/audit_policy.py",
           'private_at_home = privacy == "prywatny" and profile != "work"',
           'private_at_home = profile != "work"', "tests/test_audit_policy.py"),
    Mutant("audit bundle", "secret files not excluded", "scripts/audit_bundle.py",
           "if path.startswith(SKIP_PREFIXES) or any(fnmatch.fnmatch(name, p) for p in "
           "SKIP_NAMES):", "if False:", "tests/test_audit_bundle.py"),
    Mutant("audit bundle", "personal notes not excluded", "scripts/audit_bundle.py",
           "return ai_os and (path.startswith(AI_OS_PREFIXES) or path in AI_OS_FILES)",
           "return False", "tests/test_audit_bundle.py"),
    Mutant("external auditor re-check", "work-note line not refused", "scripts/audit_openai.py",
           "if PRACA_LINE.search(text):", "if False:", "tests/test_audit_openai.py"),
    Mutant("external auditor re-check", "bundle not re-scanned", "scripts/audit_openai.py",
           'findings = scan_text("bundle", text)', "findings = []", "tests/test_audit_openai.py"),
    Mutant("git guard", "`git push` allowed", GUARD,
           '    if name == "push":\n        return "git push"',
           '    if False:\n        return "git push"', HOOK_TESTS),
    Mutant("git guard", "push hidden in `-c alias.*` allowed", GUARD,
           "return f\"git {arg.split('=', 1)[0]} alias.* (an alias may hide a push)\"",
           "return None", HOOK_TESTS),
    Mutant("git guard", "unparseable git/gh command allowed (fail-open)", GUARD,
           'return "a git/gh command that cannot be parsed unambiguously"', "return None",
           HOOK_TESTS),
    Mutant("stop hook", "failing tests accepted", STOP,
           "    if passed:\n        return Decision(0)", "    if True:\n        return Decision(0)",
           HOOK_TESTS),
    Mutant("subagent budget", "budget never enforced", "hooks/agent-budget.py",
           "if count > budget:", "if False:", "tests/test_agent_budget.py"),
    Mutant("subagent budget", "internal error allows silently (fail-open)", "hooks/agent-budget.py",
           'ask(f"Subagent budget hook failed ({error}); confirm manually.")', "pass",
           "tests/test_agent_budget.py"),
)  # fmt: skip

Runner = Callable[[Path, str], int]


class StaleMutantError(Exception):
    """The fragment a mutant replaces is missing or not unique."""


def apply_mutant(root: Path, mutant: Mutant) -> None:
    path = root / mutant.path
    text = path.read_text()
    count = text.count(mutant.old)
    if count != 1:
        raise StaleMutantError(f"{mutant.path}: fragment found {count}x ({mutant.what})")
    path.write_text(text.replace(mutant.old, mutant.new))


def copy_repo(source: Path, destination: Path) -> None:
    for name in COPY:
        item = source / name
        if item.is_dir():
            shutil.copytree(item, destination / name, ignore=IGNORE)
        elif item.is_file():
            shutil.copy2(item, destination / name)


def pytest_runner(root: Path, tests: str) -> int:
    command = [sys.executable, "-m", "pytest", "-x", "-q", "-p", "no:cacheprovider", tests]
    try:
        run = subprocess.run(command, cwd=root, capture_output=True, check=False, timeout=300)
    except subprocess.TimeoutExpired:
        return 2
    return run.returncode


def outcome(code: int) -> str:
    """pytest exit 1 = some test failed (killed); 0 = all passed (survived); else error."""
    return {0: "survived", 1: "killed"}.get(code, "error")


def trial(source: Path, mutants: tuple[Mutant, ...], runner: Runner = pytest_runner) -> list[str]:
    """Outcome per mutant, in order. A failing baseline is an error for the whole trial."""
    results = []
    with tempfile.TemporaryDirectory() as tmp:
        baseline = Path(tmp) / "baseline"
        copy_repo(source, baseline)
        for tests in sorted({m.tests for m in mutants}):
            if runner(baseline, tests) != 0:
                raise StaleMutantError(f"baseline fails: {tests}")
        for index, mutant in enumerate(mutants):
            work = Path(tmp) / f"m{index}"
            copy_repo(source, work)
            apply_mutant(work, mutant)
            results.append(outcome(runner(work, mutant.tests)))
            shutil.rmtree(work)
    return results


def report(mutants: tuple[Mutant, ...], results: list[str]) -> str:
    lines = ["| Control | Mutant | Result |", "|---|---|---|"]
    lines += [f"| {m.control} | {m.what} | {r} |" for m, r in zip(mutants, results, strict=True)]
    killed = results.count("killed")
    lines.append(f"\n{killed}/{len(results)} mutants killed.")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--only", help="run only the mutants of this control")
    args = parser.parse_args(argv)
    mutants = tuple(m for m in MUTANTS if args.only in (None, m.control))
    try:
        results = trial(REPO, mutants)
    except StaleMutantError as error:
        print(f"Error: {error}", file=sys.stderr)
        return 2
    print(report(mutants, results))
    if "error" in results:
        return 2
    return 1 if "survived" in results else 0


if __name__ == "__main__":
    sys.exit(main())
