"""Terminal WebSocket route handler.

The terminal was withdrawn on 2026-08-02 because its containment could
not be PROVEN: a shell can ``setsid`` out of the process group the
containment record tracks, so "the terminal stopped" was never
provable, and release, hand-over and shutdown all claimed the container
was quiet. It is back on 2026-08-11 by a different resolution — not by
proving containment, which nobody has done, but by **no longer making
the claim that the terminal could falsify**.

That distinction is the whole design. Nothing here proves a detached
descendant is gone. What changed is that a container in which a
terminal ran now reports *quiescence unproven* and routes the
researcher to ``vaibify reconcile``, instead of reporting quiet. The
machinery for that was never removed — ``terminalContainment`` survived
the withdrawal precisely so records written by an earlier version could
still be reconciled, and ``fdictTerminateAndProveRecord`` already
terminates-and-proves and quarantines what it cannot prove. So the
honest downgrade is not new code; it is the behaviour that was already
there, now reached by a live feature rather than only by legacy
records.

The visible cost, which was accepted deliberately: using a terminal in
a container means that container cannot afterwards be certified quiet,
and a release may leave it quarantined until reconcile settles it. The
reasoning is that a tool which treats the command line as ground truth
must not delete the command line to keep a status line tidy.

HOST projects are served here too (2026-08-15 ruling): the same gate,
the same seam, a real PTY on the researcher's own machine journaled
with the ``terminal`` kind before the shell's first instruction — and
the same honest cost, quiescence unproven until reconcile. What a host
session adds is the banner: the first bytes the researcher sees say
this shell runs on THEIR machine and that processes can outlive the
tab, because the host-mode modal was acknowledged once at claim time
and this reminder recurs per session.

"Ask an agent" (2026-12-17) is the second endpoint here, because this
is the only module allowed to build a terminal session. It opens a
shell on the researcher's computer that runs ``vaibify agent``, for a
Hub page rather than for an environment's dashboard. Its gate is the
browser's alone -- an in-container agent is refused before anything
exists -- and it asks for no lease. Its shell is journaled like any
host shell, under a reserved identity no environment can own
(``hostAgentIdentity``), so its record never quarantines, drains or
reports on an environment. The page sends only names; the hub checks
each against a closed set or the registry, and the folder comes from
the registry, never from the page.
"""

__all__ = ["fnRegisterAll"]

import asyncio
import os
import shlex
import sys

from fastapi import Request, WebSocket

from .. import agentChatLifecycle
from .. import pipelineServer as _pipelineServer
from ..attributionLog import (
    S_TERMINAL_CHANNEL,
    S_TERMINAL_CLOSED_DETAIL,
    S_TERMINAL_OPENED_DETAIL,
)
from ..pipelineServer import (
    fnRejectTerminalStart,
    fnRunTerminalSession,
    fsContainerNameForId,
)
from ..webSocketAuthorization import (
    I_REJECT_INVALID_REQUEST,
    ffnBuildPerFrameCredentialCheck,
    fiContainerSessionRejectionCode,
    fiHostAgentSessionRejectionCode,
    fnCloseWithCode,
    fnServeUnderLiveConnectionCounters,
)
from ..terminalSession import HostTerminalSession, TerminalSession
from .. import hostAgentBriefing
from vaibify.config.hostAgentIdentity import fsMintHostAgentResourceId
from vaibify.config.terminalRcfile import S_PROMPT_RESET_RCFILE
from vaibify.config import hostAgents

# The per-session reminder Rory ruled on (2026-08-15): the host-mode
# modal is the standing consent, and this banner recurs at every shell
# start so the researcher never mistakes the pane for a contained one.
# Sent as the session's first output bytes, before any shell output.
S_HOST_TERMINAL_BANNER = (
    "\r\n"
    "\x1b[33m[vaibify]\x1b[0m This shell runs on YOUR OWN machine, in "
    "the project directory.\r\n"
    "\x1b[33m[vaibify]\x1b[0m Processes you start here can keep running "
    "after you close this session;\r\n"
    "\x1b[33m[vaibify]\x1b[0m vaibify will report this project's "
    "quiescence as unproven until reconciled.\r\n"
    "\r\n"
)


