"""Clean Zenodo API client using Bearer token authentication.

Provides upload, download, draft management, and search operations
against Zenodo or the Zenodo sandbox. A client is handed its token by
the caller; it never reaches into a keyring itself. Since 2026-10-29
the tokens live only on the host, in per-project active slots
(:mod:`vaibify.config.zenodoTokenSlots`), and every Zenodo operation
vaibify performs runs on the host, so nothing here needs a token store.

Older project images still carry a copy of this module at
``/usr/share/vaibify/zenodoClient.py`` from the time the archive ran as
a script inside the container. Nothing executes that copy any more, but
the top-level imports stay container-safe (the flat ``credentialRedactor``
fallback below) so an image that imports it for its own reasons does
not break. ``tqdm`` is optional and is imported lazily inside
``_fnStreamUpload``.
"""

import hashlib
import json
import re
import time
from pathlib import Path
from urllib.parse import urljoin, urlsplit

import requests

try:
    from vaibify.reproducibility.credentialRedactor import (
        fsRedactCredentials,
        fsRedactUrlCredentials,
    )
except ImportError:  # staged flat at /usr/share/vaibify, no package
    from credentialRedactor import (
        fsRedactCredentials,
        fsRedactUrlCredentials,
    )


class ZenodoError(Exception):
    """General Zenodo API error."""


class ZenodoAuthError(ZenodoError):
    """Authentication failed (401 or 403)."""


class ZenodoNotFoundError(ZenodoError):
    """Resource not found (404)."""


class ZenodoRateLimitError(ZenodoError):
    """Rate limit exceeded (429)."""


class ZenodoServerError(ZenodoError):
    """Zenodo answered with a 5xx: its side failed, and may not next time."""


class ZenodoRedirectRefusedError(ZenodoError):
    """A fetch would have left the allowed hosts, and was not sent.

    Raised BEFORE the request that would have crossed over: the host
    is checked on the URL a caller hands in and on every ``Location``
    a redirect names, so a redirect is never followed on trust.
    """


# The only place a Zenodo host is spelled. Every reader of a deposit
# record maps the record's service name through this table; a record
# that names any other service is refused, never fetched.
_SERVICES = {
    "zenodo": "https://zenodo.org",
    "sandbox": "https://sandbox.zenodo.org",
}

# The DOI resolver, for a deposit record the client cannot address.
# Followed BY HAND through the same origin check as every other fetch,
# so it may send a request to Zenodo and nowhere else.
S_DOI_RESOLVER_BASE = "https://doi.org/"

# DataCite's test prefix, which every sandbox DOI carries. The
# sandbox's DOIs do not contain the word "sandbox", so a classifier
# that looked for it sent every sandbox deposit to production Zenodo.
_S_SANDBOX_DOI_PREFIX = "10.5072/"

# The one Zenodo DOI grammar. A Zenodo DOI is a DataCite prefix and a
# ``zenodo.<id>`` suffix; a foreign DOI whose suffix merely ends in
# ``zenodo.NNN`` (``10.9999/notzenodo.123``) must not have a record id
# invented from it, and a bare string must not be read as a DOI at all.
# Both questions -- "which record is this" and "is this recognizably a
# Zenodo DOI" -- are answered from this one pattern so a second copy
# cannot drift from it.
_matchZenodoDoiGrammar = re.compile(r"(?:^|/)10\.\d{4,9}/zenodo\.(\d+)$")

# How many redirects a hand-followed fetch will take before refusing.
# Zenodo answers its API and file links directly (measured against
# both instances on 2026-09-11); the loop exists for the doi.org
# resolver and for the day either instance starts redirecting.
_I_MAX_REDIRECT_HOPS = 5

_CHUNK_SIZE = 1024 * 1024

# A bucket PUT is one long HTTPS request with no resume, so a connection
# dropped at 60 percent costs the whole transfer -- which is how a
# one-gigabyte environment deposit failed live (2026-09-29, an SSL EOF
# twenty-odd minutes in). Retrying is safe because a PUT to a draft's
# bucket REPLACES the object under that key; nothing accumulates, and
# nothing is published until the caller publishes. The retry covers a
# dropped connection and a gateway error, never a refusal: a 4xx means
# Zenodo read the request and said no, and asking again changes nothing.
_I_UPLOAD_ATTEMPTS = 3
_F_UPLOAD_RETRY_WAIT_SECONDS = 30.0
_T_RETRYABLE_UPLOAD_STATUSES = (502, 503, 504)
_HASH_CHUNK_SIZE = 64 * 1024
# A ceiling for reading a deposit file INTO MEMORY. The hashing
# path streams and needs no cap; the JSON path materializes, and
# a deposit key is caller-supplied, so an unbounded read would
# let one pull a dataset into the hub's address space.
_I_JSON_FETCH_BYTE_CAP = 4 * 1024 * 1024
# How long any connection to Zenodo is given to open, and to answer
# once open. Zenodo is routinely slow to complete a TLS handshake --
# tens of seconds is ordinary -- and in ``requests`` the connect timeout
# bounds the handshake too, so a short one reads a slow Zenodo as an
# unreachable one and gives up on a server that would have answered.
# The one authority: the ranged download transport and the image
# acquisition chain read these same values.
F_CONNECT_TIMEOUT_SECONDS = 120.0
F_READ_TIMEOUT_SECONDS = 120.0
_TUPLE_REQUEST_TIMEOUT_SECONDS = (F_CONNECT_TIMEOUT_SECONDS, F_READ_TIMEOUT_SECONDS)
_TUPLE_UPLOAD_TIMEOUT_SECONDS = (F_CONNECT_TIMEOUT_SECONDS, 600)


class _NoStoredCredentials(requests.auth.AuthBase):
    """Send the request exactly as built: never consult ``~/.netrc``.

    ``requests`` attaches a netrc entry's credentials whenever a call
    passes no ``auth`` (verified in 2.32.5, ``Session.prepare_request``).
    A researcher with a ``zenodo.org`` line in their netrc would have
    that password sent on every public read, and have it REPLACE the
    Bearer token on every upload. An explicit no-op auth is what turns
    the lookup off; proxy settings from the environment still apply.
    """

    def __call__(self, requestPrepared):
        return requestPrepared


__all__ = [
    "fdictBuildApiMetadata",
    "flistBuildApiCreators",
    "ZenodoClient",
    "ZenodoError",
    "ZenodoAuthError",
    "ZenodoNotFoundError",
    "ZenodoRateLimitError",
    "ZenodoRedirectRefusedError",
    "S_DOI_RESOLVER_BASE",
    "fdictZenodoServiceTable",
    "flistAllowedZenodoOrigins",
    "fresponseGetWithinAllowlist",
    "fsOriginOfUrl",
    "fsResolveServiceBaseUrl",
    "fsServiceForDoi",
    "fsExtractRecordIdFromDoi",
    "fbIsWellFormedZenodoDoi",
    "fsZenodoTokenName",
    "fdictFetchRemoteHashes",
    "fdictHashRecordFiles",
    "fbaReadRecordFile",
    "fdictObserveRecord",
    "S_RECORD_NOT_PUBLIC",
    "S_RECORD_PUBLIC",
    "S_RECORD_UNCHECKED",
    "fdictDescribeLocalFileForDeposit",
    "flistDescribeDepositDisagreement",
    "flistDescribeUnexpectedDepositFiles",
    "fsReadPlainMd5",
    "fdictRevokeZenodoToken",
    "fdictProbeToken",
    "fsClassifyZenodoFailure",
    "ftValidateZenodoCandidate",
    "fsProbeFailureClass",
    "fdictDescribeZenodoFailure",
    "S_PROBE_ACCEPTED",
    "S_PROBE_REJECTED",
    "S_PROBE_UNDETERMINED",
]


