"""Lifecycle publication with journal failures and real ownership locks.

The injected fault is an exception at the named journal API, not evidence
of a Rust helper, wire or HTTP failure. Journals, owner/lifecycle locks,
app state, result storage and production lifecycle commits remain real.
Docker outcomes use a declared adapter backed by owned files. One failed
launch test terminates a real owned child, not a Docker container.
"""

import asyncio
import fcntl
import json
import os
import signal
import subprocess
import sys
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

from vaibify.config import containerLock, journalRustBridge, mutationAdmission
from vaibify.config import operationJournal
from vaibify.docker import containerManager
from vaibify.gui import browserSession, commitCarrier, containerOwnership, sessionLifecycle
from vaibify.gui import startReservation, startResultStore


S_NAME = "lifecycleBoundary"
S_OPERATION_ID = "operation-original-23"
S_CREATED_ID = "created-container-47"
S_SUCCESSOR_ID = "successor-container-58"
S_OLD_SESSION = "session-original-32"
S_NEW_SESSION = "session-successor-63"
S_RESERVATION_ID = "4" * 32
S_NEW_RESERVATION_ID = "9" * 32
S_BACKEND_ERROR = "controlled journal-callee backend failure"
F_PHASE_COORDINATION_SECONDS = 90.0
F_PHASE_COMPLETION_SECONDS = 330.0


@pytest.fixture(name="dictLifecycle")
def fiterCreateLifecycleContext(tmp_path, monkeypatch):
    monkeypatch.setattr(operationJournal, "_S_JOURNAL_DIRECTORY", str(tmp_path / "journal"))
    monkeypatch.setattr(containerLock, "_S_LOCK_DIRECTORY", str(tmp_path / "locks"))
    monkeypatch.setattr(containerLock, "_S_LIFECYCLE_LOCK_DIRECTORY", str(tmp_path / "lifecycle"))
    dictBackend = journalRustBridge.fdictDescribeInstalledBackend()
    assert len(dictBackend["sSha256"]) == 64
    fileOwner = containerLock.ffileAcquireContainerLock(S_NAME, 0)
    recordOwner = containerOwnership.OwnerRecord(
        sLeaseId="lease-original-71", fileHandleLock=fileOwner,
        sContainerId="", sBrowserSessionId=S_OLD_SESSION,
        iOwnerGeneration=3,
    )
    recordTask = startReservation.StartTaskRecord("start-task-original-81", S_OPERATION_ID)
    reservation = startReservation.StartReservation(
        S_RESERVATION_ID, recordTask,
        identityOwnership=containerOwnership.fidentityRecordOwnership(
            recordOwner, containerOwnership.S_NO_PRIOR_OWNER,
        ),
    )
    recordOwner.reservation = reservation
    namespaceApp = SimpleNamespace(
        dictContainerOwners={S_NAME: recordOwner},
        dictSessionOwner={S_OLD_SESSION: S_NAME},
        dictSessionSockets={}, dictBrowserSessions={},
        dictStartResults=startResultStore.fdictCreateStartResultStore(),
        dictMutationSupervisors={}, dictDurableTaskRecords={},
        bMutationAdmissionsClosed=False,
    )
    startResultStore.fnOpenStartResult(namespaceApp, S_RESERVATION_ID, S_NAME, S_OLD_SESSION)
    try:
        yield {
            "namespaceApp": namespaceApp, "recordOwner": recordOwner,
            "reservation": reservation, "fileOwner": fileOwner,
            "pathJournal": Path(operationJournal.fsJournalPathFor(S_NAME)),
            "pathPhysical": tmp_path / "declared-container.json",
        }
    finally:
        if not fileOwner.closed:
            containerLock.fnReleaseContainerLock(fileOwner)


def _fnAssertOwnerFlockRetained(dictLifecycle, recordExpected):
    namespaceApp = dictLifecycle["namespaceApp"]
    assert namespaceApp.dictContainerOwners[S_NAME] is recordExpected
    assert recordExpected.fileHandleLock is dictLifecycle["fileOwner"]
    assert not recordExpected.fileHandleLock.closed
    if recordExpected is dictLifecycle["recordOwner"]:
        assert recordExpected.sLeaseId == "lease-original-71"
        assert recordExpected.iOwnerGeneration == 3
        assert recordExpected.sBrowserSessionId == S_OLD_SESSION
        assert namespaceApp.dictSessionOwner == {S_OLD_SESSION: S_NAME}
    with open(containerLock.fsLockPathFor(S_NAME), "r+b") as fileContender:
        with pytest.raises(BlockingIOError):
            fcntl.flock(fileContender, fcntl.LOCK_EX | fcntl.LOCK_NB)


def _fnSeedStartJournal(dictLifecycle, sState, iHolderPid=71):
    dictRecord = {
        "sState": sState, "sKind": "start", "sTarget": "create-start",
        "sPreparedIso": "2001-01-01T00:00:00+00:00",
    }
    if sState != "PREPARED":
        dictRecord.update({
            "sInFlightIso": "2001-01-01T00:00:01+00:00",
            "iHolderPid": iHolderPid, "sDockerContainerId": S_CREATED_ID,
            "sReservationLabel": S_RESERVATION_ID,
        })
    pathJournal = dictLifecycle["pathJournal"]
    pathJournal.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    pathJournal.write_bytes(json.dumps({
        "iSchemaVersion": 1, "sContainerName": S_NAME,
        "dictOperations": {S_OPERATION_ID: dictRecord},
    }, indent=2, sort_keys=True).encode("utf-8"))
    pathJournal.chmod(0o600)


def _frecordReplaceCurrentReservation(dictLifecycle):
    namespaceApp = dictLifecycle["namespaceApp"]
    recordSuccessor = containerOwnership.OwnerRecord(
        sLeaseId="lease-successor-92", fileHandleLock=dictLifecycle["fileOwner"],
        sContainerId=S_SUCCESSOR_ID, sBrowserSessionId=S_NEW_SESSION,
        iOwnerGeneration=4,
    )
    recordTask = startReservation.StartTaskRecord("start-task-successor-94", "operation-successor-95")
    recordSuccessor.reservation = startReservation.StartReservation(S_NEW_RESERVATION_ID, recordTask)
    namespaceApp.dictContainerOwners[S_NAME] = recordSuccessor
    namespaceApp.dictSessionOwner.clear()
    namespaceApp.dictSessionOwner[S_NEW_SESSION] = S_NAME
    startResultStore.fnOpenStartResult(namespaceApp, S_NEW_RESERVATION_ID, S_NAME, S_NEW_SESSION)
    return recordSuccessor


