# Sample audit: two model families on a real product

This is a summary of a real audit run with this workflow on 2026-12-02. The full report stays
private; this page shows the numbers, broad categories and three findings that are **already
fixed**. Findings that are not fixed yet are not described here.

## The audited product

A nightly stock-synchronisation service for an online shop, written in Python. It collects
supplier catalogues (CSV/XLSX/XLS) from several kinds of sources, works out each product's
stock, sends only the changes to the shop's inventory API, and e-mails staff a short report
with a spreadsheet of open matters. It runs unattended and holds the credentials it needs for
that. About 200 tests, 93% branch coverage. The product is not named here.

Project block: `production` + `private` (`tryb: produkcja`, `prywatnosc: prywatny`), so the
matrix in `scripts/blockinfo.py` selects both auditors.

## How the audit ran

1. **Plan.** `scripts/audit.py plan` reads the project block and the approval gate and prints
   who may audit. The second family is allowed because the project is private, not a work project.
2. **Claude auditor** (`claude-fresh`): a fresh Claude Opus agent with a clean context, given
   the rubric ([`auditors/rubric.example.md`](../auditors/rubric.example.md) is a short version).
   It can run code, so it ran the tests, linters and **mutation trials** on a copy of the repo.
3. **OpenAI auditor** (`secondary`): sees only a bundle of the source built by
   `scripts/audit_bundle.py`, path-filtered and privacy-scanned twice (by the caller and again
   by `scripts/audit_openai.py` itself). It cannot run anything.
4. **Merge and verify.** Duplicates are merged, then every finding is checked against the
   code by reproducing it, reading it, or running a test. Each gets a verdict and a triage:
   *now* (before the next deployment step) or *before production*.

Threat model written down before any finding: the service runs unattended with write access
to the shop's stock and processes files it does not control; the most common "attacker" is a
broken supplier export. The next step is the first deployment at a client, so stock
integrity, secrets and unattended reliability count as *now*.

## Numbers

| | |
|---|---|
| Unique findings (after merging duplicates) | **23** |
| Found by both auditors | 3 |
| Found only by Claude | 10 |
| Found only by OpenAI | 10 |
| Verified: confirmed / partly / rejected | **16 / 7 / 0** |
| Triage: now / before production | 14 / 9 |
| Cost of the OpenAI auditor | **$0.29** (about 96k input and 10k output tokens) |
| Deterministic checks | gitleaks clean; pip-audit 1 vulnerable dependency |
| Mutation trials (Claude) | 7 security controls disabled one at a time: 6 turned tests red, 1 stayed green (a finding) |

"Partly" means the problem is real but narrower than claimed: it needs an unusual setup, or
its impact is smaller than the auditor described.

Neither auditor found everything; only 3 of 23 findings overlap.

### Categories

My grouping of the 23 findings, with who found them (counts only):

| Category | Findings | Both | Claude only | OpenAI only |
|---|---|---|---|---|
| Security | 6 | 1 | 3 | 2 |
| Stock integrity | 6 | 1 | 2 | 3 |
| Unattended reliability | 6 | 1 | 2 | 3 |
| Report and docs vs code | 2 | 0 | 0 | 2 |
| Tests and gates | 3 | 0 | 3 | 0 |

The pattern matches the two setups: the auditor that runs code (tests, mutation trials)
found every test and gate problem; both findings where the report or the docs promise
something the code does not do came from the bundle-only auditor.

## Three fixed findings

Each fix followed the same rhythm: scenario → how it was verified → a test that failed first →
the fix. After each fix, reverting only the fix turned the new test red again.

### 1. Returning to an earlier catalogue kept a broken one in use (found by both auditors)

- **Scenario.** A supplier publishes catalogue A, then a faulty catalogue B, then goes back to
  A. The service remembered every file it had ever accepted and treated the returning A as a
  duplicate of its history, so B stayed the newest catalogue. A later "not modified" answer
  from the server then re-confirmed B. Stock kept being computed from the faulty file.
- **Verification.** Reproduced with the sequence A → B → A; it applies to every source type,
  not just download links.
- **Test that failed first.** Feed A, B, A; the newest catalogue must be A.
- **Fix.** A file counts as a duplicate only when it equals the newest file from the same kind
  of source. A return to an earlier file becomes the newest. The docs were updated to match.

### 2. FTPS and IMAPS connections accepted any certificate (found by Claude)

- **Scenario.** The FTP-over-TLS and IMAP-over-TLS clients were created with library defaults
  that do not verify the server certificate. Anyone between the service and the server could
  present their own certificate, read the passwords, and serve a forged catalogue. Outgoing
  mail already verified certificates, so the code was inconsistent with itself.
- **Verification.** Reproduced by inspecting the TLS settings of both connections: no
  certificate verification on either.
- **Test that failed first.** Both connections must require a valid certificate and check
  the host name.
- **Fix.** Both use the standard verifying TLS context, the same as outgoing mail.

### 3. Text from a supplier file could become a formula in the staff spreadsheet (found by OpenAI)

- **Scenario.** The spreadsheet e-mailed to staff quotes cells from supplier files. A cell
  starting with `=` was written as a live formula, so a crafted catalogue could put a formula
  (for example a link) in front of staff who open the attachment.
- **Verification.** Reproduced: a value starting with `=` was stored with the formula type in
  the generated file.
- **Test that failed first.** A supplier value starting with `=` must be stored as text.
- **Fix.** Every cell of that spreadsheet is written as explicit text; checked in the file's
  XML that no formula element is left.

After the fixes the product's suite grew by 11 tests, all green, with lint, format and strict
type checks clean. The other findings stay in the private report.
