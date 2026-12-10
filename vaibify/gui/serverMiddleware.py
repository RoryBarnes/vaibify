"""HTTP middleware and loopback Host/Origin validation.

Houses the three request middlewares (session-token plus Host check,
security headers, activity stamp) and the loopback Host-header
predicate behind the DNS-rebinding defence. ``fnRegisterMiddleware``
installs them, plus gzip, in the order the app factory relies on.
"""

import json
import urllib.parse
import time

from fastapi import Request
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import Response
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.routing import Match

from . import actionCatalog
from . import agentClientFreshness
from . import agentProjectScope
from . import browserSession
from . import containerOwnership

__all__ = [
    "SessionTokenMiddleware",
    "SecurityHeadersMiddleware",
    "ActivityTrackingMiddleware",
    "fbIsAllowedHostHeader",
    "fbRequestRidesAgentLane",
    "fnRegisterMiddleware",
]


_SET_LOCAL_HOST_NAMES = frozenset({"127.0.0.1", "localhost", "[::1]"})

# The two capability-exchange endpoints, exempt from the per-browser
# credential requirement because on each the posted one-time capability
# IS the credential being exchanged (launch bootstrap and the
# host-authorized transfer of design §6). Everything else under /api/
# requires a live browser credential.
_SET_CAPABILITY_EXCHANGE_PATHS = frozenset({
    "/api/bootstrap",
    "/api/transfer",
})


def fbIsAllowedHostHeader(sHostHeader, iExpectedPort):
    """Return True when sHostHeader resolves to a local loopback origin.

    Guards against DNS rebinding: an attacker-controlled domain that
    has been re-pointed at 127.0.0.1 would send its original name in
    the ``Host:`` header, so rejecting anything outside the loopback
    set prevents a remote page from driving local API endpoints.
    """
    if not sHostHeader:
        return False
    sHostPort = sHostHeader.split(",", 1)[0].strip()
    sHost, sPort = _ftSplitHostPort(sHostPort)
    if sHost not in _SET_LOCAL_HOST_NAMES:
        return False
    if sPort == "":
        return True
    try:
        iPort = int(sPort)
    except ValueError:
        return False
    return iPort == iExpectedPort


def _ftSplitHostPort(sHostPort):
    """Split host and port, tolerating bracketed IPv6 and bare hosts."""
    if sHostPort.startswith("["):
        iBracket = sHostPort.find("]")
        if iBracket == -1:
            return (sHostPort, "")
        sHost = sHostPort[: iBracket + 1]
        sRest = sHostPort[iBracket + 1:]
        sPort = sRest.lstrip(":") if sRest.startswith(":") else ""
        return (sHost, sPort)
    if ":" in sHostPort:
        sHost, sPort = sHostPort.rsplit(":", 1)
        return (sHost, sPort)
    return (sHostPort, "")


class SessionTokenMiddleware(BaseHTTPMiddleware):
    """Reject requests with unsafe Host headers or missing session tokens.

    An in-container ``vaibify-do`` agent authenticates via the
    ``X-Vaibify-Session`` header and reaches the backend through
    ``host.docker.internal``, so requests that present a valid agent
    token bypass the browser-oriented Host-header loopback check.

    Authenticating as the agent is not the same as being allowed to act:
    the agent lane is additionally filtered through the action catalog,
    so a user-only action refused by ``vaibify-do`` cannot be reached by
    calling the backend directly.
    """

    async def dispatch(self, request: Request, call_next):
        dictContainerOwners = getattr(
            request.app.state, "dictContainerOwners", {},
        )
        if _fbAgentRequestAuthorized(request, dictContainerOwners):
            if not _fbAgentLanePermitsRequest(request):
                response = _fresponseJsonError(
                    403, _fsDescribeUserOnlyRefusal(request),
                )
            else:
                response = await _fresponseServeAgentRequestInItsProject(
                    request, dictContainerOwners, call_next,
                )
            _fnStampStaleClientWarning(request, response)
            return response
        if not _fbRequestHasAllowedHost(request):
            return _fresponseJsonError(400, "Invalid Host header")
        if _fbBrowserTokenRejected(request):
            return _fresponseUnauthorized(request)
        return await call_next(request)