def _fnAssertFailedResultHasNoDeliveredAuthority(dictLifecycle):
    namespaceApp = dictLifecycle["namespaceApp"]
    recordResult = startResultStore.frecordStartResultById(namespaceApp, S_RESERVATION_ID)
    assert recordResult.sState == "FAILED"
    assert recordResult.bQuarantined is True
    assert recordResult.sContainerId == S_CREATED_ID
    assert recordResult.fSettledMonotonic > 0
    assert S_BACKEND_ERROR in recordResult.sSafeError
    iStatus, dictDelivered = startReservation._ftDeliverFailedResult(S_NAME, S_OLD_SESSION, recordResult)
    assert iStatus == 200
    assert set(dictDelivered) == {"sName", "sState", "sReservationId", "sError", "bQuarantined"}
    assert dictDelivered["sState"] == "FAILED"
    assert dictDelivered["bQuarantined"] is True
    assert not ({"sContainerId", "sLeaseId", "sAgentToken"} & set(dictDelivered))
    assert startReservation._ftDeliverFailedResult(S_NAME, "session-unrelated-96", recordResult)[0] == 403


def _fnAssertSuccessorReservationUnchanged(namespaceApp, recordSuccessor, reservationSuccessor):
    assert recordSuccessor.reservation is reservationSuccessor
    assert recordSuccessor.sLeaseId == "lease-successor-92"
    assert recordSuccessor.iOwnerGeneration == 4
    assert recordSuccessor.sBrowserSessionId == S_NEW_SESSION
    assert recordSuccessor.sContainerId == S_SUCCESSOR_ID
    assert namespaceApp.dictSessionOwner == {S_NEW_SESSION: S_NAME}
    recordResult = startResultStore.frecordStartResultById(namespaceApp, S_NEW_RESERVATION_ID)
    assert recordResult.sState == "PENDING"
    assert recordResult.fSettledMonotonic == 0
    assert recordResult.sSafeError == ""
    assert recordResult.bQuarantined is False


@pytest.mark.parametrize("bConclusive", [True, False])
@pytest.mark.parametrize("bReplaced", [False, True])
def testFailedStartJournalFaultPublishesFailureAndPreservesPhysicalUncertainty(
    dictLifecycle, monkeypatch, bConclusive, bReplaced,
):
    namespaceApp = dictLifecycle["namespaceApp"]
    reservation = dictLifecycle["reservation"]
    recordTask = reservation.recordStartTask
    pathJournal = dictLifecycle["pathJournal"]
    pathPhysical = dictLifecycle["pathPhysical"]
    pathPhysical.write_text(S_CREATED_ID, encoding="utf-8")
    recordTask.sCreatedContainerId = S_CREATED_ID
    processOwned = subprocess.Popen([sys.executable, "-I", "-S", "-c", "import time; time.sleep(60)"])
    recordTask.fnAdoptProcess(processOwned)
    listCalls = []
    errorBackend = operationJournal.OperationJournalBackendError(S_BACKEND_ERROR)
    try:
        assert processOwned.poll() is None
        _fnSeedStartJournal(dictLifecycle, "IN_FLIGHT", processOwned.pid)
        baJournalBefore = pathJournal.read_bytes()
        recordCurrent = _frecordReplaceCurrentReservation(dictLifecycle) if bReplaced else dictLifecycle["recordOwner"]
        reservationSuccessor = recordCurrent.reservation

        def fdictObserveDeclaredDockerCleanup(sReservationId, bProcessWasSignalled):
            assert sReservationId == S_RESERVATION_ID
            assert processOwned.poll() is not None
            assert bProcessWasSignalled is True
            listCalls.append("physical-cleanup-after-launch-exit")
            if bConclusive:
                pathPhysical.unlink()
            return {
                "bConclusive": bConclusive,
                "sDetail": "declared labelled container removed" if bConclusive else "declared labelled container remains unresolved",
            }

        def fnRaiseJournalBackendError(sName, sOperationId, **dictKeywords):
            assert sName == S_NAME and sOperationId == S_OPERATION_ID
            assert pathJournal.read_bytes() == baJournalBefore
            assert listCalls == ["physical-cleanup-after-launch-exit"]
            if bConclusive:
                assert dictKeywords == {}
            else:
                assert dictKeywords["sNote"] == "start settlement inconclusive: declared labelled container remains unresolved"
            listCalls.append("journal-callee-fault")
            raise errorBackend

        monkeypatch.setattr(containerManager, "fdictSettleReservationContainers", fdictObserveDeclaredDockerCleanup)
        monkeypatch.setattr(
            operationJournal,
            "fnSettleOperation" if bConclusive else "fnMarkOperationNeedsReconciliation",
            fnRaiseJournalBackendError,
        )
        assert asyncio.run(startReservation._fnSettleStartFailure(
            namespaceApp, S_NAME, reservation, RuntimeError("declared physical start failed"),
        )) is None
        assert processOwned.poll() is not None
        assert recordTask.bProcessWasSignalled is True
        assert recordTask.bCancelRequested is True
        assert recordTask.sCreatedContainerId == S_CREATED_ID
        assert pathPhysical.exists() is (not bConclusive)
        assert listCalls == ["physical-cleanup-after-launch-exit", "journal-callee-fault"]
        assert pathJournal.read_bytes() == baJournalBefore
        _fnAssertFailedResultHasNoDeliveredAuthority(dictLifecycle)
        recordResult = startResultStore.frecordStartResultById(namespaceApp, S_RESERVATION_ID)
        assert f"physical cleanup conclusive={bConclusive}" in recordResult.sSafeError
        assert "launch exited=True" in recordResult.sSafeError
        assert ("declared labelled container removed" if bConclusive else "declared labelled container remains unresolved") in recordResult.sSafeError
        if bReplaced:
            _fnAssertSuccessorReservationUnchanged(namespaceApp, recordCurrent, reservationSuccessor)
            assert dictLifecycle["recordOwner"].reservation is reservation
        else:
            assert recordCurrent.reservation is None
            assert recordCurrent.sContainerId == ""
        if bReplaced and bConclusive:
            assert recordCurrent.poison is None
        else:
            assert recordCurrent.poison.sGuardedOperationId == S_OPERATION_ID
            assert recordCurrent.poison.sContainerId == S_CREATED_ID
            assert recordCurrent.poison.sTaskHandleId == "start-task-original-81"
        _fnAssertOwnerFlockRetained(dictLifecycle, recordCurrent)
    finally:
        if processOwned.poll() is None:
            processOwned.kill()
        processOwned.wait(timeout=5)


