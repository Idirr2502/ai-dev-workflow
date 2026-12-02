"""`audit.py plan` / `bundle`: matrix, refusals, scope, report path, size guard, leaks."""

import datetime
import json

import audit
import audit_bundle
import pytest
from auditworld import make_aios, make_project
from gitutil import git, make_repo, write

TODAY = datetime.date(2026, 11, 25)


@pytest.fixture
def aios(tmp_path):
    return make_aios(tmp_path)


def plan(aios, repo, capsys, *args):
    code = audit.main(["plan", "--project-dir", str(repo), *args], root=aios, today=TODAY)
    captured = capsys.readouterr()
    return code, (json.loads(captured.out) if captured.out else None), captured.err


def test_private_production_plans_both_auditors_and_sizes_the_bundle(aios, tmp_path, capsys):
    repo = make_project(tmp_path)
    code, out, _ = plan(aios, repo, capsys)
    assert code == 0
    assert [a["name"] for a in out["auditors"]] == ["claude-fresh", "secondary"]
    assert out["auditors"][1]["model"] == "m" and out["auditors"][1]["external"] is True
    assert [(a["scope"], a["base"]) for a in out["auditors"]] == [("full", None)] * 2
    assert out["bundle"]["files"] >= 2 and out["bundle"]["tokens_estimate"] > 0
    assert out["report"].endswith("audits/2026-11-25-demo.md")
    assert out["head"] == git(repo, "rev-parse", "HEAD")


@pytest.mark.parametrize(
    ("kwargs", "lens", "audience"),
    [
        ({"mode": "produkcja"}, "full", None),
        ({"mode": "prototyp"}, "basic", None),
        ({"mode": "prototyp", "audience": "other users"}, "full", "other users"),
        ({"mode": "prototyp", "privacy": "praca"}, "full", None),
    ],
)
def test_plan_reports_the_audit_lens_and_the_declared_audience(
    aios, tmp_path, capsys, kwargs, lens, audience
):
    code, out, _ = plan(aios, make_project(tmp_path, **kwargs), capsys)
    assert code == 0
    assert (out["lens"], out["audience"]) == (lens, audience)


def test_work_project_defaults_to_claude_only_without_building_a_bundle(aios, tmp_path, capsys):
    repo = make_project(tmp_path, privacy="praca", files={"k.py": "k = 'sk-" + "a" * 30 + "'\n"})
    code, out, _ = plan(aios, repo, capsys)
    assert code == 0  # the leak is irrelevant: nothing external runs
    assert [a["name"] for a in out["auditors"]] == ["claude-fresh"]
    assert "bundle" not in out and any("no second model family" in w for w in out["warnings"])


def test_work_project_refuses_secondary_without_approval(aios, tmp_path, capsys):
    repo = make_project(tmp_path, privacy="praca")
    code, out, err = plan(aios, repo, capsys, "--with", "secondary")
    assert code == 2 and out is None and "approved-for-work" in err


def test_work_project_with_approval_and_flag_runs_secondary_with_a_warning(aios, tmp_path, capsys):
    write(aios, {"state/approved-for-work": "demo\n"})
    repo = make_project(tmp_path, privacy="praca")
    code, out, _ = plan(aios, repo, capsys, "--with", "secondary")
    assert code == 0 and [a["name"] for a in out["auditors"]] == ["claude-fresh", "secondary"]
    assert any("approved" in w for w in out["warnings"])


def test_not_an_ai_os_project_is_refused(aios, tmp_path, capsys):
    repo = make_repo(tmp_path / "plain", {"a.py": "x\n"})
    code, _, err = plan(aios, repo, capsys)
    assert code == 2 and "ai-os" in err


def test_leak_in_an_external_bundle_exits_3(aios, tmp_path, capsys):
    repo = make_project(tmp_path, files={"k.py": "k = 'sk-" + "a" * 30 + "'\n"})
    code, _, err = plan(aios, repo, capsys)
    assert code == 3 and "k.py" in err and "sk-aaaa" not in err


def commit_change(repo, text):
    write(repo, {"src/a.py": text})
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", text.strip())
    return git(repo, "rev-parse", "HEAD")


def report(aios, name, project="demo", **fields):
    lines = "".join(f"{key}: {value}\n" for key, value in fields.items())
    write(aios, {f"audits/{name}": f"---\nprojekt: {project}\n{lines}---\nold\n"})


