# Auditors (plugins)

An auditor is a **role** (`claude-fresh`, `secondary`) described by `auditors/<role>.json`. Which
roles run for a project comes from the matrix in `scripts/blockinfo.py` (`auditors()`), the gate
in `scripts/audit_policy.py` decides whether they may run, and `scripts/audit.py plan` prints
the result as JSON. The `/audit` skill drives all of it.

## Spec fields
| field | meaning |
|---|---|
| `kind` | `agent` (a Claude subagent given `prompt`) or `command` (a script, see below) |
| `external` | `true` if project data leaves Anthropic. **Missing = true** (fail closed) |
| `model`, `effort` | what the auditor runs on; `effort` default is `high` |
| `script` | (command) path relative to the ai-os root |
| `prompt` | (agent) prompt template relative to the ai-os root |

Other fields (price table, key file, timeouts) belong to the specific script.

## Contract of a `command` auditor
`python3 <script> --project-dir DIR [--effort E] [--with secondary]` — the **bundle on stdin**, the
**markdown report on stdout** (shape: `rubric.md`; public short version: `rubric.example.md`), diagnostics and usage on stderr.
Exit codes: `0` ok · `2` refused by the gate or misconfigured (nothing was sent) ·
`3` the bundle failed its own re-check (nothing was sent) · `4` incomplete answer (partial
report on stdout) · `5` API or network error, or an empty/refused answer.

An external script must **re-check everything itself**, independent of its caller: run
`audit_policy.select(...)` with the caller's `--with secondary` (the approval file alone is not
consent), require the `=== BUNDLE: project <name> at <HEAD>;` header and check that it names
this project and its current commit, apply the long-context size guard (`--allow-long`),
re-scan the bundle, refuse excluded paths, work-note lines and names of other `praca` projects. `scripts/audit_openai.py` is the reference.

## Rules that never change
- `praca` projects (and any project on a `work` machine) see an external auditor only if the
  user listed the project in `state/approved-for-work` **and** passes `--with secondary` for that
  audit. The file is the user's; Claude never creates or edits it.
- Keys live outside the repo (`~/.config/ai-os/…`, mode 600) and are never printed, logged or
  put in a prompt. Claude's own settings deny reading that directory.
- Personal notes (`projects/`, `inbox/`, `journal/`, `research/`, `audits/`, `state/`, profile)
  never go into a bundle, even for approved projects.

## Swapping or adding an auditor
- **Swap the second family** (e.g. OpenAI → another provider): write a script that follows the
  contract, point `secondary.json` (`script`, `model`, prices) at it. Blocks in project
  `CLAUDE.md` files name the role, so nothing else changes.
- **Add a role**: add `auditors/<role>.json`, add it to the matrix in `blockinfo.auditors()`,
  and extend the matrix tests. Keep `external` honest.
- Not built (possible later): OpenAI **Batch** (−50 %, results within 24 h) — needs file upload,
  polling and retrieval; only worth it if audit cost becomes a real problem.