# Through a tunnel the host banner's first sentence becomes false, and
# it is the sentence that matters: a researcher who believes a shell is
# local reasons about its blast radius as local. The remote variant
# NAMES the machine instead, because "your own machine" and
# "compute-server-3" call for different care with an rm.
#
# The quiescence sentence is unchanged and must stay: a terminal is a
# terminal wherever it runs, and vaibify still cannot prove a shell's
# descendants died.
def fsRemoteTerminalBanner(sExecutionHostname):
    """Return the banner for a shell reached over a tunnel."""
    sWhere = sExecutionHostname or "the remote machine"
    return (
        "\r\n"
        "\x1b[33m[vaibify]\x1b[0m This shell runs on \x1b[1m" + sWhere
        + "\x1b[0m, not on the computer you are sitting at.\r\n"
        "\x1b[33m[vaibify]\x1b[0m Processes you start here can keep "
        "running after you close this session;\r\n"
        "\x1b[33m[vaibify]\x1b[0m vaibify will report this project's "
        "quiescence as unproven until reconciled.\r\n"
        "\r\n"
    )


def _fnRegisterTerminalWs(app, dictCtx):
    """Register terminal WebSocket endpoint."""

    @app.websocket("/ws/terminal/{sContainerId}")
    async def fnTerminalWs(
        websocket: WebSocket, sContainerId: str
    ):
        sName = fsContainerNameForId(
            dictCtx.get("docker"), sContainerId,
        )
        iRejectCode = fiContainerSessionRejectionCode(
            websocket, dictCtx, sName,
        )
        if iRejectCode:
            await fnCloseWithCode(websocket, iRejectCode)
            return
        # AFTER the ownership gate, deliberately. A caller with no
        # standing must not be able to learn which resources are host
        # projects; the mode is answered only to a session that already
        # owns the thing it is asking about. The host branch skips the
        # daemon requirement — a host-only machine has no daemon, and
        # asking first would answer "install Docker" about a project
        # that never wanted one.
        from vaibify.config.registryManager import fbIsHostProject
        if fbIsHostProject(sName):
            await _fnTrackAndServeTerminal(
                app, websocket, dictCtx, sContainerId, sName,
                bHostProject=True,
            )
            return
        dictCtx["require"](sContainerId)
        await _fnTrackAndServeTerminal(
            app, websocket, dictCtx, sContainerId, sName,
        )


async def _fnTrackAndServeTerminal(
    app, websocket, dictCtx, sContainerId, sName, bHostProject=False,
):
    """Accept and serve a terminal session under the live-connection counters.

    Delegates to the shared counter wrapper so the app-global live
    WebSocket count is driven identically to the pipeline route; the
    idle-shutdown watchdog can never retire a hub while a terminal tab
    is attached, even briefly mid-handshake.

    The terminal is NOT budgeted by the per-container one-session
    count: one session legitimately holds several sockets at once, and
    budgeting all of them is what shipped the Run-Step-always-refused
    bug — the terminal, opened on workflow entry, held the only slot.
    """

    async def fnServe():
        await websocket.accept()
        await _fnStartAndRunTerminal(
            app, websocket, dictCtx, sContainerId, sName,
            bHostProject=bHostProject,
        )

    await fnServeUnderLiveConnectionCounters(
        websocket, dictCtx.get("dictContainerOwners", {}), sName,
        fnServe, lambda: _pipelineServer.fnIncrementWebSocketCount(app),
        lambda: _pipelineServer.fnDecrementWebSocketCount(app),
        dictSessionSockets=dictCtx.get("dictSessionSockets"),
        dictBrowserSessions=dictCtx.get("dictBrowserSessions"),
    )


