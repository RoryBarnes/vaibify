"""Owned-file witnesses for the production journal decision callers.

Every journal decision and Python commit uses the installed Rust backend.
Only named Docker, launch and process observations are controlled below;
these tests make no live Docker or process-containment claim. Expected
states and bytes follow the frozen journal contract, not backend replies.
"""

import asyncio
import copy
import fcntl
import json
import os
import stat
from pathlib import Path
from types import SimpleNamespace

import pytest

from vaibify.config import containerLock, journalRustBridge, mutationAdmission
from vaibify.config import operationJournal
from vaibify.docker import containerLifecycleRepair, containerManager
from vaibify.gui import commitCarrier, containerOwnership, hostControlChannel
from vaibify.gui import startReservation, terminalContainment


S_NAME = "journalBoundary"
S_CONTAINER_ID = "container-incarnation-47"
S_CREATED_ID = "container-created-83"
S_EXEC_ID = "exec-selected-63"
S_ALPHA = "alpha-operation"
S_BETA = "beta-operation"
S_IMAGE_IDENTITY = "sha256:" + "d" * 64
S_PREPARED_ISO = "2001-01-01T00:00:00+00:00"


def _fdictCreateLiteralRecord(sState="IN_FLIGHT", sKind="terminal"):
    dictRecord = {
        "sState": sState, "sKind": sKind, "sTarget": "target-selected",
        "sPreparedIso": S_PREPARED_ISO,
    }
    if sState != "PREPARED":
        dictRecord.update({
            "sInFlightIso": "2001-01-01T00:00:01+00:00",
            "sDockerExecId": S_EXEC_ID,
            "sDockerContainerId": S_CONTAINER_ID,
        })
    return dictRecord


def _fdictCreateLiteralPayload(sState="IN_FLIGHT", bSibling=True):
    dictOperations = {S_ALPHA: _fdictCreateLiteralRecord(sState)}
    if bSibling:
        dictOperations[S_BETA] = {
            "sState": "IN_FLIGHT", "sKind": "helper",
            "sTarget": "target-sibling", "sPreparedIso": S_PREPARED_ISO,
            "sInFlightIso": "2001-01-01T00:00:02+00:00",
            "sDockerExecId": "exec-sibling-92",
            "sDockerContainerId": "container-sibling-58",
        }
    return {
        "iSchemaVersion": 1, "sContainerName": S_NAME,
        "dictOperations": dictOperations,
    }


def _fbaSerializeLiteralPayload(dictPayload):
    return json.dumps(dictPayload, indent=2, sort_keys=True).encode("utf-8")


def _fnWriteLiteralPayload(pathJournal, dictPayload):
    pathJournal.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    pathJournal.write_bytes(_fbaSerializeLiteralPayload(dictPayload))
    pathJournal.chmod(0o600)


def _fnAssertExactPayload(pathJournal, dictExpected):
    assert pathJournal.read_bytes() == _fbaSerializeLiteralPayload(dictExpected)
    assert stat.S_IMODE(pathJournal.stat().st_mode) == 0o600
    assert list(pathJournal.parent.glob("*.partialWrite.*")) == []


def _fnAssertOwnerFlockHeld(fileOwner):
    assert not fileOwner.closed
    with open(containerLock.fsLockPathFor(S_NAME), "r+b") as fileContender:
        with pytest.raises(BlockingIOError):
            fcntl.flock(fileContender, fcntl.LOCK_EX | fcntl.LOCK_NB)


def _fnAssertLifecycleFlockHeld():
    with pytest.raises(containerLock.LifecycleLockedError):
        with containerLock.fcontextHoldLifecycleLock(S_NAME, "changed"):
            pass


@pytest.fixture(name="tOwnedJournal")
def fiterCreateOwnedJournal(tmp_path, monkeypatch):
    """Keep real journal/claim/lifecycle locks beneath this test's root."""
    monkeypatch.setattr(operationJournal, "_S_JOURNAL_DIRECTORY", str(tmp_path / "journal"))
    monkeypatch.setattr(containerLock, "_S_LOCK_DIRECTORY", str(tmp_path / "locks"))
    monkeypatch.setattr(containerLock, "_S_LIFECYCLE_LOCK_DIRECTORY", str(tmp_path / "lifecycle"))
    dictBackend = journalRustBridge.fdictDescribeInstalledBackend()
    assert len(dictBackend["sSha256"]) == 64
    assert dictBackend["iBytes"] > 0
    pathJournal = Path(operationJournal.fsJournalPathFor(S_NAME))
    fileOwner = containerLock.ffileAcquireContainerLock(S_NAME, 0)
    try:
        yield pathJournal, fileOwner
    finally:
        containerLock.fnReleaseContainerLock(fileOwner)


