"""Real legacy release-phase boundaries; none of these grants native admission."""

import asyncio
import fcntl
import json
import os
import subprocess
import sys
import tempfile
import threading
from types import SimpleNamespace

import pytest

from vaibify.config import containerLock, mutationAdmission, operationJournal, registryManager
from vaibify.gui import containerOwnership, hostControlChannel, nativeHostHandover, sessionLifecycle

S_NAME = "handover-project"
S_UUID = "0123456789abcdef0123456789abcdef"


@pytest.fixture
def fixtureHandover(tmp_path, monkeypatch):
    pathControl = tmp_path / "control"
    pathControl.mkdir()
    pathProject = tmp_path / "project"
    pathProject.mkdir()
    monkeypatch.setattr(registryManager, "_S_REGISTRY_DIRECTORY", str(pathControl))
    monkeypatch.setattr(registryManager, "_S_REGISTRY_PATH", str(pathControl / "registry.json"))
    monkeypatch.setattr(registryManager, "_S_LOCK_PATH", str(pathControl / "registry.lock"))
    monkeypatch.setattr(containerLock, "_S_LOCK_DIRECTORY", str(pathControl / "locks"))
    monkeypatch.setattr(operationJournal, "_S_JOURNAL_DIRECTORY", str(pathControl / "journal"))
    monkeypatch.setattr(mutationAdmission, "_dictAdmissionGate",
                        {"sGateId": "", "fExpiresMonotonic": None})
    registryManager.fnSaveRegistry({"listProjects": [{
        "sName": S_NAME, "sDirectory": str(pathProject),
        "sConfigPath": str(pathProject / "project.json"),
        "sContainerName": S_NAME, "sMode": "host", "sProjectUuid": S_UUID,
    }]})
    fileHandle = containerLock.ffileAcquireContainerLock(S_NAME, 8137)
    recordOwner = containerOwnership.OwnerRecord(
        sLeaseId="private-lease-a", fileHandleLock=fileHandle,
        sContainerId="different-runtime-object", sBrowserSessionId="browser-a")
    app = SimpleNamespace(state=SimpleNamespace(
        iHubPort=8137, dictContainerOwners={S_NAME: recordOwner},
        dictSessionOwner={"browser-a": S_NAME}, dictMutationSupervisors={},
        dictDurableTaskRecords={}, dictTerminalExecutionRecords={},
        listLifespanStartup=[], listLifespanShutdown=[]))
    hostControlChannel.fnRegisterHostControlChannel(app, {"docker": None})
    with tempfile.TemporaryDirectory(prefix="vaibifyHo", dir="/tmp") as sControlDirectory:
        monkeypatch.setattr(hostControlChannel, "_S_CONTROL_DIRECTORY", sControlDirectory)
        try:
            yield app, pathProject, recordOwner
        finally:
            if not fileHandle.closed:
                containerLock.fnReleaseContainerLock(fileHandle)


async def _fdictStopWithActualControl(app, dictCtx, sName, sProjectUuid, iGeneration):
    await app.state.listLifespanStartup[0](app)
    try:
        return await nativeHostHandover.fdictStopPythonHostOwner(
            app, dictCtx, sName, sProjectUuid, iGeneration)
    finally:
        await app.state.listLifespanShutdown[0](app)


def _fnAssertLockStillHeld():
    with open(containerLock.fsLockPathFor(S_NAME), "r+") as fileProbe:
        with pytest.raises(BlockingIOError):
            fcntl.flock(fileProbe, fcntl.LOCK_EX | fcntl.LOCK_NB)


async def _fnAwaitReleasePhase(app):
    async def fnWaitForPhase():
        while getattr(app.state, "dictNativeHostHandover", {}).get("sState") != (
                "RECONCILING_AND_RELEASING_PYTHON_OWNER"):
            await asyncio.sleep(0)
    await asyncio.wait_for(fnWaitForPhase(), 10)