def _fnStampStaleClientWarning(request, response):
    """Tell an agent whose ``vaibify-do`` predates this hub to ask for a rebuild.

    The warning rides a header so the client can print it on stderr and
    keep stdout one JSON document; see :mod:`agentClientFreshness`.
    """
    dictCtx = getattr(request.app.state, "dictRouteContext", None)
    sContainerId = _fsContainerIdFromPath(request.url.path)
    sWarning = agentClientFreshness.fsStaleClientWarning(
        request.headers.get(agentClientFreshness.S_CLIENT_DIGEST_HEADER, ""),
        dictCtx, sContainerId,
    )
    if sWarning:
        response.headers[agentClientFreshness.S_CLIENT_WARNING_HEADER] = (
            sWarning
        )
        agentClientFreshness.fnNoticeStaleClientOnce(dictCtx, sContainerId)


async def _fresponseServeAgentRequestInItsProject(
    request, dictContainerOwners, fresponseCallNext,
):
    """Refuse an agent request aimed at another project; name the served one.

    The hub acts on the project open in the dashboard, so a request
    from an agent that declared a different project directory is
    refused with 409 before any route runs. Every response the agent
    lane does receive carries the project it was served against. See
    :mod:`agentProjectScope` for why an undeclared project is served.
    """
    dictServedProject = agentProjectScope.fdictServedProjectForContainer(
        getattr(request.app.state, "dictRouteContext", None),
        _fsContainerIdFromPath(request.url.path),
    )
    sAgentProjectDirectory = request.headers.get(
        agentProjectScope.S_AGENT_PROJECT_HEADER, "",
    )
    if agentProjectScope.fbAgentProjectDiffers(
        sAgentProjectDirectory, dictServedProject.get("sWorkflowPath", ""),
    ) and (
        request.method, _fsRouteTemplateForRequest(request),
    ) not in agentProjectScope.SET_ROUTES_SERVED_IN_THE_AGENTS_PROJECT:
        return Response(
            status_code=409,
            content=json.dumps({
                "detail": agentProjectScope.fdictBuildMismatchRefusal(
                    sAgentProjectDirectory,
                    dictServedProject["sWorkflowPath"],
                    dictServedProject["sProjectName"],
                ),
            }),
            media_type="application/json",
            headers=agentProjectScope.fdictServedProjectHeaders(
                dictServedProject,
            ),
        )
    response = await _fresponseServeAdmittedAgentRequest(
        request, dictContainerOwners, fresponseCallNext,
    )
    if agentProjectScope.fbAgentProjectDiffers(
        sAgentProjectDirectory, dictServedProject.get("sWorkflowPath", ""),
    ):
        # A run route served for the agent's own project names THAT
        # project, never the open one it did not act on.
        response.headers[agentProjectScope.S_SERVED_PROJECT_HEADER] = (
            urllib.parse.quote(sAgentProjectDirectory)
        )
        return response
    response.headers.update(
        agentProjectScope.fdictServedProjectHeaders(dictServedProject),
    )
    return response


async def _fresponseServeAdmittedAgentRequest(
    request, dictContainerOwners, call_next,
):
    """Serve an ADMITTED agent-lane request, stamping agent liveness.

    The safe reaper's agent-liveness inputs (design §7): every admitted
    agent-lane call refreshes ``fLastAgentActivityMonotonic`` and holds
    ``iInFlightAgentRequests`` above zero for its FULL duration, so a
    long-running agent request pins its owner record however long it
    runs (case 20). Only admitted requests reach here — an invalid,
    cross-container, or catalog-refused call never pins the record.

    Accepted trade-off, recorded per design §7: a compromised agent
    can hold its own container's record alive indefinitely by polling.
    That is within the powers the agent already has, and the host-stop
    path is the backstop; the alternative — reaping under a live agent
    — would hand the container to a second owner while the first is
    still acting in it.
    """
    recordOwner = containerOwnership.frecordOwnerAuthorizedByAgentToken(
        dictContainerOwners,
        _fsAgentPresentedToken(request),
        _fsContainerIdFromPath(request.url.path),
    )
    if recordOwner is None:
        return await call_next(request)
    recordOwner.fLastAgentActivityMonotonic = time.monotonic()
    recordOwner.iInFlightAgentRequests += 1
    try:
        return await call_next(request)
    finally:
        recordOwner.iInFlightAgentRequests = max(
            0, recordOwner.iInFlightAgentRequests - 1,
        )
        recordOwner.fLastAgentActivityMonotonic = time.monotonic()


def fbRequestRidesAgentLane(request):
    """Return True when this request authenticated as an in-container agent.

    Exposed so a handler that must treat the agent differently from the
    researcher's browser (the host-writing file pull, for instance) can
    ask the same authority the middleware used, instead of re-deriving
    the lane from raw headers.
    """
    dictContainerOwners = getattr(
        request.app.state, "dictContainerOwners", {},
    )
    return _fbAgentRequestAuthorized(request, dictContainerOwners)