async def _fnStartAndRunTerminal(
    app, websocket, dictCtx, sContainerId, sName, bHostProject=False,
):
    """Start the terminal session and run it to completion.

    The session start is the journaled create → journal → start split,
    so the exec becomes a durable ``TerminalExecutionRecord`` that
    release, reaping and shutdown terminate-and-prove — and quarantine
    when they cannot. That record is what makes the weaker claim
    honest: without it a detached descendant would be invisible instead
    of merely unproven. The start runs in a worker thread — group
    discovery polls the container — so the hub event loop is never
    blocked behind a slow probe.

    The host leg builds the PTY twin instead of a Docker exec, and its
    first output is the per-session banner: the researcher is on THEIR
    OWN machine and processes can outlive the tab.
    """
    recordOwner = (dictCtx.get("dictContainerOwners") or {}).get(sName)
    dictContainment = {
        "appState": app.state,
        "sContainerName": sName,
        "iOwnerGeneration": (
            recordOwner.iOwnerGeneration if recordOwner is not None
            else 0
        ),
    }
    # The browser names the tab; the shell is told where to record the
    # agent chats it runs (agentChatLifecycle). A missing or malformed
    # id records nothing.
    dictLifecycleEnvironment = agentChatLifecycle.fdictLifecycleEnvironment(
        sName if bHostProject else sContainerId,
        websocket.query_params.get("sTerminalId", ""),
    )
    if bHostProject:
        session = HostTerminalSession(
            dictCtx["docker"], sName, dictContainment,
            dictEnvironmentOverlay=dictLifecycleEnvironment,
        )
    else:
        session = TerminalSession(
            dictCtx["docker"], sContainerId,
            sUser=dictCtx["containerUsers"].get(
                sContainerId, dictCtx.get("sTerminalUser")
            ),
            dictContainment=dictContainment,
            dictEnvironmentOverlay=dictLifecycleEnvironment,
        )
    try:
        await asyncio.to_thread(session.fnStart)
    except Exception as error:
        await fnRejectTerminalStart(websocket, error)
        return
    try:
        dictInteractive = (
            _pipelineServer.fdictInteractiveContextForContainer(sContainerId)
        )
        _fnRecordTerminalAttribution(
            dictCtx, sContainerId, S_TERMINAL_OPENED_DETAIL,
        )
        fbFrameCredentialStillActive = ffnBuildPerFrameCredentialCheck(
            websocket, dictCtx.get("dictBrowserSessions"),
        )
        sIntroductionBanner = _fsBannerForThisShell(
            dictCtx, websocket, bHostProject,
        )
    except BaseException:
        # The session is STARTED and recorded; anything that fails
        # before the runner takes it over must drain it here, or the
        # record outlives a socket that is already gone.
        await _pipelineServer._fnDrainAndCloseTerminalSession(
            session, session.sSessionId, dictCtx["terminals"],
        )
        raise
    try:
        await fnRunTerminalSession(
            session, websocket, dictCtx["terminals"],
            dictInteractive=dictInteractive,
            fbFrameCredentialStillActive=fbFrameCredentialStillActive,
            sIntroductionBanner=sIntroductionBanner,
        )
    finally:
        _fnRecordTerminalAttribution(
            dictCtx, sContainerId, S_TERMINAL_CLOSED_DETAIL,
        )


def _fsBannerForThisShell(dictCtx, websocket, bHostProject):
    """Return the banner this shell should open with.

    A remote shell is always banner-worthy, host mode or not: that it
    runs somewhere else is the surprising part, and a container on
    another machine is no more "here" than a host directory is.
    """
    from ..webSocketAuthorization import fsBrowserSessionIdForCredential
    sBrowserSessionId = fsBrowserSessionIdForCredential(
        websocket, dictCtx.get("dictBrowserSessions"),
    )
    if _pipelineServer.fbConnectionIsRemote(
        dictCtx.get("dictBrowserSessions"), sBrowserSessionId,
    ):
        return fsRemoteTerminalBanner(
            _pipelineServer.fsExecutionHostname(),
        )
    return S_HOST_TERMINAL_BANNER if bHostProject else ""