def testRealOwnerReleaseClosesCanonicalHandleAndKeepsAdmissionStopped(fixtureHandover):
    app, pathProject, recordOwner = fixtureHandover
    dictResult = asyncio.run(_fdictStopWithActualControl(
        app, {"docker": None}, S_NAME, S_UUID, 1))
    assert dictResult == {
        "sState": "PYTHON_OWNER_RELEASED_NATIVE_NOT_ADMITTED", "sProjectName": S_NAME,
        "bPythonOwnerReleased": True, "bNativeAdmissionGranted": False}
    assert recordOwner.fileHandleLock.closed
    assert S_NAME not in app.state.dictContainerOwners
    assert "browser-a" not in app.state.dictSessionOwner
    assert pathProject.is_dir()
    assert mutationAdmission.fbAdmissionGateClosed()
    assert mutationAdmission.fbOwnsClosedAdmissions(app.state.dictNativeHostHandover["sGateId"])
    with open(containerLock.fsLockPathFor(S_NAME), "r+") as fileProbe:
        fcntl.flock(fileProbe, fcntl.LOCK_EX | fcntl.LOCK_NB)
        fcntl.flock(fileProbe, fcntl.LOCK_UN)
    with pytest.raises(mutationAdmission.AdmissionsClosedError):
        mutationAdmission.fnAssertAdmissionGateOpen("A new host operation")
    with pytest.raises(nativeHostHandover.HostHandoverRefusedError, match="already retains"):
        asyncio.run(_fdictStopWithActualControl(
            app, {"docker": None}, S_NAME, S_UUID, 1))


def testInvalidGenerationAndUuidCannotCloseAdmissionOrReleaseOwner(fixtureHandover):
    app, _, recordOwner = fixtureHandover
    for iGeneration, sProjectUuid in [(True, S_UUID), (0, S_UUID), (2, S_UUID), (1, "foreign")]:
        with pytest.raises(nativeHostHandover.HostHandoverRefusedError):
            asyncio.run(_fdictStopWithActualControl(
                app, {"docker": None}, S_NAME, sProjectUuid, iGeneration))
        assert not mutationAdmission.fbAdmissionGateClosed()
        assert not recordOwner.fileHandleLock.closed
        assert getattr(app.state, "dictNativeHostHandover", None) is None
        _fnAssertLockStillHeld()


def testMalformedRegistryNeverBecomesAnEmptyNativeCatalog(fixtureHandover):
    app, _, recordOwner = fixtureHandover
    with open(registryManager._S_REGISTRY_PATH, "w", encoding="utf-8") as fileRegistry:
        fileRegistry.write("{not-json")
    with pytest.raises(ValueError):
        asyncio.run(_fdictStopWithActualControl(
            app, {"docker": None}, S_NAME, S_UUID, 1))
    assert not mutationAdmission.fbAdmissionGateClosed()
    assert app.state.dictContainerOwners[S_NAME] is recordOwner
    _fnAssertLockStillHeld()


def testDuplicateRegisteredNameIsRefusedBeforeGateClosure(fixtureHandover):
    app, _, _ = fixtureHandover
    dictRegistry = registryManager.fdictLoadRegistryOrRaise()
    dictRegistry["listProjects"].append(dict(dictRegistry["listProjects"][0]))
    registryManager.fnSaveRegistry(dictRegistry)
    with pytest.raises(nativeHostHandover.HostHandoverRefusedError, match="Exactly one"):
        asyncio.run(_fdictStopWithActualControl(
            app, {"docker": None}, S_NAME, S_UUID, 1))
    assert not mutationAdmission.fbAdmissionGateClosed()
    _fnAssertLockStillHeld()


