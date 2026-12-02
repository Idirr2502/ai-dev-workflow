# ai-dev-workflow

[![CI](https://github.com/Idirr2502/ai-dev-workflow/actions/workflows/ci.yml/badge.svg)](https://github.com/Idirr2502/ai-dev-workflow/actions/workflows/ci.yml)
![Python 3.12](https://img.shields.io/badge/python-3.12-blue)
![License: MIT](https://img.shields.io/badge/license-MIT-green)

**An engineering workflow for building software with AI coding agents (Claude Code), where the important rules are enforced by code instead of being polite requests in a prompt.**

*[Polska wersja poniżej](#wersja-polska)*

![Demo: scaffold a production project, a blocked git push, a complexity gate after an edit, and the mutation trial](docs/img/demo.gif)

<sub>Recorded from [`docs/demo/demo.py`](docs/demo/demo.py): the hooks receive the same JSON that Claude Code sends them.</sub>

---

## The problem

AI coding agents are fast. Left alone, they also:

- **drift**: they quietly change an agreed plan or fill gaps with silent assumptions;
- **cut corners**: they skip tests, let complexity grow, or "fix" a failing check by weakening it;
- **take outward-facing actions**: a stray `git push` or `gh` call is one tool call away;
- **leak**: code from a client or employer can end up in a consumer AI service;
- **review themselves**: one model checking its own family's work shares that family's blind spots.

Writing "please don't" in a system prompt reduces these problems. It does not remove them.

## The approach

| Principle | What it means in practice |
|---|---|
| **Decisions up front, then autonomy** | Larger tasks start with a structured interview: rounds of decision questions, each with a recommendation, until no assumption is silent. Then the agent works step by step without interrupting (tests → commit → one status line per step) and stops only at predefined points. |
| **Rules as code** | Anything that really matters is a hook or a pre-commit gate, not a sentence in a prompt: complexity limits, tests before handing work back, a blocked `git push`, a subagent budget. |
| **Two model families audit** | Larger stages are audited by a fresh Claude agent and, for private production code, by an OpenAI model. Every finding is verified before it is fixed. |
| **Privacy by construction** | Anything leaving the machine is path-filtered and passes a fail-closed scan (secrets, e-mails, private names); this public repository itself is produced from a strict allowlist. Work projects never reach an external auditor without an explicit, per-audit opt-in. |
| **Modes, not one size** | `prototype` stays light (KISS, basic lint, tests for logic). `production` adds the full gates. Moving a prototype to production is a single command that never overwrites files. |

## How it works

```mermaid
flowchart LR
    A["Task"] --> B["Decision interview<br/>(rounds of questions)"]
    B --> C["Approved plan<br/>steps + stop points"]
    C --> D["Autonomous step"]
    D --> E{"Hooks and gates"}
    E -- "fail" --> D
    E -- "pass" --> F["Commit + journal<br/>+ status line"]
    F --> D
    F --> G["End of stage:<br/>audit by two model families"]
    G --> H["Verified findings<br/>→ fixes + tests"]
```

What enforces each part (all of it is in this repository):

| Layer | Mechanism | Code |
|---|---|---|
| Edit time | ruff with complexity limits after every file edit; a note when a file passes 400 lines | `templates/production/.claude/hooks/ruff_on_edit.py` |
| Before handing work back | fast tests must pass, otherwise the agent is sent back once with the failure | `templates/production/.claude/hooks/stop_tests.py` |
| Outward actions | `git push`, remote changes and `gh` are blocked; unparseable git/gh commands are blocked too (fail-closed) | `templates/production/.claude/hooks/git_guard.py` |
| Cost control | a per-session subagent budget; above it, every extra subagent needs the user's approval | `hooks/agent-budget.py` |
| Commit time | ruff, pyright, pytest with ≥ 80% coverage, gitleaks, pip-audit | `templates/production/.pre-commit-config.yaml` |
| Project setup | templates per mode × privacy; prototype → production without overwriting anything | `scripts/scaffold.py`, `scripts/setmode.py` |
| Audit | who may audit what (the matrix and the approval gate), a privacy-scanned bundle, the OpenAI auditor with its own independent re-checks | `scripts/audit*.py`, `scripts/privacy_scan.py`, `auditors/` |

A longer walk-through is in [`docs/architecture.md`](docs/architecture.md).

## Results so far

- **381 automated tests, 96% coverage** of the published modules (369 fast tests plus 12 acceptance tests that drive real `uv`, `pre-commit` and `codegraph`). CI runs ruff, the fast suite and the mutation trial on every push.
- **Two cross-family audits of this system: 25 unique findings, all fixed** (the reports are private; the numbers come from their summaries). 13 of them were found *only* by the OpenAI auditor, 7 only by the Claude auditor, 5 by both. That gap is the reason for the second model family. The second audit cost $0.14 in API fees.
- **A real audit of another product, as an example:** [`examples/sample-audit.md`](examples/sample-audit.md). 23 verified findings, only 3 found by both auditors, $0.29 for the OpenAI auditor, and three fixed findings described from scenario to the test that failed first.
- **Mutation trial of the safety controls, in CI.** [`scripts/mutation_trial.py`](scripts/mutation_trial.py) disables 14 controls one at a time (privacy scan, auditor gate, bundle exclusions, the external auditor's re-checks, git guard, stop hook, subagent budget) and requires each control's tests to turn red: **14/14 killed**, about 10 seconds, on every push. The first manual round found one control without a guarding test; the test was added.
- Built and in daily use since November 2026. This repository is a snapshot of a system that is still evolving.

## What is public and what is not

This repository is a **showcase of the architecture and of the code that enforces it**. It is not a packaged product, so it does not install as a whole.

- **Here:** the hooks, the project templates, scaffolding, the audit pipeline, and their tests.
- **Not here (yet):** the global rule set, the accumulated lessons, and the skills (prompt-driven workflows) listed below. *These skills are part of my working toolkit and are still evolving; I'll publish them once they stabilise. The code that enforces their outcomes is here.*

| Skill | What it does | When |
|---|---|---|
| `grill-me` | decision interview: rounds of questions with recommendations until nothing is assumed silently | before every larger task |
| `new-project` | creates a project in the right mode and privacy level (wraps `scaffold.py new`) | start of a project |
| `set-mode` | moves a prototype to production or refreshes hooks (wraps `setmode.py`) | when a prototype has to last |
| `audit` | plans the audit, runs the auditors, verifies every finding, writes the report | end of a larger stage |
| `wrap-up` | session log: what was done, decisions, open threads, next step | end of a session |
| `weekly-review` | reviews the week's logs, promotes proposed lessons after human approval, monthly memory audit | weekly |
| `research-save` | stores an external research report after checking 3–7 of its key claims | after research |

Code and docs refer to a few private files that are not included: the global rule set (`GLOBAL.md`), the auditor rubric and prompt (`auditors/rubric.md`, `auditors/claude-fresh.md`; a short version of the rubric is [`auditors/rubric.example.md`](auditors/rubric.example.md)) and the coding standards (`standards/`). The thresholds they enforce are visible in the templates' `pyproject.toml` and `.pre-commit-config.yaml`.

Internally the system is called **ai-os**, which is why that name appears in paths and configuration (`~/ai-os`, the `ai-os:` block). Some configuration keys are in Polish (the author's working language); [`docs/architecture.md`](docs/architecture.md#configuration-keys) translates them.

## Try it

Requirements: Linux or WSL2, Python ≥ 3.10 for the scripts and ≥ 3.11 for the tests (CI uses 3.12; scaffolded projects use 3.12, which `uv` fetches), [`uv`](https://docs.astral.sh/uv/), `git`.

```bash
git clone https://github.com/Idirr2502/ai-dev-workflow.git && cd ai-dev-workflow

# the same checks as CI
uv run --no-project --with pytest --with ruff python -m pytest -q tests
uv run --no-project --with pytest --with ruff python scripts/mutation_trial.py
uv run --no-project --with ruff ruff check . --extend-exclude "templates/*/src" --extend-exclude "templates/*/tests"

# scaffold a production project and look at what it gets
python3 scripts/scaffold.py new /tmp/demo-app --mode produkcja --privacy prywatny
ls -a /tmp/demo-app /tmp/demo-app/.claude/hooks
```

The scaffold also creates `projects/demo-app/` in the clone (the project's memory notes, git-ignored). If `pre-commit` or `codegraph` is missing, it still finishes and lists the missing tools as warnings. The generated `CLAUDE.md` imports `@~/ai-os/standards/production.md`, a private file that is not in this repository, so that import does not resolve; the hooks and gates work without it. Acceptance tests need both: `pytest --run-slow`.

## Tech

Python 3.12 (standard library only in hooks and scripts), Claude Code hooks and skills, OpenAI Responses API, pytest, ruff, pyright, pre-commit, gitleaks, pip-audit, uv, GitHub Actions.

## License

MIT, see [LICENSE](LICENSE).

---

## Wersja polska

**System pracy z agentami AI do programowania (Claude Code), w którym najważniejsze reguły egzekwuje kod, a nie uprzejma prośba w prompcie.**

### Problem

Agenci AI piszą szybko, ale zostawieni sami sobie:
- **odpływają od planu**: po cichu go zmieniają albo wypełniają luki założeniami, o których nikt nie wie;
- **idą na skróty**: pomijają testy, pozwalają rosnąć złożoności, „naprawiają” czerwony test, osłabiając go;
- **robią rzeczy na zewnątrz**: przypadkowy `git push` albo wywołanie `gh` to jedno wywołanie narzędzia;
- **wynoszą dane**: kod klienta albo pracodawcy może trafić do konsumenckiej usługi AI;
- **sprawdzają sami siebie**: model oceniający pracę własnej rodziny modeli ma te same martwe pola.

Zdanie „proszę tego nie robić” w prompcie zmniejsza te problemy, ale ich nie usuwa.

### Podejście

- **Decyzje na początku, potem samodzielna praca.** Większe zadanie zaczyna się od przesłuchania: rundy pytań decyzyjnych z rekomendacjami, aż nie zostanie żadne ciche założenie. Potem agent pracuje krok po kroku bez przerywania (testy → commit → jedna linia statusu) i zatrzymuje się tylko w ustalonych punktach.
- **Reguły jako kod.** Wszystko, co naprawdę ważne, jest hookiem albo bramką pre-commit, a nie zdaniem w prompcie: limity złożoności, testy przed oddaniem pracy, zablokowany `git push`, budżet subagentów.
- **Audyt dwiema rodzinami modeli.** Po większym etapie kod sprawdza świeży agent Claude, a w prywatnym kodzie produkcyjnym także model OpenAI. Każdą uwagę weryfikuję przed poprawką.
- **Prywatność z konstrukcji.** Wszystko, co opuszcza maszynę, przechodzi przez filtr ścieżek i skan, który przy wątpliwości blokuje (sekrety, e-maile, prywatne nazwy); samo to repozytorium powstaje z białej listy plików. Projekty z pracy nie trafiają do zewnętrznego audytora bez wyraźnej zgody na konkretny audyt.
- **Tryby zamiast jednego rozmiaru.** Prototyp jest lekki. Produkcja ma pełne bramki. Przejście z prototypu do produkcji to jedno polecenie, które niczego nie nadpisuje.

### Wyniki

- **381 testów automatycznych, pokrycie 96%** publikowanych modułów (369 szybkich i 12 akceptacyjnych na prawdziwych narzędziach). CI uruchamia ruff, szybkie testy i próbę mutacyjną przy każdym pushu.
- **Dwa audyty tego systemu dwiema rodzinami modeli: 25 unikalnych uwag, wszystkie poprawione** (raporty są prywatne, liczby pochodzą z ich podsumowań). 13 znalazł *tylko* audytor OpenAI, 7 tylko Claude, 5 obaj. Drugi audyt kosztował 0,14 USD.
- **Przykład prawdziwego audytu innego produktu:** [`examples/sample-audit.md`](examples/sample-audit.md) (po angielsku): 23 zweryfikowane uwagi, tylko 3 znalezione przez obu audytorów, 0,29 USD za audytora OpenAI i trzy poprawione uwagi opisane od scenariusza do testu, który najpierw padał.
- **Próba mutacyjna kontroli bezpieczeństwa, w CI:** `scripts/mutation_trial.py` wyłącza po kolei 14 kontroli i wymaga, żeby ich testy zrobiły się czerwone: **14/14**, ok. 10 sekund przy każdym pushu. Pierwsza ręczna runda znalazła jedną kontrolę bez testu; test dopisany.
- Zbudowany i używany codziennie od listopada 2026. To repozytorium jest migawką systemu, który wciąż się rozwija.

### Co jest publiczne

To repozytorium pokazuje architekturę i kod, który ją egzekwuje: hooki, szablony projektów, scaffolding, pipeline audytu i testy. Nie ma tu globalnego zestawu reguł, zebranych lekcji ani skilli (procedur opartych na promptach, lista wyżej). *Skille są częścią mojego codziennego narzędzia i wciąż je rozwijam; opublikuję je, gdy się ustabilizują. Kod, który pilnuje ich efektów, jest tutaj.*

Wewnętrznie system nazywa się **ai-os**, stąd ta nazwa w ścieżkach i konfiguracji.