class ZenodoClient:
    """Thin wrapper around the Zenodo REST API."""

    def __init__(self, sService="sandbox", sToken=None, sBaseUrl=None):
        _fnValidateService(sService)
        self._sService = sService
        self._sBaseUrl = sBaseUrl or f"{_SERVICES[sService]}/api"
        self._sToken = sToken

    @property
    def sService(self):
        """The service key this client was built for."""
        return self._sService

    def flistAllowedOrigins(self):
        """Return the origins a GET from this client may reach.

        The table's hosts plus this client's own base URL, so a client
        built over an injected base (a loopback fixture, the container
        script's fixed API base) can reach it and nothing else.
        """
        listOrigins = flistAllowedZenodoOrigins()
        sOwnOrigin = fsOriginOfUrl(self._sBaseUrl)
        if sOwnOrigin not in listOrigins:
            listOrigins.append(sOwnOrigin)
        return listOrigins

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def fnUploadFile(self, iDepositId, sFilePath):
        """Upload a file to an existing deposit's bucket."""
        dictDeposit = self.fdictGetDeposit(iDepositId)
        sBucketUrl = _fsExtractBucketUrl(dictDeposit)
        _fnStreamUpload(self, sBucketUrl, sFilePath)

    def fnUploadToBucket(
        self, sBucketUrl, sFilePath, fnReportProgress=None,
        fnReportAttemptFailed=None,
    ):
        """Upload a file directly to a known bucket URL.

        Host callers use :meth:`fnUploadFile`, which refetches the
        deposit to discover the bucket. Container callers already have
        the bucket URL from the draft they just created, so this path
        skips the extra GET and the tqdm progress bar (tqdm is not
        guaranteed to be installed inside the container).

        ``fnReportProgress(iBytesSent, iBytesTotal, iAttempt)`` is
        called as the bytes go out, so a long upload can be told apart
        from a stalled one. A dropped connection, a timeout or a
        gateway error is retried from the start, up to
        ``_I_UPLOAD_ATTEMPTS`` times, and each attempt that ends that
        way is reported to ``fnReportAttemptFailed`` with how far it
        got, how long it ran and why it ended -- the evidence a
        researcher needs to judge whether trying again is worthwhile.
        """
        pathFile = Path(sFilePath)
        if not pathFile.is_file():
            raise FileNotFoundError(f"File not found: '{sFilePath}'")
        sUploadUrl = f"{sBucketUrl}/{pathFile.name}"
        for iAttempt in range(1, _I_UPLOAD_ATTEMPTS + 1):
            dictAttempt = _fdictPutFileOnce(
                self, sUploadUrl, pathFile, fnReportProgress, iAttempt,
            )
            responseHttp = dictAttempt.pop("responseHttp")
            errorConnection = dictAttempt.pop("errorConnection")
            if responseHttp is not None and responseHttp.status_code not in (
                _T_RETRYABLE_UPLOAD_STATUSES
            ):
                _fnCheckResponse(responseHttp)
                return
            if fnReportAttemptFailed is not None:
                fnReportAttemptFailed(dictAttempt)
            if iAttempt == _I_UPLOAD_ATTEMPTS:
                _fnRaiseUploadExhausted(responseHttp, errorConnection)
            time.sleep(_F_UPLOAD_RETRY_WAIT_SECONDS)

    def fnDownloadFile(self, iRecordId, sFileName, sDestination):
        """Download a named file from a published record."""
        sUrl = f"{self._sBaseUrl}/records/{iRecordId}"
        dictRecord = self._fdictRequest("GET", sUrl)
        sFileUrl = _fsFindFileUrl(dictRecord, sFileName)
        _fnStreamDownload(self, sFileUrl, sDestination, sFileName)

    def fjsonFetchRecordFile(self, sRecordId, sFileName):
        """Return one deposit file decoded as JSON, or ``None``.

        ``None`` means "this record does not serve a readable JSON
        file by that name", and covers all three ways that happens:
        the deposit has no such key, the download fails, or the bytes
        do not parse. A caller cannot act differently on those, and
        raising here would turn a routine absence -- an archive
        published before any rerun existed -- into a failed verify.

        A record-scoped error (auth, 404, rate limit) still propagates
        from :func:`_fdictGetRecordSafely`: a researcher who cannot
        read their own declared record needs to be told that, rather
        than have it reported as an absent file.

        A method rather than a module function because the client is
        then ``self``, and because :meth:`fnDownloadFile` beside it
        already owns the by-name file lookup this parallels.
        """
        dictRecord = _fdictGetRecordSafely(self, sRecordId)
        return _fjsonDecodeRecordFile(self, dictRecord, sFileName)

    def fdictFetchPublishedRecord(self, sRecordId):
        """Return one PUBLISHED record's metadata dict.

        Published records are public, so this works without a token —
        which is what lets a researcher point at an existing
        environment archive from the host, where no Zenodo credential
        lives. A record-scoped failure (404, auth, rate limit) is
        re-raised with the id named rather than swallowed: a
        researcher who mistyped a DOI needs to be told that, not shown
        an empty answer that reads as "the deposit does not describe
        its image".
        """
        return _fdictGetRecordSafely(self, sRecordId)

    def fdictCreateDraft(self, dictMetadata=None):
        """Create a new deposit draft and return its metadata.

        ``dictMetadata`` is optional; when ``None`` the draft is
        created with the minimal placeholder metadata from
        ``_fdictEmptyMetadata``. The archive flow passes the full
        Zenodo-shape metadata here so the metadata and the draft are
        created in a single POST.
        """
        sUrl = f"{self._sBaseUrl}/deposit/depositions"
        dictPayload = {
            "metadata": dictMetadata or _fdictEmptyMetadata(),
        }
        return self._fdictRequest("POST", sUrl, json=dictPayload)

    def fnSetMetadata(self, iDepositId, dictMetadata):
        """Update deposit metadata before publishing."""
        sUrl = f"{self._sBaseUrl}/deposit/depositions/{iDepositId}"
        dictPayload = {"metadata": dictMetadata}
        self._fdictRequest("PUT", sUrl, json=dictPayload)

    def fnPublishDraft(self, iDepositId):
        """Publish an existing draft deposit."""
        sUrl = self._fsPublishUrl(iDepositId)
        self._fdictRequest("POST", sUrl)

    def fdictPublishDraft(self, iDepositId):
        """Publish a draft and return the published deposit dict.

        The archive flow needs the ``doi``, ``conceptdoi`` and
        ``links.html`` fields from the publish response; this is the
        dict-returning counterpart to :meth:`fnPublishDraft`.
        """
        return self._fdictRequest("POST", self._fsPublishUrl(iDepositId))

    def fnDeleteDraft(self, iDepositId):
        """Delete an unpublished draft deposit."""
        sUrl = f"{self._sBaseUrl}/deposit/depositions/{iDepositId}"
        self._fdictRequest("DELETE", sUrl)

    def fdictCopyDraft(self, iDepositId):
        """Create a new version draft from a published deposit.

        Returns the raw ``newversion`` action response, whose
        ``links.latest_draft`` points at the new draft. Call
        :meth:`fdictGetNewVersionDraft` for the complete draft dict in
        one hop.
        """
        sUrl = (
            f"{self._sBaseUrl}/deposit/depositions"
            f"/{iDepositId}/actions/newversion"
        )
        return self._fdictRequest("POST", sUrl)

    def fdictGetNewVersionDraft(self, iParentDepositId):
        """Create a newversion draft and return the draft dict itself.

        Combines the ``actions/newversion`` POST with the
        ``links.latest_draft`` GET so callers (notably the container-
        side archive script) get a draft dict with ``id`` and
        ``links.bucket`` in one call.
        """
        dictNewVersion = self.fdictCopyDraft(iParentDepositId)
        sDraftUrl = dictNewVersion["links"]["latest_draft"]
        return self._fdictRequest("GET", sDraftUrl)

    def fnClearDraftFiles(self, iDepositId):
        """Delete every existing file attached to a draft deposit.

        The newversion flow inherits the parent's file list; vaibify
        re-uploads a fresh set per version, so inherited files must be
        cleared before the new uploads to avoid duplicates.
        """
        dictDeposit = self.fdictGetDeposit(iDepositId)
        for dictFile in dictDeposit.get("files", []):
            sFileId = dictFile.get("id") or dictFile.get("file_id")
            if not sFileId:
                continue
            sUrl = (
                f"{self._sBaseUrl}/deposit/depositions"
                f"/{iDepositId}/files/{sFileId}"
            )
            self._fdictRequest("DELETE", sUrl)

    def fnDeleteDraftFile(self, iDepositId, sFileId):
        """Delete ONE file from a draft deposit, by its file id.

        A completion version inherits its checkpoint's files and replaces
        only the receipt, so it cannot clear the draft the way an
        ordinary archive does.
        """
        sUrl = (
            f"{self._sBaseUrl}/deposit/depositions"
            f"/{iDepositId}/files/{sFileId}"
        )
        self._fdictRequest("DELETE", sUrl)

    def fdictGetDeposit(self, iDepositId):
        """Retrieve metadata for a deposit."""
        sUrl = f"{self._sBaseUrl}/deposit/depositions/{iDepositId}"
        return self._fdictRequest("GET", sUrl)

    def flistSearchDeposits(self, sQuery):
        """Search deposits and return a list of result dicts."""
        sUrl = f"{self._sBaseUrl}/deposit/depositions"
        return self._fdictRequest("GET", sUrl, params={"q": sQuery})

    def _fsPublishUrl(self, iDepositId):
        """Return the publish-action URL for a given deposit id."""
        return (
            f"{self._sBaseUrl}/deposit/depositions"
            f"/{iDepositId}/actions/publish"
        )

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _fdictRequest(self, sMethod, sUrl, **kwargs):
        """Send an authenticated request and return decoded JSON.

        A GET is hand-followed through :func:`fresponseGetWithinAllowlist`
        so no redirect is taken before its target host is checked. Any
        other method is sent without following redirects at all: a
        mutating call Zenodo answers with a 3xx is an error to report,
        never a request to replay somewhere else.
        """
        dictHeaders = _fdictBuildAuthHeader(self._fsGetToken())
        kwargs.setdefault("headers", {}).update(dictHeaders)
        kwargs.setdefault("timeout", _TUPLE_REQUEST_TIMEOUT_SECONDS)
        if sMethod.upper() == "GET":
            responseHttp = fresponseGetWithinAllowlist(
                sUrl, self.flistAllowedOrigins(),
                dictHeaders=kwargs["headers"], tTimeout=kwargs["timeout"],
                dictParams=kwargs.get("params"),
            )
        else:
            kwargs.setdefault("allow_redirects", False)
            kwargs.setdefault("auth", _NoStoredCredentials())
            responseHttp = requests.request(sMethod, sUrl, **kwargs)
        _fnCheckResponse(responseHttp)
        if responseHttp.status_code == 204:
            return {}
        return responseHttp.json()

    def _fsGetToken(self):
        """Return the token this client was built with, "" when none.

        Absence is an answer, not an error. Published records are
        public, so the read paths (record fetch, file hashing) work
        without a token. A mutating call sent without one gets Zenodo's
        own 401, surfaced as the actionable ``ZenodoAuthError``. The
        client never reaches into a keyring: which token a caller may
        spend is the caller's decision, made from the project's ACTIVE
        host slot, and a client that looked one up itself would be a
        second authority on that question.
        """
        return self._sToken or ""