def _fbAgentLanePermitsRequest(request):
    """Return True when the catalog admits this request on the agent lane."""
    return actionCatalog.fbAgentLanePermitsRoute(
        request.method, _fsRouteTemplateForRequest(request),
    )


def _fsDescribeUserOnlyRefusal(request):
    """Return the agent's refusal, naming the host command when one exists.

    A catalog action the agent may not run is still one the researcher
    can run without the dashboard, so the sentence names both routes.
    """
    sTemplate = _fsRouteTemplateForRequest(request)
    listNames = [
        dictEntry["sName"] for dictEntry in actionCatalog.LIST_AGENT_ACTIONS
        if dictEntry["sMethod"] == request.method
        and dictEntry["sPath"] == sTemplate
    ]
    sDetail = "User-only action: ask the researcher to run it from the dashboard"
    if listNames:
        sDetail += f", or on the host with `vaibify do {listNames[0]}`"
    return sDetail


def _fsRouteTemplateForRequest(request):
    """Return the path template of the route that will serve this request.

    The middleware runs before routing, so the catalog lookup has only a
    concrete URL to work with while the catalog is keyed by templates
    like ``/api/files/{sContainerId}/pull``. Asking each registered
    route whether it fully matches the request scope recovers the
    template the router itself will choose. An unmatched request yields
    ``""``, which the catalog treats as an unregistered route and fails
    closed for state-mutating methods.
    """
    for route in request.app.routes:
        if not hasattr(route, "matches"):
            continue
        matchResult, _ = route.matches(request.scope)
        if matchResult == Match.FULL:
            return getattr(route, "path", "")
    return ""


def _fbAgentRequestAuthorized(request, dictContainerOwners):
    """Authorize an in-container agent by its per-container token.

    The agent presents its container's own token (the ``X-Vaibify-Session``
    header on REST) and may act only on the container named by the
    request path, so a token minted for one container never authorizes
    another. The agent reaches the backend over ``host.docker.internal``,
    so this lane intentionally precedes — and on success bypasses — the
    loopback Host check.
    """
    sPresented = _fsAgentPresentedToken(request)
    sContainerId = _fsContainerIdFromPath(request.url.path)
    return containerOwnership.fbAgentTokenAuthorizesContainerId(
        dictContainerOwners, sPresented, sContainerId,
    )


def _fsAgentPresentedToken(request):
    """Return the agent's presented token: header for REST, query for WS."""
    sHeader = request.headers.get(
        actionCatalog.S_SESSION_HEADER_NAME.lower(), "",
    )
    if sHeader:
        return sHeader
    if request.headers.get("upgrade", "").lower() == "websocket":
        return request.query_params.get("sToken", "")
    return ""


def _fsContainerIdFromPath(sPath):
    """Return the container-id path segment of an ``/api`` or ``/ws`` route."""
    listSegments = sPath.split("/")
    if len(listSegments) > 3 and listSegments[1] in ("api", "ws"):
        return listSegments[3]
    return ""


def _fbBrowserTokenRejected(request):
    """Return True when a browser request to a guarded path lacks a credential.

    Accepts only a per-browser credential minted via the capability
    bootstrap (``/api/bootstrap``); the retired shared hub session token is
    no longer honored, closing the oracle a container-side actor on loopback
    could once read. The capability-exchange endpoints — ``/api/bootstrap``
    and ``/api/transfer`` — are the only unauthenticated entry points: on
    each, the presented capability IS the credential being exchanged.
    """
    sPath = request.url.path
    bNeedsToken = (
        sPath.startswith("/api/")
        and sPath not in _SET_CAPABILITY_EXCHANGE_PATHS
    )
    if not bNeedsToken:
        return False
    sPresented = _fsBrowserPresentedToken(request, sPath)
    dictBrowserSessions = getattr(
        request.app.state, "dictBrowserSessions", None,
    )
    return not (
        dictBrowserSessions is not None
        and browserSession.fbValidateCredential(
            dictBrowserSessions, sPresented,
        )
    )


def _fsBrowserPresentedToken(request, sPath):
    """Return the browser token, via the ONE presentation rule.

    Delegated rather than restated: this middleware and
    ``routeScope``'s container authority both decide whether a request
    carries a credential, and when each kept its own copy of the rule
    they drifted -- the download carve-out landed here and not there,
    so every file download cleared the middleware and was refused by
    the authority.
    """
    del sPath
    return browserSession.fsBrowserPresentedCredential(request)