def testGenerationAbaWhileWaitingForActualMutationLockKeepsSuccessor(fixtureHandover):
    app, _, recordOwner = fixtureHandover
    async def fnDrive():
        lockMutation = sessionLifecycle.flockContainerMutationForAppState(app.state, S_NAME)
        await lockMutation.acquire()
        taskStop = asyncio.create_task(_fdictStopWithActualControl(
            app, {"docker": None}, S_NAME, S_UUID, 1))
        await _fnAwaitReleasePhase(app)
        recordOwner.iOwnerGeneration += 1
        lockMutation.release()
        with pytest.raises(nativeHostHandover.HostHandoverRefusedError, match="generation changed"):
            await taskStop
    asyncio.run(fnDrive())
    assert app.state.dictContainerOwners[S_NAME] is recordOwner
    assert mutationAdmission.fbAdmissionGateClosed()
    assert app.state.dictNativeHostHandover["errorFailure"] is not None
    _fnAssertLockStillHeld()


def testRootAliasRebindingWhileWaitingCannotReleaseOriginalOwner(fixtureHandover):
    app, pathProject, recordOwner = fixtureHandover
    async def fnDrive():
        lockMutation = sessionLifecycle.flockContainerMutationForAppState(app.state, S_NAME)
        await lockMutation.acquire()
        taskStop = asyncio.create_task(_fdictStopWithActualControl(
            app, {"docker": None}, S_NAME, S_UUID, 1))
        await _fnAwaitReleasePhase(app)
        pathProject.rename(pathProject.with_name("original-project"))
        pathProject.mkdir()
        lockMutation.release()
        with pytest.raises(nativeHostHandover.HostHandoverRefusedError, match="root changed"):
            await taskStop
    asyncio.run(fnDrive())
    assert app.state.dictContainerOwners[S_NAME] is recordOwner
    _fnAssertLockStillHeld()


def testNewNamedInodeDoesNotBecomeTheHeldCanonicalLock(fixtureHandover):
    app, _, recordOwner = fixtureHandover
    os.unlink(containerLock.fsLockPathFor(S_NAME))
    with open(containerLock.fsLockPathFor(S_NAME), "w", encoding="utf-8") as fileReplacement:
        fileReplacement.write("{}")
    with pytest.raises(nativeHostHandover.HostHandoverRefusedError, match="canonical named inode"):
        asyncio.run(_fdictStopWithActualControl(
            app, {"docker": None}, S_NAME, S_UUID, 1))
    assert not recordOwner.fileHandleLock.closed
    assert not mutationAdmission.fbAdmissionGateClosed()


def testForeignGateCannotBeBorrowedOrReopened(fixtureHandover):
    app, _, _ = fixtureHandover
    sOtherGate = mutationAdmission.fsCloseAdmissions()
    with pytest.raises(mutationAdmission.AdmissionsClosedError):
        asyncio.run(_fdictStopWithActualControl(
            app, {"docker": None}, S_NAME, S_UUID, 1))
    assert mutationAdmission.fbOwnsClosedAdmissions(sOtherGate)
    assert getattr(app.state, "dictNativeHostHandover", None) is None
    mutationAdmission.fnReopenAdmissions("wrong-generation")
    assert mutationAdmission.fbOwnsClosedAdmissions(sOtherGate)
    _fnAssertLockStillHeld()


def testFalseyPoisonWithoutJournalProofRetainsOwner(fixtureHandover):
    app, _, recordOwner = fixtureHandover
    recordOwner.poison = {}
    with pytest.raises(nativeHostHandover.HostHandoverRefusedError, match="Poison has no matching"):
        asyncio.run(_fdictStopWithActualControl(
            app, {"docker": None}, S_NAME, S_UUID, 1))
    assert recordOwner.poison == {}
    assert app.state.dictContainerOwners[S_NAME] is recordOwner
    assert mutationAdmission.fbAdmissionGateClosed()
    _fnAssertLockStillHeld()


