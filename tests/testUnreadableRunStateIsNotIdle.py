"""A run state that cannot be read may belong to a live run.

The reader answered ``None`` both for a file that is not there and for
one it could not read, so a brief failure looked like an idle container.
Everything automatic then went ahead: another browser could take it
over, the reaper could release it, and the hub could shut itself down in
the middle of a run.

What the researcher asks for by hand still works over an unreadable
state, and stopping the container clears it.
"""

import json
import time
from types import SimpleNamespace

import pytest

from tests.testProjectScopedAgentActions import (
    S_REPO_OPEN, S_WORKFLOW_OPEN, _FakeContainerFiles, _fdictRunningState,
)
from vaibify.config import containerLock, operationJournal, registryManager
from vaibify.gui import (
    containerOwnership, pipelineState, registryRoutes, serverLifespan,
)
from vaibify.gui.routes import rebuildRoutes

pytestmark = pytest.mark.falsification

S_NAME = "stateproj"
S_CONTAINER_ID = "cid-state-distinct-from-name"


@pytest.fixture(autouse=True)
def fixtureIsolateHostFiles(tmp_path, monkeypatch):
    """Keep the registry, the locks and the journal under tmp_path."""
    monkeypatch.setattr(
        registryManager, "_S_REGISTRY_DIRECTORY", str(tmp_path))
    monkeypatch.setattr(
        registryManager, "_S_REGISTRY_PATH", str(tmp_path / "registry.json"))
    monkeypatch.setattr(
        registryManager, "_S_LOCK_PATH", str(tmp_path / "registry.lock"))
    monkeypatch.setattr(
        containerLock, "_S_LOCK_DIRECTORY", str(tmp_path / "locks"))
    monkeypatch.setattr(
        operationJournal, "_S_JOURNAL_DIRECTORY", str(tmp_path / "journal"))


class _StateDocker(_FakeContainerFiles):
    """A running container whose state file can fail to be read."""

    def __init__(self):
        super().__init__()
        self.errorOnRead = None
        self.bContainerRuns = True

    def flistGetRunningContainers(self):
        return [{"sName": S_NAME, "sContainerId": S_CONTAINER_ID}] * (
            self.bContainerRuns)

    def fbaFetchFile(self, sContainerId, sPath, iMaxBytes=None):
        if self.errorOnRead is not None:
            raise self.errorOnRead
        return super().fbaFetchFile(sContainerId, sPath, iMaxBytes)

    def fnSetStateBytes(self, baContent):
        self.dictFiles[pipelineState.fsStatePathFor(
            S_CONTAINER_ID, S_REPO_OPEN)] = baContent


def _fdictContext(dockerFake):
    return {
        "docker": dockerFake,
        "workflows": {S_CONTAINER_ID: {"sProjectRepoPath": S_REPO_OPEN}},
        "paths": {S_CONTAINER_ID: S_WORKFLOW_OPEN},
        "pipelineTasks": {}, "lastDiscoveredWorkflows": {},
    }


def _fappIdleHub():
    """Return a hub that has been idle for hours and owns one container."""
    recordOwner = containerOwnership.OwnerRecord(
        sLeaseId="lease-gone", fileHandleLock=None, sAgentToken="",
        sContainerId=S_CONTAINER_ID, sBrowserSessionId="session-gone",
    )
    recordOwner.fLastSeenMonotonic = time.monotonic() - 100000
    return SimpleNamespace(state=SimpleNamespace(
        dictContainerOwners={S_NAME: recordOwner}, iHubPort=8137,
        iActiveWebSockets=0,
        fLastActivityMonotonic=time.monotonic() - 100000,
    ))


def _fdictAskEveryAutomaticDecision(dockerFake):
    """Return, by name, whether each automatic decision sees a live run."""
    app, dictCtx = _fappIdleHub(), _fdictContext(dockerFake)
    return {
        "takeOver": registryRoutes._fbNameHasRunningPipeline(
            dictCtx, app.state, S_NAME),
        "reaper": serverLifespan._fbOwnedNamePipelineRunning(
            app, dictCtx, S_NAME),
        "selfExit": not serverLifespan._fbHubShouldSelfExit(
            app, dictCtx, 10.0),
    }


