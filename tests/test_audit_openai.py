"""The OpenAI auditor: refuses before sending, never leaks the key, parses the answer."""

import io
import json
import urllib.error
from types import SimpleNamespace

import audit_openai
import pytest
from auditworld import make_aios, make_project
from gitutil import git, write

KEY = "sk-test-" + "k" * 40
HEADER = "=== BUNDLE: project demo at {head}; 1 file(s); omitted (symlink/binary/large/private): 0 ===\n\n"
REPORT = "## Findings\n\n### F1 [important] a.py:1 — x\n"


def answer(status="completed", text=REPORT, usage=None, reason=None):
    return {
        "status": status,
        "incomplete_details": {"reason": reason} if reason else None,
        "output": [
            {"type": "reasoning", "summary": []},
            {"type": "message", "content": [{"type": "output_text", "text": text}]},
        ],
        "usage": usage
        or {
            "input_tokens": 100_000,
            "input_tokens_details": {"cached_tokens": 0},
            "output_tokens": 10_000,
            "output_tokens_details": {"reasoning_tokens": 6_000},
        },
    }


class Sender:
    """Replaces the network: records what would be sent, returns a canned answer."""

    def __init__(self, response=None):
        self.response = response or answer()
        self.calls = []

    def __call__(self, url, key, body, timeout):
        self.calls.append({"url": url, "key": key, "body": body, "timeout": timeout})
        return self.response


@pytest.fixture
def world(tmp_path, monkeypatch):
    key_file = tmp_path / "openai.key"
    key_file.write_text(KEY + "\n")
    key_file.chmod(0o600)
    root = make_aios(tmp_path, key_file=key_file)
    sender = Sender()
    monkeypatch.setattr(audit_openai, "post_json", sender)
    return root, sender, key_file


def stamp(bundle, repo):
    """Fill in the origin a real bundle of `repo` carries (project name and HEAD)."""
    return bundle.replace("{head}", git(repo, "rev-parse", "HEAD").strip())


def run(
    world, tmp_path, bundle=HEADER + "=== FILE: src/a.py ===\nx = 1\n", *, extra=False, **project
):
    root, _, _ = world
    repo = tmp_path / "demo"
    if not repo.exists():  # a test may call this several times against one project
        repo = make_project(tmp_path, **project)
    options = audit_openai.SendOptions(with_secondary=extra)
    return audit_openai.run(root, repo, stamp(bundle, repo), options)


def refused(world, tmp_path, code, bundle=HEADER + "=== FILE: src/a.py ===\nx = 1\n", **project):
    with pytest.raises(audit_openai.ExitError) as error:
        run(world, tmp_path, bundle, **project)
    assert error.value.code == code
    assert world[1].calls == []  # nothing was sent
    return str(error.value)


def test_happy_path_sends_a_private_store_false_request(world, tmp_path):
    report, line, code = run(world, tmp_path)
    _, sender, _ = world
    assert (code, report) == (0, REPORT.strip())
    (call,) = sender.calls
    body = call["body"]
    assert call["key"] == KEY and call["url"].startswith("https://api.openai.com/")
    assert body["model"] == "m" and body["store"] is False
    assert body["reasoning"] == {"effort": "high"} and body["max_output_tokens"] == 40000
    assert body["instructions"] == "RUBRIC\n" and "x = 1" in body["input"]
    assert KEY not in str(body)
    assert "input=100000" in line and "reasoning 6000" in line and "$0.3000" in line


def test_preface_carries_the_lens_but_never_the_audience_text(world, tmp_path):
    secret_text = "the Foo team"
    run(world, tmp_path, audience=secret_text)
    sent = world[1].calls[0]["body"]["input"]
    assert "lens: full" in sent and "audience declared: yes" in sent
    assert secret_text not in str(sent)