def _fsRecordRealChild(processChild):
    sOperationId = operationJournal.fsPrepareOperation(S_NAME, "helper", "recorded handover child")
    operationJournal.fnPromoteOperationToInFlight(
        S_NAME, sOperationId,
        {"iHolderPid": processChild.pid, "iHolderProcessGroup": processChild.pid})
    operationJournal.fnMarkOperationNeedsReconciliation(S_NAME, sOperationId)
    return sOperationId


def testActualLiveChildCannotBeReconciledAwayToReleaseTheOwner(fixtureHandover):
    app, _, recordOwner = fixtureHandover
    processChild = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(60)"], start_new_session=True)
    try:
        sOperationId = _fsRecordRealChild(processChild)
        recordOwner.poison = containerOwnership.PoisonRecord(sGuardedOperationId=sOperationId)
        with pytest.raises(nativeHostHandover.HostHandoverRefusedError):
            asyncio.run(_fdictStopWithActualControl(
                app, {"docker": None}, S_NAME, S_UUID, 1))
        assert processChild.poll() is None
        assert recordOwner.poison is not None
        assert app.state.dictContainerOwners[S_NAME] is recordOwner
        assert sOperationId in operationJournal.fdictReadJournalOutcome(S_NAME)["dictOperations"]
        _fnAssertLockStillHeld()
    finally:
        processChild.kill()
        processChild.wait()


def testRealExitedChildReconciliationPrecedesTheCanonicalRelease(fixtureHandover):
    app, _, recordOwner = fixtureHandover
    processChild = subprocess.Popen([sys.executable, "-c", "pass"], start_new_session=True)
    assert processChild.wait() == 0
    sOperationId = _fsRecordRealChild(processChild)
    recordOwner.poison = containerOwnership.PoisonRecord(sGuardedOperationId=sOperationId)
    dictResult = asyncio.run(_fdictStopWithActualControl(
        app, {"docker": None}, S_NAME, S_UUID, 1))
    assert dictResult["bPythonOwnerReleased"]
    assert not dictResult["bNativeAdmissionGranted"]
    assert recordOwner.poison is None
    assert recordOwner.fileHandleLock.closed
    assert operationJournal.fdictReadJournalOutcome(S_NAME)["sReadState"] in ("absent", "valid")
    assert not operationJournal.fdictReadJournalOutcome(S_NAME)["dictOperations"]
    assert app.state.dictNativeHostHandover["dictReconciliation"]["bReconciled"]


def testCancellationWhileWaitingRetainsGateOwnerAndActualException(fixtureHandover):
    app, _, recordOwner = fixtureHandover
    async def fnDrive():
        lockMutation = sessionLifecycle.flockContainerMutationForAppState(app.state, S_NAME)
        await lockMutation.acquire()
        taskStop = asyncio.create_task(_fdictStopWithActualControl(
            app, {"docker": None}, S_NAME, S_UUID, 1))
        await _fnAwaitReleasePhase(app)
        taskStop.cancel()
        with pytest.raises(asyncio.CancelledError):
            await taskStop
        lockMutation.release()
        with pytest.raises(asyncio.CancelledError):
            await app.state.dictNativeHostHandover["taskRelease"]
    asyncio.run(fnDrive())
    assert isinstance(app.state.dictNativeHostHandover["errorFailure"], asyncio.CancelledError)
    assert mutationAdmission.fbAdmissionGateClosed()
    assert app.state.dictContainerOwners[S_NAME] is recordOwner
    _fnAssertLockStillHeld()