def scopes(out):
    return {a["name"]: (a["scope"], a["base"]) for a in out["auditors"]}


def test_legacy_report_counts_for_the_auditors_it_names(aios, tmp_path, capsys):
    repo = make_project(tmp_path)
    base = git(repo, "rev-parse", "HEAD")
    report(
        aios,
        "2026-11-20-demo.md",
        commit=base,
        audytorzy="[claude-fresh (opus, high), secondary (m, high)]",
    )
    commit_change(repo, "x = 2\n")
    _, out, _ = plan(aios, repo, capsys)
    assert scopes(out) == {"claude-fresh": ("diff", base), "secondary": ("diff", base)}
    assert out["bundle"]["files"] == 1


def test_a_report_that_names_no_auditor_gives_no_coverage(aios, tmp_path, capsys):
    repo = make_project(tmp_path)
    report(aios, "2026-11-20-demo.md", commit=git(repo, "rev-parse", "HEAD"))
    _, out, _ = plan(aios, repo, capsys)
    assert set(scopes(out).values()) == {("full", None)}


def test_coverage_is_per_auditor_so_a_skipped_secondary_still_gets_the_full_history(
    aios, tmp_path, capsys
):
    repo = make_project(tmp_path)
    first = git(repo, "rev-parse", "HEAD")
    report(aios, "2026-11-20-demo.md", **{"commit_claude-fresh": first})  # Opus-only audit
    commit_change(repo, "x = 2\n")
    _, out, _ = plan(aios, repo, capsys)
    assert scopes(out) == {"claude-fresh": ("diff", first), "secondary": ("full", None)}
    assert out["bundle"]["files"] >= 2  # secondary's bundle is the full one, not the diff


def test_newer_report_of_the_same_day_wins_whatever_the_file_names_sort_like(
    aios, tmp_path, capsys
):
    repo = make_project(tmp_path)
    first = git(repo, "rev-parse", "HEAD")
    second = commit_change(repo, "x = 2\n")
    commit_change(repo, "x = 3\n")
    report(aios, "2026-11-25-demo.md", **{"commit_claude-fresh": first})
    report(aios, "2026-11-25-demo-2.md", **{"commit_claude-fresh": second})
    _, out, _ = plan(aios, repo, capsys, "--without", "secondary")
    assert scopes(out) == {"claude-fresh": ("diff", second)}


def test_a_report_of_a_project_with_a_similar_name_is_ignored(aios, tmp_path, capsys):
    repo = make_project(tmp_path)
    other = commit_change(repo, "x = 2\n")
    report(aios, "2026-11-25-demo-2.md", "demo-2", **{"commit_claude-fresh": other})
    _, out, _ = plan(aios, repo, capsys, "--without", "secondary")
    assert scopes(out) == {"claude-fresh": ("full", None)}


def test_forced_diff_without_own_coverage_is_refused_and_names_the_auditor(aios, tmp_path, capsys):
    repo = make_project(tmp_path)
    report(aios, "2026-11-20-demo.md", **{"commit_claude-fresh": git(repo, "rev-parse", "HEAD")})
    code, _, err = plan(aios, repo, capsys, "--scope", "diff")
    assert code == 2 and "`secondary`" in err


def test_without_secondary_skips_it_with_a_warning_and_builds_no_bundle(aios, tmp_path, capsys):
    code, out, _ = plan(aios, make_project(tmp_path), capsys, "--without", "secondary")
    assert code == 0 and [a["name"] for a in out["auditors"]] == ["claude-fresh"]
    assert "bundle" not in out and any("on request" in w for w in out["warnings"])


def test_with_and_without_secondary_together_are_refused(aios, tmp_path, capsys):
    code, _, err = plan(
        aios, make_project(tmp_path), capsys, "--with", "secondary", "--without", "secondary"
    )
    assert code == 2 and "mutually exclusive" in err


def test_report_path_does_not_overwrite_an_existing_report(aios, tmp_path, capsys):
    write(aios, {"audits/2026-11-25-demo.md": "x", "audits/2026-11-25-demo-2.md": "x"})
    _, out, _ = plan(aios, make_project(tmp_path), capsys)
    assert out["report"].endswith("2026-11-25-demo-3.md")


