"""Real journal/control boundaries, with explicitly declared callee faults.

These cases require the installed backend. The socket race is driven by an
OS writer thread and the actual journal mutex/files. Lifecycle error rows
inject only a callee failure and make no installed-mutant claim; the separate
installed witness owns real slow/hung helper and descriptor controls.
"""

import asyncio
import contextlib
import fcntl
import json
import pathlib
import threading
import time
from types import SimpleNamespace

import pytest

from vaibify.config import containerLock, journalRustBridge, operationJournal
from vaibify.gui import (browserSession, commitCarrier, containerOwnership,
    hostControlChannel, sessionLifecycle)
from tests.testHostControlChannel import _fappBuildFakeHubApplication, _fdictDriveOneRequest

pytestmark = pytest.mark.exclusive

S_NAME = "async-owned-project"
S_CONTAINER_ID = "incarnation-distinct-17"
S_BACKEND_ERROR = (
    "The operation journal backend did not finish within its bounded "
    "deadline; this journal step was not committed.")


@pytest.fixture
def tOwnedBoundary(tmp_path, monkeypatch):
    monkeypatch.setattr(operationJournal, "_S_JOURNAL_DIRECTORY", str(tmp_path / "journal"))
    monkeypatch.setattr(containerLock, "_S_LOCK_DIRECTORY", str(tmp_path / "locks"))
    monkeypatch.setattr(containerLock, "_S_LIFECYCLE_LOCK_DIRECTORY", str(tmp_path / "lifecycle"))
    fileOwner = containerLock.ffileAcquireContainerLock(S_NAME, 0)
    recordOwner = containerOwnership.OwnerRecord(
        "lease-current", fileOwner, sContainerId=S_CONTAINER_ID,
        sBrowserSessionId="session-current", iOwnerGeneration=7)
    appState = SimpleNamespace(dictContainerOwners={S_NAME: recordOwner},
        dictSessionOwner={"session-current": S_NAME},
        dictMutationSupervisors={}, dictDurableTaskRecords={},
        dictBrowserSessions=browserSession.fdictCreateBrowserSessionStore())
    dictLane = {"sLane": "browser", "sContainerName": S_NAME,
        "sLeaseId": "lease-current", "sBrowserSessionId": "session-current",
        "iOwnerGeneration": 7}
    try:
        yield appState, recordOwner, dictLane
    finally:
        containerLock.fnReleaseContainerLock(fileOwner)


def _fnRequireFlockHeld(recordOwner):
    assert not recordOwner.fileHandleLock.closed
    with open(containerLock.fsLockPathFor(S_NAME), "r+b") as fileOther:
        with pytest.raises(BlockingIOError):
            fcntl.flock(fileOther, fcntl.LOCK_EX | fcntl.LOCK_NB)


def _fsPrepareInFlight():
    sOperationId = operationJournal.fsPrepareOperation(S_NAME, "helper", "owned-worker")
    operationJournal.fnPromoteOperationToInFlight(
        S_NAME, sOperationId, {"sDockerExecId": "exec-distinct-29"})
    return sOperationId


@pytest.mark.falsification
def testForceAbandonCannotPoisonOsThreadJournalSuccessor(
    tOwnedBoundary, tmp_path, monkeypatch,
):
    """Kills: discarding the journal snapshot consume guard."""
    _fnAssertForceAbandonRefusesChangedTarget(tOwnedBoundary, monkeypatch, "journal")


@pytest.mark.falsification
def testForceAbandonCannotPoisonReplacedOwnerAfterJournalRead(tOwnedBoundary, monkeypatch):
    """Kills: dropping the current-owner comparison at snapshot consume."""
    _fnAssertForceAbandonRefusesChangedTarget(tOwnedBoundary, monkeypatch, "owner")


@pytest.mark.falsification
def testForceAbandonCannotPoisonChangedGenerationAfterJournalRead(tOwnedBoundary, monkeypatch):
    """Kills: dropping the owner-generation comparison at snapshot consume."""
    _fnAssertForceAbandonRefusesChangedTarget(tOwnedBoundary, monkeypatch, "generation")