def _ftCreateCurrentOwner(fileOwner):
    recordOwner = containerOwnership.OwnerRecord(
        sLeaseId="lease-current-21", fileHandleLock=fileOwner,
        sContainerId=S_CONTAINER_ID, sBrowserSessionId="session-current-32",
        iOwnerGeneration=3,
    )
    namespaceApp = SimpleNamespace(
        dictContainerOwners={S_NAME: recordOwner},
        dictMutationSupervisors={}, dictDurableTaskRecords={},
        bMutationAdmissionsClosed=False,
    )
    dictLane = {
        "sLane": "browser", "sContainerName": S_NAME,
        "iOwnerGeneration": 3, "sLeaseId": "lease-current-21",
        "sBrowserSessionId": "session-current-32",
    }
    return namespaceApp, recordOwner, dictLane


class ControlledExecObservation:
    """Declare only the external exec inspection, never journal state."""

    def __init__(self):
        self.listInspectIds = []

    def fdictInspectExec(self, sExecId):
        self.listInspectIds.append(sExecId)
        assert sExecId == S_EXEC_ID
        return {"Running": False}


def _frecordCreateTerminal(connectionDocker, sExecId=S_EXEC_ID, iHolderPid=0):
    recordTerminal = terminalContainment.TerminalExecutionRecord(
        sOperationId=S_ALPHA, sContainerName=S_NAME,
        sContainerId=S_CONTAINER_ID, sDockerExecId=sExecId,
        iOwnerGeneration=3, connectionDocker=connectionDocker,
        dictRegistry=None, iHolderPid=iHolderPid,
    )
    recordSibling = terminalContainment.TerminalExecutionRecord(
        sOperationId=S_BETA, sContainerName=S_NAME,
        sContainerId="container-sibling-58", sDockerExecId="exec-sibling-92",
        iOwnerGeneration=4, connectionDocker=connectionDocker,
        dictRegistry=None,
    )
    dictRegistry = {S_NAME: {S_ALPHA: recordTerminal, S_BETA: recordSibling}}
    recordTerminal.dictRegistry = dictRegistry
    recordSibling.dictRegistry = dictRegistry
    return recordTerminal


def testTerminalGroupAmendmentPreservesSiblingAndRefusesIdentityChange(tOwnedJournal):
    pathJournal, fileOwner = tOwnedJournal
    dictExpected = _fdictCreateLiteralPayload()
    _fnWriteLiteralPayload(pathJournal, dictExpected)
    assert terminalContainment.fnRecordTerminalProcessGroup(S_NAME, S_ALPHA, 17) is None
    dictExpected["dictOperations"][S_ALPHA]["iHolderProcessGroup"] = 17
    _fnAssertExactPayload(pathJournal, dictExpected)
    with pytest.raises(operationJournal.OperationJournalRecordError, match="iHolderProcessGroup"):
        terminalContainment.fnRecordTerminalProcessGroup(S_NAME, S_ALPHA, 18)
    _fnAssertExactPayload(pathJournal, dictExpected)
    _fnAssertOwnerFlockHeld(fileOwner)


def testUndiscoveredHostTerminalSettlesOnlyItsRecord(tOwnedJournal, monkeypatch):
    pathJournal, fileOwner = tOwnedJournal
    dictExpected = _fdictCreateLiteralPayload()
    del dictExpected["dictOperations"][S_ALPHA]["sDockerExecId"]
    del dictExpected["dictOperations"][S_ALPHA]["sDockerContainerId"]
    dictExpected["dictOperations"][S_ALPHA].update({
        "iHolderPid": 41173, "iHolderProcessGroup": 41173,
    })
    _fnWriteLiteralPayload(pathJournal, dictExpected)
    connectionDocker = ControlledExecObservation()
    recordTerminal = _frecordCreateTerminal(connectionDocker, sExecId="", iHolderPid=41173)
    fnOriginalKill = os.kill
    listObserved = []

    def fnObserveDeclaredDeadPid(iPid, iSignal):
        if iPid == 41173:
            assert iSignal == 0
            listObserved.append(iPid)
            raise ProcessLookupError("declared dead suspended shell")
        fnOriginalKill(iPid, iSignal)

    monkeypatch.setattr(os, "kill", fnObserveDeclaredDeadPid)
    dictOutcome = terminalContainment._fdictResolveUndiscoveredRecord(recordTerminal)
    assert dictOutcome == {
        "bProvenEmpty": True,
        "sDetail": "the suspended shell died before its gate opened; nothing was ever spawned",
    }
    assert listObserved == [41173]
    assert connectionDocker.listInspectIds == []
    assert recordTerminal.sState == "settled"
    assert set(recordTerminal.dictRegistry[S_NAME]) == {S_BETA}
    del dictExpected["dictOperations"][S_ALPHA]
    _fnAssertExactPayload(pathJournal, dictExpected)
    _fnAssertOwnerFlockHeld(fileOwner)