@pytest.mark.falsification
@pytest.mark.parametrize("sJournal,bSuccessor,sExpectedReason", [
    ("clean", False, ""),
    ("missing", False, ""),
    ("poisoned-sibling", False, ""),
    ("malformed", False, "the operation journal is unreadable"),
    ("requires-upgrade", False, "the operation journal is unreadable"),
    ("quarantined", False, "this start's journal record already needs reconciliation"),
    ("malformed", True, "the operation journal is unreadable"),
    ("quarantined", True, "this start's journal record already needs reconciliation"),
])
def testFailedStartPreservesJournalQuarantineAfterConfirmedCleanup(
    dictLifecycle, monkeypatch, sJournal, bSuccessor, sExpectedReason,
):
    """Keep evidence from the exact journal operation despite a clean physical result.

    Kills: discard the failed start's quarantine reason during journal settlement.
    """
    namespaceApp = dictLifecycle["namespaceApp"]
    reservation = dictLifecycle["reservation"]
    pathJournal = dictLifecycle["pathJournal"]
    _fnSeedStartJournal(dictLifecycle, "IN_FLIGHT")
    sSibling = operationJournal.fsPrepareOperation(S_NAME, "exec", "unrelated operation")
    assert sSibling != S_OPERATION_ID
    if sJournal == "poisoned-sibling":
        operationJournal.fnMarkOperationNeedsReconciliation(S_NAME, sSibling, "unrelated note")
    if sJournal == "missing":
        operationJournal.fnSettleOperation(S_NAME, S_OPERATION_ID)
    if sJournal == "quarantined":
        operationJournal.fnMarkOperationNeedsReconciliation(S_NAME, S_OPERATION_ID, "original quarantine note")
    dictCleanJournal = json.loads(pathJournal.read_bytes())
    dictCleanJournal["dictOperations"].pop(S_OPERATION_ID, None)
    if sJournal == "malformed":
        pathJournal.write_bytes(b"{")
    elif sJournal == "requires-upgrade":
        pathJournal.write_bytes(b'{"iSchemaVersion":2,"dictOperations":{}}')
    baJournalBefore = pathJournal.read_bytes()
    recordCurrent = _frecordReplaceCurrentReservation(dictLifecycle) if bSuccessor else dictLifecycle["recordOwner"]
    reservationCurrent = recordCurrent.reservation
    listProbes = []

    def ftAnswerEmptyReservation(saCommand):
        assert saCommand == ["docker", "ps", "-a", "-q", "--filter", f"label=vaibify.reservation={S_RESERVATION_ID}"]
        listProbes.append(tuple(saCommand))
        return True, ""

    monkeypatch.setattr(containerManager, "_ftRunProbeCommand", ftAnswerEmptyReservation)
    asyncio.run(startReservation._fnSettleStartFailure(
        namespaceApp, S_NAME, reservation, startReservation.StartCancelledError("fixture cancelled"),
    ))
    assert len(listProbes) == 2
    recordResult = startResultStore.frecordStartResultById(namespaceApp, S_RESERVATION_ID)
    iStatus, dictDelivered = startReservation._ftDeliverFailedResult(S_NAME, S_OLD_SESSION, recordResult)
    assert iStatus == 200
    assert dictDelivered["sState"] == "FAILED"
    assert dictDelivered["bQuarantined"] is bool(sExpectedReason)
    assert not ({"sLeaseId", "sContainerId", "sAgentToken"} & dictDelivered.keys())
    if sExpectedReason:
        assert "physical cleanup was conclusive" in dictDelivered["sError"]
        assert sExpectedReason in dictDelivered["sError"]
        assert pathJournal.read_bytes() == baJournalBefore
        _fnAssertOwnerFlockRetained(dictLifecycle, recordCurrent)
    else:
        assert "vaibify reconcile" not in dictDelivered["sError"]
        assert S_NAME not in namespaceApp.dictContainerOwners
        assert dictLifecycle["fileOwner"].closed
        assert json.loads(pathJournal.read_bytes()) == dictCleanJournal
        if sJournal == "missing":
            assert pathJournal.read_bytes() == baJournalBefore
    if bSuccessor:
        assert recordCurrent.poison is None
        _fnAssertSuccessorReservationUnchanged(namespaceApp, recordCurrent, reservationCurrent)
    else:
        assert recordCurrent.reservation is None
        if sExpectedReason:
            assert recordCurrent.poison.sGuardedOperationId == S_OPERATION_ID
        else:
            assert recordCurrent.poison is None


@pytest.mark.falsification
def testFailedStartWaitsForTheSignalReportAfterTheOwnedChildExits(dictLifecycle, monkeypatch):
    """An exited child can still have a pending termination report.

    Kills: release the process lock before terminating and recording the signal.
    """
    namespaceApp = dictLifecycle["namespaceApp"]
    reservation = dictLifecycle["reservation"]
    recordTask = reservation.recordStartTask
    pathJournal = dictLifecycle["pathJournal"]
    sOperationId = operationJournal.fsPrepareOperation(S_NAME, "start", "create-start")
    assert sOperationId != S_RESERVATION_ID
    recordTask.sJournalOperationId = sOperationId
    operationJournal.fnPromoteOperationToInFlight(S_NAME, sOperationId, {
        "iHolderPid": os.getpid(), "sReservationLabel": S_RESERVATION_ID,
    })
    eventChildExited = threading.Event()
    eventPublishSignal = threading.Event()
    eventSecondAttempt = threading.Event()
    listLockContention = []
    listProbes = []
    lockInner = threading.Lock()
    ffdictTerminate = containerManager.fdictTerminateDockerProcess

    class ObservedTerminationLock:
        def __enter__(self):
            bAcquired = lockInner.acquire(blocking=False)
            listLockContention.append(not bAcquired)
            if len(listLockContention) == 2:
                eventSecondAttempt.set()
            if not bAcquired:
                assert lockInner.acquire(timeout=10.0)

        def __exit__(self, *args):
            lockInner.release()

    def fdictHoldSignalReport(processChild):
        assert processChild is processOwned
        dictOutcome = ffdictTerminate(processChild)
        assert dictOutcome["bExited"]
        if dictOutcome["bTerminated"]:
            dictRecord = json.loads(pathJournal.read_bytes())["dictOperations"][sOperationId]
            assert dictRecord["sState"] == "CANCEL_REQUESTED"
            eventChildExited.set()
            assert eventPublishSignal.wait(10.0)
        return dictOutcome

    def ftAnswerEmptyReservation(saCommand):
        assert saCommand == ["docker", "ps", "-a", "-q", "--filter", f"label=vaibify.reservation={S_RESERVATION_ID}"]
        listProbes.append(recordTask.bProcessWasSignalled)
        return True, ""

    async def fnSettleAfterChildExit():
        assert await asyncio.to_thread(eventChildExited.wait, 10.0)
        await startReservation._fnSettleStartFailure(
            namespaceApp, S_NAME, reservation, startReservation.StartCancelledError("fixture cancelled"),
        )

    async def ftCancelAndAllowSignalReport():
        taskFailure = asyncio.create_task(fnSettleAfterChildExit())
        namespaceApp.dictDurableTaskRecords[S_NAME] = SimpleNamespace(taskAsync=taskFailure)
        reservation.taskStart = taskFailure
        taskCancel = asyncio.create_task(startReservation.ftCancelStart(
            namespaceApp, S_NAME, S_OLD_SESSION, S_RESERVATION_ID,
        ))
        try:
            assert await asyncio.to_thread(eventSecondAttempt.wait, 10.0)
            assert processOwned.returncode == -signal.SIGTERM
            assert not recordTask.bProcessWasSignalled
            assert listLockContention == [False, True]
            assert not listProbes
        finally:
            eventPublishSignal.set()
            await asyncio.wait_for(asyncio.gather(taskFailure, taskCancel), 20.0)
        return taskCancel.result()

    monkeypatch.setattr(containerManager, "fdictTerminateDockerProcess", fdictHoldSignalReport)
    monkeypatch.setattr(containerManager, "_ftRunProbeCommand", ftAnswerEmptyReservation)
    monkeypatch.setattr(containerManager, "_F_SETTLEMENT_WINDOW_SECONDS", 0.0)
    with subprocess.Popen(
        [sys.executable, "-I", "-B", "-c", "import sys; sys.stdin.buffer.read()"],
        stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    ) as processOwned:
        recordTask.fnAdoptProcess(processOwned)
        recordTask.lockProcess = ObservedTerminationLock()
        try:
            iStatus, dictReply = asyncio.run(ftCancelAndAllowSignalReport())
        finally:
            eventPublishSignal.set()
            if processOwned.poll() is None:
                processOwned.kill()
            processOwned.wait(timeout=5)
    assert listProbes == [True]
    assert iStatus == 200
    assert dictReply["sReservationId"] == S_RESERVATION_ID
    assert dictReply["sState"] == "FAILED"
    assert dictReply["bQuarantined"] is True
    dictRecord = json.loads(pathJournal.read_bytes())["dictOperations"][sOperationId]
    assert dictRecord["sState"] == "NEEDS_RECONCILIATION"
    assert dictRecord["sReservationLabel"] == S_RESERVATION_ID
    assert dictRecord["iHolderPid"] == os.getpid()
    assert "the daemon may still create one" in dictRecord["sNote"]
    recordOwner = dictLifecycle["recordOwner"]
    assert recordOwner.reservation is None
    assert recordOwner.poison.sGuardedOperationId == sOperationId
    _fnAssertOwnerFlockRetained(dictLifecycle, recordOwner)


