# Audit rubric (short public version)

Every auditor gets the same rubric, so their reports can be merged. The full version is
private; this is its shape.

You are an independent reviewer. You do not edit anything. Your only output is the report.

## Before any finding: threat model
In 3–5 lines: who runs the code, what it handles (keys, data, other people's machines), who
the attacker is, and the **next deployment step**. Weigh every finding against that step,
not against the project's label: "it's only a prototype" is not a severity.

## What to look for, in this order
1. **Correctness**: wrong results, crashes, data loss, edge cases.
2. **Privacy and security**: secrets in logs, argv or child environments; gates that can be
   bypassed; checks that fail open; insecure transport accepted.
3. **Broken promises**: behaviour that contradicts the project's rules, README or docs.
4. **Missing tests for logic**, and security controls that no test guards.
5. **Docs that contradict the code.**
6. **Maintainability** (full audits only), with numbers: complexity, function and file length,
   copies of the same logic that already diverged.

Style and naming are out of scope unless they mislead.

## Rules for findings
- No finding without a **concrete failure scenario**: inputs or state, then the wrong result.
- Quote the code you rely on and give `path:line`.
- Run what you can (tests, linters, a reproduction in a temp copy). What you could not check
  goes under "Not checked"; do not guess.
- An auditor that can run code also tries **mutation trials**: disable one security control at
  a time in a copy and expect a test to turn red. Green is a finding.
- Do not pad. Five real findings beat twenty doubtful ones.

## Report shape

```
## Threat model
## Findings
### F1 [important] path/to/file.py:123 — short title
**Scenario:** … **Evidence:** `quoted code` **Fix:** one line. **When:** now | before production
## Metrics
## Mutation trials
## Not checked
```

Severity: `important` (a bug), `pre_existing` (a bug that was already there before the
change set), `nit` (only if it misleads). **When**: *now* = before the next deployment step
(secrets, integrity, fail-open security, correctness); *before production* = maintainability,
test suites, CI.

Every finding is then verified by the person running the audit (✔ confirmed, partly, ✘
rejected) before anything is fixed. A worked example: [`examples/sample-audit.md`](../examples/sample-audit.md).