def testUndiscoveredDockerTerminalUsesExactExecAndPreservesSibling(tOwnedJournal):
    pathJournal, fileOwner = tOwnedJournal
    dictExpected = _fdictCreateLiteralPayload()
    _fnWriteLiteralPayload(pathJournal, dictExpected)
    connectionDocker = ControlledExecObservation()
    recordTerminal = _frecordCreateTerminal(connectionDocker)
    dictOutcome = terminalContainment._fdictResolveUndiscoveredRecord(recordTerminal)
    assert dictOutcome == {
        "bProvenEmpty": True,
        "sDetail": "the exec died before the wrapper reached the shell; nothing was ever spawned",
    }
    assert connectionDocker.listInspectIds == [S_EXEC_ID]
    assert recordTerminal.sState == "settled"
    assert set(recordTerminal.dictRegistry[S_NAME]) == {S_BETA}
    del dictExpected["dictOperations"][S_ALPHA]
    _fnAssertExactPayload(pathJournal, dictExpected)
    _fnAssertOwnerFlockHeld(fileOwner)


@pytest.mark.parametrize("sState", ["IN_FLIGHT", "NEEDS_RECONCILIATION"])
def testProvenTerminalSettlementHasHonestRefusalAndQuarantineFollowup(tOwnedJournal, sState):
    pathJournal, fileOwner = tOwnedJournal
    dictExpected = _fdictCreateLiteralPayload(sState)
    _fnWriteLiteralPayload(pathJournal, dictExpected)
    recordTerminal = _frecordCreateTerminal(ControlledExecObservation())
    dictOutcome = terminalContainment._fdictSettleProvenRecord(
        recordTerminal, {"bProvenEmpty": True, "sDetail": "declared controlled probe"},
    )
    if sState == "IN_FLIGHT":
        assert dictOutcome == {"bProvenEmpty": True, "sDetail": "declared controlled probe"}
        assert recordTerminal.sState == "settled"
        del dictExpected["dictOperations"][S_ALPHA]
    else:
        sReason = (
            "the group is empty but the record could not settle: Operation alpha-operation "
            "needs reconciliation and cannot be settled by the ordinary completion path; "
            "run the reconciliation transaction instead"
        )
        assert dictOutcome == {"bProvenEmpty": False, "sDetail": sReason}
        assert recordTerminal.sState == "quarantined"
        dictExpected["dictOperations"][S_ALPHA]["sNote"] = sReason
    assert set(recordTerminal.dictRegistry[S_NAME]) == {S_BETA}
    _fnAssertExactPayload(pathJournal, dictExpected)
    _fnAssertOwnerFlockHeld(fileOwner)


def testTerminalQuarantineRetainsRecordAndOwnerFlock(tOwnedJournal):
    pathJournal, fileOwner = tOwnedJournal
    dictExpected = _fdictCreateLiteralPayload()
    _fnWriteLiteralPayload(pathJournal, dictExpected)
    recordTerminal = _frecordCreateTerminal(ControlledExecObservation())
    dictOutcome = terminalContainment._fdictQuarantineRecord(recordTerminal, "declared inconclusive group probe")
    assert dictOutcome == {"bProvenEmpty": False, "sDetail": "declared inconclusive group probe"}
    assert recordTerminal.sState == "quarantined"
    assert set(recordTerminal.dictRegistry[S_NAME]) == {S_BETA}
    dictExpected["dictOperations"][S_ALPHA].update({
        "sState": "NEEDS_RECONCILIATION", "sNote": "declared inconclusive group probe",
    })
    _fnAssertExactPayload(pathJournal, dictExpected)
    _fnAssertOwnerFlockHeld(fileOwner)