# ------------------------------------------------------------------
# Module-level helpers (keep class methods short)
# ------------------------------------------------------------------


def _fnValidateService(sService):
    """Raise ValueError for unknown service names."""
    if sService not in _SERVICES:
        raise ValueError(
            f"Unknown Zenodo service '{sService}'. "
            f"Valid options: {sorted(_SERVICES)}"
        )


def fsResolveServiceBaseUrl(sService):
    """Return the base URL of a validated service name; raise otherwise."""
    _fnValidateService(sService)
    return _SERVICES[sService]


def fdictZenodoServiceTable():
    """Return a copy of the service -> base-URL table.

    For the one other place a Zenodo host must be known -- the shell
    ``reproduce.sh`` renders -- which is generated from this table so
    the two lanes cannot disagree about where a deposit lives.
    """
    return dict(_SERVICES)


def fsServiceForDoi(sDoi):
    """Return the service a DOI's PREFIX names: sandbox or production.

    Used only for a deposit record written before the record carried
    its service. A sandbox DOI is ``10.5072/zenodo.<id>`` -- DataCite's
    test prefix -- and nothing in it says "sandbox"; classifying by the
    word sent every sandbox deposit to production Zenodo, where the
    record 404s and the caller fell through to composing a download
    URL from a DataCite error page.
    """
    if str(sDoi or "").strip().startswith(_S_SANDBOX_DOI_PREFIX):
        return "sandbox"
    return "zenodo"


def fsExtractRecordIdFromDoi(sDoi):
    """Return the record id embedded in a genuine Zenodo DOI, or ``""``.

    The DOI may carry a resolver prefix (``https://doi.org/10.5281/
    zenodo.1``); anything whose shape is not a Zenodo DOI answers
    empty rather than having an id invented from it.
    """
    matchDoi = _matchZenodoDoiGrammar.search(str(sDoi or "").strip())
    return matchDoi.group(1) if matchDoi else ""


def fbIsWellFormedZenodoDoi(sDoi):
    """Return True when a string is recognizably a Zenodo DOI.

    Distinct from :func:`fsServiceForDoi`, which is total because its
    caller must pick a host: this one may answer no. It is the
    positive evidence a permanence claim needs, so an empty or
    malformed string must not pass it.
    """
    return bool(fsExtractRecordIdFromDoi(sDoi))


def fsOriginOfUrl(sUrl):
    """Return ``scheme://netloc`` of a URL, lowercased, or ``""``.

    The netloc is compared whole -- port and any userinfo included --
    so ``zenodo.org:8443`` and ``zenodo.org@evil.example`` are both
    different origins from ``zenodo.org``, and refused.
    """
    tParts = urlsplit(str(sUrl or ""))
    if not tParts.scheme or not tParts.netloc:
        return ""
    return f"{tParts.scheme.lower()}://{tParts.netloc.lower()}"


def flistAllowedZenodoOrigins():
    """Return the origins of every service in the table."""
    return [fsOriginOfUrl(sBaseUrl) for sBaseUrl in _SERVICES.values()]


def fresponseGetWithinAllowlist(
    sUrl, listAllowedOrigins, dictHeaders=None, bStream=False,
    tTimeout=_TUPLE_REQUEST_TIMEOUT_SECONDS, dictParams=None,
):
    """GET one URL, following redirects BY HAND; return the response.

    Every hop's origin -- the URL handed in, then each ``Location`` --
    is checked against ``listAllowedOrigins`` BEFORE the request for
    it is sent. ``requests`` with ``allow_redirects=True`` (and ``curl
    -L``) has already contacted the redirected host by the time the
    final URL is readable, which is why the following is done here
    rather than delegated. A ``Location`` whose origin differs from the
    URL that answered it is fetched without the Authorization header,
    so a token is never carried to a host that did not receive the
    first request.

    Raises :class:`ZenodoRedirectRefusedError`, naming the refused
    host and never echoing the URL's path or query, when a hop leaves
    the allowlist or the hop limit is exceeded.
    """
    dictHeaders = dict(dictHeaders or {})
    for _iHop in range(_I_MAX_REDIRECT_HOPS + 1):
        _fnRefuseOutsideAllowlist(sUrl, listAllowedOrigins)
        responseHttp = requests.get(
            sUrl, headers=dictHeaders, stream=bStream, timeout=tTimeout,
            params=dictParams, allow_redirects=False,
            auth=_NoStoredCredentials(),
        )
        if not _fbAnswersWithRedirect(responseHttp):
            return responseHttp
        sNextUrl = urljoin(sUrl, str(responseHttp.headers.get("Location")))
        responseHttp.close()
        if fsOriginOfUrl(sNextUrl) != fsOriginOfUrl(sUrl):
            dictHeaders.pop("Authorization", None)
        sUrl, dictParams = sNextUrl, None
    raise ZenodoRedirectRefusedError(
        f"refusing to follow more than {_I_MAX_REDIRECT_HOPS} redirects "
        f"from {fsOriginOfUrl(sUrl)}"
    )


def _fbAnswersWithRedirect(responseHttp):
    """Return True iff the response is a 3xx that names a ``Location``.

    Read off the status code and the header rather than the library's
    ``is_redirect`` so a stand-in response with neither reads as a
    final answer, never as a hop to follow.
    """
    iStatus = getattr(responseHttp, "status_code", None)
    if not isinstance(iStatus, int) or not 300 <= iStatus < 400:
        return False
    dictHeaders = getattr(responseHttp, "headers", None) or {}
    return bool(dictHeaders.get("Location"))


def _fnRefuseOutsideAllowlist(sUrl, listAllowedOrigins):
    """Raise unless ``sUrl``'s origin is one of the allowed ones."""
    sOrigin = fsOriginOfUrl(sUrl)
    if sOrigin and sOrigin in listAllowedOrigins:
        return
    raise ZenodoRedirectRefusedError(
        "refusing to fetch from "
        + (sOrigin or "a URL with no host")
        + ": it is not a Zenodo host this vaibify knows ("
        + ", ".join(listAllowedOrigins) + ")"
    )