@pytest.mark.parametrize("bReplaced", [False, True])
def testConfirmedStartJournalFaultKeepsRunningFactsWithoutCleanupOrRetry(
    dictLifecycle, monkeypatch, bReplaced,
):
    namespaceApp = dictLifecycle["namespaceApp"]
    reservation = dictLifecycle["reservation"]
    pathJournal = dictLifecycle["pathJournal"]
    pathPhysical = dictLifecycle["pathPhysical"]
    _fnSeedStartJournal(dictLifecycle, "PREPARED")
    configProject = SimpleNamespace(sProjectName=S_NAME, bNeverSleep=False)
    listCalls = []
    listJournalBefore = []
    listCurrentOwners = []
    errorBackend = operationJournal.OperationJournalBackendError(S_BACKEND_ERROR)

    def fdictObserveAbsentContainer(sName):
        assert sName == S_NAME
        assert not pathPhysical.exists()
        return {"bExists": False, "bRunning": False, "sStatus": "absent"}

    def fsCreateDeclaredContainer(config, sReservationId, fnRegisterProcess=None):
        assert config is configProject and sReservationId == S_RESERVATION_ID
        assert listCalls == []
        pathPhysical.write_text("created:" + S_CREATED_ID, encoding="utf-8")
        listCalls.append("create")
        return S_CREATED_ID

    def fnStartDeclaredContainer(sContainerId, fnRegisterProcess=None):
        assert sContainerId == S_CREATED_ID
        assert pathPhysical.read_text(encoding="utf-8") == "created:" + S_CREATED_ID
        dictRecorded = json.loads(pathJournal.read_bytes())["dictOperations"][S_OPERATION_ID]
        assert dictRecorded["sState"] == "IN_FLIGHT"
        assert dictRecorded["sDockerContainerId"] == S_CREATED_ID
        pathPhysical.write_text("running:" + S_CREATED_ID, encoding="utf-8")
        listCalls.append("start")

    def fdictObservePresence(sName):
        assert sName == S_NAME
        listCalls.append("presence-confirmation")
        return {"bAnswered": True, "bExists": pathPhysical.exists()}

    def fbObserveRunning(sContainerId):
        assert sContainerId == S_CREATED_ID
        listCalls.append("running-confirmation")
        return pathPhysical.read_text(encoding="utf-8") == "running:" + S_CREATED_ID

    def fnRefuseUnexpectedCleanup(*args, **kwargs):
        pytest.fail("journal settlement failure must not clean up, stop or retry the confirmed start")

    def fnRaiseSettlementError(sName, sOperationId):
        assert sName == S_NAME and sOperationId == S_OPERATION_ID
        assert listCalls == ["create", "start", "presence-confirmation", "running-confirmation"]
        assert pathPhysical.read_text(encoding="utf-8") == "running:" + S_CREATED_ID
        listJournalBefore.append(pathJournal.read_bytes())
        listCalls.append("journal-callee-fault")
        raise errorBackend

    monkeypatch.setattr(containerManager, "fdictGetContainerStatus", fdictObserveAbsentContainer)
    monkeypatch.setattr(containerManager, "fsCreateContainerForReservation", fsCreateDeclaredContainer)
    monkeypatch.setattr(containerManager, "fnStartCreatedContainer", fnStartDeclaredContainer)
    monkeypatch.setattr(containerManager, "fdictProbeContainerPresence", fdictObservePresence)
    monkeypatch.setattr(containerManager, "fbContainerIsRunning", fbObserveRunning)
    monkeypatch.setattr(containerManager, "fdictSettleReservationContainers", fnRefuseUnexpectedCleanup)
    monkeypatch.setattr(containerManager, "fnStopContainer", fnRefuseUnexpectedCleanup)
    monkeypatch.setattr(containerManager, "fnRemoveStopped", fnRefuseUnexpectedCleanup)
    monkeypatch.setattr(operationJournal, "fnSettleOperation", fnRaiseSettlementError)

    async def fnCompleteConfirmedStart():
        sContainerId = await asyncio.to_thread(startReservation._fsExecuteReservedStart, S_NAME, reservation, configProject)
        assert sContainerId == S_CREATED_ID
        recordCurrent = _frecordReplaceCurrentReservation(dictLifecycle) if bReplaced else dictLifecycle["recordOwner"]
        listCurrentOwners.append((recordCurrent, recordCurrent.reservation))
        await startReservation._fnSettleStartSuccess(namespaceApp, S_NAME, reservation, sContainerId, configProject)

    assert asyncio.run(fnCompleteConfirmedStart()) is None
    assert listCalls == ["create", "start", "presence-confirmation", "running-confirmation", "journal-callee-fault"]
    assert len(listJournalBefore) == 1
    assert pathJournal.read_bytes() == listJournalBefore[0]
    assert pathPhysical.read_text(encoding="utf-8") == "running:" + S_CREATED_ID
    assert reservation.recordStartTask.sCreatedContainerId == S_CREATED_ID
    assert reservation.recordStartTask.bProcessWasSignalled is False
    assert reservation.recordStartTask.bCancelRequested is False
    _fnAssertFailedResultHasNoDeliveredAuthority(dictLifecycle)
    recordResult = startResultStore.frecordStartResultById(namespaceApp, S_RESERVATION_ID)
    assert "creation/start returned and running confirmation completed" in recordResult.sSafeError
    recordCurrent, reservationSuccessor = listCurrentOwners[0]
    if bReplaced:
        _fnAssertSuccessorReservationUnchanged(namespaceApp, recordCurrent, reservationSuccessor)
        assert recordCurrent.poison is None
        assert dictLifecycle["recordOwner"].reservation is reservation
    else:
        assert recordCurrent.sContainerId == S_CREATED_ID
        assert recordCurrent.reservation is None
        assert recordCurrent.poison.sContainerId == S_CREATED_ID
        assert recordCurrent.poison.sGuardedOperationId == S_OPERATION_ID
    _fnAssertOwnerFlockRetained(dictLifecycle, recordCurrent)


