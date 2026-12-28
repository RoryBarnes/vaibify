"""Mutation-coverage tests for credentialRedactor.

These tests close coverage holes surfaced by mutation testing. Each
asserts the correct, unmutated behaviour and is constructed to FAIL
when its specific surviving mutant is applied.

SECURITY NOTE: several of these tests deliberately use KEYWORD-FREE
carrier messages (no occurrence of the words ``token``, ``password``,
``bearer``, or ``authorization``) so that the whole-line keyword
scrubber is NOT what catches the secret. That isolates the GitHub-token
regex and the sensitive-keyword list from one another — the redundancy
between them is exactly what the mutants exploit to survive.
"""

import pytest

from vaibify.reproducibility.credentialRedactor import (
    fbNamesACredentialParameter,
    fsRedactCredentials,
    fsRedactUrlCredentials,
)

pytestmark = pytest.mark.falsification


# ── Hole: 'token' dropped from _LIST_SENSITIVE_KEYWORDS ──────────


def test_token_keyword_redacts_whole_line_not_just_keyword_span():
    """The whole line must die, not just the ``token here`` span.

    With ``token`` in the sensitive-keyword list the entire line is
    replaced. Without it, the fallback Bearer regex only consumes
    ``token here`` and leaves the trailing secret exposed.

    Kills: Remove 'token' from _LIST_SENSITIVE_KEYWORDS (lines 57-59).
    """
    sScrubbed = fsRedactCredentials(
        "the token here is invalid: SECRET123"
    )
    assert "SECRET123" not in sScrubbed


# ── Hole: 'ghr' / 'github_pat' dropped from _REGEX_GITHUB_TOKEN ──


@pytest.mark.parametrize("sPrefix", [
    "ghp", "gho", "ghu", "ghs", "ghr", "github_pat",
])
def test_github_prefixes_scrubbed_in_keyword_free_message(sPrefix):
    """Each GitHub-token prefix must be scrubbed by the regex alone.

    The carrier message contains no sensitive keyword, so the
    whole-line scrubber cannot mask a dropped prefix. Only the
    GitHub-token regex can catch the secret here.

    Kills: Remove any prefix (e.g. 'ghr', 'github_pat') from the
    _REGEX_GITHUB_TOKEN prefix alternation (line 51).
    """
    sToken = f"{sPrefix}_ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"
    sScrubbed = fsRedactCredentials(
        f"unexpected value {sToken} in output"
    )
    assert sToken not in sScrubbed


# ── Hole: 'or' -> 'and' in _fsScrubUrlQueryParts netloc guard ───


def test_scheme_present_empty_netloc_short_circuits_unchanged():
    """A scheme-only URL with empty netloc must pass through unchanged.

    ``not scheme or not netloc`` short-circuits to True (netloc empty)
    and returns the candidate verbatim. Mutating the ``or`` to ``and``
    would instead strip the query, deleting ``keepme``.

    Kills: Change 'not result.scheme or not result.netloc' to
    '... and ...' in _fsScrubUrlQueryParts (line 128).
    """
    sInput = "https:///path?token=keepme"
    assert fsRedactUrlCredentials(sInput) == sInput


# ── The spellings a secret arrives in ───────────────────────────


S_PLANTED = "plantedValue"


@pytest.mark.parametrize("sText", [
    "client_secret=" + S_PLANTED,
    "passwd=" + S_PLANTED,
    "access_key=" + S_PLANTED,
    "AWS_SECRET_ACCESS_KEY=" + S_PLANTED,
])
def test_every_secret_name_is_hidden(sText):
    """A name that ends in a secret word hides its value.

    Kills: naming only access_token, api_key, apikey, secret and password
    """
    sScrubbed = fsRedactCredentials("refused: " + sText + " (code 4)")
    assert S_PLANTED not in sScrubbed
    assert sScrubbed.endswith(" (code 4)")