def _fnAssertForceAbandonRefusesChangedTarget(tOwnedBoundary, monkeypatch, sReplacement):
    appState, recordOwner, _ = tOwnedBoundary
    sOriginal = _fsPrepareInFlight()
    app = _fappBuildFakeHubApplication()
    app.state = appState
    app.state.iHubPort = 8123
    app.state.listLifespanStartup = []
    app.state.listLifespanShutdown = []
    import tempfile
    with tempfile.TemporaryDirectory(prefix="journalCtl", dir="/tmp") as sControl:
        monkeypatch.setattr(hostControlChannel, "_S_CONTROL_DIRECTORY", sControl)
        eventBoundary = threading.Event()
        eventReplaced = threading.Event()
        listWriterErrors = []
        dictWriter = {}
        dictCurrent = {"recordOwner": recordOwner}
        genericOriginalContext = operationJournal.fcontextHoldJournalSnapshot

        def fnReplaceOnOsThread():
            try:
                assert eventBoundary.wait(10)
                sCurrentOperation = sOriginal
                if sReplacement == "journal":
                    operationJournal.fnSettleOperation(S_NAME, sOriginal)
                    sCurrentOperation = _fsPrepareInFlight()
                    assert sCurrentOperation != sOriginal
                dictWriter["sOperationId"] = sCurrentOperation
                dictWriter["baCommitted"] = pathlib.Path(operationJournal.fsJournalPathFor(S_NAME)).read_bytes()
            except BaseException as errorCaught:
                listWriterErrors.append(errorCaught)
            finally:
                eventReplaced.set()

        @contextlib.contextmanager
        def contextAtCriticalBoundary(sName, sSnapshotSha256):
            eventBoundary.set()
            assert eventReplaced.wait(10)
            if sReplacement in ("owner", "generation"):
                recordCurrent = recordOwner
                if sReplacement == "owner":
                    recordCurrent = containerOwnership.OwnerRecord(
                        "lease-successor", recordOwner.fileHandleLock,
                        sContainerId="incarnation-successor-31",
                        sBrowserSessionId="session-successor", iOwnerGeneration=8)
                else:
                    recordCurrent.iOwnerGeneration = 8
                    recordCurrent.sLeaseId = "lease-successor"
                    recordCurrent.sBrowserSessionId = "session-successor"
                appState.dictContainerOwners[S_NAME] = recordCurrent
                appState.dictSessionOwner.clear()
                appState.dictSessionOwner["session-successor"] = S_NAME
                dictCurrent["recordOwner"] = recordCurrent
            with genericOriginalContext(sName, sSnapshotSha256) as bCurrent:
                assert bCurrent is (sReplacement != "journal")
                yield bCurrent

        monkeypatch.setattr(operationJournal, "fcontextHoldJournalSnapshot", contextAtCriticalBoundary)
        threadWriter = threading.Thread(target=fnReplaceOnOsThread)
        threadWriter.start()
        try:
            async def fdictRequestWhileDrainHeld():
                lockDrain = sessionLifecycle.flockContainerMutationForAppState(app.state, S_NAME)
                await lockDrain.acquire()
                try:
                    return await asyncio.wait_for(_fdictDriveOneRequest(app, {}, {
                        "sOperation": "force-abandon", "sContainerName": S_NAME,
                        "sExpectedOperationId": sOriginal}), timeout=8)
                finally:
                    lockDrain.release()
            dictReply = asyncio.run(fdictRequestWhileDrainHeld())
        finally:
            eventBoundary.set()
            threadWriter.join(15)
        assert not threadWriter.is_alive() and listWriterErrors == []
        assert dictReply["bAccepted"] is False
        assert recordOwner.poison is None
        recordCurrent = dictCurrent["recordOwner"]
        assert appState.dictContainerOwners[S_NAME] is recordCurrent
        assert recordCurrent.poison is None
        if sReplacement != "journal":
            assert recordCurrent.iOwnerGeneration == 8
            assert recordCurrent.sLeaseId == "lease-successor"
            assert recordCurrent.sBrowserSessionId == "session-successor"
            assert appState.dictSessionOwner == {"session-successor": S_NAME}
        assert pathlib.Path(operationJournal.fsJournalPathFor(S_NAME)).read_bytes() == dictWriter["baCommitted"]
        assert set(operationJournal.fdictReadJournalOutcome(S_NAME)["dictOperations"]) == {dictWriter["sOperationId"]}
        _fnRequireFlockHeld(recordCurrent)


@pytest.mark.falsification
def testSnapshotConsumeRefusesBusyMutexWithoutWaitingForItsOwner(tOwnedBoundary):
    """Kills: waiting on a wedged writer while consuming a snapshot."""
    _, recordOwner, _ = tOwnedBoundary
    _fsPrepareInFlight()
    _, sSnapshot = operationJournal.ftReadJournalSnapshot(S_NAME)
    eventHeld = threading.Event()
    eventRelease = threading.Event()

    def fnHoldMutex():
        with operationJournal._LOCK_JOURNAL_WRITE:
            eventHeld.set()
            eventRelease.wait(5)

    threadHolder = threading.Thread(target=fnHoldMutex)
    threadHolder.start()
    assert eventHeld.wait(5)
    try:
        fBefore = time.monotonic()
        with operationJournal.fcontextHoldJournalSnapshot(S_NAME, sSnapshot) as bCurrent:
            assert bCurrent is False
        assert time.monotonic() - fBefore < 1.0
    finally:
        eventRelease.set()
        threadHolder.join(6)
    assert not threadHolder.is_alive()
    _fnRequireFlockHeld(recordOwner)