def _fnRecordTerminalAttribution(dictCtx, sContainerId, sDetail):
    """Record a terminal open/close as a Supervised-mode event.

    The terminal is a recorded CHANNEL, not (yet) recorded content —
    a change made while a terminal session is open attributes to the
    session, but its keystrokes are not captured. The Supervised
    docs state this granularity.

    The channel and the two detail strings come from
    :mod:`vaibify.gui.attributionLog`, which pairs them into the open
    interval that makes a long session attributive. A literal here
    that drifted from the judge's spelling would silently reduce the
    interval back to two unpaired instants.
    """
    from ..routeContext import fnRecordAttributionEvent
    dictWorkflow = (
        dictCtx.get("workflows") or {}
    ).get(sContainerId) or {}
    fnRecordAttributionEvent(
        dictCtx, sContainerId, dictWorkflow, S_TERMINAL_CHANNEL,
        sDetail,
    )


# ---------------------------------------------------------------------
# Ask an agent: a host shell that runs `vaibify agent`.
# ---------------------------------------------------------------------

# The page sends at most this many startup warnings; a banner shows far
# fewer, and the launch line must stay bounded.
_I_MAX_WARNINGS = 32
_I_MAX_PARAMETER_LENGTH = 256

# Runs the hub's own vaibify, whatever the folder holds: `python -m`
# would put the working directory first on sys.path, and an
# environment's folder may well contain a package named vaibify.
_S_PINNED_VAIBIFY_LAUNCHER = (
    "import sys; sys.path[:] = [s for s in sys.path if s]; "
    "sys.path.insert(0, sys.argv.pop(1)); "
    "from vaibify.cli.main import main; main(prog_name='vaibify')"
)


class HostAgentRequestError(ValueError):
    """A host-agent request named something the hub does not know."""


def fsHostAgentBanner(sExecutionHostname=""):
    """Return the host-agent panel's first output, naming where it runs."""
    sWhere = (
        "on \x1b[1m" + sExecutionHostname + "\x1b[0m, not on the "
        "computer you are sitting at" if sExecutionHostname
        else "on YOUR OWN machine, not in a container"
    )
    return (
        "\r\n"
        "\x1b[33m[vaibify]\x1b[0m This terminal runs " + sWhere + ".\r\n"
        "\x1b[33m[vaibify]\x1b[0m The agent starts in its "
        "ask-before-acting mode. Processes started\r\n"
        "\x1b[33m[vaibify]\x1b[0m here can keep running after you "
        "close this panel.\r\n"
        "\r\n"
    )


def _fsRequireChoice(dictQuery, sKey, tChoices, bOptional=False):
    """Return a query value that is one of ``tChoices``, or raise."""
    sValue = dictQuery.get(sKey, "")
    if (bOptional and not sValue) or sValue in tChoices:
        return sValue
    raise HostAgentRequestError(f"Unknown {sKey}: {sValue[:64]!r}")


def _ftResolveRegisteredFolder(sEnvironmentName):
    """Return ``(registry entry or None, folder)``; home with no name."""
    if not sEnvironmentName:
        return (None, os.path.realpath(os.path.expanduser("~")))
    from vaibify.config.registryManager import fdictGetProject
    dictProject = fdictGetProject(sEnvironmentName)
    if dictProject is None:
        raise HostAgentRequestError(
            f"No environment named {sEnvironmentName[:64]!r} is registered"
        )
    sFolder = os.path.realpath(dictProject["sDirectory"])
    if not os.path.isdir(sFolder):
        raise HostAgentRequestError(
            f"The folder of environment {sEnvironmentName!r} is missing"
        )
    return (dictProject, sFolder)