def fsZenodoTokenName(sService):
    """Return the keyring slot name for a given Zenodo service.

    ``sService`` is the ZenodoClient service key (``"sandbox"`` or
    ``"zenodo"``); the keyring slot follows the instance naming the
    user sees in the UI (``sandbox`` / ``production``).
    """
    _fnValidateService(sService)
    if sService == "zenodo":
        return "zenodo_token_production"
    return "zenodo_token_sandbox"


S_PROBE_ACCEPTED = "accepted"
S_PROBE_REJECTED = "rejected"
S_PROBE_UNDETERMINED = "undetermined"


def fdictProbeToken(sService, sToken):
    """Ask ``sService`` whether ``sToken`` works; never discard or activate.

    Returns ``{"sOutcome", "sDetail", "listDepositTitles"}`` where the
    outcome is ``accepted`` (a 2xx on the depositions listing),
    ``rejected`` (401 or 403) or ``undetermined`` (a network error, a
    timeout, 429 or 5xx -- the instance was not reached or did not
    answer the question). Undetermined is not rejected: a token the
    host could not check is retried, never thrown away. The titles are
    what the dashboard shows the researcher so they can recognise whose
    token this is before confirming it.

    A failure also carries ``sClass``, the credential failure class
    (:func:`fsClassifyZenodoFailure`), which separates a rate limit and
    a silent service from a rejection. Zenodo answers a 403 to a token
    it does not know exactly as it answers no token at all (measured
    against sandbox.zenodo.org, 2026-11-24), so a rejection cannot say
    whether the token is wrong or merely lacks the deposit scopes.
    """
    from vaibify.config import credentialFailures
    _fnValidateService(sService)
    if not sToken:
        return {
            "sOutcome": S_PROBE_REJECTED, "sDetail": "no token",
            "sClass": credentialFailures.S_CLASS_TOKEN_MISSING,
            "listDepositTitles": [],
        }
    try:
        listDeposits = ZenodoClient(sService, sToken=sToken)._fdictRequest(
            "GET", f"{_SERVICES[sService]}/api/deposit/depositions",
            params={"size": 5},
        )
    except ZenodoAuthError as error:
        return {
            "sOutcome": S_PROBE_REJECTED, "sDetail": str(error),
            "sClass": fsClassifyZenodoFailure(error),
            "listDepositTitles": [],
        }
    except (ZenodoError, requests.RequestException) as error:
        return {
            "sOutcome": S_PROBE_UNDETERMINED,
            "sDetail": f"{type(error).__name__}: {error}",
            "sClass": fsClassifyZenodoFailure(error),
            "listDepositTitles": [],
        }
    return {
        "sOutcome": S_PROBE_ACCEPTED, "sDetail": "", "sClass": "",
        "listDepositTitles": _flistDepositTitles(listDeposits),
    }


def ftValidateZenodoCandidate(sService, sCandidateToken):
    """Ask a Zenodo instance whether a token NOT yet stored works.

    Returns ``(sClass, sDetail)`` with ``sClass`` '' when it does.
    ``sService`` is the ZenodoClient key (``sandbox`` or ``zenodo``).
    """
    _fnValidateService(sService)
    dictProbe = fdictProbeToken(sService, sCandidateToken)
    if dictProbe["sOutcome"] == S_PROBE_ACCEPTED:
        return ("", "")
    return (fsProbeFailureClass(dictProbe), dictProbe.get("sDetail", ""))


def fsProbeFailureClass(dictProbe):
    """Return a failed probe's credential failure class.

    A probe answer from before the class existed (a stand-in, a cached
    answer) is read by its outcome: rejected is the token's, anything
    else is no answer.
    """
    from vaibify.config import credentialFailures
    if dictProbe.get("sClass"):
        return dictProbe["sClass"]
    if dictProbe.get("sOutcome") == S_PROBE_REJECTED:
        return credentialFailures.S_CLASS_TOKEN_REJECTED
    return credentialFailures.S_CLASS_NO_ANSWER


def fsClassifyZenodoFailure(error):
    """Return the credential failure class a Zenodo exception names.

    Read off the exception's CLASS, which :func:`_fnCheckResponse` chose
    from the status code, never off its message. A 404 on a record the
    token could otherwise reach is access, not the token; everything the
    service did not answer -- a timeout, a 5xx, a refused redirect, a
    connection that never opened -- is no answer.
    """
    from vaibify.config import credentialFailures
    if isinstance(error, ZenodoAuthError):
        return credentialFailures.S_CLASS_TOKEN_REJECTED
    if isinstance(error, ZenodoNotFoundError):
        return credentialFailures.S_CLASS_ACCESS_DENIED
    if isinstance(error, ZenodoRateLimitError):
        return credentialFailures.S_CLASS_RATE_LIMITED
    return credentialFailures.S_CLASS_NO_ANSWER


def _fdictZenodoSentences(sService):
    """Return the fixed sentence for each class a Zenodo check can end in."""
    from vaibify.config import credentialFailures as failures
    _fnValidateService(sService)
    sHost = urlsplit(_SERVICES[sService]).netloc
    sOther = urlsplit(
        _SERVICES["sandbox" if sService == "zenodo" else "zenodo"],
    ).netloc
    sWhereToMakeOne = (
        f"Create one on {sHost} (Account, Applications, Personal access "
        "tokens) with the deposit:write and deposit:actions scopes."
    )
    return {
        failures.S_CLASS_TOKEN_MISSING: (
            f"No {sHost} token is stored on this computer for this "
            f"project. Store one. {sWhereToMakeOne}"
        ),
        failures.S_CLASS_KEYRING_UNREADABLE: (
            "vaibify could not read this computer's keychain, so whether "
            f"a {sHost} token is stored is unknown. Unlock the keychain, "
            "or allow vaibify to use it, and try again."
        ),
        failures.S_CLASS_KEYRING_UNWRITABLE: (
            f"This computer's keychain did not confirm storing the {sHost} "
            "token, so it is not treated as stored. Unlock the keychain "
            "and try again."
        ),
        failures.S_CLASS_TOKEN_REJECTED: (
            f"{sHost} rejected the token. Check that the token was "
            f"created on {sHost} — not {sOther}; the two instances "
            "have separate accounts and tokens, and the instance "
            "selector above chooses which one is tested — and that "
            "it has the deposit:write and deposit:actions scopes. "
            "Zenodo answers a token it does not know and one without "
            "those scopes the same way, so either may be the cause."
        ),
        failures.S_CLASS_ACCESS_DENIED: (
            f"{sHost} accepts the token, but it cannot reach this record. "
            "The record may belong to another Zenodo account or no longer "
            "exist; if it belongs to another account, store that "
            "account's token."
        ),
        failures.S_CLASS_RATE_LIMITED: (
            f"{sHost} is limiting requests from this computer. Wait a few "
            "minutes and try again; this is not a problem with the token."
        ),
        failures.S_CLASS_SERVICE_REFUSED: (
            f"{sHost} refused the request without rejecting the token. "
            "Try again; if it persists, check the record on the site."
        ),
        failures.S_CLASS_NO_ANSWER: (
            f"This computer could not get an answer from {sHost} — a "
            "network or service problem, not a token problem. Nothing "
            "about the token was decided; try again."
        ),
        failures.S_CLASS_INPUT_INVALID: (
            "That is not a Zenodo instance vaibify knows; choose sandbox "
            "or production."
        ),
        failures.S_CLASS_SLOT_CHANGED: (
            f"This project's {sHost} token was changed by another window "
            "or command while this one was being checked, so this one was "
            "not stored. Check again to replace the newer one."
        ),
    }


def fdictDescribeZenodoFailure(sClass, sService, sDetail=""):
    """Return ``{sClass, sMessage, listActions}`` for a Zenodo failure.

    Only a failure to get an answer carries its detail, which names the
    network error. Every other detail is a Zenodo response body, and a
    body can echo what was sent to it; the fixed sentence says what to
    do without it (``testARejectionNamesTheInstanceThatRejectedAndNotTheResponse``).
    """
    from vaibify.config import credentialFailures
    sKeptDetail = (
        sDetail if sClass == credentialFailures.S_CLASS_NO_ANSWER else ""
    )
    return credentialFailures.fdictDescribeFailure(
        sClass, _fdictZenodoSentences(sService)[sClass], sKeptDetail,
    )