@pytest.mark.parametrize("bConflict", [False, True])
def testReservedStartPersistsCreatedIdentityBeforeControlledStart(tOwnedJournal, monkeypatch, tmp_path, bConflict):
    pathJournal, fileOwner = tOwnedJournal
    dictOriginal = _fdictCreateLiteralPayload("PREPARED")
    if bConflict:
        dictOriginal["dictOperations"][S_ALPHA]["sDockerContainerId"] = "incarnation-already-recorded"
    _fnWriteLiteralPayload(pathJournal, dictOriginal)
    recordTask = startReservation.StartTaskRecord("start-task-15", S_ALPHA)
    reservation = startReservation.StartReservation("7" * 32, recordTask)
    configProject = SimpleNamespace(sProjectName=S_NAME)
    listBeforeCreate = []
    listStarted = []
    pathEffect = tmp_path / "declared-start-effect.json"

    def fdictObserveAbsentContainer(sName):
        assert sName == S_NAME
        return {"bExists": False, "bRunning": False, "sStatus": "absent"}

    def fsCreateDeclaredContainer(config, sReservationId, fnRegisterProcess=None):
        assert config is configProject
        assert sReservationId == "7" * 32
        _fnAssertOwnerFlockHeld(fileOwner)
        _fnAssertLifecycleFlockHeld()
        dictDuring = json.loads(pathJournal.read_bytes())
        assert dictDuring["dictOperations"][S_BETA] == dictOriginal["dictOperations"][S_BETA]
        assert dictDuring["dictOperations"][S_ALPHA]["sState"] == "IN_FLIGHT"
        assert dictDuring["dictOperations"][S_ALPHA]["iHolderPid"] == os.getpid()
        assert dictDuring["dictOperations"][S_ALPHA]["sReservationLabel"] == "7" * 32
        listBeforeCreate.append(dictDuring)
        return S_CREATED_ID

    def fnStartDeclaredContainer(sContainerId, fnRegisterProcess=None):
        assert sContainerId == S_CREATED_ID
        dictExpected = copy.deepcopy(listBeforeCreate[0])
        dictExpected["dictOperations"][S_ALPHA]["sDockerContainerId"] = S_CREATED_ID
        _fnAssertExactPayload(pathJournal, dictExpected)
        mutationAdmission.fnAssertOperationAdmittedByIdentity(S_NAME, S_ALPHA, {"sDockerContainerId": S_CREATED_ID})
        _fnAssertLifecycleFlockHeld()
        listStarted.append(sContainerId)
        pathEffect.write_text(sContainerId, encoding="utf-8")

    def fdictObserveCreatedPresence(sName):
        assert sName == S_NAME
        return {"bAnswered": True, "bExists": True}

    def fbObserveCreatedRunning(sContainerId):
        assert sContainerId == S_CREATED_ID
        return True

    monkeypatch.setattr(containerManager, "fdictGetContainerStatus", fdictObserveAbsentContainer)
    monkeypatch.setattr(containerManager, "fsCreateContainerForReservation", fsCreateDeclaredContainer)
    monkeypatch.setattr(containerManager, "fnStartCreatedContainer", fnStartDeclaredContainer)
    monkeypatch.setattr(containerManager, "fdictProbeContainerPresence", fdictObserveCreatedPresence)
    monkeypatch.setattr(containerManager, "fbContainerIsRunning", fbObserveCreatedRunning)
    if bConflict:
        with pytest.raises(operationJournal.OperationJournalRecordError, match="sDockerContainerId"):
            startReservation._fsExecuteReservedStart(S_NAME, reservation, configProject)
        assert listStarted == []
        assert not pathEffect.exists()
        _fnAssertExactPayload(pathJournal, listBeforeCreate[0])
    else:
        assert startReservation._fsExecuteReservedStart(S_NAME, reservation, configProject) == S_CREATED_ID
        assert listStarted == [S_CREATED_ID]
        assert pathEffect.read_text(encoding="utf-8") == S_CREATED_ID
    assert recordTask.sCreatedContainerId == S_CREATED_ID
    _fnAssertOwnerFlockHeld(fileOwner)