def fdictValidateHostAgentRequest(websocket):
    """Return the request's validated names, or raise HostAgentRequestError.

    Every value is checked against a closed set or the registry. The
    working directory is the registry's folder for the named
    environment; nothing the page sends can name a folder.
    """
    listWarnings = websocket.query_params.getlist("sWarning")
    dictQuery = {sKey: websocket.query_params.get(sKey, "") for sKey in
                 ("sAgent", "sHub", "sAbout", "sEnvironment")}
    if len(listWarnings) > _I_MAX_WARNINGS or any(
        len(sValue) > _I_MAX_PARAMETER_LENGTH
        for sValue in list(dictQuery.values()) + listWarnings
    ):
        raise HostAgentRequestError("The request is too long")
    dictProject, sFolder = _ftResolveRegisteredFolder(
        dictQuery["sEnvironment"],
    )
    setRepositoryNames = (
        hostAgentBriefing.fsetRepositoryNamesForEnvironment(dictProject)
    )
    return {
        "sAgent": _fsRequireChoice(
            dictQuery, "sAgent", tuple(hostAgents.DICT_HOST_AGENT_VENDORS)),
        "sHub": _fsRequireChoice(
            dictQuery, "sHub", hostAgentBriefing.TUPLE_HUB_NAMES),
        "sAbout": _fsRequireChoice(
            dictQuery, "sAbout", tuple(hostAgentBriefing.DICT_BANNER_TOPICS),
            bOptional=True),
        "sEnvironmentName": dictQuery["sEnvironment"],
        "sWorkingDirectory": sFolder,
        "listWarnings": [
            hostAgentBriefing.ftSanitizeWarning(
                *hostAgentBriefing.ftParseWarningArgument(sWarning),
                setRepositoryNames,
            )
            for sWarning in listWarnings
        ],
    }


def fsBuildHostAgentLaunchLine(dictRequest):
    """Return the rcfile line that runs ``vaibify agent``, every word quoted."""
    import vaibify
    sPackageParent = os.path.dirname(
        os.path.dirname(os.path.abspath(vaibify.__file__)),
    )
    listWords = [
        sys.executable, "-c", _S_PINNED_VAIBIFY_LAUNCHER, sPackageParent,
        "agent", "--agent", dictRequest["sAgent"],
        "--hub", dictRequest["sHub"],
    ]
    if dictRequest["sEnvironmentName"]:
        listWords += ["--environment", dictRequest["sEnvironmentName"]]
    if dictRequest["sAbout"]:
        listWords += ["--about", dictRequest["sAbout"]]
    for sCode, sSubject in dictRequest["listWarnings"]:
        listWords += ["--warning", f"{sCode}:{sSubject}"]
    return " ".join(shlex.quote(sWord) for sWord in listWords) + "\n"


def _fsessionBuildHostAgent(app, dictRequest):
    """Return the unstarted host-agent shell, under its reserved identity.

    The host leg is built here rather than taken from the router: the
    router sends a name it does not know to the Docker leg, and this
    identity is one no registry entry will ever hold. Its resolver
    answers for that identity alone.
    """
    from vaibify.host.hostConnection import (
        HostConnection, UnknownHostProjectError,
    )
    sResourceId = fsMintHostAgentResourceId()
    sFolder = dictRequest["sWorkingDirectory"]

    def fsResolveFolder(sRequestedId):
        if sRequestedId != sResourceId:
            raise UnknownHostProjectError(sRequestedId)
        return sFolder

    return HostTerminalSession(
        HostConnection(fnResolveProjectRoot=fsResolveFolder), sResourceId,
        {"appState": app.state, "sContainerName": sResourceId,
         "iOwnerGeneration": 0},
        sRcfileText=S_PROMPT_RESET_RCFILE + fsBuildHostAgentLaunchLine(
            dictRequest,
        ),
    )


async def _fnRefuseInvalidHostAgentRequest(websocket, sMessage):
    """Say what was wrong, then close with the invalid-request code."""
    await websocket.accept()
    await websocket.send_json({"sType": "error", "sMessage": sMessage})
    await websocket.close(code=I_REJECT_INVALID_REQUEST)


