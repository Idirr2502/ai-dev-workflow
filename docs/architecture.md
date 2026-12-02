# Architecture

How the workflow fits together: what is a prompt, what is code, and how data flows between them.

## Three layers

| Layer | What it is | Where | Public? |
|---|---|---|---|
| **Rules** | a global rule set loaded into every Claude Code session (how to plan, when to stop, privacy, reporting format) plus per-mode coding standards | a global `CLAUDE.md` import, `standards/` | no |
| **Skills** | prompt-driven procedures the agent runs on demand (`grill-me`, `audit`, `wrap-up`, …) | `skills/` | no (still evolving) |
| **Enforcement** | hooks, pre-commit gates, scaffolding and the audit pipeline: everything that must hold even when a prompt is ignored | `hooks/`, `templates/`, `scripts/` | yes |

Design rule: **if breaking a rule is expensive, it moves from the first layer to the third.** A prompt describes intent; code guarantees the minimum.

## Lifecycle of a task

```mermaid
sequenceDiagram
    participant U as User
    participant A as Agent
    participant H as Hooks / gates
    U->>A: larger task
    A->>A: check facts itself (files, docs, environment)
    loop rounds until nothing is assumed
        A->>U: decision questions + recommendation each
        U->>A: answers (often just "yes")
    end
    A->>U: plan: steps, decisions, subagent budget, stop points
    U->>A: approve
    loop each step
        A->>H: edits, tests, commit
        H-->>A: block / warn / pass
        A->>U: one status line
    end
    A->>U: stage report + hand-off prompt for a fresh session
```

- **Facts are the agent's, decisions are the user's.** The agent never asks something it can check itself, and asks only where options really differ in cost, risk or reversibility. Everything else is listed as "assumptions (veto?)" in the plan.
- **Stop points are explicit:** leaving the plan, failing verification after 2–3 attempts, anything irreversible or external (push, deleting data, sending data out), changing global configuration (shown as a diff), going over the subagent budget.
- **Sessions are cheap to cut.** After each step a short "state" section is updated in `docs/handoff.md`; at the end of a stage the agent writes a ready start prompt for a fresh session. Long threads re-read their whole context on every turn, so a new session per stage saves usage limits.

## Modes and privacy

Every project declares a block in its `CLAUDE.md`:

```yaml
ai-os:
  tryb: produkcja        # mode: prototyp | produkcja
  prywatnosc: prywatny   # privacy: prywatny (private) | praca (work)
  audytorzy: [claude-fresh, secondary]
```

| | private | work |
|---|---|---|
| **prototype** | KISS, basic ruff, tests for logic; auditor: fresh Claude agent | same + security rules in full; Claude files kept out of the repo |
| **production** | full gates (below); auditors: Claude **and** OpenAI | full gates; Claude only, OpenAI only by explicit per-project approval **and** a per-audit flag |

An optional `odbiorcy:` (audience) field marks a project that other people will run: its audit uses the full lens.

Work projects are repositories the user does not own, so the owner's conventions win: assistant configuration (`CLAUDE.local.md`, `.claude/`, `.mcp.json`) stays local via `.git/info/exclude`, commits follow the owner's format, and an external auditor may see the code only with the owner's consent (see the audit pipeline below).

### Configuration keys

| Key / value | Meaning |
|---|---|
| `tryb` | mode |
| `prototyp` / `produkcja` | prototype / production |
| `prywatnosc` | privacy |
| `prywatny` / `praca` | private / work |
| `audytorzy` | auditors (roles, not models) |
| `odbiorcy` | audience: who will run it (optional) |
| `tak` / `nie` | yes / no (CLI values, e.g. `--codegraph tak`) |

The keys stay in Polish on purpose: the block is a protocol shared by existing projects, and renaming it would mean migrating all of them for no functional gain.

## Enforcement in a production project

`scripts/scaffold.py new` renders `templates/production/` into a new repository and wires up `.claude/settings.json`:

| Event | Hook | Behaviour | Failure policy |
|---|---|---|---|
| `PreToolUse` (Bash) | `git_guard.py` | blocks `git push`, remote changes, `gh`, push hidden behind `git -c alias.*` | **fail-closed**: a git/gh command it cannot parse is blocked |
| `PostToolUse` (Write/Edit) | `ruff_on_edit.py` | `ruff check --fix-only` + `ruff format` on the edited file, returns remaining errors to the agent; notes files over 400 lines | inactive with a clear message until `uv sync` creates `.venv` |
| `Stop` | `stop_tests.py` | runs the fast tests when Python files changed; on failure sends the agent back once with the tail of the output | blocks once, then lets the user decide (no infinite loop) |
| `SessionStart` | `session_start.py` | rebuilds the code-graph index when codegraph is enabled | reports a missing binary instead of failing the session |
| `PreToolUse` (Agent), global | `hooks/agent-budget.py` | counts subagents per session; above the budget every next one needs approval | **fail-safe**: any internal error asks the user instead of allowing |

