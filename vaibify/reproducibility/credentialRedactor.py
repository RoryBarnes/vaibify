"""Shared credential-redaction helpers for user-facing error messages.

Single source of truth for scrubbing tokens, passwords, and other
secret material out of strings that might surface in logs, exception
messages, or GUI toasts. Previously the same scrubbing logic was
duplicated across :mod:`githubMirror`, :mod:`overleafMirror`, and
:mod:`zenodoClient` with subtly different rules; consolidating here
keeps the rules consistent and lets every caller benefit when a new
leak vector is discovered.

Two public functions:

* :func:`fsRedactCredentials` — the union of all three predecessors.
  Scrubs URL-embedded ``user:token@`` and ``https://token@`` segments,
  GitHub PAT prefixes (``ghp_``, ``gho_``, ``ghu_``, ``ghs_``, ``ghr_``,
  ``github_pat_``) and Anthropic keys (``sk-ant-``), whole-line
  ``Authorization:`` / ``password:`` / ``token=`` patterns, the value
  given to a name ending in ``api_key``, ``access_key``, ``secret`` or
  ``passwd`` in any common spelling, secrets in a URL's query, and
  Bearer token grammar.
* :func:`fsRedactUrlCredentials` — URL-only form, used where only the
  URL itself (not its surrounding text) needs scrubbing.

Two lists of query parameter names, on purpose. The short one makes a
clone URL REFUSED (:func:`fbNamesACredentialParameter`), so a broad name
there would turn away a working URL. The wide one only hides a value,
and applies only inside URLs: "key" is an ordinary word elsewhere.

Every regular expression runs in linear time: none nests a quantifier,
and none begins with a run that each later character could begin again.
"""

import re
from urllib.parse import unquote_plus, urlparse, urlunparse


__all__ = [
    "fbNamesACredentialParameter",
    "fsRedactCredentials",
    "fsRedactUrlCredentials",
]


_S_REDACTED = "<redacted>"

_REGEX_URL_WITH_CREDENTIALS = re.compile(
    # ``user:token@`` only counts when it sits between ``://`` and the
    # *first* ``/``, ``?``, ``#``, or whitespace — i.e. inside the URL
    # netloc. Permitting slashes in the user-info segment caused
    # benign query values like ``?path=user:thing@x`` to look like a
    # credential URL and over-redact downstream text.
    #
    # ANY scheme, not just http(s): ``ssh://user:key@host`` carries a
    # credential in exactly the same place, and the http-only spelling
    # left every ssh remote unredacted -- including in the refusal that
    # exists to say a URL carries a credential (found by review,
    # 2026-09-07). A ``scheme://user:secret@`` shape is a credential
    # whatever the scheme is. The scheme itself stays in the message.
    # The password may be empty: ``https://token:@host`` is how a token
    # is sent as the user name.
    r"(?<=://)[^:@\s/?#]*:[^@\s/?#]*@",
)
_REGEX_URL_WITH_BARE_SECRET = re.compile(
    # Over http a lone name before the ``@`` is usually a token. Over
    # ssh it is the login name (``ssh://git@host``), which is no secret.
    r"(?i)(?:(?<=http://)|(?<=https://))[^:@\s/?#]+@",
)
_REGEX_BEARER_TOKEN = re.compile(
    r"(?i)(authorization|bearer|token)[\s:=]+\S+",
)
_REGEX_GITHUB_TOKEN = re.compile(
    r"\b(?:ghp|gho|ghu|ghs|ghr|github_pat)_[A-Za-z0-9_]{20,}\b",
)
_REGEX_ANTHROPIC_KEY = re.compile(
    r"(?<![A-Za-z0-9])sk-ant-[A-Za-z0-9_\-]+",
)
_REGEX_NAMED_SECRET = re.compile(
    # The name may end a longer one (``client_secret``, ``x-api-key``)
    # and may be quoted, as in JSON, escaped or not. A quoted value is
    # hidden to its closing quote, or to the end of the line without one.
    r"(?i)(access_token|api[_\-]?key|access[_\-]?key|"
    r"secret(?:[_\-]?key)?|passwd|password)"
    r"(\\?[\"']?[ \t]*[=:][ \t]*)"
    r"(?:\\?\"[^\"\n]*\"?|\\?'[^'\n]*'?|[^\s\"'&]+)",
)
_REGEX_URL_REMAINDER = re.compile(r"://\S+")
_REGEX_URL_QUERY_PAIR = re.compile(
    r"([?&])([^=&\s?#]+)=[^&\s#\"'<>]+",
)
_REGEX_SECRET_NAME_IN_A_URL = re.compile(
    r"(?:^|_)(?:key|apikey|sig|signature|secret|passwd|password|token)$",
)
_LIST_SENSITIVE_KEYWORDS = (
    "password", "token", "bearer", "authorization",
)
# The names that make a clone URL refused. Do not widen it to hide more.
_TUPLE_QUERY_PARAM_NAMES = ("access_token", "token")