def test_effort_override_is_validated(world, tmp_path):
    root, sender, _ = world
    repo = make_project(tmp_path)
    bundle = stamp(HEADER + "=== FILE: a ===\nx\n", repo)
    audit_openai.run(root, repo, bundle, audit_openai.SendOptions("medium"))
    assert sender.calls[0]["body"]["reasoning"] == {"effort": "medium"}
    with pytest.raises(audit_openai.ExitError, match="effort"):
        audit_openai.run(root, repo, bundle, audit_openai.SendOptions("extreme"))


def test_work_project_without_approval_is_refused_before_anything_is_read(world, tmp_path):
    message = refused(world, tmp_path, 2, privacy="praca")
    assert "approved-for-work" in message


def test_approved_work_project_goes_through_with_the_gate_satisfied(world, tmp_path):
    write(world[0], {"state/approved-for-work": "demo\n"})
    _, _, code = run(world, tmp_path, privacy="praca", extra=True)
    assert code == 0


def test_approval_alone_is_not_consent_the_flag_is_required_at_the_sender(world, tmp_path):
    write(world[0], {"state/approved-for-work": "demo\n"})
    assert "AND --with secondary" in refused(world, tmp_path, 2, privacy="praca")


def test_input_that_is_not_a_generated_bundle_is_refused(world, tmp_path):
    assert "not a bundle" in refused(world, tmp_path, 3, "just some internal note\n")


def test_a_work_note_line_in_the_bundle_is_refused_even_inside_a_diff(world, tmp_path):
    leak = HEADER + "=== DIFF since x ===\n-prywatnosc: praca\n-SECRET\n"
    assert "a work note" in refused(world, tmp_path, 3, leak)


def test_a_completed_but_empty_answer_is_an_error_not_a_success(world, tmp_path):
    world[1].response = answer(text="")
    with pytest.raises(audit_openai.ExitError) as error:
        run(world, tmp_path)
    assert error.value.code == 5 and "empty response" in str(error.value)


def test_bundle_rescan_catches_secrets_excluded_paths_and_work_names(world, tmp_path):
    secret = HEADER + "=== FILE: a.py ===\nk = 'sk-" + "a" * 30 + "'\n"
    assert "secret" in refused(world, tmp_path, 3, secret)
    assert "excluded files" in refused(world, tmp_path, 3, HEADER + "=== FILE: .env ===\nA=1\n")
    diff = HEADER + "diff --git a/uv.lock b/uv.lock\n+x\n"
    assert "excluded files" in refused(world, tmp_path, 3, diff)
    assert "another work project" in refused(world, tmp_path, 3, HEADER + "=== FILE: a.md ===\nsee SecretProj\n")


@pytest.mark.parametrize("mode", [0o644, 0o640, 0o604])
def test_key_file_readable_by_others_is_refused(world, tmp_path, mode):
    world[2].chmod(mode)
    assert "600" in refused(world, tmp_path, 2)


def test_missing_or_empty_key_is_refused(world, tmp_path):
    world[2].write_text("\n")
    assert "empty key file" in refused(world, tmp_path, 2)
    world[2].unlink()
    assert "no API key" in refused(world, tmp_path, 2)


def test_incomplete_answer_is_returned_with_exit_4(world, tmp_path):
    world[1].response = answer("incomplete", "partial", reason="max_output_tokens")
    report, line, code = run(world, tmp_path)
    assert (report, code) == ("partial", 4) and "INCOMPLETE: max_output_tokens" in line


def test_unexpected_response_shape_is_an_api_error(world, tmp_path):
    world[1].response = {"status": "completed", "output": []}  # no usage
    with pytest.raises(audit_openai.ExitError) as error:
        run(world, tmp_path)
    assert error.value.code == 5