@pytest.mark.parametrize("sText", [
    "secret: " + S_PLANTED,
    "api_key: " + S_PLANTED,
    "x-api-key: " + S_PLANTED,
    '{"api_key": "' + S_PLANTED + ' and more"}',
    '{\\"client_secret\\": \\"' + S_PLANTED + '\\"}',
])
def test_a_secret_after_a_colon_is_hidden(sText):
    """Headers, YAML and JSON write a colon where a query writes "=".

    Kills: accepting only "=" between the name and the value
    """
    sScrubbed = fsRedactCredentials(sText)
    assert S_PLANTED not in sScrubbed
    assert "and more" not in sScrubbed


def test_a_secret_with_a_plus_or_a_slash_is_hidden_whole():
    """Base64 secrets contain both, and half a secret is still a leak.

    Kills: ending the hidden value at the first "+" or "/"
    """
    sScrubbed = fsRedactCredentials("secret=first+second/third==")
    assert sScrubbed == "secret=<redacted>"


@pytest.mark.parametrize("fsRedact", [
    fsRedactCredentials, fsRedactUrlCredentials,
])
@pytest.mark.parametrize("sScheme", ["https", "http", "ssh"])
def test_a_token_with_an_empty_password_is_hidden(fsRedact, sScheme):
    """``token:@host`` is how a token is sent as the user name.

    Kills: requiring at least one character of password
    """
    sScrubbed = fsRedact(f"{sScheme}://{S_PLANTED}:@host.example/r.git")
    assert S_PLANTED not in sScrubbed
    assert "host.example/r.git" in sScrubbed


@pytest.mark.parametrize("fsRedact", [
    fsRedactCredentials, fsRedactUrlCredentials,
])
def test_a_secret_alone_before_the_host_is_hidden(fsRedact):
    """A forge accepts a token as the user name, with no colon.

    Kills: hiding only the ``user:password@`` form
    """
    assert fsRedact("https://" + S_PLANTED + "@host.example/p.git") == (
        "https://<redacted>@host.example/p.git")


def test_an_ssh_login_name_stays_readable():
    """``git@`` over ssh is the login every such remote has.

    Kills: hiding a lone name before the host whatever the scheme
    """
    sUrl = "ssh://git@host.example/p.git"
    assert fsRedactCredentials(sUrl) == sUrl
    assert fsRedactUrlCredentials(sUrl) == sUrl


def test_a_bare_anthropic_key_is_hidden():
    """A key quoted on its own has no name beside it to give it away.

    Kills: removing the pattern for these keys
    """
    sKey = "sk-ant-" + S_PLANTED
    assert fsRedactCredentials("unexpected value " + sKey) == (
        "unexpected value <redacted>")


@pytest.mark.parametrize("sName", ["key", "sig", "X-Goog-Signature"])
def test_a_broad_name_hides_its_value_inside_a_url(sName):
    """Signed links carry their secret under a name as plain as "key".

    Kills: hiding in a URL only the names that make it refused
    """
    sUrl = f"https://host.example/f?page=2&{sName}={S_PLANTED}"
    sScrubbed = fsRedactCredentials("GET " + sUrl + " failed")
    assert S_PLANTED not in sScrubbed
    assert "page=2" in sScrubbed and sScrubbed.endswith(" failed")
    assert fsRedactUrlCredentials(sUrl) == "https://host.example/f?page=2"


def test_a_broad_name_outside_a_url_stays_readable():
    """ "key" is an ordinary word, and the message still has to explain.

    Kills: hiding a broad name's value everywhere
    """
    sMessage = "no such entry: key=temperature?key=pressure"
    assert fsRedactCredentials(sMessage) == sMessage


def test_hiding_more_refuses_no_more():
    """A clone URL with a plain "key" parameter still works.

    Kills: adding the names that are only hidden to the refused ones
    """
    assert not fbNamesACredentialParameter("key")
    assert fbNamesACredentialParameter("access%5Ftoken")