def fsRedactCredentials(sMessage):
    """Return ``sMessage`` with all known credential shapes redacted.

    Operates in this order: URL-embedded credentials first (so the
    ``user:token@`` form is scrubbed before per-line keyword
    redaction), whole-line redaction for lines naming a credential
    keyword, then named values and URL queries, then known token
    shapes (GitHub, Anthropic, Bearer-style tokens). Empty / ``None``
    input returns ``""`` so callers can pass an unchecked stderr blob.
    """
    if not sMessage:
        return ""
    sRedacted = _fsRedactUserInfo(sMessage)
    sRedacted = _fsRedactSensitiveLines(sRedacted)
    sRedacted = _REGEX_NAMED_SECRET.sub(
        lambda matchNamed: matchNamed.group(1) + matchNamed.group(2)
        + _S_REDACTED, sRedacted,
    )
    sRedacted = _REGEX_URL_REMAINDER.sub(
        lambda matchUrl: _REGEX_URL_QUERY_PAIR.sub(
            _fsRedactQueryPair, matchUrl.group(0)), sRedacted,
    )
    sRedacted = _REGEX_GITHUB_TOKEN.sub(_S_REDACTED, sRedacted)
    sRedacted = _REGEX_ANTHROPIC_KEY.sub(_S_REDACTED, sRedacted)
    sRedacted = _REGEX_BEARER_TOKEN.sub(_S_REDACTED, sRedacted)
    return sRedacted


def fsRedactUrlCredentials(sUrl):
    """Return ``sUrl`` with embedded credentials and secret query params stripped.

    Strips both the user-info segment of the netloc and every query
    parameter whose name says it carries a secret. Non-URL inputs are
    returned unchanged.
    """
    if not sUrl:
        return ""
    return _fsScrubUrlQueryParts(_fsRedactUserInfo(sUrl))


def _fsRedactUserInfo(sText):
    """Hide what stands before the ``@`` in every URL of the text."""
    return _REGEX_URL_WITH_BARE_SECRET.sub(
        _S_REDACTED + "@",
        _REGEX_URL_WITH_CREDENTIALS.sub(_S_REDACTED + "@", sText))


def _fsRedactQueryPair(matchPair):
    """Return one ``?name=value`` with the value hidden if it is a secret."""
    if not _fbNamesASecretInAUrl(matchPair.group(2)):
        return matchPair.group(0)
    return matchPair.group(1) + matchPair.group(2) + "=" + _S_REDACTED


def _fbNamesASecretInAUrl(sRawName):
    """Return True when a URL parameter's name says its value is secret."""
    return fbNamesACredentialParameter(sRawName) or bool(
        _REGEX_SECRET_NAME_IN_A_URL.search(
            unquote_plus(sRawName).strip().lower().replace("-", "_")))


def _fsRedactSensitiveLines(sMessage):
    """Replace any line naming a credential keyword with ``<redacted>``."""
    listLines = [
        _fsRedactLineIfSensitive(sLine)
        for sLine in sMessage.splitlines()
    ]
    return "\n".join(listLines)


def _fsRedactLineIfSensitive(sLine):
    """Return ``<redacted>`` when the line names a credential concept."""
    sLower = sLine.lower()
    for sKeyword in _LIST_SENSITIVE_KEYWORDS:
        if sKeyword in sLower:
            return _S_REDACTED
    return sLine


def _fsScrubUrlQueryParts(sCandidate):
    """If ``sCandidate`` parses as a URL, drop credential query params."""
    if "://" not in sCandidate:
        return sCandidate
    try:
        result = urlparse(sCandidate)
    except ValueError:
        return sCandidate
    if not result.scheme or not result.netloc:
        return sCandidate
    sQuery = _fsScrubQueryString(result.query)
    return urlunparse(result._replace(query=sQuery))


def _fsScrubQueryString(sQuery):
    """Remove the parameters that carry a secret from a URL query string.

    The name is PERCENT-DECODED before it is compared, because a
    server decodes it too: ``?access%5Ftoken=…`` and
    ``?access_token=…`` name the same parameter and carry the same
    secret, and comparing the raw spelling scrubbed one and kept the
    other (found by review, 2026-09-07). Pairs that survive keep their
    original encoding -- this scrubs, it does not rewrite.
    """
    if not sQuery:
        return sQuery
    listKept = [
        sPair for sPair in sQuery.split("&")
        if not _fbNamesASecretInAUrl(sPair.split("=", 1)[0])
    ]
    return "&".join(listKept)


def fbNamesACredentialParameter(sRawName):
    """Return True when a query parameter makes a clone URL refused.

    The one place that comparison is made. Everything it names is also
    hidden wherever a URL is shown, so nothing refused is ever echoed;
    what is hidden may be more, and must not be added here.
    """
    return unquote_plus(sRawName or "").strip().lower() in (
        _TUPLE_QUERY_PARAM_NAMES
    )