@pytest.mark.parametrize("bConclusive", [False, True])
def testFailedStartJournalPreparationPoisonsOnlyInconclusiveOutcome(tOwnedJournal, bConclusive):
    pathJournal, fileOwner = tOwnedJournal
    dictExpected = _fdictCreateLiteralPayload()
    _fnWriteLiteralPayload(pathJournal, dictExpected)
    startReservation._fnPrepareFailedStartJournal(
        S_NAME, S_ALPHA,
        {"bConclusive": bConclusive, "sDetail": "declared unresolved created incarnation"},
        {"bExited": True},
    )
    if bConclusive:
        del dictExpected["dictOperations"][S_ALPHA]
    else:
        dictExpected["dictOperations"][S_ALPHA].update({
            "sState": "NEEDS_RECONCILIATION",
            "sNote": "start settlement inconclusive: declared unresolved created incarnation",
        })
    _fnAssertExactPayload(pathJournal, dictExpected)
    _fnAssertOwnerFlockHeld(fileOwner)


@pytest.mark.parametrize("sState", ["IN_FLIGHT", "NEEDS_RECONCILIATION"])
def testQuietStartSettlementRemovesLastOrRetainsPoison(tOwnedJournal, sState):
    pathJournal, fileOwner = tOwnedJournal
    dictOriginal = _fdictCreateLiteralPayload(sState, bSibling=False)
    _fnWriteLiteralPayload(pathJournal, dictOriginal)
    assert startReservation._fnSettleJournalQuietly(S_NAME, S_ALPHA) is None
    if sState == "IN_FLIGHT":
        assert not pathJournal.exists()
    else:
        _fnAssertExactPayload(pathJournal, dictOriginal)
    _fnAssertOwnerFlockHeld(fileOwner)


@pytest.mark.parametrize("sState", ["IN_FLIGHT", "CANCEL_REQUESTED"])
def testQuietStartCancellationChangesOnceAndKeepsRepeatBytes(tOwnedJournal, sState):
    pathJournal, fileOwner = tOwnedJournal
    dictExpected = _fdictCreateLiteralPayload(sState)
    _fnWriteLiteralPayload(pathJournal, dictExpected)
    assert startReservation._fnRequestJournalCancelQuietly(S_NAME, S_ALPHA) is None
    dictExpected["dictOperations"][S_ALPHA]["sState"] = "CANCEL_REQUESTED"
    _fnAssertExactPayload(pathJournal, dictExpected)
    _fnAssertOwnerFlockHeld(fileOwner)


def testCarrierIdentityRefusalSettlesNeverLaunchedRecordBeforeEffect(tOwnedJournal, tmp_path):
    pathJournal, fileOwner = tOwnedJournal
    dictOriginal = _fdictCreateLiteralPayload("NEEDS_RECONCILIATION", bSibling=False)
    _fnWriteLiteralPayload(pathJournal, dictOriginal)
    namespaceApp, _, dictLane = _ftCreateCurrentOwner(fileOwner)
    pathEffect = tmp_path / "refused-effect.txt"

    def fnWriteUnreachedEffect():
        pathEffect.write_text("must not be written", encoding="utf-8")

    with pytest.raises(mutationAdmission.MutationNotAdmittedError, match="quarantined journal record"):
        commitCarrier.fdictCommitSynchronousMutation(
            namespaceApp, S_NAME, S_CONTAINER_ID, dictLane, "helper", "unlaunched-write",
            fnWriteUnreachedEffect, {"iHolderPid": os.getpid()},
        )
    assert not pathEffect.exists()
    _fnAssertExactPayload(pathJournal, dictOriginal)
    _fnAssertOwnerFlockHeld(fileOwner)


@pytest.mark.parametrize("sState", ["IN_FLIGHT", "NEEDS_RECONCILIATION"])
def testQuietCarrierSettlementReturnsLiteralDispositionAndPreservesPoison(tOwnedJournal, sState):
    pathJournal, fileOwner = tOwnedJournal
    dictOriginal = _fdictCreateLiteralPayload(sState, bSibling=False)
    _fnWriteLiteralPayload(pathJournal, dictOriginal)
    assert commitCarrier._fbSettleQuietly(S_NAME, S_ALPHA) is (sState == "IN_FLIGHT")
    if sState == "IN_FLIGHT":
        assert not pathJournal.exists()
    else:
        _fnAssertExactPayload(pathJournal, dictOriginal)
    _fnAssertOwnerFlockHeld(fileOwner)