def test_size_guard_refuses_a_huge_bundle_unless_allowed(aios, tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(audit, "LONG_GUARD_TOKENS", 10)
    repo = make_project(tmp_path)
    code, _, err = plan(aios, repo, capsys)
    assert code == 2 and "272" in err
    code, out, _ = plan(aios, repo, capsys, "--allow-long")
    assert code == 0 and out["bundle"]["tokens_estimate"] > 10


def test_bundle_command_writes_a_private_file_and_uses_the_same_gate(aios, tmp_path, capsys):
    out_file = tmp_path / "out" / "bundle.txt"
    repo = make_project(tmp_path)
    assert (
        audit.main(["bundle", "--project-dir", str(repo), "--out", str(out_file)], root=aios) == 0
    )
    assert "=== FILE: src/a.py ===" in out_file.read_text()
    head = git(repo, "rev-parse", "HEAD").strip()
    assert out_file.read_text().startswith(f"=== BUNDLE: project demo at {head}; ")
    assert out_file.stat().st_mode & 0o777 == 0o600
    work = make_project(tmp_path, "job", privacy="praca")
    refused = audit.main(["bundle", "--project-dir", str(work), "--out", str(out_file)], root=aios)
    assert refused == 2
    capsys.readouterr()


def test_bundle_for_an_approved_work_project_needs_the_flag_too(aios, tmp_path, capsys):
    write(aios, {"state/approved-for-work": "job\n"})
    work = make_project(tmp_path, "job", privacy="praca")
    out_file = tmp_path / "b.txt"
    base = ["bundle", "--project-dir", str(work), "--out", str(out_file)]
    assert audit.main(base, root=aios) == 2 and not out_file.exists()
    assert audit.main([*base, "--with", "secondary"], root=aios) == 0
    assert out_file.read_text().startswith("=== BUNDLE:")
    capsys.readouterr()


def test_inline_comments_in_report_values_do_not_break_the_coverage(aios, tmp_path, capsys):
    repo = make_project(tmp_path)
    base = git(repo, "rev-parse", "HEAD")
    report(
        aios,
        "2026-11-20-demo.md",
        **{"commit_claude-fresh": f"{base}   # one line per auditor", "commit_secondary": base},
    )
    commit_change(repo, "x = 2\n")
    _, out, _ = plan(aios, repo, capsys)
    assert scopes(out) == {"claude-fresh": ("diff", base), "secondary": ("diff", base)}


def test_bundle_file_is_private_before_any_data_is_written(aios, tmp_path, capsys, monkeypatch):
    """A failure mid-write must not leave code in a world-readable file (audit 2026-12-02 #17)."""
    real = audit.external_bundle

    def unwritable(*args, **kwargs):
        bundle = real(*args, **kwargs)
        return type(bundle)(bundle.text + "\ud800", bundle.files, bundle.skipped)

    monkeypatch.setattr(audit, "external_bundle", unwritable)
    monkeypatch.setattr(audit_bundle, "estimate_tokens", lambda _: 0)  # it would encode first
    out_file = tmp_path / "b.txt"
    out_file.write_text("old")
    out_file.chmod(0o644)
    repo = make_project(tmp_path)
    with pytest.raises(UnicodeEncodeError):
        audit.main(["bundle", "--project-dir", str(repo), "--out", str(out_file)], root=aios)
    assert out_file.stat().st_mode & 0o777 == 0o600


def test_plan_warns_when_the_bundle_reads_uncommitted_changes(aios, tmp_path, capsys):
    """`head` names a commit, a full bundle reads the working tree (audit 2026-12-02 #10)."""
    repo = make_project(tmp_path)
    _, clean, _ = plan(aios, repo, capsys)
    assert not any("uncommitted" in w for w in clean["warnings"])
    write(repo, {"src/a.py": "x = 2\n"})
    _, dirty, _ = plan(aios, repo, capsys)
    assert any("uncommitted" in w for w in dirty["warnings"])


def test_bundle_command_has_the_same_size_guard_as_plan(aios, tmp_path, capsys, monkeypatch):
    """The guard must not live only in `plan` (audit 2026-12-02 #8)."""
    monkeypatch.setattr(audit, "LONG_GUARD_TOKENS", 10)
    repo, out_file = make_project(tmp_path), tmp_path / "bundle.txt"
    args = ["bundle", "--project-dir", str(repo), "--out", str(out_file)]
    assert audit.main(args, root=aios) == 2
    assert "272" in capsys.readouterr().err and not out_file.exists()
    assert audit.main([*args, "--allow-long"], root=aios) == 0