def testPostCloseErrorRetainsPartialRealityAndNeverGrantsAdmission(fixtureHandover, monkeypatch):
    app, _, recordOwner = fixtureHandover
    fnReleaseReal = containerOwnership.fnReleaseContainerLock
    errorInjected = OSError("injected after real unlock and close")
    def fnReleaseThenFail(fileHandle):
        fnReleaseReal(fileHandle)
        raise errorInjected
    monkeypatch.setattr(containerOwnership, "fnReleaseContainerLock", fnReleaseThenFail)
    with pytest.raises(OSError, match="after real unlock"):
        asyncio.run(_fdictStopWithActualControl(
            app, {"docker": None}, S_NAME, S_UUID, 1))
    assert recordOwner.fileHandleLock.closed
    assert S_NAME not in app.state.dictContainerOwners
    assert app.state.dictNativeHostHandover["errorFailure"] is errorInjected
    assert app.state.dictNativeHostHandover["sState"] == "HANDOVER_HOLD_RECONCILE_ACTUAL_STATE"
    assert mutationAdmission.fbAdmissionGateClosed()


def testDescriptorHolderMustNameTheActualCurrentHub(fixtureHandover):
    app, _, recordOwner = fixtureHandover
    fileHandle = recordOwner.fileHandleLock
    fileHandle.seek(0)
    dictHolder = json.load(fileHandle)
    dictHolder["iPid"] = os.getpid() + 1000000
    fileHandle.seek(0)
    json.dump(dictHolder, fileHandle)
    fileHandle.truncate()
    fileHandle.flush()
    with pytest.raises(nativeHostHandover.HostHandoverRefusedError, match="does not identify"):
        asyncio.run(_fdictStopWithActualControl(
            app, {"docker": None}, S_NAME, S_UUID, 1))
    assert not mutationAdmission.fbAdmissionGateClosed()
    _fnAssertLockStillHeld()


def testCallerCancellationAfterRealDrainKeepsPhysicalTaskAndMutexOwned(
    fixtureHandover, monkeypatch,
):
    app, _, recordOwner = fixtureHandover
    fnDrainReal = sessionLifecycle._fnDrainAndCloseBeforeRelease
    async def fnDrive():
        eventDrained = asyncio.Event()
        eventContinue = asyncio.Event()
        async def fnDrainThenPause(appState, sName):
            await fnDrainReal(appState, sName)
            eventDrained.set()
            await eventContinue.wait()
        monkeypatch.setattr(sessionLifecycle, "_fnDrainAndCloseBeforeRelease", fnDrainThenPause)
        taskStop = asyncio.create_task(_fdictStopWithActualControl(
            app, {"docker": None}, S_NAME, S_UUID, 1))
        await asyncio.wait_for(eventDrained.wait(), 10)
        taskStop.cancel()
        with pytest.raises(asyncio.CancelledError):
            await taskStop
        dictTransition = app.state.dictNativeHostHandover
        assert dictTransition["lockMutation"].locked()
        assert not dictTransition["taskRelease"].cancelled()
        assert not dictTransition["taskRelease"].done()
        assert dictTransition["bPhysicalTransitionStarted"]
        assert dictTransition["bCallerCancelled"]
        assert app.state.dictContainerOwners[S_NAME] is recordOwner
        _fnAssertLockStillHeld()
        eventContinue.set()
        dictPhysical = await dictTransition["taskRelease"]
        assert dictPhysical["bPythonOwnerReleased"]
        assert not dictPhysical["bNativeAdmissionGranted"]
        assert not dictTransition["lockMutation"].locked()
        assert dictTransition["sState"] == "HANDOVER_HOLD_RECONCILE_ACTUAL_STATE"
        assert isinstance(dictTransition["errorFailure"], asyncio.CancelledError)
    asyncio.run(fnDrive())
    assert recordOwner.fileHandleLock.closed
    assert mutationAdmission.fbAdmissionGateClosed()


def testMalformedCurrentOwnerFieldsDoNotMasqueradeAsARealGeneration(fixtureHandover):
    app, _, recordOwner = fixtureHandover
    for sField, jsonValue in [("iOwnerGeneration", True), ("sLeaseId", ""),
                              ("sBrowserSessionId", None)]:
        jsonOriginal = getattr(recordOwner, sField)
        setattr(recordOwner, sField, jsonValue)
        try:
            with pytest.raises(nativeHostHandover.HostHandoverRefusedError, match="no longer current"):
                asyncio.run(_fdictStopWithActualControl(
                    app, {"docker": None}, S_NAME, S_UUID, 1))
            assert not mutationAdmission.fbAdmissionGateClosed()
            _fnAssertLockStillHeld()
        finally:
            setattr(recordOwner, sField, jsonOriginal)


