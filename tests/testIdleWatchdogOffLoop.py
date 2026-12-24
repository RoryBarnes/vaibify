"""The idle watchdog's container probes run off the hub's event loop.

A watchdog tick asks the daemon about every held container. Run on the
loop's own thread, a slow or wedged daemon froze every route for as long
as it took to answer. Each probe now runs on a worker thread; the reaper,
which mutates the owner map the routes share, stays on the loop and
reads the probe's answer instead of asking the daemon itself.
"""

import asyncio
import fcntl
import pathlib
import subprocess
import sys
import threading
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from fastapi import FastAPI

from vaibify.config import containerLock, journalRustBridge, operationJournal
from vaibify.gui import containerOwnership, pipelineServer, serverLifespan
from tests.testSafeReaper import (
    S_PROJECT_NAME,
    _appBuildReaperApplication,
    _recordBuildOrphanedRecord,
)


@pytest.fixture(autouse=True)
def fixtureIsolateJournalAndLockDirectories(tmp_path, monkeypatch):
    monkeypatch.setattr(
        operationJournal, "_S_JOURNAL_DIRECTORY", str(tmp_path / "journal"),
    )
    monkeypatch.setattr(
        containerLock, "_S_LOCK_DIRECTORY", str(tmp_path / "locks"),
    )


def _fdictRunOneWatchdogTick():
    """Drive the watchdog through one tick; return the thread of each probe."""
    dictThreadByCall = {}
    app = SimpleNamespace(state=SimpleNamespace(
        bReapOwnerships=True,
        dictContainerOwners={S_PROJECT_NAME: _recordBuildOrphanedRecord()},
        fLastActivityMonotonic=0.0,
    ))

    def flistRunningContainers():
        dictThreadByCall["docker"] = threading.get_ident()
        return []

    def fnSweep(appSwept, dictCtx):
        dictThreadByCall["sweep"] = threading.get_ident()

    def fbShouldSelfExit(appAsked, dictCtx, fTimeout):
        dictThreadByCall["selfExit"] = threading.get_ident()
        return True

    async def fnReapOwnedSnapshot(
        appReaped, dictCtx, dictPipelineRunningByName, dictOwnerSnapshot,
    ):
        dictThreadByCall["reap"] = threading.get_ident()
        dictThreadByCall["snapshot"] = dictPipelineRunningByName

    dictCtx = {"docker": SimpleNamespace(
        flistGetRunningContainers=flistRunningContainers)}

    async def fnDrive():
        dictThreadByCall["loop"] = threading.get_ident()
        await serverLifespan._fnIdleShutdownWatchdogLoop(
            app, dictCtx, 0.001, 1.0,
        )

    with patch(
        "vaibify.config.registryManager.fbIsHostProject", lambda sName: False,
    ), patch.object(
        serverLifespan, "_fnSweepSleepPreventionForApp", fnSweep,
    ), patch.object(
        serverLifespan, "_fnReapIdleOwnershipsWithoutBlocking", fnReapOwnedSnapshot,
    ), patch.object(
        pipelineServer, "_fbHubShouldSelfExit", fbShouldSelfExit,
    ), patch.object(serverLifespan.os, "kill", lambda iPid, iSignal: None):
        asyncio.run(asyncio.wait_for(fnDrive(), timeout=10.0))
    return dictThreadByCall


@pytest.mark.falsification
def testTheOwnedPipelineProbeRunsOffTheEventLoop():
    """Kills: asking the daemon about every owner on the event loop."""
    dictThreadByCall = _fdictRunOneWatchdogTick()
    assert dictThreadByCall["docker"] != dictThreadByCall["loop"]
    assert dictThreadByCall["snapshot"] == {S_PROJECT_NAME: False}


@pytest.mark.falsification
def testTheSleepPreventionSweepRunsOffTheEventLoop():
    """Kills: the keep-alive sweep's daemon queries on the event loop."""
    dictThreadByCall = _fdictRunOneWatchdogTick()
    assert dictThreadByCall["sweep"] != dictThreadByCall["loop"]


@pytest.mark.falsification
def testTheSelfExitDecisionRunsOffTheEventLoop():
    """Kills: the busy-veto's daemon queries on the event loop."""
    dictThreadByCall = _fdictRunOneWatchdogTick()
    assert dictThreadByCall["selfExit"] != dictThreadByCall["loop"]


def testTheReaperStaysOnTheLoopWithTheOwnerMap():
    """The owner map is shared with the routes, so its reaper never leaves."""
    dictThreadByCall = _fdictRunOneWatchdogTick()
    assert dictThreadByCall["reap"] == dictThreadByCall["loop"]


