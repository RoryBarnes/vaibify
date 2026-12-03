"""The hub that claims a sealed container points its proxy at itself.

A freshly started web or allowlist proxy serves no hub, and the session
push that pins it runs only when a project is OPENED. The page reads
the container's readiness, and draws the network banner from it, before
that: so every fresh start showed "This container's network proxy
serves no hub; this dashboard is 8050. Reopen the container from this
dashboard...", and the banner kept saying so after opening the project
had pinned the proxy seconds later (researcher-reported, 2026-11-30).
The claim comes before the readiness read on both paths the page takes,
a start and a takeover of a running container, so the claim pins.

The claim is driven over HTTP through the real route, with the hub's
port (8053) distinct from the default the agent would otherwise be told
(8050) and from the port another hub left behind (8051).
"""

import os
from types import SimpleNamespace

import pytest

from vaibify.config import containerLock
from vaibify.docker import egressProxy, projectEgress
from vaibify.gui import projectEgressLifecycle

S_UUID = "d" * 32
S_CONTAINER_NAME = "projectEmber"
I_THIS_HUB_PORT = 8053
I_OTHER_HUB_PORT = 8051
S_REPINNABLE_COMMAND = (
    '["python","/vaibifyEgress/vaibifyEgressProxy.py","--hub-host",'
    '"host.docker.internal","--hub-port-file","/vaibifyEgressGateway/hubPort"]\n')


class _ScriptedProxyDaemon:
    """Answers the egress commands a running, file-pinned proxy answers."""

    DICT_ANSWERS = {
        "inspect --format {{json .Config.Cmd}}": S_REPINNABLE_COMMAND,
        "inspect --format {{.State.Running}}": "true\n",
        "logs": egressProxy.S_PROXY_READY_LINE + " on 172.30.0.2:8888\n",
    }

    def __call__(self, listArguments, fTimeoutSeconds=60.0):
        sCommand = " ".join(listArguments)
        for sPrefix, sOut in self.DICT_ANSWERS.items():
            if sCommand.startswith(sPrefix):
                return SimpleNamespace(returncode=0, stdout=sOut, stderr="")
        return SimpleNamespace(returncode=1, stdout="", stderr="unscripted")


@pytest.fixture
def clientHub(monkeypatch, tmp_path):
    """A hub on port 8053 whose registry knows one sealed project."""
    from fastapi import FastAPI
    from starlette.testclient import TestClient
    from vaibify.gui.registryRoutes import fnRegisterRegistryRoutes
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setattr(containerLock, "_S_LOCK_DIRECTORY", str(tmp_path))
    monkeypatch.setattr(projectEgress, "_fprocessDocker", _ScriptedProxyDaemon())
    monkeypatch.setattr(
        "vaibify.config.registryManager.fdictGetProject",
        lambda sName: ({"sProjectUuid": S_UUID, "sMode": "container"}
                       if sName == S_CONTAINER_NAME else None))
    app = FastAPI()
    app.state.dictContainerOwners = {}
    app.state.iHubPort = I_THIS_HUB_PORT
    fnRegisterRegistryRoutes(app, {"require": lambda *aArgs: None, "docker": None})
    return TestClient(app)


def _fnLeaveTheProxyServing(iHubPort):
    """Write the pin as a launch (0) or another hub's connect left it."""
    projectEgress._fnWriteHubPort(S_UUID, iHubPort)


def _fsBannerSentence():
    return projectEgressLifecycle.fdictDescribeProjectEgress(
        S_UUID, I_THIS_HUB_PORT)["sHubPinMismatch"]


def _fiPinnedPort():
    return projectEgress.fdictReadHubPin(S_UUID)["iPinnedHubPort"]


@pytest.mark.falsification
def test_a_claim_points_a_fresh_proxy_at_the_claiming_hub(clientHub):
    """The readiness read after the claim finds the proxy serving this hub.

    Kills: the claim pinning nothing, leaving the pin to the project
    being opened, after the banner has been drawn.
    """
    _fnLeaveTheProxyServing(0)
    assert "serves no hub" in _fsBannerSentence()
    response = clientHub.post(f"/api/registry/{S_CONTAINER_NAME}/claim")
    assert response.status_code == 200, response.text
    assert _fiPinnedPort() == I_THIS_HUB_PORT
    assert _fsBannerSentence() == ""


def test_a_claim_takes_over_a_proxy_another_hub_left_pinned(clientHub):
    """The same holds for a running container another hub last opened."""
    _fnLeaveTheProxyServing(I_OTHER_HUB_PORT)
    assert f"serves hub port {I_OTHER_HUB_PORT}" in _fsBannerSentence()
    assert clientHub.post(
        f"/api/registry/{S_CONTAINER_NAME}/claim").status_code == 200
    assert _fiPinnedPort() == I_THIS_HUB_PORT
    assert _fsBannerSentence() == ""


@pytest.mark.falsification
def test_a_refused_claim_leaves_the_proxy_where_it_was(clientHub):
    """A claimant that does not become the owner redirects nothing.

    Pointing the proxy at a hub that was refused the container would cut
    the owner's agent off from its own hub.

    Kills: pinning on every claim verdict rather than only a granted one.
    """
    assert clientHub.post(
        f"/api/registry/{S_CONTAINER_NAME}/claim").status_code == 200
    _fnLeaveTheProxyServing(I_OTHER_HUB_PORT)
    response = clientHub.post(f"/api/registry/{S_CONTAINER_NAME}/claim")
    assert response.status_code == 409, response.text
    assert _fiPinnedPort() == I_OTHER_HUB_PORT


def test_a_host_project_claim_asks_no_daemon(monkeypatch, clientHub):
    """A host project has no proxy, and a claim must succeed with no daemon."""
    def fnRefuseDockerCall(listArguments, fTimeoutSeconds=60.0):
        raise AssertionError("a host project's claim asked the daemon")
    monkeypatch.setattr(projectEgress, "_fprocessDocker", fnRefuseDockerCall)
    monkeypatch.setattr(
        "vaibify.config.registryManager.fdictGetProject",
        lambda sName: {"sProjectUuid": S_UUID, "sMode": "host"})
    projectEgressLifecycle.fnPinProjectEgressForClaim(
        S_CONTAINER_NAME, I_THIS_HUB_PORT)
    assert not os.path.exists(projectEgress._fsHubPortPath(S_UUID))