def testCompletedWorkerJournalFaultRetainsCommittedResultAndRethrowsTypedError(dictLifecycle, monkeypatch, tmp_path):
    namespaceApp = dictLifecycle["namespaceApp"]
    namespaceApp.dictStartResults.clear()
    dictLifecycle["recordOwner"].reservation = None
    dictLifecycle["recordOwner"].sContainerId = S_CREATED_ID
    dictLane = {
        "sLane": "browser", "sContainerName": S_NAME, "iOwnerGeneration": 3,
        "sBrowserSessionId": S_OLD_SESSION, "sLeaseId": "lease-original-71",
    }
    pathEffect = tmp_path / "committed-effect.bin"
    pathJournal = dictLifecycle["pathJournal"]
    listSupervisors = []
    listJournalBefore = []
    dictExpectedResult = {"sOutcome": "owned effect committed", "iBytes": 6}
    errorBackend = operationJournal.OperationJournalBackendError(S_BACKEND_ERROR)

    def fdictWriteOwnedEffect(supervisor):
        mutationAdmission.fnAssertContainerCommandAdmitted(S_CREATED_ID, "owned-effect")
        listSupervisors.append(supervisor)
        pathEffect.write_bytes(b"effect")
        return dictExpectedResult

    def fnRaiseSettlementError(sName, sOperationId):
        assert sName == S_NAME
        assert len(listSupervisors) == 1
        assert listSupervisors[0].sOperationId == sOperationId
        assert pathEffect.read_bytes() == b"effect"
        listJournalBefore.append(pathJournal.read_bytes())
        assert json.loads(listJournalBefore[0])["dictOperations"][sOperationId]["sState"] == "IN_FLIGHT"
        raise errorBackend

    monkeypatch.setattr(operationJournal, "fnSettleOperation", fnRaiseSettlementError)
    with pytest.raises(operationJournal.OperationJournalBackendError) as errorCaptured:
        asyncio.run(commitCarrier.fdictRunLockHeldMutation(
            namespaceApp, S_NAME, S_CREATED_ID, dictLane,
            "helper", "owned-effect", fdictWriteOwnedEffect,
        ))
    assert errorCaptured.value is errorBackend
    assert pathEffect.read_bytes() == b"effect"
    assert len(listSupervisors) == 1 and len(listJournalBefore) == 1
    supervisor = listSupervisors[0]
    assert supervisor.dictOutcome == {
        "bCommitted": True, "bCancelRequested": False,
        "sOperationId": supervisor.sOperationId,
        "bJournalSettled": False, "result": dictExpectedResult,
        "sError": S_BACKEND_ERROR,
    }
    assert supervisor.dictOutcome["result"] is dictExpectedResult
    assert pathJournal.read_bytes() == listJournalBefore[0]
    assert not sessionLifecycle.flockContainerMutationForAppState(namespaceApp, S_NAME).locked()
    _fnAssertOwnerFlockRetained(dictLifecycle, dictLifecycle["recordOwner"])