@pytest.mark.falsification
def testCancelledJournalAwaitRetainsSubmittedThreadUntilItsActualEnd(tOwnedBoundary, tmp_path):
    """Kills: allowing requester cancellation to discard submitted journal work.

    Callee coordination proves ownership, not an installed native timeout.
    """
    _, recordOwner, _ = tOwnedBoundary
    eventEntered = threading.Event()
    eventRelease = threading.Event()
    pathEffect = tmp_path / "owned-thread-effect"

    def fnDoActualOwnedWrite():
        eventEntered.set()
        eventRelease.wait(10)
        pathEffect.write_bytes(b"the submitted worker really finished")

    async def fnRun():
        taskCaller = asyncio.create_task(journalRustBridge.fgenericAwaitJournalIo(fnDoActualOwnedWrite))
        assert await asyncio.to_thread(eventEntered.wait, 5)
        taskCaller.cancel()
        await asyncio.sleep(0.01)
        assert not taskCaller.done()
        assert not pathEffect.exists()
        eventRelease.set()
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(taskCaller, 5)
        assert pathEffect.read_bytes() == b"the submitted worker really finished"

    try:
        asyncio.run(fnRun())
    finally:
        eventRelease.set()
    _fnRequireFlockHeld(recordOwner)


def testRequesterCancellationAndShutdownDrainKeepRealSupervisorAndFlock(tOwnedBoundary, tmp_path):
    appState, recordOwner, dictLane = tOwnedBoundary
    eventWorker = threading.Event()
    eventRelease = threading.Event()
    pathEffect = tmp_path / "worker-after-request-cancellation"
    listSupervisors = []

    def fsWorker(supervisor):
        listSupervisors.append(supervisor)
        eventWorker.set()
        assert eventRelease.wait(15)
        pathEffect.write_bytes(b"real admitted worker output")
        return "settled-output"

    async def fnRun():
        taskRequest = asyncio.create_task(commitCarrier.fdictRunLockHeldMutation(
            appState, S_NAME, S_CONTAINER_ID, dictLane, "helper", "owned-effect", fsWorker))
        assert await asyncio.to_thread(eventWorker.wait, 10)
        assert len(listSupervisors) == 1
        supervisor = listSupervisors[0]
        taskRequest.cancel()
        with pytest.raises(asyncio.CancelledError):
            await taskRequest
        dictDrain = await commitCarrier.fdictDrainMutationSupervisors(appState, fTimeoutSeconds=0.01)
        assert dictDrain == {"setUndrainedNames": {S_NAME}}
        assert not supervisor.taskSupervisor.done()
        assert not supervisor.taskSupervisor.cancelled()
        _fnRequireFlockHeld(recordOwner)
        assert not pathEffect.exists()
        eventRelease.set()
        dictResult = await asyncio.wait_for(asyncio.shield(supervisor.taskSupervisor), 10)
        assert dictResult["bCommitted"] and dictResult["bJournalSettled"]
        assert dictResult["result"] == "settled-output"
        assert pathEffect.read_bytes() == b"real admitted worker output"
        assert not pathlib.Path(operationJournal.fsJournalPathFor(S_NAME)).exists()
        assert sessionLifecycle.flockContainerMutationForAppState(appState, S_NAME).locked() is False
        _fnRequireFlockHeld(recordOwner)

    try:
        asyncio.run(fnRun())
    finally:
        eventRelease.set()


def testQueuedJournalMutexWorkDoesNotBlockTheOwningEventLoop(tOwnedBoundary):
    _fsPrepareInFlight()
    eventHeld = threading.Event()
    eventRelease = threading.Event()

    def fnHoldMutex():
        with operationJournal._LOCK_JOURNAL_WRITE:
            eventHeld.set()
            eventRelease.wait(10)

    threadHolder = threading.Thread(target=fnHoldMutex)
    threadHolder.start()
    assert eventHeld.wait(5)

    async def fnRun():
        taskRead = asyncio.create_task(journalRustBridge.fgenericAwaitJournalIo(
            operationJournal.fdictReadJournalOutcome, S_NAME))
        # Snapshot acquisition, unlike a normal read, takes the real mutex.
        taskSnapshot = asyncio.create_task(journalRustBridge.fgenericAwaitJournalIo(
            operationJournal.ftReadJournalSnapshot, S_NAME))
        iTicks = 0
        fBefore = time.monotonic()
        while time.monotonic() - fBefore < 0.05:
            await asyncio.sleep(0.001)
            iTicks += 1
        assert iTicks >= 3 and not taskSnapshot.done()
        eventRelease.set()
        assert (await asyncio.wait_for(taskSnapshot, 10))[0]["sReadState"] == "valid"
        assert (await asyncio.wait_for(taskRead, 10))["sReadState"] == "valid"

    try:
        asyncio.run(fnRun())
    finally:
        eventRelease.set()
        threadHolder.join(11)
    assert not threadHolder.is_alive()