def test_http_error_text_never_contains_the_key(monkeypatch):
    body = io.BytesIO(f"bad key {KEY} rejected".encode())
    error = urllib.error.HTTPError("u", 401, "x", {}, body)
    monkeypatch.setattr(
        audit_openai.urllib.request, "urlopen", lambda *_a, **_k: (_ for _ in ()).throw(error)
    )
    with pytest.raises(audit_openai.ExitError) as caught:
        audit_openai.post_json("https://x", KEY, {}, 5)
    assert caught.value.code == 5 and KEY not in str(caught.value) and "<key>" in str(caught.value)
    assert "key rejected" in str(caught.value)


def test_network_error_text_never_contains_the_key(monkeypatch):
    def boom(*_a, **_k):
        raise urllib.error.URLError(f"connect failed for {KEY}")

    monkeypatch.setattr(audit_openai.urllib.request, "urlopen", boom)
    with pytest.raises(audit_openai.ExitError) as caught:
        audit_openai.post_json("https://x", KEY, {}, 5)
    assert KEY not in str(caught.value)


def test_cost_uses_cache_and_the_long_context_multipliers():
    config = {
        "price_per_mtok": {"input": 2.0, "cached_input": 0.1, "output": 10.0},
        "long_context_tokens": 272000,
        "long_context_multipliers": {"input": 2.0, "output": 1.5},
    }
    short = {"input_tokens": 100_000, "output_tokens": 10_000}
    assert audit_openai.cost_usd(short, config) == pytest.approx(0.3)
    cached = {"input_tokens": 100_000, "input_tokens_details": {"cached_tokens": 50_000}} | {
        "output_tokens": 0
    }
    assert audit_openai.cost_usd(cached, config) == pytest.approx(0.105)
    long = {"input_tokens": 300_000, "output_tokens": 10_000}
    assert audit_openai.cost_usd(long, config) == pytest.approx(1.35)


def test_main_prints_report_to_stdout_and_usage_to_stderr_without_the_key(
    world, tmp_path, monkeypatch, capsys
):
    root, _, _ = world
    repo = make_project(tmp_path)
    bundle = stamp(HEADER + "=== FILE: src/a.py ===\nx = 1\n", repo)
    monkeypatch.setattr("sys.stdin", io.StringIO(bundle))
    assert audit_openai.main(["--project-dir", str(repo)], root=root) == 0
    out = capsys.readouterr()
    assert out.out.strip() == REPORT.strip() and "usage:" in out.err
    assert KEY not in out.out + out.err


def test_main_reports_a_refusal_on_stderr_with_its_exit_code(world, tmp_path, monkeypatch, capsys):
    root, sender, _ = world
    repo = make_project(tmp_path, privacy="praca")
    monkeypatch.setattr("sys.stdin", io.StringIO("x"))
    assert audit_openai.main(["--project-dir", str(repo)], root=root) == 2
    assert "approved-for-work" in capsys.readouterr().err and sender.calls == []


def test_check_bundle_refuses_private_terms_only_for_the_ai_os_repo(world, tmp_path):
    root, _, _ = world
    text = HEADER + "=== FILE: scripts/a.py ===\n# the secretword\n"
    with pytest.raises(audit_openai.ExitError) as error:
        audit_openai.check_bundle(root, SimpleNamespace(repo=root, name="ai-os"), text)
    assert error.value.code == 3 and "private names" in str(error.value)
    audit_openai.check_bundle(root, SimpleNamespace(repo=tmp_path / "app", name="app"), text)


def test_check_bundle_for_ai_os_fails_closed_without_the_terms_list(world):
    root, _, _ = world
    (root / "state" / "private-terms").unlink()
    with pytest.raises(audit_openai.ExitError) as error:
        audit_openai.check_bundle(root, SimpleNamespace(repo=root, name="ai-os"), HEADER + "x")
    assert error.value.code == 2