@pytest.mark.falsification
def testTransferRechecksOwnerAfterActualJournalReadBeforeSessionMint(dictLifecycle, monkeypatch):
    """Kills: skipping the post-journal-read pre-mint transfer revalidation."""
    namespaceApp = dictLifecycle["namespaceApp"]
    pathJournal = dictLifecycle["pathJournal"]
    recordOwner = dictLifecycle["recordOwner"]
    recordOwner.reservation = None
    recordOwner.sContainerId = S_CREATED_ID
    recordOwner.iOwnerGeneration = 7
    namespaceApp.dictStartResults.clear()
    dictStore = browserSession.fdictCreateBrowserSessionStore()
    namespaceApp.dictBrowserSessions = dictStore
    sBootstrap = browserSession.fsMintBootstrapCapability(dictStore)
    sOldSession, sOldCredential = browserSession.ftRedeemCapability(dictStore, sBootstrap)
    sBootstrapSuccessor = browserSession.fsMintBootstrapCapability(dictStore)
    sNewSession, sNewCredential = browserSession.ftRedeemCapability(dictStore, sBootstrapSuccessor)
    recordOwner.sBrowserSessionId = sOldSession
    recordOwner.sLeaseId = "lease-before-suspension-71"
    namespaceApp.dictSessionOwner = {sOldSession: S_NAME}
    sCapability = browserSession.fsMintTransferCapability(dictStore, S_NAME, 7)
    setCredentialsBefore = set(dictStore["dictSessionsByCredential"])
    eventReadCompleted = threading.Event()
    eventReturnRead = threading.Event()
    listMintCalls = []
    fdictOriginalRead = operationJournal.fdictReadJournalOutcome
    ftOriginalMint = browserSession.ftMintDetachedSessionRecord

    def fdictSuspendAfterRealRead(sName):
        assert sName == S_NAME
        dictOutcome = fdictOriginalRead(sName)
        assert dictOutcome["sReadState"] == "absent"
        eventReadCompleted.set()
        assert eventReturnRead.wait(F_PHASE_COORDINATION_SECONDS)
        return dictOutcome

    def ftObserveActualSessionMint(dictSessions):
        listMintCalls.append("actual detached session mint")
        return ftOriginalMint(dictSessions)

    monkeypatch.setattr(operationJournal, "fdictReadJournalOutcome", fdictSuspendAfterRealRead)
    monkeypatch.setattr(browserSession, "ftMintDetachedSessionRecord", ftObserveActualSessionMint)

    async def fnRotateFixtureIdentityAtJournalSuspension():
        taskTransfer = asyncio.create_task(sessionLifecycle.ftTransferOwnership(namespaceApp, sCapability))
        try:
            assert await asyncio.to_thread(eventReadCompleted.wait, F_PHASE_COORDINATION_SECONDS)
            assert sessionLifecycle.flockContainerMutationForAppState(namespaceApp, S_NAME).locked()
            assert not pathJournal.exists()
            # Deliberate fixture authority injection, not a lock-taking transfer.
            recordOwner.iOwnerGeneration = 8
            recordOwner.sBrowserSessionId = sNewSession
            recordOwner.sLeaseId = "lease-successor-after-suspension-92"
            namespaceApp.dictSessionOwner = {sNewSession: S_NAME}
            eventReturnRead.set()
            sOutcome, dictPayload = await asyncio.wait_for(asyncio.shield(taskTransfer), F_PHASE_COMPLETION_SECONDS)
            assert sOutcome == "staleGeneration"
            assert set(dictPayload) == {"sMessage"}
            assert listMintCalls == []
            assert not sessionLifecycle.flockContainerMutationForAppState(namespaceApp, S_NAME).locked()
        finally:
            eventReturnRead.set()
            if not taskTransfer.done():
                await asyncio.wait_for(asyncio.shield(taskTransfer), F_PHASE_COMPLETION_SECONDS)

    asyncio.run(fnRotateFixtureIdentityAtJournalSuspension())
    assert namespaceApp.dictContainerOwners[S_NAME] is recordOwner
    assert recordOwner.iOwnerGeneration == 8
    assert recordOwner.sBrowserSessionId == sNewSession
    assert recordOwner.sLeaseId == "lease-successor-after-suspension-92"
    assert recordOwner.sContainerId == S_CREATED_ID
    assert namespaceApp.dictSessionOwner == {sNewSession: S_NAME}
    assert set(dictStore["dictSessionsByCredential"]) == setCredentialsBefore
    assert browserSession.fbValidateCredential(dictStore, sOldCredential)
    assert browserSession.fbValidateCredential(dictStore, sNewCredential)
    recordCapability = dictStore["dictCapabilities"][sCapability]
    assert recordCapability.sState == "EXPIRED"
    assert recordCapability.sIssuedSessionId == ""
    assert recordCapability.sIssuedCredential == ""
    assert recordCapability.sIssuedLease == ""
    assert recordCapability.iIssuedOwnerGeneration == 0
    assert not pathJournal.exists()
    assert not dictLifecycle["fileOwner"].closed
    with open(containerLock.fsLockPathFor(S_NAME), "r+b") as fileContender:
        with pytest.raises(BlockingIOError):
            fcntl.flock(fileContender, fcntl.LOCK_EX | fcntl.LOCK_NB)


@pytest.mark.falsification
@pytest.mark.parametrize("sReplacement", ["reservation", "owner"])
def testFailedStartRechecksIdentityDuringJournalPreparationSuspension(dictLifecycle, monkeypatch, sReplacement):
    """Kills: treating a successor reservation as the failed start reservation."""
    namespaceApp = dictLifecycle["namespaceApp"]
    reservation = dictLifecycle["reservation"]
    reservation.recordStartTask.sCreatedContainerId = S_CREATED_ID
    pathJournal = dictLifecycle["pathJournal"]
    pathPhysical = dictLifecycle["pathPhysical"]
    pathPhysical.write_text(S_CREATED_ID, encoding="utf-8")
    _fnSeedStartJournal(dictLifecycle, "IN_FLIGHT")
    baBefore = pathJournal.read_bytes()
    eventJournalRead = threading.Event()
    eventReturnJournal = threading.Event()
    listCurrent = []
    listJournalCalls = []
    errorBackend = operationJournal.OperationJournalBackendError(S_BACKEND_ERROR)
    fdictOriginalRead = operationJournal.fdictReadJournalOutcome

    def fdictObserveDeclaredCleanCreation(sReservationId, bProcessWasSignalled):
        assert sReservationId == S_RESERVATION_ID
        assert bProcessWasSignalled is False
        pathPhysical.unlink()
        return {"bConclusive": True, "sDetail": "declared clean old creation"}

    def fnSuspendJournalCalleeThenRaise(sName, sOperationId):
        assert sName == S_NAME and sOperationId == S_OPERATION_ID
        dictOutcome = fdictOriginalRead(sName)
        assert dictOutcome["sReadState"] == "valid"
        assert set(dictOutcome["dictOperations"]) == {S_OPERATION_ID}
        listJournalCalls.append(sOperationId)
        eventJournalRead.set()
        assert eventReturnJournal.wait(F_PHASE_COORDINATION_SECONDS)
        raise errorBackend

    monkeypatch.setattr(containerManager, "fdictSettleReservationContainers", fdictObserveDeclaredCleanCreation)
    monkeypatch.setattr(operationJournal, "fnSettleOperation", fnSuspendJournalCalleeThenRaise)

    async def fnReplaceFixtureAtJournalPreparation():
        taskFailure = asyncio.create_task(startReservation._fnSettleStartFailure(
            namespaceApp, S_NAME, reservation, RuntimeError("declared old creation failed"),
        ))
        try:
            assert await asyncio.to_thread(eventJournalRead.wait, F_PHASE_COORDINATION_SECONDS)
            assert sessionLifecycle.flockContainerMutationForAppState(namespaceApp, S_NAME).locked()
            assert sessionLifecycle._flockObtainSessionCardinality(
                sessionLifecycle._fdictLockStoreForAppState(namespaceApp),
            ).locked()
            assert pathJournal.read_bytes() == baBefore
            assert not pathPhysical.exists()
            # Deliberate fixture identity injection while both locks are held.
            if sReplacement == "owner":
                recordCurrent = _frecordReplaceCurrentReservation(dictLifecycle)
            else:
                recordCurrent = dictLifecycle["recordOwner"]
                recordCurrent.reservation = startReservation.StartReservation(
                    S_NEW_RESERVATION_ID,
                    startReservation.StartTaskRecord("start-task-later-97", "operation-later-98"),
                )
                startResultStore.fnOpenStartResult(namespaceApp, S_NEW_RESERVATION_ID, S_NAME, S_OLD_SESSION)
            listCurrent.append((recordCurrent, recordCurrent.reservation))
            eventReturnJournal.set()
            assert await asyncio.wait_for(asyncio.shield(taskFailure), F_PHASE_COMPLETION_SECONDS) is None
        finally:
            eventReturnJournal.set()
            if not taskFailure.done():
                await asyncio.wait_for(asyncio.shield(taskFailure), F_PHASE_COMPLETION_SECONDS)

    asyncio.run(fnReplaceFixtureAtJournalPreparation())
    recordCurrent, reservationCurrent = listCurrent[0]
    assert listJournalCalls == [S_OPERATION_ID]
    assert pathJournal.read_bytes() == baBefore
    assert recordCurrent.reservation is reservationCurrent
    assert recordCurrent.poison is None
    assert reservation.recordStartTask.sCreatedContainerId == S_CREATED_ID
    _fnAssertFailedResultHasNoDeliveredAuthority(dictLifecycle)
    recordLaterResult = startResultStore.frecordStartResultById(namespaceApp, S_NEW_RESERVATION_ID)
    assert recordLaterResult.sState == "PENDING"
    assert recordLaterResult.fSettledMonotonic == 0
    assert recordLaterResult.sSafeError == ""
    if sReplacement == "owner":
        _fnAssertSuccessorReservationUnchanged(namespaceApp, recordCurrent, reservationCurrent)
    else:
        assert recordCurrent is dictLifecycle["recordOwner"]
        assert recordCurrent.sContainerId == ""
        assert recordLaterResult.sInitiatingSessionId == S_OLD_SESSION
    _fnAssertOwnerFlockRetained(dictLifecycle, recordCurrent)


