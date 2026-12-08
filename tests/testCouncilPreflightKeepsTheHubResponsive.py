"""The council pre-flight never holds up the rest of the hub.

Opening a project asks the hub what the Agent Council button can do,
and the answer weighs the project's repository inside the container. On
a project with hundreds of thousands of files that took about ninety
seconds, and because the route ran its container reads on the event
loop, nothing else was served meanwhile: the dashboard poll stopped and
the terminal would not open (researcher-reported, 2026-12-02).

These tests serve the real application on a real loopback socket, hold
the repository read open on purpose, and ask a cheap route meanwhile.
An in-process client would prove nothing here: it calls the routes one
at a time, so a blocked loop and a free one look the same.
"""

import threading
import time

import httpx
import pytest
import uvicorn

from tests.testCouncilReadiness import (  # noqa: F401 -- fixture wiring
    S_CONTAINER_ID,
    S_PROJECT_REPO,
    _tBuildClient,
    sEvidencePath,
)
from tests.testProjectScopedAgentActions import _fiFreePort

pytestmark = pytest.mark.exclusive

F_RELEASE_SECONDS = 8.0
F_CHEAP_REQUEST_LIMIT_SECONDS = 2.0


def _fnHoldTheRepositoryWeighOpen(connectionDocker):
    """Make the whole-directory walk wait until the test releases it.

    Returns ``(eventStarted, eventRelease)``. The wait has a ceiling, so
    a mutant that blocks the loop still lets the server finish and the
    test end with a failure rather than a hang.
    """
    eventStarted = threading.Event()
    eventRelease = threading.Event()
    fnOriginal = connectionDocker.fdictWeighRepository

    def fdictWeighSlowly(sContainerId, sRepositoryPath):
        eventStarted.set()
        eventRelease.wait(F_RELEASE_SECONDS)
        return fnOriginal(sContainerId, sRepositoryPath)

    connectionDocker.fdictWeighRepository = fdictWeighSlowly
    return eventStarted, eventRelease


def _fsServeOnLoopback(app):
    """Start the app on a free loopback port; return its URL and server."""
    iPort = _fiFreePort()
    serverUvicorn = uvicorn.Server(uvicorn.Config(
        app, host="127.0.0.1", port=iPort, log_level="error"))
    threadServer = threading.Thread(target=serverUvicorn.run, daemon=True)
    threadServer.start()
    fDeadline = time.monotonic() + 10.0
    while not serverUvicorn.started and time.monotonic() < fDeadline:
        time.sleep(0.05)
    assert serverUvicorn.started, "uvicorn did not start"
    return f"http://127.0.0.1:{iPort}", serverUvicorn, threadServer


def _fnAssertACheapRequestIsServedWhileHeld(
        tmp_path, monkeypatch, sSlowPath):
    """Hold ``sSlowPath`` in the repository read; time a cheap request."""
    app, clientInProcess = _tBuildClient(tmp_path, monkeypatch)
    eventStarted, eventRelease = _fnHoldTheRepositoryWeighOpen(
        app.state.dictRouteContext["docker"])
    dictHeaders = dict(clientInProcess.headers)
    sUrl, serverUvicorn, threadServer = _fsServeOnLoopback(app)
    dictSlowAnswer = {}

    def fnAskTheSlowRoute():
        with httpx.Client(headers=dictHeaders, timeout=30.0) as clientSlow:
            dictSlowAnswer["response"] = clientSlow.get(sUrl + sSlowPath)

    threadSlow = threading.Thread(target=fnAskTheSlowRoute, daemon=True)
    try:
        threadSlow.start()
        assert eventStarted.wait(10.0), "the slow route never weighed"
        fStarted = time.monotonic()
        with httpx.Client(headers=dictHeaders,
                          timeout=F_CHEAP_REQUEST_LIMIT_SECONDS) as clientCheap:
            try:
                responseCheap = clientCheap.get(sUrl + "/api/user")
            except httpx.TimeoutException:
                pytest.fail(
                    "a cheap request waited on the repository weigh: the "
                    "pre-flight is holding the event loop")
        fElapsed = time.monotonic() - fStarted
        assert responseCheap.status_code == 200, responseCheap.text
        assert fElapsed < F_CHEAP_REQUEST_LIMIT_SECONDS
        assert threadSlow.is_alive(), (
            "the slow route finished before the cheap one was asked, so "
            "this run measured nothing")
    finally:
        eventRelease.set()
        threadSlow.join(timeout=30.0)
        serverUvicorn.should_exit = True
        threadServer.join(timeout=10.0)
    assert dictSlowAnswer["response"].status_code == 200, (
        dictSlowAnswer["response"].text)


@pytest.mark.falsification
def testTheCapabilitiesReadLeavesTheHubResponsive(
        tmp_path, monkeypatch, sEvidencePath):
    """A project's open must not stop the hub while its repository is weighed.

    Kills: running the capabilities pre-flight on the event loop.
    """
    _fnAssertACheapRequestIsServedWhileHeld(
        tmp_path, monkeypatch,
        f"/api/agent-councils/{S_CONTAINER_ID}/capabilities")


@pytest.mark.falsification
def testTheSnapshotFeasibilityReadLeavesTheHubResponsive(
        tmp_path, monkeypatch, sEvidencePath):
    """The convene form's per-directory weigh must not stop the hub either.

    Which directory to weigh is resolved from the tracked-repos sidecar,
    a read this test is not about, so the resolver names the project
    repository directly; the weigh it leads to is the real one.

    Kills: running the per-directory feasibility walk on the event loop.
    """
    from vaibify.gui.routes import councilRoutes
    monkeypatch.setattr(
        councilRoutes, "fsResolveDominantRepositoryPath",
        lambda dictCtx, sContainerId, sChosenDirectory="": S_PROJECT_REPO)
    _fnAssertACheapRequestIsServedWhileHeld(
        tmp_path, monkeypatch,
        f"/api/agent-councils/{S_CONTAINER_ID}/snapshot-feasibility")