Commit-time gates (`.pre-commit-config.yaml`): ruff (C901 ≤ 10, ≤ 5 arguments, `E,F,W,I,B,UP,SIM,N,PL,C90`), pyright, pytest with coverage ≥ 80%, gitleaks on staged changes, pip-audit when `uv.lock` changes. Missing system binaries fail the commit.

`scripts/setmode.py` moves a prototype to production: it only **creates** missing files, **appends** missing ignore lines, and writes an `*.ai-os-proposed` file next to any existing file it would otherwise change. `--dry-run` shows the plan; nothing is overwritten.

## Audit pipeline

```mermaid
flowchart TD
    P["audit.py plan"] --> M["matrix: mode × privacy × machine profile<br/>(blockinfo.auditors)"]
    M --> G["approval gate<br/>(audit_policy.select)"]
    G --> C["claude-fresh<br/>(fresh Claude agent, clean context)"]
    G --> B["audit.py bundle<br/>diff since its own last audit or full repo"]
    B --> S["exclusions + privacy scan<br/>(audit_bundle, privacy_scan)"]
    S --> O["audit_openai.py<br/>re-checks everything itself, then calls the API"]
    C --> R["report: every finding verified<br/>by experiment or in code"]
    O --> R
```

- **Roles, not models.** Projects name `claude-fresh` and `secondary`; `auditors/<role>.json` maps a role to a model, a script and prices. Swapping the second family means one new script that follows the contract in `auditors/README.md`.
- **Defence in depth.** The external script trusts nothing from its caller: it re-runs the approval gate, requires the bundle header and checks that it names this project and its current commit (a bundle of another repo or an older commit is refused), re-scans for secrets and e-mails, refuses excluded paths, work-note lines and names of other work projects. Exit codes separate "refused, nothing sent" from API errors.
- **Scope per auditor.** Each auditor's report records the commit it saw, so a diff audit covers exactly what that auditor has not seen yet.
- **Cost guard.** `audit.py plan` estimates the bundle size; above the long-context threshold (where pricing doubles) it refuses unless given `--scope diff` or an explicit `--allow-long`. `bundle` and the sender apply the same guard (both take `--allow-long`), so a bundle built or piped in by hand cannot skip it. A deleted file enters a diff bundle as a header only, not as its old text.
- **Why two families.** In two audits of this system, 13 of 25 unique findings came only from the second family.

## Memory and learning

The agent's memory is plain Markdown in a private repository, split by how much it can be trusted:

| Kind | Example | Path to memory |
|---|---|---|
| project facts | data sources, decisions, current state | written directly to the project's notes |
| explicit preferences | "explain with numbers, not formulas" | written directly to the profile (stated = approved) |
| inferred lessons | "a security control needs a test that fails without it" | proposal in an inbox → promoted **only after human approval** |

Lessons stay short (1–3 lines each, ~50 lines total) because they are loaded into every session. A weekly review promotes or rejects proposals; a monthly pass removes duplicates, contradictions and stale entries.

## Context and cost

- Only the MCP servers a project really uses (each server adds tool descriptions to every request). Claude.ai connectors are disabled in Claude Code.
- A code graph (codegraph) is optional per project. `scripts/codegraph_opt.py advise` recommends it from numbers: supported-language share and file count.
- Subagents run on a smaller model by default and are used for clean context (fresh review, broad search), not as cheap labour.
- No background automation calls a model. Rituals (wrap-up, weekly review) are run by hand: with fixed subscription limits, automatic model calls cost more than they return.

## Design decisions

- **Standard library only** in hooks and scripts, so they run with any `python3` and start fast.
- **Allowlist over denylist** for this public export: a mistake means a missing file, not a leak. Audit bundles take git-tracked files minus excluded paths (secrets, Claude files, personal notes) and then a fail-closed scan, because an auditor needs the whole project.
- **Translate and anonymise at the source**, not during export, so the public copy is always exactly the code that runs privately.
- **Fail-closed where safety matters** (git guard, privacy scans, missing gitleaks), **fail-open with a visible message** where the cost is only convenience (quality hooks before `.venv` exists).