@pytest.mark.falsification
def testAnOwnerMissingFromTheSnapshotIsNotReaped():
    """A record claimed after the probe was taken reads as busy.

    Kills: defaulting a name absent from the snapshot to "not running".
    """
    recordOwner = _recordBuildOrphanedRecord()
    app, dictCtx = _appBuildReaperApplication(recordOwner)
    serverLifespan._fnReapIdleOwnershipsForApp(app, dictCtx, {})
    assert S_PROJECT_NAME in app.state.dictContainerOwners
    serverLifespan._fnReapIdleOwnershipsForApp(
        app, dictCtx, {S_PROJECT_NAME: True})
    assert S_PROJECT_NAME in app.state.dictContainerOwners
    serverLifespan._fnReapIdleOwnershipsForApp(
        app, dictCtx, {S_PROJECT_NAME: False})
    assert S_PROJECT_NAME not in app.state.dictContainerOwners


@pytest.fixture(name="dictWatchdogBackendFailure")
def fiterCreateWatchdogBackendFailure(tmp_path, monkeypatch):
    """A bad real helper exchange cannot free its lock or abort later owners."""
    app = FastAPI()
    app.state.bReapOwnerships = True
    app.state.dictContainerOwners = {}
    app.state.dictSessionOwner = {}
    app.state.dictBrowserSessions = {}
    app.state.dictMutationSupervisors = {}
    app.state.dictDurableTaskRecords = {}
    app.state.dictTerminalExecutionRecords = {}
    app.state.iActiveWebSockets = 1
    dictControl = {"listChildren": [], "listReadFailures": [], "listReadSuccesses": [],
        "listSweeps": [], "listSelfExit": [], "iSleepCalls": 0,
        "dictLockHeld": {}, "dictOwnersBefore": {}, "dictJournalBefore": {}}
    listLocks = []
    try:
        pathlib.Path(operationJournal._S_JOURNAL_DIRECTORY).mkdir(exist_ok=True)
        for sName in ("FaultOwner", "ReadyOwner"):
            fileLock = containerLock.ffileAcquireContainerLock(sName, 8050)
            listLocks.append(fileLock)
            recordOwner = _recordBuildOrphanedRecord()
            recordOwner.fileHandleLock = fileLock
            recordOwner.sLeaseId = "lease-" + sName
            recordOwner.sAgentToken = "agent-" + sName
            recordOwner.sContainerId = "id-" + sName
            recordOwner.sBrowserSessionId = "session-" + sName
            app.state.dictContainerOwners[sName] = recordOwner
            app.state.dictSessionOwner[recordOwner.sBrowserSessionId] = sName
            dictControl["dictOwnersBefore"][sName] = recordOwner
            pathJournal = pathlib.Path(operationJournal.fsJournalPathFor(sName))
            pathJournal.write_bytes(b'{"iSchemaVersion":1,"dictOperations":{}}\n')
            dictControl["dictJournalBefore"][sName] = pathJournal.read_bytes()
        dictCtx = {"docker": SimpleNamespace(flistGetRunningContainers=lambda: [])}
        fftReadSnapshot = operationJournal.ftReadJournalSnapshot
        ffbShouldSelfExit = pipelineServer._fbHubShouldSelfExit

        def fprocessLaunch(listArguments, **kwargs):
            if not dictControl["listChildren"]:
                listArguments = [sys.executable, "-c",
                    "import sys; sys.stdout.write('broken-profile\\n'); sys.stdout.flush()"]
            processChild = subprocess.Popen(listArguments, **kwargs)
            dictControl["listChildren"].append(processChild)
            return processChild

        def ftObserveSnapshot(sName):
            try:
                tRead = fftReadSnapshot(sName)
            except operationJournal.OperationJournalBackendError as errorCaught:
                dictControl["listReadFailures"].append((sName, errorCaught))
                raise
            dictControl["listReadSuccesses"].append((sName, tRead))
            return tRead

        def fnObserveSweep(appSwept, dictContext):
            dictControl["listSweeps"].append(appSwept)

        def fbObserveSelfExit(appAsked, dictContext, fTimeout):
            bShouldExit = ffbShouldSelfExit(appAsked, dictContext, fTimeout)
            dictControl["listSelfExit"].append(bShouldExit)
            return bShouldExit

        async def fnSleepForOneTick(fInterval):
            dictControl["iSleepCalls"] += 1
            if dictControl["iSleepCalls"] > 1:
                raise asyncio.CancelledError
            await asyncio.sleep(0)

        monkeypatch.setattr("vaibify.config.registryManager.fbIsHostProject", lambda sName: False)
        monkeypatch.setattr(journalRustBridge, "subprocess", SimpleNamespace(
            Popen=fprocessLaunch, PIPE=subprocess.PIPE, TimeoutExpired=subprocess.TimeoutExpired))
        monkeypatch.setattr(operationJournal, "ftReadJournalSnapshot", ftObserveSnapshot)
        monkeypatch.setattr(serverLifespan, "_fnSweepSleepPreventionForApp", fnObserveSweep)
        monkeypatch.setattr(pipelineServer, "_fbHubShouldSelfExit", fbObserveSelfExit)
        monkeypatch.setattr(serverLifespan, "asyncio", SimpleNamespace(
            sleep=fnSleepForOneTick, to_thread=asyncio.to_thread, CancelledError=asyncio.CancelledError))
        asyncio.run(serverLifespan._fnIdleShutdownWatchdogLoop(app, dictCtx, 0.001, 1.0))
        if (len(dictControl["listReadFailures"]) != 1
                or dictControl["listReadFailures"][0][0] != "FaultOwner"
                or not dictControl["listChildren"]):
            raise RuntimeError("Watchdog control did not reach the real failed journal exchange")
        for processChild in dictControl["listChildren"]:
            if processChild.returncode is None or not all(filePipe.closed for filePipe in (
                    processChild.stdin, processChild.stdout, processChild.stderr)):
                raise RuntimeError("Watchdog control left a helper or pipe unsettled")
        for sName in ("FaultOwner", "ReadyOwner"):
            pathJournal = pathlib.Path(operationJournal.fsJournalPathFor(sName))
            if pathJournal.read_bytes() != dictControl["dictJournalBefore"][sName]:
                raise RuntimeError("Watchdog control changed an owned journal")
            with open(containerLock.fsLockPathFor(sName), "a+") as fileProbe:
                try:
                    fcntl.flock(fileProbe, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    dictControl["dictLockHeld"][sName] = True
                else:
                    dictControl["dictLockHeld"][sName] = False
                    fcntl.flock(fileProbe, fcntl.LOCK_UN)
        dictControl["app"] = app
        yield dictControl
    finally:
        for processChild in dictControl["listChildren"]:
            if processChild.poll() is None:
                processChild.kill()
            for filePipe in (processChild.stdin, processChild.stdout, processChild.stderr):
                if filePipe is not None:
                    filePipe.close()
            processChild.wait(timeout=5.0)
        for fileLock in listLocks:
            if not fileLock.closed:
                containerLock.fnReleaseContainerLock(fileLock)


@pytest.mark.falsification
def testOneBackendErrorRetainsOnlyItsOwnerAndCompletesTheTick(dictWatchdogBackendFailure):
    """Kills: reraising one owner's typed backend error across the whole tick.

    Real journal bytes, a malformed helper exchange and physical owner
    flocks are setup facts. These call assertions judge per-owner progress;
    the unrelated live socket honestly vetoes self-exit, not its decision.
    """
    app = dictWatchdogBackendFailure["app"]
    recordFailed = dictWatchdogBackendFailure["dictOwnersBefore"]["FaultOwner"]
    assert app.state.dictContainerOwners == {"FaultOwner": recordFailed}
    assert recordFailed.sState == containerOwnership.S_OWNER_STATE_ORPHANED_SESSION
    assert app.state.dictSessionOwner == {"session-FaultOwner": "FaultOwner"}
    assert dictWatchdogBackendFailure["dictLockHeld"] == {"FaultOwner": True, "ReadyOwner": False}
    assert [sName for sName, _ in dictWatchdogBackendFailure["listReadSuccesses"]] == ["ReadyOwner"]
    assert len(dictWatchdogBackendFailure["listSweeps"]) == 1
    assert dictWatchdogBackendFailure["listSelfExit"] == [False]


@pytest.mark.parametrize("sFailureEdge", ["terminal-drain", "orphan-predicate"])
def testSynchronousBackendErrorsVetoOnlyTheirOwner(
    tmp_path, monkeypatch, sFailureEdge,
):
    from vaibify.gui import terminalContainment
    app = FastAPI()
    app.state.bReapOwnerships = True
    app.state.dictContainerOwners = {}
    app.state.dictSessionOwner = {}
    app.state.dictBrowserSessions = {}
    app.state.dictMutationSupervisors = {}
    app.state.dictDurableTaskRecords = {}
    app.state.dictTerminalExecutionRecords = {}
    listLocks = []
    dictOwners = {}
    dictJournalBefore = {}
    pathlib.Path(operationJournal._S_JOURNAL_DIRECTORY).mkdir(exist_ok=True)
    try:
        for sName in ("FaultOwner", "ReadyOwner"):
            fileLock = containerLock.ffileAcquireContainerLock(sName, 8050)
            listLocks.append(fileLock)
            recordOwner = _recordBuildOrphanedRecord()
            recordOwner.fileHandleLock = fileLock
            recordOwner.sLeaseId = "lease-" + sName
            recordOwner.sContainerId = "id-" + sName
            recordOwner.sBrowserSessionId = "session-" + sName
            app.state.dictContainerOwners[sName] = recordOwner
            app.state.dictSessionOwner[recordOwner.sBrowserSessionId] = sName
            dictOwners[sName] = recordOwner
            pathJournal = pathlib.Path(operationJournal.fsJournalPathFor(sName))
            pathJournal.write_bytes(b'{"iSchemaVersion":1,"dictOperations":{}}\n')
            dictJournalBefore[sName] = pathJournal.read_bytes()
        if sFailureEdge == "terminal-drain":
            # Real drain record, with group probing explicitly modeled, no Docker claim.
            connection = SimpleNamespace(
                fnSignalProcessGroupMembers=lambda *args: None,
                fdictProbeProcessGroupMembers=lambda *args: {"bConclusive": True, "iMemberCount": 0})
            recordTerminal = terminalContainment.TerminalExecutionRecord(
                "terminal-operation", "FaultOwner", "id-FaultOwner", "exec-not-name",
                0, connection, app.state.dictTerminalExecutionRecords, iProcessGroup=41)
            app.state.dictTerminalExecutionRecords["FaultOwner"] = {
                "terminal-operation": recordTerminal}
            def fnFailJournalSettlement(sName, sOperation):
                raise operationJournal.OperationJournalBackendError("controlled backend failure")
            monkeypatch.setattr(operationJournal, "fnSettleOperation", fnFailJournalSettlement)
        else:
            ffdictRead = operationJournal.fdictReadJournalOutcome
            def fdictReadWithOneFailure(sName):
                if sName == "FaultOwner":
                    raise operationJournal.OperationJournalBackendError("controlled backend failure")
                return ffdictRead(sName)
            monkeypatch.setattr(operationJournal, "fdictReadJournalOutcome", fdictReadWithOneFailure)
        serverLifespan._fnReapIdleOwnershipsForApp(app, {}, {
            "FaultOwner": False, "ReadyOwner": False})
        assert app.state.dictContainerOwners == {"FaultOwner": dictOwners["FaultOwner"]}
        assert app.state.dictSessionOwner == {"session-FaultOwner": "FaultOwner"}
        if sFailureEdge == "terminal-drain":
            assert terminalContainment.fbContainerHasLiveTerminalRecords(app.state, "FaultOwner")
        for sName, bExpectedHeld in [("FaultOwner", True), ("ReadyOwner", False)]:
            with open(containerLock.fsLockPathFor(sName), "a+") as fileProbe:
                try:
                    fcntl.flock(fileProbe, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    bHeld = True
                else:
                    bHeld = False
                    fcntl.flock(fileProbe, fcntl.LOCK_UN)
            assert bHeld is bExpectedHeld
            assert pathlib.Path(operationJournal.fsJournalPathFor(sName)).read_bytes() == dictJournalBefore[sName]
    finally:
        for fileLock in listLocks:
            if not fileLock.closed:
                containerLock.fnReleaseContainerLock(fileLock)


@pytest.mark.parametrize("errorRaised", [ValueError("unrelated"), asyncio.CancelledError()])
def testPerOwnerReapingDoesNotSwallowUnrelatedOrCancellationErrors(monkeypatch, errorRaised):
    from vaibify.gui import terminalContainment
    recordOwner = _recordBuildOrphanedRecord()
    app = SimpleNamespace(state=SimpleNamespace(bReapOwnerships=True,
        dictContainerOwners={"FaultOwner": recordOwner}, dictBrowserSessions={},
        dictMutationSupervisors={}, dictDurableTaskRecords={}))
    def fbRaiseUnrelated(appState, sName):
        raise errorRaised
    monkeypatch.setattr(terminalContainment, "fbContainerHasLiveTerminalRecords", fbRaiseUnrelated)
    with pytest.raises(type(errorRaised)):
        asyncio.run(serverLifespan._fnReapIdleOwnershipsWithoutBlocking(
            app, {}, {"FaultOwner": False}, {"FaultOwner": (recordOwner, recordOwner.iOwnerGeneration)}))
    assert app.state.dictContainerOwners["FaultOwner"] is recordOwner