def _flistDepositTitles(listDeposits):
    if not isinstance(listDeposits, list):
        return []
    return [
        str((dictDeposit.get("metadata") or {}).get("title") or "")
        for dictDeposit in listDeposits if isinstance(dictDeposit, dict)
    ]


def _fdictBuildAuthHeader(sToken):
    """Return an Authorization header dict, empty when there is no token.

    Sending ``Bearer <empty>`` would turn a public, tokenless read
    into a 401; sending nothing lets Zenodo answer by resource — a
    published record serves, a mutation refuses with its own 401.
    """
    if not sToken:
        return {}
    return {"Authorization": f"Bearer {sToken}"}


def fdictBuildApiMetadata(dictMetadata, sUploadType="dataset"):
    """Translate a vaibify metadata dict into the Zenodo API shape.

    Vaibify carries metadata in its own Hungarian shape (``sTitle``,
    ``listCreators``) and Zenodo requires ``title``, ``creators`` and
    an upload type. Passing the vaibify shape straight to the API is
    not a partial success -- Zenodo rejects the draft with "Missing
    data for required field" naming three fields at once, which is
    what the environment-archive deposit did until 2026-09-09.

    It lives HERE, at the Zenodo boundary both deposit paths already
    import, because the mapping carries defaults a caller cannot see:
    a creators list that falls back to a placeholder rather than an
    empty array Zenodo refuses, and a licence default. Two copies of
    that would diverge silently, and the divergence would only ever
    surface as a rejected upload after a multi-hundred-megabyte
    save.
    """
    sTitle = (dictMetadata.get("sTitle") or "").strip() or (
        "Vaibify archive"
    )
    sDescription = (
        dictMetadata.get("sDescription") or ""
    ).strip() or f"Archived by Vaibify ({sTitle})"
    dictApi = {
        "title": sTitle,
        "upload_type": sUploadType,
        "description": sDescription,
        "creators": flistBuildApiCreators(
            dictMetadata.get("listCreators") or []
        ),
        "license": (
            dictMetadata.get("sLicense") or "CC-BY-4.0"
        ).strip(),
    }
    listKeywords = [
        sKeyword.strip()
        for sKeyword in (dictMetadata.get("listKeywords") or [])
        if isinstance(sKeyword, str) and sKeyword.strip()
    ]
    if listKeywords:
        dictApi["keywords"] = listKeywords
    sRelatedUrl = (dictMetadata.get("sRelatedGithubUrl") or "").strip()
    if sRelatedUrl:
        dictApi["related_identifiers"] = [{
            "identifier": sRelatedUrl,
            "relation": "isSupplementTo",
            "resource_type": "software",
        }]
    return dictApi


def flistBuildApiCreators(listCreators):
    """Build the Zenodo creators list; fall back to a placeholder.

    Zenodo refuses an empty creators array, so a project that has
    declared none still deposits rather than failing at the upload.
    """
    listApi = []
    for dictCreator in listCreators:
        sName = (dictCreator.get("sName") or "").strip()
        if not sName:
            continue
        listApi.append(_fdictBuildOneApiCreator(dictCreator, sName))
    return listApi or [{"name": "Vaibify User"}]


def _fdictBuildOneApiCreator(dictCreator, sName):
    """Build a single Zenodo-shaped creator dict from a vaibify creator."""
    dictApi = {"name": sName}
    sAffiliation = (dictCreator.get("sAffiliation") or "").strip()
    if sAffiliation:
        dictApi["affiliation"] = sAffiliation
    sOrcid = (dictCreator.get("sOrcid") or "").strip()
    if sOrcid:
        dictApi["orcid"] = sOrcid
    return dictApi


def _fdictEmptyMetadata():
    """Return the minimal metadata dict for a new deposit."""
    return {
        "title": "",
        "upload_type": "dataset",
        "description": "Uploaded by Vaibify",
        "creators": [{"name": "Vaibify"}],
    }


def _fsExtractBucketUrl(dictDeposit):
    """Extract the bucket URL from a deposit metadata dict."""
    try:
        return dictDeposit["links"]["bucket"]
    except KeyError:
        raise ZenodoError(
            "Deposit metadata missing 'links.bucket'. "
            "Is this an unpublished draft?"
        )


def _fsFindFileUrl(dictRecord, sFileName):
    """Find the download URL for a file within a record."""
    for dictFile in dictRecord.get("files", []):
        if dictFile.get("key") == sFileName:
            return dictFile["links"]["self"]
    raise ZenodoNotFoundError(
        f"File '{sFileName}' not found in record."
    )


def _fdictBuildUploadHeaders(clientZenodo):
    """Return auth + content-type headers for a Zenodo bucket PUT."""
    dictHeaders = _fdictBuildAuthHeader(clientZenodo._fsGetToken())
    dictHeaders["Content-Type"] = "application/octet-stream"
    return dictHeaders


class _ProgressReportingReader:
    """A file handle that reports how many bytes the upload has read.

    ``requests`` streams any body with a ``read`` method, and sizes the
    request from ``__len__``. Deliberately NOT iterable: an iterable
    body is sent with chunked transfer encoding, which a Zenodo bucket
    does not need and a declared length makes unnecessary.

    It hands the connection ``_CHUNK_SIZE`` bytes per read whatever
    size is asked for, and that is the difference between a usable and
    an unusable deposit. ``http.client`` asks for 8 KB at a time, and
    every block sent has to win the interpreter lock back; inside the
    hub, where other threads are busy, each win waits for the lock's
    switch interval. Measured with one busy thread beside the upload:
    8 KB blocks ran at 0.7 MB/s, 1 MiB blocks at 26 MB/s, the same as
    an idle process (2026-09-29, after three deposits of a 0.7 GB
    image timed out on a link a browser used at full speed).
    """

    def __init__(self, fileHandle, iBytesTotal, fnReportProgress, iAttempt):
        self._fileHandle = fileHandle
        self._iBytesTotal = iBytesTotal
        self._fnReportProgress = fnReportProgress
        self._iAttempt = iAttempt
        self.iBytesSent = 0
        self._iBytesReported = 0

    def __len__(self):
        return self._iBytesTotal

    def __bool__(self):
        return True

    def read(self, iSize=-1):
        bReadAll = iSize is None or iSize < 0
        baChunk = self._fileHandle.read(
            iSize if bReadAll else max(iSize, _CHUNK_SIZE),
        )
        self.iBytesSent += len(baChunk)
        bFinished = not baChunk
        if self._fnReportProgress is not None and (
            bFinished
            or self.iBytesSent - self._iBytesReported >= _CHUNK_SIZE
        ):
            self._iBytesReported = self.iBytesSent
            self._fnReportProgress(
                self.iBytesSent, self._iBytesTotal, self._iAttempt,
            )
        return baChunk


def _fdictPutFileOnce(
    clientZenodo, sUploadUrl, pathFile, fnReportProgress, iAttempt,
):
    """Send one PUT of the whole file; return what happened to it.

    ``sCause`` is ``""`` when Zenodo answered, else why the attempt
    ended without an answer it could act on: ``dropped`` (the
    connection closed mid-transfer), ``timed-out`` (nothing moved for
    the timeout), or ``gateway`` (a 502/503/504, with ``iStatus``).
    """
    iBytesTotal = pathFile.stat().st_size
    fStarted = time.monotonic()
    responseHttp, errorConnection, sCause = None, None, ""
    with open(pathFile, "rb") as fileHandle:
        fileBody = _ProgressReportingReader(
            fileHandle, iBytesTotal, fnReportProgress, iAttempt,
        )
        try:
            responseHttp = requests.put(
                sUploadUrl, headers=_fdictBuildUploadHeaders(clientZenodo),
                data=fileBody, timeout=_TUPLE_UPLOAD_TIMEOUT_SECONDS,
                auth=_NoStoredCredentials(),
            )
        except requests.exceptions.Timeout as errorTimeout:
            errorConnection, sCause = errorTimeout, "timed-out"
        except requests.exceptions.ConnectionError as errorDropped:
            errorConnection, sCause = errorDropped, "dropped"
    iStatus = responseHttp.status_code if responseHttp is not None else 0
    if iStatus in _T_RETRYABLE_UPLOAD_STATUSES:
        sCause = "gateway"
    return {
        "iAttempt": iAttempt, "iBytesSent": fileBody.iBytesSent,
        "iBytesTotal": iBytesTotal,
        "fSeconds": round(time.monotonic() - fStarted, 1),
        "sCause": sCause, "iStatus": iStatus,
        "responseHttp": responseHttp, "errorConnection": errorConnection,
    }