def _fsHostAgentBannerForThisSocket(dictCtx, websocket):
    from ..webSocketAuthorization import fsBrowserSessionIdForCredential
    sBrowserSessionId = fsBrowserSessionIdForCredential(
        websocket, dictCtx.get("dictBrowserSessions"),
    )
    if _pipelineServer.fbConnectionIsRemote(
        dictCtx.get("dictBrowserSessions"), sBrowserSessionId,
    ):
        return fsHostAgentBanner(
            _pipelineServer.fsExecutionHostname() or "the remote machine",
        )
    return fsHostAgentBanner()


async def _fnStartAndRunHostAgent(app, websocket, dictCtx, dictRequest):
    """Start the journaled host shell and relay it like any terminal."""
    await websocket.accept()
    session = _fsessionBuildHostAgent(app, dictRequest)
    try:
        await asyncio.to_thread(session.fnStart)
    except Exception as error:
        await fnRejectTerminalStart(websocket, error)
        return
    try:
        fbFrameCredentialStillActive = ffnBuildPerFrameCredentialCheck(
            websocket, dictCtx.get("dictBrowserSessions"),
        )
        sBanner = _fsHostAgentBannerForThisSocket(dictCtx, websocket)
    except BaseException:
        await _pipelineServer._fnDrainAndCloseTerminalSession(
            session, session.sSessionId, dictCtx["terminals"],
        )
        raise
    await fnRunTerminalSession(
        session, websocket, dictCtx["terminals"],
        fbFrameCredentialStillActive=fbFrameCredentialStillActive,
        sIntroductionBanner=sBanner,
    )


def _fnRegisterHostAgentWs(app, dictCtx):
    """Register the host-agent WebSocket: browser-only, no lease."""

    @app.websocket("/ws/host-agent")
    async def fnHostAgentWs(websocket: WebSocket):
        iRejectCode = fiHostAgentSessionRejectionCode(websocket, dictCtx)
        if iRejectCode:
            await fnCloseWithCode(websocket, iRejectCode)
            return
        try:
            dictRequest = await asyncio.to_thread(
                fdictValidateHostAgentRequest, websocket,
            )
        except HostAgentRequestError as error:
            await _fnRefuseInvalidHostAgentRequest(websocket, str(error))
            return
        await fnServeUnderLiveConnectionCounters(
            websocket, dictCtx.get("dictContainerOwners", {}), "",
            lambda: _fnStartAndRunHostAgent(
                app, websocket, dictCtx, dictRequest,
            ),
            lambda: _pipelineServer.fnIncrementWebSocketCount(app),
            lambda: _pipelineServer.fnDecrementWebSocketCount(app),
            dictSessionSockets=dictCtx.get("dictSessionSockets"),
            dictBrowserSessions=dictCtx.get("dictBrowserSessions"),
        )


def _fnRegisterHostAgentDetection(app):
    """Register GET /api/host-agents: what is installed, read-only."""
    from ..routeContext import fnRejectAgentTokenLane

    @app.get("/api/host-agents")
    async def fdictListHostAgents(requestHttp: Request):
        fnRejectAgentTokenLane(requestHttp)
        listDetected = await asyncio.to_thread(
            hostAgents.flistDetectHostAgents,
        )
        return {
            "listAgents": [
                {sKey: dictAgent[sKey] for sKey in (
                    "sAgent", "sDisplayName", "bEnabled",
                    "sAskModeDescription", "sDisabledReason",
                    "bFenceAvailable",
                )}
                for dictAgent in listDetected
            ],
            "listInstallGuides": hostAgents.flistInstallGuides(),
            "sContainerLoginNote": hostAgents.S_CONTAINER_LOGIN_NOTE,
        }


def fnRegisterAll(app, dictCtx):
    """Register all terminal routes."""
    _fnRegisterTerminalWs(app, dictCtx)
    _fnRegisterHostAgentWs(app, dictCtx)
    _fnRegisterHostAgentDetection(app)