def testBooleanGenerationRebindingDuringActualDrainWaitIsRefused(fixtureHandover):
    app, _, recordOwner = fixtureHandover
    async def fnDrive():
        lockMutation = sessionLifecycle.flockContainerMutationForAppState(app.state, S_NAME)
        await lockMutation.acquire()
        taskStop = asyncio.create_task(_fdictStopWithActualControl(
            app, {"docker": None}, S_NAME, S_UUID, 1))
        await _fnAwaitReleasePhase(app)
        recordOwner.iOwnerGeneration = True
        lockMutation.release()
        with pytest.raises(nativeHostHandover.HostHandoverRefusedError, match="generation changed"):
            await taskStop
    asyncio.run(fnDrive())
    assert app.state.dictContainerOwners[S_NAME] is recordOwner
    assert mutationAdmission.fbAdmissionGateClosed()
    _fnAssertLockStillHeld()


def testNewHandoverRequiresTheActualLiveControlLifetime(fixtureHandover):
    app, _, recordOwner = fixtureHandover
    async def fnDrive():
        with pytest.raises(nativeHostHandover.HostHandoverRefusedError, match="lifetime is unknown"):
            await nativeHostHandover.fdictStopPythonHostOwner(app, {}, S_NAME, S_UUID, 1)
    asyncio.run(fnDrive())
    assert not mutationAdmission.fbAdmissionGateClosed()
    assert app.state.dictContainerOwners[S_NAME] is recordOwner
    _fnAssertLockStillHeld()


@pytest.mark.parametrize("bSpawnChild", [False, True])
def testAcceptedControlCannotStartItsOwnHandover(fixtureHandover, monkeypatch, bSpawnChild):
    app, _, recordOwner = fixtureHandover
    async def fdictRequestHandover(app, dictCtx, dictRequest):
        if bSpawnChild:
            return await asyncio.create_task(nativeHostHandover.fdictStopPythonHostOwner(
                app, dictCtx, S_NAME, S_UUID, 1))
        return await nativeHostHandover.fdictStopPythonHostOwner(
            app, dictCtx, S_NAME, S_UUID, 1)
    monkeypatch.setitem(hostControlChannel._DICT_SOCKET_OPERATION_HANDLERS,
                        "describe-busy", fdictRequestHandover)
    async def fnDrive():
        await app.state.listLifespanStartup[0](app)
        try:
            tConnection = await asyncio.open_unix_connection(
                hostControlChannel.fsControlSocketPathForPort(app.state.iHubPort))
            tConnection[1].write(b'{"sOperation":"describe-busy"}\n')
            await tConnection[1].drain()
            assert await asyncio.wait_for(tConnection[0].read(), 10) == b""
            tConnection[1].close()
            await tConnection[1].wait_closed()
            await asyncio.sleep(0)
            listFailures = app.state.dictHostControlLifetime["listFailures"]
            assert len(listFailures) == 1
            assert isinstance(listFailures[0], nativeHostHandover.HostHandoverRefusedError)
            assert "own handler lineage" in str(listFailures[0])
        finally:
            await app.state.listLifespanShutdown[0](app)
    asyncio.run(fnDrive())
    assert not mutationAdmission.fbAdmissionGateClosed()
    assert getattr(app.state, "dictNativeHostHandover", None) is None
    assert app.state.dictContainerOwners[S_NAME] is recordOwner
    _fnAssertLockStillHeld()