@pytest.mark.falsification
@pytest.mark.parametrize("sPhase", ["prepare", "settle"])
def testPublicRequesterCancellationPreservesSupervisorAtJournalPhase(dictLifecycle, monkeypatch, tmp_path, sPhase):
    """Kills: forwarding requester cancellation into its journal-phase supervisor."""
    namespaceApp = dictLifecycle["namespaceApp"]
    namespaceApp.dictStartResults.clear()
    dictLifecycle["recordOwner"].reservation = None
    dictLifecycle["recordOwner"].sContainerId = S_CREATED_ID
    pathJournal = dictLifecycle["pathJournal"]
    pathEffect = tmp_path / "phase-owned-effect.bin"
    eventPhaseEntered = threading.Event()
    eventReturnPhase = threading.Event()
    listPhaseIds = []
    listWorkers = []
    dictExpectedResult = {"sOutcome": "phase effect committed", "iBytes": 6}
    dictLane = {
        "sLane": "browser", "sContainerName": S_NAME, "iOwnerGeneration": 3,
        "sBrowserSessionId": S_OLD_SESSION, "sLeaseId": "lease-original-71",
    }
    fsOriginalPrepare = operationJournal.fsPrepareOperation
    fnOriginalSettle = operationJournal.fnSettleOperation

    def fsSuspendAfterActualPrepare(sName, sKind, sTarget):
        sOperationId = fsOriginalPrepare(sName, sKind, sTarget)
        listPhaseIds.append(sOperationId)
        eventPhaseEntered.set()
        assert eventReturnPhase.wait(F_PHASE_COORDINATION_SECONDS)
        return sOperationId

    def fnSuspendBeforeActualSettle(sName, sOperationId):
        assert pathEffect.read_bytes() == b"effect"
        listPhaseIds.append(sOperationId)
        eventPhaseEntered.set()
        assert eventReturnPhase.wait(F_PHASE_COORDINATION_SECONDS)
        fnOriginalSettle(sName, sOperationId)

    def fdictWritePhaseEffect(supervisor):
        mutationAdmission.fnAssertContainerCommandAdmitted(S_CREATED_ID, "phase-effect")
        listWorkers.append(supervisor.sOperationId)
        pathEffect.write_bytes(b"effect")
        return dictExpectedResult

    if sPhase == "prepare":
        monkeypatch.setattr(operationJournal, "fsPrepareOperation", fsSuspendAfterActualPrepare)
    else:
        monkeypatch.setattr(operationJournal, "fnSettleOperation", fnSuspendBeforeActualSettle)

    async def fnCancelOnlyPublicRequester():
        taskRequester = asyncio.create_task(commitCarrier.fdictRunLockHeldMutation(
            namespaceApp, S_NAME, S_CREATED_ID, dictLane,
            "helper", "phase-effect", fdictWritePhaseEffect,
        ))
        try:
            assert await asyncio.to_thread(eventPhaseEntered.wait, F_PHASE_COORDINATION_SECONDS)
            assert len(namespaceApp.dictMutationSupervisors) == 1
            supervisor = next(iter(namespaceApp.dictMutationSupervisors.values()))
            assert supervisor.taskSupervisor is not taskRequester
            taskRequester.cancel()
            setCompleted, _ = await asyncio.wait({taskRequester}, timeout=5)
            assert taskRequester in setCompleted, "request cancellation stayed attached to pending journal work"
            with pytest.raises(asyncio.CancelledError):
                await taskRequester
            assert taskRequester.cancelled()
            assert not supervisor.taskSupervisor.cancelled()
            assert not supervisor.taskSupervisor.done()
            assert sessionLifecycle.flockContainerMutationForAppState(namespaceApp, S_NAME).locked()
            _fnAssertOwnerFlockRetained(dictLifecycle, dictLifecycle["recordOwner"])
            assert len(listPhaseIds) == 1
            dictOperations = json.loads(pathJournal.read_bytes())["dictOperations"]
            assert set(dictOperations) == {listPhaseIds[0]}
            if sPhase == "prepare":
                assert supervisor.sOperationId == ""
                assert supervisor.dictOutcome == {}
                assert dictOperations[listPhaseIds[0]]["sState"] == "PREPARED"
                assert not pathEffect.exists()
                assert listWorkers == []
            else:
                assert supervisor.sOperationId == listPhaseIds[0]
                assert dictOperations[listPhaseIds[0]]["sState"] == "IN_FLIGHT"
                assert pathEffect.read_bytes() == b"effect"
                assert supervisor.dictOutcome == {
                    "bCommitted": True, "bCancelRequested": False,
                    "sOperationId": listPhaseIds[0], "bJournalSettled": False,
                    "result": dictExpectedResult,
                }
            assert await commitCarrier.fdictDrainMutationSupervisors(namespaceApp, fTimeoutSeconds=0.01) == {
                "setUndrainedNames": {S_NAME},
            }
            assert not supervisor.taskSupervisor.cancelled()
            assert not supervisor.taskSupervisor.done()
            assert sessionLifecycle.flockContainerMutationForAppState(namespaceApp, S_NAME).locked()
            assert commitCarrier.fsetNamesWithLiveMutationWork(namespaceApp) == {S_NAME}
            eventReturnPhase.set()
            dictOutcome = await asyncio.wait_for(asyncio.shield(supervisor.taskSupervisor), F_PHASE_COMPLETION_SECONDS)
            assert dictOutcome == {
                "bCommitted": True, "bCancelRequested": False,
                "sOperationId": listPhaseIds[0], "bJournalSettled": True,
                "result": dictExpectedResult,
            }
            assert listWorkers == [listPhaseIds[0]]
            assert pathEffect.read_bytes() == b"effect"
            assert not pathJournal.exists()
            assert not sessionLifecycle.flockContainerMutationForAppState(namespaceApp, S_NAME).locked()
            assert not supervisor.taskSupervisor.cancelled()
            assert commitCarrier.fsetNamesWithLiveMutationWork(namespaceApp) == set()
            _fnAssertOwnerFlockRetained(dictLifecycle, dictLifecycle["recordOwner"])
        finally:
            eventReturnPhase.set()
            for supervisorRemaining in list(namespaceApp.dictMutationSupervisors.values()):
                if supervisorRemaining.taskSupervisor is not None and not supervisorRemaining.taskSupervisor.done():
                    try:
                        await asyncio.wait_for(asyncio.shield(supervisorRemaining.taskSupervisor), F_PHASE_COMPLETION_SECONDS)
                    except asyncio.CancelledError:
                        pass
            if not taskRequester.done():
                try:
                    await asyncio.wait_for(asyncio.shield(taskRequester), F_PHASE_COMPLETION_SECONDS)
                except asyncio.CancelledError:
                    pass

    asyncio.run(fnCancelOnlyPublicRequester())


