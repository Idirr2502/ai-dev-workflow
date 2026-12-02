"""Which auditors may run: the matrix plus the hard gate for external ones."""

import json

import audit_policy
import pytest
from audit_policy import AuditRefusedError, AuditTarget, select


def write_specs(root, *, secondary_external=True, with_secondary=True):
    (root / "auditors").mkdir(parents=True, exist_ok=True)
    (root / "auditors" / "claude-fresh.json").write_text(
        json.dumps({"kind": "agent", "external": False})
    )
    if with_secondary:
        spec = {"kind": "command", "script": "openai_audit.py"}
        if secondary_external is not None:
            spec["external"] = secondary_external
        (root / "auditors" / "secondary.json").write_text(json.dumps(spec))


def approve(root, *names, extra=""):
    (root / "state").mkdir(exist_ok=True)
    (root / "state" / "approved-for-work").write_text("\n".join(names) + "\n" + extra)


def names(selection):
    return [a.name for a in selection.auditors]


@pytest.fixture
def root(tmp_path):
    write_specs(tmp_path)
    return tmp_path


def run(root, *, mode="produkcja", privacy="prywatny", project="demo", profile="home", extra=False):
    target = AuditTarget(mode=mode, privacy=privacy, project=project, profile=profile)
    return select(root, target, with_secondary=extra)


def test_private_production_gets_both_families(root):
    selection = run(root)
    assert names(selection) == ["claude-fresh", "secondary"]
    assert selection.warnings == []


def test_prototype_gets_only_claude_with_the_warning(root):
    selection = run(root, mode="prototyp")
    assert names(selection) == ["claude-fresh"]
    assert any("no second model family" in w for w in selection.warnings)


def test_work_project_is_claude_only_by_default(root):
    selection = run(root, privacy="praca")
    assert names(selection) == ["claude-fresh"]
    assert any("no second model family" in w for w in selection.warnings)


@pytest.mark.parametrize("project", ["demo", None])
def test_work_project_cannot_opt_in_without_approval(root, project):
    with pytest.raises(AuditRefusedError, match="approved-for-work"):
        run(root, privacy="praca", project=project, extra=True)


def test_work_project_opt_in_needs_both_approval_and_the_flag(root):
    approve(root, "demo")
    assert names(run(root, privacy="praca")) == ["claude-fresh"]  # approved, but no flag
    selection = run(root, privacy="praca", extra=True)
    assert names(selection) == ["claude-fresh", "secondary"]
    assert any("praca" in w and "approved" in w for w in selection.warnings)


def test_approval_is_per_project_and_ignores_comments(root):
    approve(root, "other", extra="# demo\n\n   \n")
    with pytest.raises(AuditRefusedError):
        run(root, privacy="praca", extra=True)


def test_work_machine_needs_approval_even_for_a_private_project(root):
    assert names(run(root, profile="work")) == ["claude-fresh"]
    with pytest.raises(AuditRefusedError):
        run(root, profile="work", extra=True)
    approve(root, "demo")
    assert names(run(root, profile="work", extra=True)) == ["claude-fresh", "secondary"]


def test_flag_on_a_private_prototype_adds_secondary_without_approval(root):
    assert names(run(root, mode="prototyp", extra=True)) == ["claude-fresh", "secondary"]


def test_a_misconfigured_matrix_still_cannot_reach_an_external_auditor(root, monkeypatch):
    monkeypatch.setattr(audit_policy, "auditors", lambda *_: ["claude-fresh", "secondary"])
    with pytest.raises(AuditRefusedError, match="approved-for-work"):
        run(root, privacy="praca")


def test_spec_without_external_field_is_treated_as_external(root):
    write_specs(root, secondary_external=None)
    with pytest.raises(AuditRefusedError):
        run(root, privacy="praca", extra=True)


def test_missing_secondary_spec_degrades_with_a_warning_by_default(tmp_path):
    write_specs(tmp_path, with_secondary=False)
    selection = run(tmp_path)
    assert names(selection) == ["claude-fresh"]
    assert any("secondary" in w for w in selection.warnings)


def test_missing_secondary_spec_is_an_error_when_explicitly_requested(tmp_path):
    write_specs(tmp_path, with_secondary=False)
    with pytest.raises(AuditRefusedError, match="secondary"):
        run(tmp_path, extra=True)


def test_missing_claude_spec_is_an_error(tmp_path):
    with pytest.raises(AuditRefusedError, match="claude-fresh"):
        run(tmp_path)


def test_without_secondary_drops_it_and_says_so(root):
    target = AuditTarget(mode="produkcja", privacy="prywatny", project="demo", profile="home")
    selection = select(root, target, without_secondary=True)
    assert names(selection) == ["claude-fresh"]
    assert [w for w in selection.warnings if "on request" in w] and len(selection.warnings) == 1


def test_with_and_without_are_mutually_exclusive(root):
    target = AuditTarget(mode="produkcja", privacy="prywatny", project="demo", profile="home")
    with pytest.raises(AuditRefusedError, match="mutually exclusive"):
        select(root, target, with_secondary=True, without_secondary=True)