@pytest.mark.parametrize("sCancellation", ["none", "caller", "handler"])
def testHandoverWaitsForAcceptedRealJournalWorker(fixtureHandover, monkeypatch, sCancellation):
    from vaibify.config import reconciliation
    app, _, recordOwner = fixtureHandover
    sOperationId = operationJournal.fsPrepareOperation(S_NAME, "helper", "handover")
    dictBarriers = {"entered": threading.Event(), "continue": threading.Event()}
    fdictProveReal = reconciliation.fdictProveJournalRecordsSettled
    def fdictProveAfterBarrier(*args, **kwargs):
        if dictBarriers["entered"].is_set():
            return fdictProveReal(*args, **kwargs)
        assert sOperationId in operationJournal.fdictReadJournalOutcome(S_NAME)["dictOperations"]
        dictBarriers["entered"].set()
        if not dictBarriers["continue"].wait(10):
            raise RuntimeError("The test did not release the real journal worker")
        return fdictProveReal(*args, **kwargs)
    monkeypatch.setattr(reconciliation, "fdictProveJournalRecordsSettled", fdictProveAfterBarrier)
    async def fnDrive():
        await app.state.listLifespanStartup[0](app)
        tConnection = await asyncio.open_unix_connection(
            hostControlChannel.fsControlSocketPathForPort(app.state.iHubPort))
        taskStop = None
        try:
            tConnection[1].write(json.dumps({"sOperation": "reconcile", "sContainerName": S_NAME,
                                          "listExpectedOperationIds": [sOperationId]}).encode() + b"\n")
            await tConnection[1].drain()
            assert await asyncio.to_thread(dictBarriers["entered"].wait, 10)
            dictLifetime = app.state.dictHostControlLifetime
            assert len(dictLifetime["dictHandlers"]) == 1
            if sCancellation == "handler":
                taskHandler = next(iter(dictLifetime["dictHandlers"]))
                taskHandler.cancel()
                await asyncio.sleep(0)
                assert not taskHandler.done()
            taskStop = asyncio.create_task(nativeHostHandover.fdictStopPythonHostOwner(
                app, {"docker": None}, S_NAME, S_UUID, 1))
            async def fnWaitForStop():
                while dictLifetime["bAccepting"]:
                    await asyncio.sleep(0)
            await asyncio.wait_for(fnWaitForStop(), 10)
            assert not dictLifetime["server"].is_serving()
            assert not taskStop.done()
            assert not recordOwner.fileHandleLock.closed
            _fnAssertLockStillHeld()
            if sCancellation == "caller":
                taskStop.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await taskStop
                assert not app.state.dictNativeHostHandover["taskRelease"].done()
                assert len(dictLifetime["dictHandlers"]) == 1
            dictBarriers["continue"].set()
            if sCancellation == "handler":
                assert await asyncio.wait_for(tConnection[0].read(), 10) == b""
                with pytest.raises(nativeHostHandover.HostHandoverRefusedError,
                                   match="did not settle normally"):
                    await taskStop
                assert sOperationId in operationJournal.fdictReadJournalOutcome(S_NAME)["dictOperations"]
                assert not recordOwner.fileHandleLock.closed
                _fnAssertLockStillHeld()
            else:
                dictResponse = json.loads(await asyncio.wait_for(tConnection[0].readline(), 10))
                assert dictResponse["bAccepted"] is True
                assert dictResponse["listReconciledOperationIds"] == [sOperationId]
                assert not operationJournal.fdictReadJournalOutcome(S_NAME)["dictOperations"]
            if sCancellation == "caller":
                with pytest.raises(asyncio.CancelledError):
                    await app.state.dictNativeHostHandover["taskRelease"]
                assert not recordOwner.fileHandleLock.closed
                _fnAssertLockStillHeld()
            elif sCancellation == "none":
                dictResult = await asyncio.wait_for(taskStop, 10)
                assert dictResult["bPythonOwnerReleased"] is True
                assert dictResult["bNativeAdmissionGranted"] is False
                assert recordOwner.fileHandleLock.closed
            assert not dictLifetime["dictHandlers"]
            assert bool(dictLifetime["listFailures"]) is (sCancellation == "handler")
        finally:
            dictBarriers["continue"].set()
            tConnection[1].close()
            await tConnection[1].wait_closed()
            if taskStop is not None and not taskStop.done():
                await asyncio.wait_for(asyncio.shield(taskStop), 10)
            await app.state.listLifespanShutdown[0](app)
    asyncio.run(fnDrive())
    assert mutationAdmission.fbAdmissionGateClosed()


