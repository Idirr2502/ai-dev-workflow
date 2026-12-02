"""The shared text scan: e-mails, secrets, git remotes and the private-term list."""

import pytest
from privacy_scan import load_private_terms, scan_text

AT = "@"  # addresses are assembled so that this file itself carries no literal address


def rules(text):
    return [f.rule for f in scan_text("t", text)]


@pytest.mark.parametrize(
    "text",
    [
        "git remote add origin git" + AT + "github.com:owner/repo.git",
        "url = ssh://git" + AT + "github.com/owner/repo.git",
        "clone git" + AT + "host.example.net:team/app.git now",
    ],
)
def test_git_remote_syntax_is_not_an_email_address(text):
    assert rules(text) == []


@pytest.mark.parametrize(
    "text",
    [
        "write to git" + AT + "corp.com please",
        "mail: someone" + AT + "corp.pl",
        "x" + AT + "y.org and git" + AT + "corp.com.",
    ],
)
def test_real_addresses_are_still_found(text):
    assert "e-mail address" in rules(text)


def test_secrets_are_still_found():
    assert rules("k = 'sk-" + "a" * 30 + "'") == ["secret pattern"]


@pytest.mark.parametrize(
    "text",
    [
        'export API_TOKEN="$APP_TOKEN"',
        'APP_TOKEN="${APP_TOKEN:-}"',
        "token: '{env:APP_TOKEN}'",
        "token = '$env:APP_TOKEN'",
        'set "password=%APP_PASSWORD%"',
        'api_key = "${APP_KEY_FROM_CONFIG}"',
    ],
)
def test_references_to_variables_are_not_secrets(text):
    assert rules(text) == []


# Keyword names are split so that this file itself holds no secret-looking literal.
TOK, PASS, KEY, SEC = "tok" + "en", "pass" + "word", "api_" + "key", "sec" + "ret"


@pytest.mark.parametrize(
    "text",
    [
        TOK + ' = "abcdefghijkl1234"',
        PASS + ': "$ecretPassw0rd!"',
        KEY + ' = "prefix-${APP_TOKEN}-literal"',
        SEC + "='real-looking-value-123'",
    ],
)
def test_literal_values_next_to_variable_syntax_are_still_secrets(text):
    assert rules(text) == ["secret pattern"]


def test_private_terms_load_from_a_data_file_and_match_with_or_without_diacritics(tmp_path):
    (tmp_path / "state").mkdir()
    (tmp_path / "state" / "private-terms").write_text("# comment\n\nzolwik\nlodz\n")
    terms = load_private_terms(tmp_path)
    for text in ("Zolwik", "ŻÓŁWIK", "żółwik", "Łódź", "lodz"):
        assert terms.search(text), text
    assert terms.search("unrelated") is None


def test_missing_or_empty_term_list_is_none(tmp_path):
    assert load_private_terms(tmp_path) is None
    (tmp_path / "state").mkdir()
    (tmp_path / "state" / "private-terms").write_text("# only a comment\n")
    assert load_private_terms(tmp_path) is None


@pytest.mark.parametrize(
    "line", ["+@pytest.mark.parametrize(", "-@pytest.fixture", " @pytest.mark.slow", "+@dataclass"]
)
def test_decorators_on_diff_lines_are_not_email_addresses(line):
    assert rules(line) == []


def test_a_colon_after_git_at_host_is_not_enough_to_call_it_a_remote():
    assert "e-mail address" in rules("git" + AT + "corp.com:(backup contact)")
    assert rules("clone git" + AT + "host.example.net:repo.git") == []
    assert rules("clone git" + AT + "host.example.net:~user/repo") == []


@pytest.mark.parametrize(
    "text",
    [
        "from: reports" + AT + "example.invalid",
        "to: stock" + AT + "demo.example",
        "Stock" + AT + "Alpha.example",
        "user" + AT + "host.test",
        "dev" + AT + "localhost.localhost",
        "a" + AT + "example.net",
    ],
)
def test_reserved_domains_are_not_real_addresses(text):
    assert rules(text) == []


@pytest.mark.parametrize(
    "text",
    [
        "x" + AT + "example.invalid.com",
        "x" + AT + "corp.test.pl",
        "x" + AT + "notexample.net",
    ],
)
def test_lookalikes_of_reserved_domains_are_still_found(text):
    assert rules(text) == ["e-mail address"]


def test_allowlist_pragma_exempts_a_secret_on_its_own_line():
    assert rules('TOKEN = "cli-test-token"  # pragma: allowlist secret') == []


def test_allowlist_pragma_on_another_line_exempts_nothing():
    text = '# pragma: allowlist secret\nTOKEN = "cli-test-token"\n'
    assert rules(text) == ["secret pattern"]


def test_allowlist_pragma_does_not_exempt_addresses():
    assert rules("x" + AT + "corp.com  # pragma: allowlist secret") == ["e-mail address"]