def _fresponseUnauthorized(request):
    """Refuse an unauthenticated browser request, saying why if it can.

    A bare "Unauthorized" is the correct answer to a caller with no
    standing, and the wrong one to the researcher whose own session the
    hub ended overnight while nobody was watching. When the credential
    the request presents belongs to a session THIS hub revoked, the
    refusal carries that session's own ending — what happened, when by
    the wall clock, and what became of the container.

    Nothing is disclosed by this: the notice is keyed on the credential
    the caller already holds, so an unknown or guessed credential
    answers exactly what it answered before.
    """
    dictNotice = _fdictEndingNoticeForRequest(request)
    if dictNotice is None:
        return _fresponseJsonError(401, "Unauthorized")
    # A structured ``detail``, which the dashboard's error extractor
    # already normalizes: the sentence lands in ``sMessage`` like every
    # other refusal, and the wall clock rides beside it rather than
    # being spliced into the prose, so the page can render the time in
    # the researcher's own locale.
    return Response(
        status_code=401,
        content=json.dumps({"detail": {
            "sMessage": dictNotice["sEndedMessage"],
            "sEndedWallClockIso": dictNotice["sEndedWallClockIso"],
        }}),
        media_type="application/json",
    )


def _fdictEndingNoticeForRequest(request):
    """Return the ending notice for this request's credential, or None."""
    dictBrowserSessions = getattr(
        request.app.state, "dictBrowserSessions", None,
    )
    if dictBrowserSessions is None:
        return None
    return browserSession.fdictEndingNoticeForCredential(
        dictBrowserSessions,
        _fsBrowserPresentedToken(request, request.url.path),
    )


def _fresponseJsonError(iStatusCode, sDetail):
    """Return a JSON error Response with the given status and detail."""
    return Response(
        status_code=iStatusCode,
        content='{"detail":"' + sDetail + '"}',
        media_type="application/json",
    )


def _fbRequestHasAllowedHost(request):
    """Return True when the request Host header is a permitted loopback.

    An application whose state was never initialised carries no
    ``iExpectedPort`` at all. That is a misconfiguration, not a
    deliberate opt-out, so it fails closed rather than silently
    disabling the DNS-rebinding defence for every request the app
    serves. The explicit value ``0`` remains the documented opt-out for
    the in-process test harness, whose default ``Host`` is
    ``testserver``; every production entry point passes its real bind
    port, which ``testProductionEntryPointsBindHostCheck`` enforces.
    """
    iExpectedPort = getattr(request.app.state, "iExpectedPort", None)
    if iExpectedPort is None:
        return False
    if not iExpectedPort:
        return True
    sHostHeader = request.headers.get("host", "")
    return fbIsAllowedHostHeader(sHostHeader, iExpectedPort)


class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    """Add security headers to all HTTP responses."""

    async def dispatch(self, request: Request, call_next):
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = (
            "strict-origin-when-cross-origin"
        )
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; "
            "script-src 'self'; "
            "worker-src 'self' blob:; "
            "style-src 'self' 'unsafe-inline' "
            "https://fonts.googleapis.com; "
            "font-src 'self' https://fonts.gstatic.com; "
            "img-src 'self' data: blob:; "
            "connect-src 'self' "
            "ws://127.0.0.1:* wss://127.0.0.1:* "
            "ws://localhost:* wss://localhost:*; "
            # base-uri 'none' stops an injected <base> tag from
            # re-homing the dashboard's root-relative API calls to an
            # attacker origin (there is no fallback to default-src for
            # base-uri or form-action). form-action 'self' likewise
            # confines any injected form. Both close the escalation a
            # hostile filename in the file browser could otherwise reach
            # even under the script-src restriction. No CDN origin is
            # granted script execution: pdf.js and xterm are vendored
            # locally, so script-src is 'self' only and worker-src adds
            # only blob:.
            "base-uri 'none'; "
            "form-action 'self'; "
            "frame-ancestors 'none'"
        )
        return response


class ActivityTrackingMiddleware(BaseHTTPMiddleware):
    """Stamp ``app.state.fLastActivityMonotonic`` on every HTTP request.

    The monotonic clock is the idle watchdog's HTTP-activity signal.
    Live-browser presence is tracked separately by the WebSocket
    counter so a connected-but-quiet tab never trips the timeout.
    """

    async def dispatch(self, request: Request, call_next):
        request.app.state.fLastActivityMonotonic = time.monotonic()
        return await call_next(request)


def fnRegisterMiddleware(app):
    """Add the activity, session-token, security-header, and gzip layers."""
    app.add_middleware(ActivityTrackingMiddleware)
    app.add_middleware(SessionTokenMiddleware)
    app.add_middleware(SecurityHeadersMiddleware)
    app.add_middleware(GZipMiddleware, minimum_size=1024)