def testPhysicalHandoverIsOwnedBeforeDrainWithSupportedEagerFactory(fixtureHandover, monkeypatch):
    app, _, recordOwner = fixtureHandover
    fnDrainReal = hostControlChannel.fnStopAndDrainHostControlForHandover
    async def fnObserveOwnedTask(app, dictLifetime):
        assert app.state.dictNativeHostHandover["taskRelease"] is asyncio.current_task()
        await fnDrainReal(app, dictLifetime)
    monkeypatch.setattr(hostControlChannel, "fnStopAndDrainHostControlForHandover", fnObserveOwnedTask)
    async def fnDrive():
        loopRunning = asyncio.get_running_loop()
        if sys.version_info >= (3, 12):
            loopRunning.set_task_factory(asyncio.eager_task_factory)
        try:
            dictResult = await _fdictStopWithActualControl(app, {"docker": None}, S_NAME, S_UUID, 1)
            assert dictResult["bPythonOwnerReleased"] is True
        finally:
            loopRunning.set_task_factory(None)
    asyncio.run(fnDrive())
    assert recordOwner.fileHandleLock.closed
    assert mutationAdmission.fbAdmissionGateClosed()


def testReplacedControlLifetimeCannotReleaseTheCanonicalOwner(fixtureHandover):
    app, _, recordOwner = fixtureHandover
    async def fnDrive():
        await app.state.listLifespanStartup[0](app)
        dictLifetime = app.state.dictHostControlLifetime
        try:
            app.state.dictHostControlLifetime = dict(dictLifetime)
            with pytest.raises(nativeHostHandover.HostHandoverRefusedError, match="lifetime is unknown"):
                await nativeHostHandover.fdictStopPythonHostOwner(app, {}, S_NAME, S_UUID, 1)
        finally:
            app.state.dictHostControlLifetime = dictLifetime
            await app.state.listLifespanShutdown[0](app)
    asyncio.run(fnDrive())
    assert not mutationAdmission.fbAdmissionGateClosed()
    assert app.state.dictContainerOwners[S_NAME] is recordOwner
    _fnAssertLockStillHeld()


def testPriorLiveListenerCannotBeHiddenByASecondStartup(fixtureHandover):
    app, _, recordOwner = fixtureHandover
    async def fnDrive():
        listListeners = []
        try:
            await app.state.listLifespanStartup[0](app)
            listListeners.append(app.state.serverHostControl)
            await app.state.listLifespanStartup[0](app)
            listListeners.append(app.state.serverHostControl)
            assert len(app.state.listHostControlLifetimes) == 2
            with pytest.raises(nativeHostHandover.HostHandoverRefusedError, match="lifetime is unknown"):
                await nativeHostHandover.fdictStopPythonHostOwner(app, {}, S_NAME, S_UUID, 1)
        finally:
            for iIndex in range(len(listListeners)):
                listListeners[iIndex].close()
            await asyncio.gather(*(listListeners[iIndex].wait_closed()
                                   for iIndex in range(len(listListeners))))
            await app.state.listLifespanShutdown[0](app)
    asyncio.run(fnDrive())
    assert not mutationAdmission.fbAdmissionGateClosed()
    assert app.state.dictContainerOwners[S_NAME] is recordOwner
    _fnAssertLockStillHeld()