def _fnRaiseUploadExhausted(responseHttp, errorConnection):
    """Raise for an upload whose every attempt ended without an answer."""
    if responseHttp is not None:
        _fnCheckResponse(responseHttp)
    raise ZenodoError(
        f"The upload to Zenodo did not complete in {_I_UPLOAD_ATTEMPTS} "
        f"attempts (last: {type(errorConnection).__name__})."
    ) from errorConnection


def _fnStreamUpload(clientZenodo, sBucketUrl, sFilePath):
    """Stream-upload a file to a Zenodo bucket with progress bar."""
    from tqdm import tqdm
    pathFile = Path(sFilePath)
    if not pathFile.is_file():
        raise FileNotFoundError(f"File not found: '{sFilePath}'")
    iFileSize = pathFile.stat().st_size
    sFileName = pathFile.name
    sUrl = f"{sBucketUrl}/{sFileName}"
    dictHeaders = _fdictBuildUploadHeaders(clientZenodo)
    with open(pathFile, "rb") as fileHandle:
        barProgress = tqdm(
            total=iFileSize, unit="B",
            unit_scale=True, desc=sFileName,
        )
        responseHttp = requests.put(
            sUrl, headers=dictHeaders,
            data=_fiterReadChunks(fileHandle, barProgress),
            timeout=_TUPLE_UPLOAD_TIMEOUT_SECONDS,
            auth=_NoStoredCredentials(),
        )
        barProgress.close()
    _fnCheckResponse(responseHttp)


def _fiterReadChunks(fileHandle, barProgress):
    """Yield file chunks and update the progress bar."""
    while True:
        baChunk = fileHandle.read(_CHUNK_SIZE)
        if not baChunk:
            break
        barProgress.update(len(baChunk))
        yield baChunk


def _fnStreamDownload(clientZenodo, sFileUrl, sDestination, sFileName):
    """Stream-download a file with progress bar."""
    pathDest = Path(sDestination)
    pathDest.mkdir(parents=True, exist_ok=True)
    pathOutput = pathDest / sFileName
    responseHttp = fresponseGetWithinAllowlist(
        sFileUrl, clientZenodo.flistAllowedOrigins(),
        dictHeaders=_fdictBuildAuthHeader(clientZenodo._fsGetToken()),
        bStream=True, tTimeout=_TUPLE_REQUEST_TIMEOUT_SECONDS,
    )
    _fnCheckResponse(responseHttp)
    iTotal = int(responseHttp.headers.get("content-length", 0))
    _fnWriteStreamToFile(responseHttp, pathOutput, sFileName, iTotal)


def _fnWriteStreamToFile(responseHttp, pathOutput, sFileName, iTotal):
    """Write streaming response content to disk with progress bar."""
    from tqdm import tqdm
    barProgress = tqdm(
        total=iTotal, unit="B",
        unit_scale=True, desc=sFileName,
    )
    with open(pathOutput, "wb") as fileHandle:
        for baChunk in responseHttp.iter_content(_CHUNK_SIZE):
            fileHandle.write(baChunk)
            barProgress.update(len(baChunk))
    barProgress.close()


def _fnCheckResponse(responseHttp):
    """Raise a typed exception for HTTP errors.

    The response body is scrubbed of token-bearing URLs before being
    embedded in any exception message; this prevents tokens echoed in
    Zenodo error payloads (e.g. on per-file fetches) from leaking
    into raised exceptions, logs, or user-visible toasts.
    """
    iStatus = responseHttp.status_code
    if 200 <= iStatus < 300:
        return
    sBody = _fsRedactToken(responseHttp.text[:500])
    if iStatus in (401, 403):
        raise ZenodoAuthError(
            f"Zenodo authentication failed ({iStatus}): {sBody}"
        )
    if iStatus == 404:
        raise ZenodoNotFoundError(
            f"Zenodo resource not found ({iStatus}): {sBody}"
        )
    if iStatus == 429:
        raise ZenodoRateLimitError(
            f"Zenodo rate limit exceeded ({iStatus}): {sBody}"
        )
    if iStatus >= 500:
        raise ZenodoServerError(
            f"Zenodo server error ({iStatus}): {sBody}"
        )
    raise ZenodoError(
        f"Zenodo API error ({iStatus}): {sBody}"
    )


def fdictFetchRemoteHashes(
    sRecordId, listRelPaths=None, clientZenodo=None, sService="sandbox",
):
    """Fetch each file in a Zenodo deposit and return SHA-256 hex digests.

    Returns a dict mapping each deposit file's ``key`` (its path on
    Zenodo) to its SHA-256 hex digest. When ``listRelPaths`` is
    ``None`` every file in the record is hashed. When provided, only
    files whose key is in ``listRelPaths`` are hashed; requested keys
    that are absent from the deposit map to ``None``. The result
    iterates in the deposit's listing order, with any missing
    ``listRelPaths`` entries appended afterward in the order given.

    Streams each download in 64 KB chunks so multi-gigabyte files do
    not load into memory. Raises actionable errors for auth (401/403),
    record-not-found (404), and rate-limit (429) responses; tokens are
    redacted from any URL that appears in an error message.
    """
    clientResolved = clientZenodo or ZenodoClient(sService=sService)
    dictRecord = _fdictGetRecordSafely(clientResolved, sRecordId)
    listFiles = list(dictRecord.get("files", []))
    return _fdictHashSelectedFiles(clientResolved, listFiles, listRelPaths)


# ------------------------------------------------------------------
# What a reader is served: one anonymous observation per record
# ------------------------------------------------------------------

S_RECORD_PUBLIC = "public"
S_RECORD_NOT_PUBLIC = "not-public"
S_RECORD_UNCHECKED = "unchecked"
_T_RECORD_ABSENT_STATUSES = (401, 403, 404, 410)


def fdictObserveRecord(sRecordId, sService="sandbox"):
    """Return what Zenodo serves a READER of one record.

    ``{sRecordId, sState, sReason, dictRecord}``: ``sState`` is
    ``public``, ``not-public`` or ``unchecked``, and ``dictRecord`` is
    the record's metadata when it was served (the files a verify then
    hashes, never fetched a second time).

    Asked as a reader asks, through :func:`_fclientAnonymous`: Level 2
    is about what a reader can retrieve, and a restricted record
    answers a reader 200 with an empty file list.
    """
    clientAnonymous = _fclientAnonymous(sService)
    sUrl = f"{clientAnonymous._sBaseUrl}/records/{sRecordId}"
    dictHeaders = {"Accept": "application/json"}
    dictHeaders.update(_fdictBuildAuthHeader(clientAnonymous._fsGetToken()))
    try:
        responseHttp = fresponseGetWithinAllowlist(
            sUrl, clientAnonymous.flistAllowedOrigins(),
            dictHeaders=dictHeaders,
        )
    except (requests.RequestException, ZenodoError) as errorCaught:
        return _fdictRecordObservation(
            sRecordId, S_RECORD_UNCHECKED,
            "vaibify could not reach Zenodo for record "
            f"{sRecordId}: {_fsRedactToken(str(errorCaught))}",
        )
    return _fdictJudgeRecordResponse(sRecordId, responseHttp)


def _fclientAnonymous(sService):
    """Return the client every reader-access read goes through: NO token.

    The one place the verify's anonymity is decided. The verify was
    tokenless before the access question existed, but nothing pinned
    it; every read below builds its headers from this client, so a
    token here would travel on every request a test can see.
    """
    return ZenodoClient(sService=sService, sToken=None)


def _fdictRecordObservation(sRecordId, sState, sReason, dictRecord=None):
    """Return one observation in the shape every reader of it expects."""
    return {
        "sRecordId": str(sRecordId), "sState": sState,
        "sReason": sReason, "dictRecord": dictRecord,
    }


def _fdictJudgeRecordResponse(sRecordId, responseHttp):
    """Map one anonymous record answer onto a reader-access verdict."""
    iStatus = responseHttp.status_code
    if iStatus in _T_RECORD_ABSENT_STATUSES:
        return _fdictRecordObservation(sRecordId, S_RECORD_NOT_PUBLIC, (
            f"Zenodo does not serve record {sRecordId} to a reader: it "
            "is unpublished, deleted, or the id is wrong."
        ))
    if iStatus != 200:
        return _fdictRecordObservation(sRecordId, S_RECORD_UNCHECKED, (
            f"Zenodo answered record {sRecordId} with HTTP {iStatus}, "
            "which says neither; verify again later."
        ))
    try:
        dictRecord = responseHttp.json()
    except ValueError:
        dictRecord = None
    if not isinstance(dictRecord, dict):
        return _fdictRecordObservation(sRecordId, S_RECORD_UNCHECKED, (
            f"Zenodo's answer for record {sRecordId} was not a record; "
            "verify again later."
        ))
    return _fdictJudgeAccessRight(sRecordId, dictRecord)


