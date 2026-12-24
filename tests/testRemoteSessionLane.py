"""A remote session gets its own hold window, end to end.

Through the tunnel a remote browser IS an ordinary loopback client.
That is the property that keeps Host, Origin, credential and lease
checks completely unweakened -- and it is exactly why the hub cannot
DETECT a remote session and has to be TOLD. The fact rides the
capability, minted by the one process that knows.

Getting this wrong is not cosmetic. The remote client retries a
dropped tunnel for fifteen minutes; a hub that held the session for
fifteen seconds would refuse every attempt after the first few, and
the refusal would surface to the researcher as a dead server. That is
the exact mismatch this branch fixed for the local lane, and shipping
the remote lane without this would reintroduce it one lane over.

The pair is symmetric on purpose: "remote sessions get 900s" is
equally satisfied by giving EVERY session 900s, which would quietly
multiply the local lane's credential lifetime by sixty.
"""

from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from vaibify.config import containerLock
from vaibify.gui import browserSession, pipelineServer, sessionLifecycle
from tests.testAgentLaneEnforcement import (
    MockDockerConnection,
    S_CONTAINER_ID,
    S_CONTAINER_NAME,
)


@pytest.fixture(autouse=True)
def fixtureIsolateLockDir(tmp_path, monkeypatch):
    monkeypatch.setattr(
        containerLock, "_S_LOCK_DIRECTORY", str(tmp_path),
    )


@pytest.fixture
def clientHub():
    """Keep one hub lifespan through bootstrap, ownership and connection."""
    with patch.object(
        pipelineServer, "_fconnectionCreateDocker",
        MockDockerConnection,
    ):
        appHub = pipelineServer.fappCreateHubApplication(iExpectedPort=0)
    with TestClient(appHub) as client:
        yield client


def _fsCredentialForLane(clientHub, bRemoteSession):
    """Bootstrap a credential on the given lane, as the hub would."""
    sCapability = browserSession.fsMintBootstrapCapability(
        clientHub.app.state.dictBrowserSessions, bRemoteSession,
    )
    responseBootstrap = clientHub.post(
        "/api/bootstrap", json={"sCapability": sCapability},
    )
    assert responseBootstrap.status_code == 200, responseBootstrap.text
    return responseBootstrap.json()["sCredential"]


def _fdictConnectBrowser(clientHub, sCredential):
    """Claim by name and connect by id on the same running hub."""
    dictHeaders = {"X-Session-Token": sCredential}
    responseClaim = clientHub.post(
        f"/api/registry/{S_CONTAINER_NAME}/claim", headers=dictHeaders,
    )
    assert responseClaim.status_code == 200, responseClaim.text
    dictHeaders["X-Vaibify-Lease"] = responseClaim.json()["sLeaseId"]
    responseConnect = clientHub.post(
        f"/api/connect/{S_CONTAINER_ID}", headers=dictHeaders,
    )
    assert responseConnect.status_code == 200, responseConnect.text
    return responseConnect.json()


def test_a_remote_session_is_told_the_remote_window(clientHub):
    """The whole chain: minted remote, redeemed, reported at connect."""
    sCredential = _fsCredentialForLane(clientHub, bRemoteSession=True)
    fWindow = _fdictConnectBrowser(clientHub, sCredential)["fReconnectWindowSeconds"]
    assert fWindow == sessionLifecycle.F_REMOTE_RECONNECT_WINDOW_SECONDS
    assert fWindow > sessionLifecycle.F_RECONNECT_WINDOW_SECONDS


def test_a_local_session_is_still_told_the_local_window(clientHub):
    """The symmetric half, and it is not a formality.

    Widening every session would satisfy the test above and multiply
    the local lane's credential lifetime by sixty.
    """
    sCredential = _fsCredentialForLane(clientHub, bRemoteSession=False)
    fWindow = _fdictConnectBrowser(clientHub, sCredential)["fReconnectWindowSeconds"]
    assert fWindow == sessionLifecycle.F_RECONNECT_WINDOW_SECONDS


def test_the_flag_does_not_leak_into_an_unrelated_session(clientHub):
    """One remote session must not make the next one remote too.

    The store is process-wide, so a flag written anywhere other than
    the individual record would leak across sessions -- invisibly,
    because both sessions still work.
    """
    _fsCredentialForLane(clientHub, bRemoteSession=True)
    sCredentialLocal = _fsCredentialForLane(clientHub, bRemoteSession=False)
    assert _fdictConnectBrowser(clientHub, sCredentialLocal)["fReconnectWindowSeconds"] == (
        sessionLifecycle.F_RECONNECT_WINDOW_SECONDS
    )


def test_the_client_and_the_hub_agree_on_the_remote_window():
    """Two numbers in two modules that must not drift apart.

    The client retries for its window; the hub holds for its window.
    If the client's is longer, its tail presents a revoked credential
    -- the defect this whole contract exists to prevent.
    """
    from vaibify.cli.commandRemote import F_RECONNECT_WINDOW_SECONDS
    assert F_RECONNECT_WINDOW_SECONDS <= (
        sessionLifecycle.F_REMOTE_RECONNECT_WINDOW_SECONDS
    ), (
        "the remote client retries for longer than the hub promises to "
        "hold the session; the last attempts would be refused and "
        "reported to the researcher as a dead server"
    )


def test_the_connect_payload_names_the_execution_host(clientHub):
    """The dashboard cannot say where it is without being told."""
    sCredential = _fsCredentialForLane(clientHub, bRemoteSession=True)
    dictPayload = _fdictConnectBrowser(clientHub, sCredential)
    assert dictPayload["bRemoteSession"] is True
    assert dictPayload["sExecutionHostname"], (
        "a remote dashboard with no hostname can only say 'somewhere "
        "else', which is not something a researcher can act on"
    )


def test_a_local_connect_is_not_labelled_remote(clientHub):
    """The symmetric half: labelling everything remote is no answer."""
    sCredential = _fsCredentialForLane(clientHub, bRemoteSession=False)
    assert _fdictConnectBrowser(clientHub, sCredential)["bRemoteSession"] is False


def test_the_remote_terminal_banner_names_the_machine():
    """"Your own machine" is false through a tunnel; this is the fix.

    The quiescence sentence must survive the rewrite: a terminal is a
    terminal wherever it runs, and vaibify still cannot prove a
    shell's descendants died.
    """
    from vaibify.gui.routes.terminalRoutes import (
        S_HOST_TERMINAL_BANNER, fsRemoteTerminalBanner,
    )
    sBanner = fsRemoteTerminalBanner("compute-server-3")
    assert "compute-server-3" in sBanner
    assert "not on the computer you are sitting at" in sBanner
    assert "YOUR OWN machine" not in sBanner, (
        "the remote banner must not repeat the local claim"
    )
    assert "quiescence as unproven" in sBanner, (
        "the containment caveat is not about locality and must stay"
    )
    assert "quiescence as unproven" in S_HOST_TERMINAL_BANNER


def test_the_remote_banner_survives_an_unknown_hostname():
    """A hostname lookup can fail; the banner still must not lie."""
    from vaibify.gui.routes.terminalRoutes import fsRemoteTerminalBanner
    sBanner = fsRemoteTerminalBanner("")
    assert "the remote machine" in sBanner
    assert "not on the computer you are sitting at" in sBanner