def _fnBreakTheStateFile(dockerFake, sHow):
    if sHow == "read fails":
        dockerFake.errorOnRead = OSError("the reader was killed")
    else:
        dockerFake.fnSetStateBytes({
            "cut short": b'{"bRunning": tr', "empty": b"", "a list": b"[]",
        }[sHow])


@pytest.mark.parametrize(
    "sHow", ["read fails", "cut short", "empty", "a list"])
def testNothingAutomaticHappensWhileTheStateCannotBeRead(sHow):
    """Kills: reading an unreadable state as "no run"."""
    dockerFake = _StateDocker()
    _fnBreakTheStateFile(dockerFake, sHow)
    assert _fdictAskEveryAutomaticDecision(dockerFake) == {
        "takeOver": True, "reaper": True, "selfExit": True}


def testAnIdleContainerIsStillReleasedAutomatically():
    """No file, or one saying nothing runs, is a real answer.

    Kills: reading a file that is not there as unreadable
    """
    dockerFake = _StateDocker()
    dictIdle = {"takeOver": False, "reaper": False, "selfExit": False}
    assert _fdictAskEveryAutomaticDecision(dockerFake) == dictIdle
    dockerFake.errorOnRead = OSError("busy")
    assert _fdictAskEveryAutomaticDecision(dockerFake) != dictIdle
    dockerFake.errorOnRead = None
    dockerFake.fnSetStateBytes(json.dumps({"bRunning": False}).encode())
    assert _fdictAskEveryAutomaticDecision(dockerFake) == dictIdle


def testQuitStillWorksWhenTheStateCannotBeRead():
    """Quit has no override, so a broken file must not take it away.

    Kills: Quit refusing over an unreadable run state
    """
    dockerFake = _StateDocker()
    dockerFake.fnSetStateBytes(b"broken")
    assert serverLifespan.flistHubBusyReasons(
        _fappIdleHub(), _fdictContext(dockerFake)) == []
    dockerFake.fnSetStateBytes(json.dumps(
        _fdictRunningState(S_REPO_OPEN, S_WORKFLOW_OPEN)).encode())
    assert serverLifespan.flistHubBusyReasons(
        _fappIdleHub(), _fdictContext(dockerFake)) != []


def testSwitchingImagesStillWorksWhenTheStateCannotBeRead():
    """Kills: the image switch refusing over an unreadable run state"""
    dockerFake = _StateDocker()
    dockerFake.fnSetStateBytes(b"broken")
    assert rebuildRoutes._fsDescribeLiveWork(
        _fappIdleHub(), _fdictContext(dockerFake), S_NAME) == ""


def testARefusedTakeOverSaysHowToRecoverAndStoppingRecovers():
    """Kills: refusing with only "In use in another browser session" """
    dockerFake = _StateDocker()
    dockerFake.fnSetStateBytes(b"broken")
    app, dictCtx = _fappIdleHub(), _fdictContext(dockerFake)

    def ftTakeOver():
        return containerOwnership.ftClaim(
            app.state.dictContainerOwners, S_NAME, None, 8137,
            fbPipelineRunning=lambda sName: (
                registryRoutes._fbNameHasRunningPipeline(
                    dictCtx, app.state, sName)),
        )

    dictOwners = app.state.dictContainerOwners
    dictOwners.clear()
    assert ftTakeOver()[0] == 200
    try:
        dictOwners[S_NAME].fLastSeenMonotonic = time.monotonic() - 100000
        iStatus, dictBody = ftTakeOver()
        assert iStatus == 409
        assert f"vaibify stop --project {S_NAME}" in dictBody["sMessage"]
        assert "vaibify reconcile" not in dictBody["sMessage"]
        dockerFake.bContainerRuns = False
        assert ftTakeOver()[0] == 200
    finally:
        containerOwnership._fnForceReleaseOwnership(dictOwners, S_NAME)