def test_diff_headers_with_spaces_are_parsed_and_excluded_paths_found(world, tmp_path):
    ok = HEADER + "diff --git a/team docs/x.py b/team docs/x.py\n+x\n"
    assert run(world, tmp_path, ok)[2] == 0
    world[1].calls.clear()  # the valid bundle was sent; the next one must not be
    bad = (
        HEADER + "diff --git a/team docs/settings.local.json b/team docs/settings.local.json\n+x\n"
    )
    assert "excluded files" in refused(world, tmp_path, 3, bad)


@pytest.mark.parametrize(
    "header",
    [
        'diff --git "a/we\\tird.py" "b/we\\tird.py"',  # quoted path
        "diff --git a/old.py b/new.py",  # rename: both sides differ
    ],
)
def test_a_diff_header_that_cannot_be_verified_refuses_the_bundle(world, tmp_path, header):
    assert "cannot be verified" in refused(world, tmp_path, 3, HEADER + header + "\n+x\n")


def test_an_indented_work_note_line_is_refused_too(world, tmp_path):
    leak = HEADER + "=== FILE: n.md ===\n---\n  prywatnosc: praca\n---\n"
    assert "a work note" in refused(world, tmp_path, 3, leak)


def test_a_missing_rubric_is_a_refusal_before_the_key_is_read(world, tmp_path):
    """The public tree has no `auditors/rubric.md` (audit 2026-12-02 #6)."""
    root, _, key_file = world
    (root / "auditors" / "rubric.md").unlink()
    key_file.unlink()  # a key error would come first if the rubric were read after the key
    message = refused(world, tmp_path, 2)
    assert "auditors/rubric.md is missing" in message and "API key" not in message


def test_the_sender_refuses_a_spec_that_claims_not_to_be_external(world, tmp_path):
    """`external: false` must not turn off the consent gate for a network sender (#14)."""
    root, _, _ = world
    spec = json.loads((root / "auditors" / "secondary.json").read_text())
    (root / "auditors" / "secondary.json").write_text(json.dumps(spec | {"external": False}))
    assert "external" in refused(world, tmp_path, 2, privacy="praca", extra=True)


def test_an_http_error_cut_through_the_key_shows_no_part_of_it(monkeypatch):
    """Redact before truncating (#18)."""
    body = io.BytesIO(("x" * 580 + f" {KEY} tail").encode())
    error = urllib.error.HTTPError("u", 400, "x", {}, body)
    monkeypatch.setattr(
        audit_openai.urllib.request, "urlopen", lambda *_a, **_k: (_ for _ in ()).throw(error)
    )
    with pytest.raises(audit_openai.ExitError) as caught:
        audit_openai.post_json("https://x", KEY, {}, 5)
    assert "sk-test" not in str(caught.value)


def test_the_sender_has_its_own_size_guard(world, tmp_path, monkeypatch):
    """A long bundle piped in by hand costs double; refuse unless allowed (audit #8)."""
    import audit

    monkeypatch.setattr(audit, "LONG_GUARD_TOKENS", 5)
    message = refused(world, tmp_path, 2)
    assert "272" in message
    root, sender, _ = world
    bundle = stamp(HEADER + "=== FILE: src/a.py ===\nx = 1\n", tmp_path / "demo")
    audit_openai.run(root, tmp_path / "demo", bundle, audit_openai.SendOptions(allow_long=True))
    assert len(sender.calls) == 1


@pytest.mark.parametrize(
    ("header", "why"),
    [
        ("=== BUNDLE: project other at {head}; 1 file(s); omitted (x): 0 ===\n", "built for"),
        ("=== BUNDLE: project demo at 0000000; 1 file(s); omitted (x): 0 ===\n", "built for"),
        ("=== BUNDLE: 1 file(s); omitted (x): 0 ===\n", "no origin"),
    ],
)
def test_a_bundle_of_another_project_or_commit_is_refused(world, tmp_path, header, why):
    """The sender checks where a bundle came from, not only what it says (audit #13)."""
    assert why in refused(world, tmp_path, 3, header + "=== FILE: src/a.py ===\nx = 1\n")