def _fdictJudgeAccessRight(sRecordId, dictRecord):
    """Read a served record's ``metadata.access_right``."""
    dictMetadata = dictRecord.get("metadata")
    dictMetadata = dictMetadata if isinstance(dictMetadata, dict) else {}
    sAccessRight = dictMetadata.get("access_right")
    if sAccessRight == "open":
        return _fdictRecordObservation(sRecordId, S_RECORD_PUBLIC, (
            f"Zenodo serves record {sRecordId}'s files to readers."
        ), dictRecord)
    if sAccessRight == "embargoed":
        sDate = str(dictMetadata.get("embargo_date") or "an unstated date")
        return _fdictRecordObservation(sRecordId, S_RECORD_NOT_PUBLIC, (
            f"Zenodo record {sRecordId} is embargoed until {sDate[:40]}. "
            "Its files become public then; verify again after that date."
        ))
    if sAccessRight in ("restricted", "closed"):
        return _fdictRecordObservation(sRecordId, S_RECORD_NOT_PUBLIC, (
            f"Zenodo record {sRecordId} restricts its files. Edit the "
            "record on Zenodo, set its files to public, and publish the "
            "edit; its DOI does not change."
        ))
    return _fdictRecordObservation(sRecordId, S_RECORD_UNCHECKED, (
        f"Zenodo's answer for record {sRecordId} names no access level "
        "vaibify knows; verify again later."
    ))


def fdictHashRecordFiles(dictObservation, listRelPaths=None, sService="sandbox"):
    """Hash the files of an OBSERVED record; the record is not re-fetched.

    The same contract as :func:`fdictFetchRemoteHashes`, over the
    record :func:`fdictObserveRecord` already holds, through
    :func:`_fclientAnonymous`.
    """
    clientAnonymous = _fclientAnonymous(sService)
    dictRecord = dictObservation.get("dictRecord") or {}
    listFiles = list(dictRecord.get("files", []) or [])
    return _fdictHashSelectedFiles(clientAnonymous, listFiles, listRelPaths)


def fbaReadRecordFile(dictObservation, sFileName, sService="sandbox"):
    """Return one file of an OBSERVED record, or ``None`` when it serves none.

    ``None`` means only that the record lists no file by that name. A
    download that fails, or a file over the byte cap, RAISES
    :class:`ZenodoError`: a file vaibify could not read is not a file
    the record lacks. Answering ``None`` for both once recorded a
    Zenodo gateway timeout as "this archive carries no attestation",
    which dropped a published project from Level 3.
    """
    sFileUrl = _fsFindFileUrlOrNone(
        dictObservation.get("dictRecord") or {}, sFileName)
    if not sFileUrl:
        return None
    return _fbaFetchBoundedContentOrRaise(
        _fclientAnonymous(sService), sFileUrl)