def testFailedCarrierWorkerPreservesEffectAndPoisonsRealRecord(tOwnedJournal, tmp_path):
    pathJournal, fileOwner = tOwnedJournal
    namespaceApp, _, dictLane = _ftCreateCurrentOwner(fileOwner)
    pathEffect = tmp_path / "worker-effect.txt"
    listSupervisors = []

    def fnWriteThenFail(supervisor):
        listSupervisors.append(supervisor)
        mutationAdmission.fnAssertContainerCommandAdmitted(S_CONTAINER_ID, "controlled-worker")
        pathEffect.write_text("effect happened before failure", encoding="utf-8")
        raise RuntimeError("declared external worker failed")

    with pytest.raises(RuntimeError, match="declared external worker failed"):
        asyncio.run(commitCarrier.fdictRunLockHeldMutation(
            namespaceApp, S_NAME, S_CONTAINER_ID, dictLane,
            "helper", "controlled-worker", fnWriteThenFail,
        ))
    assert pathEffect.read_text(encoding="utf-8") == "effect happened before failure"
    assert len(listSupervisors) == 1
    supervisor = listSupervisors[0]
    assert supervisor.dictOutcome == {
        "bCommitted": False, "bCancelRequested": False,
        "sOperationId": supervisor.sOperationId,
        "sError": "declared external worker failed",
    }
    dictPayload = json.loads(pathJournal.read_bytes())
    assert set(dictPayload["dictOperations"]) == {supervisor.sOperationId}
    dictRecord = dictPayload["dictOperations"][supervisor.sOperationId]
    assert dictRecord["sState"] == "NEEDS_RECONCILIATION"
    assert dictRecord["sTarget"] == "controlled-worker"
    assert dictRecord["sNote"] == "worker failed before settling: declared external worker failed"
    assert dictRecord["iHolderPid"] == os.getpid()
    _fnAssertOwnerFlockHeld(fileOwner)


def testSupervisorCancellationRequiresCurrentOwnerAndPersistsBeforeHook(tOwnedJournal):
    pathJournal, fileOwner = tOwnedJournal
    dictExpected = _fdictCreateLiteralPayload()
    _fnWriteLiteralPayload(pathJournal, dictExpected)
    namespaceApp, _, dictLane = _ftCreateCurrentOwner(fileOwner)
    listTerminations = []

    def fnObserveDeclaredTerminationRequest():
        _fnAssertExactPayload(pathJournal, dictExpected)
        listTerminations.append("requested; termination not proven")

    supervisor = commitCarrier.MutationSupervisor(
        "supervisor-selected", S_NAME, S_CONTAINER_ID, dictLane,
        fnTerminateWorker=fnObserveDeclaredTerminationRequest, sOperationId=S_ALPHA,
    )
    supervisorForeign = commitCarrier.MutationSupervisor(
        "supervisor-foreign", "anotherJournal", "container-other-94", {}, sOperationId=S_BETA,
    )
    namespaceApp.dictMutationSupervisors.update({
        supervisor.sSupervisorId: supervisor,
        supervisorForeign.sSupervisorId: supervisorForeign,
    })
    dictStale = dict(dictLane, sLeaseId="lease-stale-85")
    assert commitCarrier.fdictRequestLockHeldCancel(namespaceApp, S_NAME, dictStale)["bCancelSignalled"] is False
    _fnAssertExactPayload(pathJournal, dictExpected)
    assert not supervisor.eventCancelRequested.is_set()
    assert listTerminations == []
    dictExpected["dictOperations"][S_ALPHA]["sState"] = "CANCEL_REQUESTED"
    dictOutcome = commitCarrier.fdictRequestLockHeldCancel(namespaceApp, S_NAME, dictLane)
    assert dictOutcome == {"bCancelSignalled": True, "listSupervisorIds": ["supervisor-selected"]}
    assert supervisor.eventCancelRequested.is_set()
    assert not supervisorForeign.eventCancelRequested.is_set()
    assert listTerminations == ["requested; termination not proven"]
    _fnAssertExactPayload(pathJournal, dictExpected)
    _fnAssertOwnerFlockHeld(fileOwner)


