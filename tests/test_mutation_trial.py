"""Tests for the mutation-trial runner (the full trial itself runs in CI and by hand)."""

from pathlib import Path

import mutation_trial as mt
import pytest
from conftest import REPO


@pytest.mark.parametrize("mutant", mt.MUTANTS, ids=lambda m: f"{m.control}: {m.what}")
def test_every_mutant_still_matches_the_source_exactly_once(mutant):
    assert (REPO / mutant.path).read_text().count(mutant.old) == 1
    assert (REPO / mutant.tests).is_file()


def make_source(root: Path) -> Path:
    for name in ("scripts", "hooks", "templates", "tests"):
        (root / name).mkdir(parents=True)
    (root / "scripts" / "a.py").write_text("GATE = True\n")
    return root


MUTANT = mt.Mutant("gate", "gate off", "scripts/a.py", "GATE = True", "GATE = False", "tests/t.py")


def test_apply_replaces_the_fragment(tmp_path):
    root = make_source(tmp_path)
    mt.apply_mutant(root, MUTANT)
    assert (root / "scripts" / "a.py").read_text() == "GATE = False\n"


@pytest.mark.parametrize("text", ["nothing here\n", "GATE = True\nGATE = True\n"])
def test_a_missing_or_repeated_fragment_is_stale(tmp_path, text):
    root = make_source(tmp_path)
    (root / "scripts" / "a.py").write_text(text)
    with pytest.raises(mt.StaleMutantError):
        mt.apply_mutant(root, MUTANT)


def test_trial_classifies_killed_survived_and_error(tmp_path):
    root = make_source(tmp_path)
    codes = iter([0, 1, 0, 4])  # baseline passes, then killed, survived, error

    def runner(work, tests):
        return next(codes)

    results = mt.trial(root, (MUTANT, MUTANT, MUTANT), runner)
    assert results == ["killed", "survived", "error"]


def test_trial_runs_each_mutant_on_a_mutated_copy_not_the_source(tmp_path):
    root = make_source(tmp_path)
    seen = []

    def runner(work, tests):
        seen.append((work / "scripts" / "a.py").read_text())
        return 0 if len(seen) == 1 else 1

    assert mt.trial(root, (MUTANT,), runner) == ["killed"]
    assert seen == ["GATE = True\n", "GATE = False\n"]
    assert (root / "scripts" / "a.py").read_text() == "GATE = True\n"


def test_a_failing_baseline_stops_the_trial(tmp_path):
    root = make_source(tmp_path)
    with pytest.raises(mt.StaleMutantError, match="baseline"):
        mt.trial(root, (MUTANT,), lambda work, tests: 1)


def test_exit_code_reflects_survivors(monkeypatch):
    def one_survivor(source, mutants):
        return ["killed"] * (len(mutants) - 1) + ["survived"]

    monkeypatch.setattr(mt, "trial", one_survivor)
    assert mt.main(["--only", "git guard"]) == 1
    monkeypatch.setattr(mt, "trial", lambda source, mutants: ["killed"] * len(mutants))
    assert mt.main([]) == 0