def _fjsonDecodeRecordFile(clientZenodo, dictRecord, sFileName):
    """Return a record's file decoded as JSON; ``None`` when it is not one."""
    sFileUrl = _fsFindFileUrlOrNone(dictRecord, sFileName)
    if not sFileUrl:
        return None
    baContent = _fbaFetchBoundedContent(clientZenodo, sFileUrl)
    if baContent is None:
        return None
    try:
        return json.loads(baContent.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return None


_RECORD_ERROR_TEMPLATES = (
    (
        ZenodoAuthError,
        "Zenodo authentication failed while fetching record '{id}'. "
        "Verify the stored Zenodo token. ({detail})",
    ),
    (
        ZenodoNotFoundError,
        "Zenodo record '{id}' not found. ({detail})",
    ),
    (
        ZenodoRateLimitError,
        "Zenodo rate limit hit while fetching record '{id}'; "
        "retry after a backoff. ({detail})",
    ),
)


def _fdictGetRecordSafely(clientZenodo, sRecordId):
    """GET a published record, surfacing record-scoped errors clearly."""
    sUrl = f"{clientZenodo._sBaseUrl}/records/{sRecordId}"
    try:
        return clientZenodo._fdictRequest("GET", sUrl)
    except ZenodoError as errorCaught:
        _fnReraiseRecordError(errorCaught, sRecordId)


def _fnReraiseRecordError(excOriginal, sRecordId):
    """Re-raise a record-scoped Zenodo error with a friendlier message."""
    sDetail = _fsRedactToken(str(excOriginal))
    for clsError, sTemplate in _RECORD_ERROR_TEMPLATES:
        if isinstance(excOriginal, clsError):
            raise clsError(
                sTemplate.format(id=sRecordId, detail=sDetail)
            ) from None
    raise excOriginal


def _fsFindFileUrlOrNone(dictRecord, sFileName):
    """Return the download URL for a deposit key, or "" when absent."""
    for dictFile in dictRecord.get("files", []) or []:
        if dictFile.get("key") == sFileName:
            dictLinks = dictFile.get("links") or {}
            return dictLinks.get("self") or dictLinks.get("download") or ""
    return ""


def _fbaFetchBoundedContent(clientZenodo, sFileUrl):
    """Stream up to the byte cap; ``None`` on any transport failure."""
    try:
        return _fbaFetchBoundedContentOrRaise(clientZenodo, sFileUrl)
    except ZenodoError:
        return None


def _fbaFetchBoundedContentOrRaise(clientZenodo, sFileUrl):
    """Stream up to the byte cap; raise :class:`ZenodoError` on any failure.

    A bounded read is the one download path where the caller must be
    able to see the ceiling, so the cap is a module constant beside
    the chunk sizes rather than a parameter. A file over the cap
    raises too: the bytes were not read, so nothing may be said about
    what they hold.
    """
    try:
        responseHttp = fresponseGetWithinAllowlist(
            sFileUrl, clientZenodo.flistAllowedOrigins(),
            dictHeaders=_fdictBuildAuthHeader(clientZenodo._fsGetToken()),
            bStream=True, tTimeout=_TUPLE_REQUEST_TIMEOUT_SECONDS,
        )
        _fnCheckResponse(responseHttp)
        baBuffer = bytearray()
        for baChunk in responseHttp.iter_content(_HASH_CHUNK_SIZE):
            baBuffer.extend(baChunk)
            if len(baBuffer) > _I_JSON_FETCH_BYTE_CAP:
                raise ZenodoError(
                    f"a Zenodo file is larger than the "
                    f"{_I_JSON_FETCH_BYTE_CAP} bytes vaibify reads whole")
    except requests.RequestException as errorCaught:
        raise ZenodoError(
            f"Network error fetching Zenodo file: "
            f"{_fsRedactToken(str(errorCaught))}"
        ) from None
    return bytes(baBuffer)


def _fdictHashSelectedFiles(clientZenodo, listFiles, listRelPaths):
    """Hash the subset of listFiles selected by listRelPaths."""
    dictResult = {}
    setRequested = set(listRelPaths) if listRelPaths is not None else None
    for dictFile in listFiles:
        sKey = dictFile.get("key")
        if setRequested is not None and sKey not in setRequested:
            continue
        dictResult[sKey] = _fsHashRemoteFile(clientZenodo, dictFile)
    if listRelPaths is not None:
        _fnFillMissingRequestedPaths(dictResult, listRelPaths)
    return dictResult


def _fnFillMissingRequestedPaths(dictResult, listRelPaths):
    """Add ``None`` entries for requested paths not present in deposit."""
    for sRelPath in listRelPaths:
        if sRelPath not in dictResult:
            dictResult[sRelPath] = None


def _fsHashRemoteFile(clientZenodo, dictFile):
    """Stream-download one deposit file and return its SHA-256 digest."""
    sFileUrl = dictFile["links"]["self"]
    try:
        responseHttp = fresponseGetWithinAllowlist(
            sFileUrl, clientZenodo.flistAllowedOrigins(),
            dictHeaders=_fdictBuildAuthHeader(clientZenodo._fsGetToken()),
            bStream=True, tTimeout=_TUPLE_REQUEST_TIMEOUT_SECONDS,
        )
    except requests.RequestException as errorCaught:
        raise ZenodoError(
            f"Network error fetching Zenodo file: "
            f"{_fsRedactToken(str(errorCaught))}"
        ) from None
    _fnCheckResponse(responseHttp)
    return _fsHashStreamingResponse(responseHttp)


def _fsHashStreamingResponse(responseHttp):
    """Consume an iter_content stream and return its SHA-256 hex digest."""
    from vaibify.reproducibility._hashing import fsHashChunkIteratorSha256
    return fsHashChunkIteratorSha256(
        responseHttp.iter_content(_HASH_CHUNK_SIZE),
    )


def _fsRedactToken(sMessage):
    """Strip credential-bearing URLs / tokens from sMessage.

    Preserves Zenodo's behaviour of redacting per-URL query parameters
    (``access_token=…`` / ``token=…``) so the surrounding error text
    survives intact, while also scrubbing any other credential shapes
    via :func:`fsRedactCredentials`.
    """
    if not sMessage:
        return ""
    listParts = [
        fsRedactUrlCredentials(sPart) for sPart in sMessage.split()
    ]
    return fsRedactCredentials(" ".join(listParts))


def fsReadPlainMd5(sChecksum):
    """Return the archive's md5 hex, or ``""`` when it is not one.

    UNCHECKED is not mismatched, and this is the one place the
    distinction could have been lost. Zenodo publishes ``md5:<hex>``
    today; an object store reporting a composite checksum (S3's
    multipart ETag is ``<hex>-<partcount>``), or Zenodo moving to a
    different algorithm, would otherwise make every deposit REFUSE --
    the check turning into an outage over a format it merely failed
    to recognize. Answering empty leaves the size comparison standing
    and lets the sha256, which is the real integrity claim, remain
    the thing a download verifies.
    """
    sText = str(sChecksum or "").strip().lower()
    sDigest = sText.split(":")[-1] if sText.startswith("md5:") else ""
    if len(sDigest) != 32:
        return ""
    return sDigest if all(
        sCharacter in "0123456789abcdef" for sCharacter in sDigest
    ) else ""


def fdictDescribeLocalFileForDeposit(sFilePath):
    """Return the deposit key, md5 and byte count of a file to upload.

    MD5 because it is the vocabulary the ARCHIVE speaks: Zenodo
    computes and publishes each file's md5 server-side, so this is the
    only digest an agreement can be stated in. It is not the integrity
    claim -- that stays sha256, wherever the lane records one.

    Duplicated against ``_hashing.ftHashFileSha256AndMd5`` on purpose:
    this module is staged flat into the container at
    ``/usr/share/vaibify``, where no vaibify package exists to import
    from, and the deposit script runs there.
    """
    pathFile = Path(sFilePath)
    hasherMd5 = hashlib.md5(usedforsecurity=False)
    with open(pathFile, "rb") as fileHandle:
        for baChunk in iter(
            lambda: fileHandle.read(_HASH_CHUNK_SIZE), b"",
        ):
            hasherMd5.update(baChunk)
    return {
        "sKey": pathFile.name,
        "sMd5": hasherMd5.hexdigest(),
        "iBytes": pathFile.stat().st_size,
    }


def _fdictIndexDepositFilesByKey(dictDeposit):
    """Return the deposit's file entries keyed by the name it serves."""
    return {
        str(dictFile.get("key") or dictFile.get("filename") or ""):
        dictFile
        for dictFile in dictDeposit.get("files") or []
        if isinstance(dictFile, dict)
    }


def _fiReadDepositFileSize(dictFile):
    """Return the byte count the archive reports, or -1 when it gives none."""
    iReported = dictFile.get("filesize")
    if iReported is None:
        iReported = dictFile.get("size")
    return int(-1 if iReported is None else iReported)


def _flistDescribeOneFileDisagreement(dictServed, dictExpected):
    """Return every way the archive's report of one file contradicts ours.

    Compared on the deposit KEY, the md5 and the size together. The
    name alone is meaningless -- a Zenodo deposit is flat, so a file
    of the right name is easy to have and says nothing about its
    bytes -- and the size alone would pass a same-length
    substitution.
    """
    sKey = str(dictExpected.get("sKey") or "")
    dictFile = dictServed.get(sKey)
    if dictFile is None:
        return ["it serves no file named " + (sKey or "(unnamed)") + "."]
    listProblems = []
    sReported = fsReadPlainMd5(dictFile.get("checksum"))
    sSent = str(dictExpected.get("sMd5") or "")
    if sReported and sReported != sSent:
        listProblems.append(
            sKey + ": the archive reports md5 " + sReported
            + " and vaibify uploaded " + sSent + "."
        )
    iReported = _fiReadDepositFileSize(dictFile)
    if iReported != int(dictExpected.get("iBytes") or 0):
        listProblems.append(
            sKey + ": the archive reports " + str(iReported)
            + " bytes and vaibify uploaded "
            + str(dictExpected.get("iBytes")) + "."
        )
    return listProblems


def flistDescribeDepositDisagreement(dictDeposit, listExpected):
    """Return every way a deposit's own report contradicts what we sent.

    ``listExpected`` holds one
    :func:`fdictDescribeLocalFileForDeposit` dict per uploaded file.
    Asking the draft costs one small request, not a re-download,
    because Zenodo computes each file's md5 when the bucket receives
    it -- so agreement is a statement about the bytes Zenodo holds,
    made by Zenodo.

    Both deposit lanes call this. They cannot share an implementation
    any other way: the environment archive is uploaded from the host
    and the project files from inside the container, and only this
    module is staged on both sides.
    """
    dictServed = _fdictIndexDepositFilesByKey(dictDeposit)
    listProblems = []
    for dictExpected in listExpected:
        listProblems.extend(
            _flistDescribeOneFileDisagreement(dictServed, dictExpected),
        )
    return listProblems


def flistDescribeUnexpectedDepositFiles(dictDeposit, listExpected):
    """Return a lone problem naming files the archive holds and we did not send.

    Separate from the disagreement list because only the versioning
    lane can produce one. A ``newversion`` draft INHERITS the parent's
    file list and vaibify clears it before uploading; a delete that
    quietly did not happen publishes a record mixing this version's
    files with the last one's, and every per-file comparison still
    passes. A fresh draft cannot reach this state, which is why the
    environment-archive lane does not ask.
    """
    setSent = {
        str(dictExpected.get("sKey") or "")
        for dictExpected in listExpected
    }
    listExtra = sorted(
        sKey for sKey in _fdictIndexDepositFilesByKey(dictDeposit)
        if sKey not in setSent
    )
    if not listExtra:
        return []
    return [
        "it also serves " + ", ".join(listExtra)
        + ", which vaibify did not upload."
    ]


def fdictRevokeZenodoToken(sService, sProjectUuid):
    """Clear one project's ACTIVE Zenodo token from the host keyring.

    Zenodo does not expose a token-revocation endpoint, so the
    upstream side is logged as a no-op pointing to the web UI. The
    slot cleared is the project's active slot for the instance
    (:mod:`vaibify.config.zenodoTokenSlots`). Returns the same dict
    shape as the GitHub and Overleaf revokers so the CLI can render a
    uniform status.
    """
    from vaibify.config.zenodoTokenSlots import fsActiveSlot
    sInstance = "production" if sService == "zenodo" else "sandbox"
    sSlot = fsActiveSlot(sInstance, sProjectUuid)
    bLocal, sLocalMessage = _ftClearLocalZenodoCredential(sSlot)
    sWebPath = (
        "zenodo.org/account/settings/applications"
        if sService == "zenodo"
        else "sandbox.zenodo.org/account/settings/applications"
    )
    return {
        "bUpstreamRevoked": False,
        "bLocalCleared": bLocal,
        "sMessage": (
            f"Zenodo does not expose a revocation API; revoke at "
            f"{sWebPath}, then "
        ) + sLocalMessage,
    }


def _ftClearLocalZenodoCredential(sSlot):
    """Delete one Zenodo keyring slot, under the slot's host-wide lock."""
    from vaibify.config.credentialReplacement import fnDeleteSlotUnderLock
    try:
        fnDeleteSlotUnderLock(sSlot)
    except Exception as errorDelete:
        return (
            False,
            f"local clear failed ({type(errorDelete).__name__}).",
        )
    return (True, f"local slot '{sSlot}' cleared.")