@pytest.mark.parametrize("bPoison", [False, True])
def testHostExecSettlementRetainsIdentityGateAndHonestPoison(tOwnedJournal, bPoison):
    pathJournal, fileOwner = tOwnedJournal
    dictHandle = mutationAdmission.fdictBeginJournaledHostExec(S_NAME, "controlled-host-exec")
    mutationAdmission.fnPromoteJournaledHostExec(dictHandle, os.getpid(), os.getpgrp())
    baBefore = pathJournal.read_bytes()
    with pytest.raises(mutationAdmission.MutationNotAdmittedError, match="iHolderPid"):
        mutationAdmission.fnAssertOperationAdmittedByIdentity(
            S_NAME, dictHandle["sOperationId"], {"iHolderPid": os.getpid() + 1},
        )
    assert pathJournal.read_bytes() == baBefore
    if bPoison:
        operationJournal.fnMarkOperationNeedsReconciliation(
            S_NAME, dictHandle["sOperationId"], sNote="declared unresolved host process group",
        )
        baBefore = pathJournal.read_bytes()
    assert mutationAdmission.fnSettleJournaledHostExec(dictHandle) is None
    if bPoison:
        assert pathJournal.read_bytes() == baBefore
    else:
        assert not pathJournal.exists()
    _fnAssertOwnerFlockHeld(fileOwner)


def testDockerExecSettlementUsesRealCarrierAndDistinctIdentity(tOwnedJournal, tmp_path):
    pathJournal, fileOwner = tOwnedJournal
    namespaceApp, _, dictLane = _ftCreateCurrentOwner(fileOwner)
    pathEffect = tmp_path / "declared-exec-effect.txt"
    listNestedIds = []

    def fnObserveAdmittedExec():
        mutationAdmission.fnAssertContainerCommandAdmitted(S_CONTAINER_ID, "declared-exec")
        with pytest.raises(mutationAdmission.MutationNotAdmittedError):
            mutationAdmission.fnAssertContainerCommandAdmitted("different-container-99", "declared-exec")
        dictHandle = mutationAdmission.fdictBeginJournaledCommandExec(S_CONTAINER_ID)
        assert dictHandle is not None
        mutationAdmission.fnPromoteJournaledExec(dictHandle, S_EXEC_ID)
        sNestedId = dictHandle["sOperationId"]
        listNestedIds.append(sNestedId)
        baBefore = pathJournal.read_bytes()
        with pytest.raises(mutationAdmission.MutationNotAdmittedError, match="sDockerExecId"):
            mutationAdmission.fnAssertOperationAdmittedByIdentity(S_NAME, sNestedId, {"sDockerExecId": "exec-wrong-74"})
        assert pathJournal.read_bytes() == baBefore
        pathEffect.write_text("declared completed exec", encoding="utf-8")
        assert sNestedId in dictHandle["admission"].dictLiveState["setActiveExecOperationIds"]
        mutationAdmission.fnSettleJournaledExec(dictHandle)
        assert sNestedId not in dictHandle["admission"].dictLiveState["setActiveExecOperationIds"]
        dictRemaining = json.loads(pathJournal.read_bytes())["dictOperations"]
        assert sNestedId not in dictRemaining
        assert len(dictRemaining) == 1
        assert next(iter(dictRemaining.values()))["sTarget"] == "outer-controlled-exec"

    tokenLane = mutationAdmission.ftokenMarkEnforcedLane()
    try:
        dictOutcome = commitCarrier.fdictCommitSynchronousMutation(
            namespaceApp, S_NAME, S_CONTAINER_ID, dictLane, "helper", "outer-controlled-exec",
            fnObserveAdmittedExec, {"iHolderPid": os.getpid()},
        )
    finally:
        mutationAdmission.fnResetEnforcedLane(tokenLane)
    assert dictOutcome["bCommitted"] is True
    assert dictOutcome["bJournalSettled"] is True
    assert len(listNestedIds) == 1
    assert dictOutcome["sOperationId"] != listNestedIds[0]
    assert pathEffect.read_text(encoding="utf-8") == "declared completed exec"
    assert not pathJournal.exists()
    _fnAssertOwnerFlockHeld(fileOwner)