@pytest.mark.falsification
def testStartCancelKeepsCapturedReservationAfterJournalAwait(dictLifecycle, monkeypatch):
    """Kills: re-reading the successor task after the cancellation journal await.

    Only the cancel transition runs; no durable start settler or Docker daemon
    is represented. Both launch handles are real owned child processes.
    """
    namespaceApp = dictLifecycle["namespaceApp"]
    reservation = dictLifecycle["reservation"]
    recordTask = reservation.recordStartTask
    pathJournal = dictLifecycle["pathJournal"]
    processOriginal = None
    processSuccessor = None
    eventJournalReturned = threading.Event()
    eventReleaseJournal = threading.Event()
    dictObserved = {}
    fnOriginalCancel = operationJournal.fnRequestOperationCancel
    try:
        processOriginal = subprocess.Popen([sys.executable, "-I", "-S", "-c", "import time; time.sleep(600)"])
        processSuccessor = subprocess.Popen([sys.executable, "-I", "-S", "-c", "import time; time.sleep(600)"])
        recordTask.fnAdoptProcess(processOriginal)
        _fnSeedStartJournal(dictLifecycle, "IN_FLIGHT", processOriginal.pid)
        dictExpected = json.loads(pathJournal.read_bytes())
        dictExpected["dictOperations"]["operation-successor-95"] = {
            "sState": "IN_FLIGHT", "sKind": "start", "sTarget": "successor-create-start",
            "sPreparedIso": "2001-01-01T00:00:02+00:00",
            "sInFlightIso": "2001-01-01T00:00:03+00:00",
            "iHolderPid": processSuccessor.pid, "sDockerContainerId": S_SUCCESSOR_ID,
            "sReservationLabel": S_NEW_RESERVATION_ID,
        }
        pathJournal.write_bytes(json.dumps(dictExpected, indent=2, sort_keys=True).encode("utf-8"))
        dictExpected["dictOperations"][S_OPERATION_ID]["sState"] = "CANCEL_REQUESTED"

        def fnSuspendAfterActualCancel(sName, sOperationId):
            assert sName == S_NAME and sOperationId == S_OPERATION_ID
            fnOriginalCancel(sName, sOperationId)
            assert json.loads(pathJournal.read_bytes()) == dictExpected
            dictObserved["baCommitted"] = pathJournal.read_bytes()
            eventJournalReturned.set()
            assert eventReleaseJournal.wait(F_PHASE_COORDINATION_SECONDS)

        monkeypatch.setattr(operationJournal, "fnRequestOperationCancel", fnSuspendAfterActualCancel)

        async def fnReplaceFixtureAtCancelJournalAwait():
            taskCancel = asyncio.create_task(startReservation.ftCancelStart(
                namespaceApp, S_NAME, S_OLD_SESSION, S_RESERVATION_ID,
            ))
            try:
                assert await asyncio.to_thread(eventJournalReturned.wait, F_PHASE_COORDINATION_SECONDS)
                assert sessionLifecycle.flockContainerMutationForAppState(namespaceApp, S_NAME).locked()
                assert processOriginal.poll() is None and processSuccessor.poll() is None
                assert recordTask.bCancelRequested is True
                recordCurrent = _frecordReplaceCurrentReservation(dictLifecycle)
                reservationCurrent = recordCurrent.reservation
                reservationCurrent.recordStartTask.fnAdoptProcess(processSuccessor)
                dictObserved["recordCurrent"] = recordCurrent
                dictObserved["reservationCurrent"] = reservationCurrent
                eventReleaseJournal.set()
                iStatus, dictReply = await asyncio.wait_for(asyncio.shield(taskCancel), F_PHASE_COMPLETION_SECONDS)
                assert iStatus == 200
                assert dictReply["sReservationId"] == S_RESERVATION_ID
                assert dictReply["sState"] == "PENDING"
            finally:
                eventReleaseJournal.set()
                if not taskCancel.done():
                    await asyncio.wait_for(asyncio.shield(taskCancel), F_PHASE_COMPLETION_SECONDS)

        asyncio.run(fnReplaceFixtureAtCancelJournalAwait())
        recordCurrent = dictObserved["recordCurrent"]
        reservationCurrent = dictObserved["reservationCurrent"]
        assert processOriginal.poll() is not None
        assert recordTask.bProcessWasSignalled is True
        assert processSuccessor.poll() is None
        assert reservationCurrent.recordStartTask.bCancelRequested is False
        assert reservationCurrent.recordStartTask.bProcessWasSignalled is False
        assert pathJournal.read_bytes() == dictObserved["baCommitted"]
        assert json.loads(pathJournal.read_bytes()) == dictExpected
        assert dictLifecycle["recordOwner"].reservation is reservation
        assert dictLifecycle["recordOwner"].poison is None and recordCurrent.poison is None
        _fnAssertSuccessorReservationUnchanged(namespaceApp, recordCurrent, reservationCurrent)
        _fnAssertOwnerFlockRetained(dictLifecycle, recordCurrent)
    finally:
        eventReleaseJournal.set()
        for processChild in (processOriginal, processSuccessor):
            if processChild is not None:
                if processChild.poll() is None:
                    processChild.kill()
                processChild.wait(timeout=5)