@pytest.mark.parametrize("bRaise", [False, True])
def testRestartFinallySettlesThroughActualGatewayAndHeldLocks(tOwnedJournal, monkeypatch, bRaise):
    pathJournal, fileOwner = tOwnedJournal
    listCalls = []

    def fnRestartDeclaredContainer(sName):
        assert sName == S_NAME
        _fnAssertOwnerFlockHeld(fileOwner)
        _fnAssertLifecycleFlockHeld()
        dictOperations = json.loads(pathJournal.read_bytes())["dictOperations"]
        assert len(dictOperations) == 1
        dictRecord = next(iter(dictOperations.values()))
        assert dictRecord["sState"] == "IN_FLIGHT"
        assert dictRecord["sTarget"] == "repair-restart"
        assert dictRecord["iHolderPid"] == os.getpid()
        listCalls.append(sName)
        if bRaise:
            raise RuntimeError("declared daemon restart failed")

    monkeypatch.setattr(containerManager, "_fnRestartContainerInPlace", fnRestartDeclaredContainer)
    if bRaise:
        with pytest.raises(containerLifecycleRepair.RepairRefusedError, match="declared daemon restart failed"):
            containerLifecycleRepair.fdictRestartUnderJournal(S_NAME)
    else:
        assert containerLifecycleRepair.fdictRestartUnderJournal(S_NAME) == {"bRepaired": True, "sOperation": "restart"}
    assert listCalls == [S_NAME]
    assert not pathJournal.exists()
    _fnAssertOwnerFlockHeld(fileOwner)


@pytest.mark.parametrize("bImageKnown", [False, True])
def testRecreateRequiresPinnedImageBeforeJournalAndSettlesExactGateway(tOwnedJournal, monkeypatch, bImageKnown):
    pathJournal, fileOwner = tOwnedJournal
    configProject = SimpleNamespace(sProjectName=S_NAME)
    listCalls = []

    def fjsonObserveImage(sName):
        assert sName == S_NAME
        assert not pathJournal.exists()
        return {"Image": S_IMAGE_IDENTITY if bImageKnown else ""}

    def fdictObserveAbsentContainer(sName):
        assert sName == S_NAME
        return {"bExists": False, "bRunning": False, "sStatus": "absent"}

    def fsRecreateDeclaredContainer(config, sImageIdentity):
        assert config is configProject
        assert sImageIdentity == S_IMAGE_IDENTITY
        _fnAssertOwnerFlockHeld(fileOwner)
        _fnAssertLifecycleFlockHeld()
        dictOperations = json.loads(pathJournal.read_bytes())["dictOperations"]
        assert len(dictOperations) == 1
        dictRecord = next(iter(dictOperations.values()))
        assert dictRecord["sState"] == "IN_FLIGHT"
        assert dictRecord["sTarget"] == "repair-recreate"
        assert dictRecord["iHolderPid"] == os.getpid()
        listCalls.append(sImageIdentity)
        return S_CREATED_ID

    monkeypatch.setattr(containerManager, "fjsonInspectContainer", fjsonObserveImage)
    monkeypatch.setattr(containerManager, "fdictGetContainerStatus", fdictObserveAbsentContainer)
    monkeypatch.setattr(containerManager, "fsRecreateContainerDetachedFromImage", fsRecreateDeclaredContainer)
    if bImageKnown:
        assert containerLifecycleRepair.fdictRecreateUnderJournal(configProject, S_NAME) == {
            "bRepaired": True, "sOperation": "recreate",
            "sImageIdentity": S_IMAGE_IDENTITY, "sContainerId": S_CREATED_ID,
        }
        assert listCalls == [S_IMAGE_IDENTITY]
    else:
        with pytest.raises(containerLifecycleRepair.RepairRefusedError, match="could not be resolved"):
            containerLifecycleRepair.fdictRecreateUnderJournal(configProject, S_NAME)
        assert listCalls == []
    assert not pathJournal.exists()
    _fnAssertOwnerFlockHeld(fileOwner)


def testHostAbandonMirrorPoisonsOnlyNamedOperationWithLiteralWarning(tOwnedJournal):
    pathJournal, fileOwner = tOwnedJournal
    dictExpected = _fdictCreateLiteralPayload()
    _fnWriteLiteralPayload(pathJournal, dictExpected)
    assert hostControlChannel._fbMirrorPoisonIntoJournal(S_NAME, S_ALPHA) is True
    dictExpected["dictOperations"][S_ALPHA].update({
        "sState": "NEEDS_RECONCILIATION",
        "sNote": "host force-abandon; worker termination unproven",
    })
    _fnAssertExactPayload(pathJournal, dictExpected)
    assert hostControlChannel._fbMirrorPoisonIntoJournal(S_NAME, "missing-operation-54") is False
    _fnAssertExactPayload(pathJournal, dictExpected)
    _fnAssertOwnerFlockHeld(fileOwner)
