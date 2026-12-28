"""Real metadata contention and stale-holder boundaries; no native admission."""

import asyncio
import contextlib
import fcntl
import json
import multiprocessing
import os
from pathlib import Path
import time

import pytest

from vaibify.config import containerLock, operationJournal, registryManager


def _fnHoldCoordinator(sCoordinatorPath, eventReady, eventRelease):
    registryManager._S_LOCK_PATH = sCoordinatorPath
    with registryManager._ffileOpenRegistryLock():
        eventReady.set()
        if not eventRelease.wait(20):
            raise TimeoutError("Parent did not release the coordinator fixture")


def _fnHoldLiveClaim(
    sLockDirectory, sCoordinatorPath, sJournalDirectory,
    sRegistryDirectory, sRegistryPath, eventReady, eventRelease,
):
    containerLock._S_LOCK_DIRECTORY = sLockDirectory
    registryManager._S_LOCK_PATH = sCoordinatorPath
    registryManager._S_REGISTRY_DIRECTORY = sRegistryDirectory
    registryManager._S_REGISTRY_PATH = sRegistryPath
    operationJournal._S_JOURNAL_DIRECTORY = sJournalDirectory
    fileHandle = containerLock.ffileAcquireContainerLock("resource-name", 8137)
    try:
        eventReady.set()
        if not eventRelease.wait(20):
            raise TimeoutError("Parent did not release the claim fixture")
    finally:
        containerLock.fnReleaseContainerLock(fileHandle)


@contextlib.contextmanager
def _fcontextHoldChildLock(fnTarget, tArguments):
    contextSpawn = multiprocessing.get_context("spawn")
    eventReady = contextSpawn.Event()
    eventRelease = contextSpawn.Event()
    processChild = contextSpawn.Process(target=fnTarget, args=(*tArguments, eventReady, eventRelease))
    processChild.start()
    try:
        assert eventReady.wait(15), "actual child never acquired the requested kernel lock"
        yield processChild
    finally:
        eventRelease.set()
        processChild.join(15)
        if processChild.is_alive():
            processChild.kill()
            processChild.join(15)
        assert processChild.exitcode == 0


@pytest.fixture(name="pathPrepareMetadata")
def fpathPrepareMetadata(tmp_path, monkeypatch):
    pathLocks = tmp_path / "locks"
    pathLocks.mkdir()
    monkeypatch.setattr(containerLock, "_S_LOCK_DIRECTORY", str(pathLocks))
    monkeypatch.setattr(registryManager, "_S_LOCK_PATH", str(tmp_path / "registry.lock"))
    monkeypatch.setattr(registryManager, "_S_REGISTRY_DIRECTORY", str(tmp_path))
    monkeypatch.setattr(registryManager, "_S_REGISTRY_PATH", str(tmp_path / "registry.json"))
    return pathLocks


@pytest.fixture(name="appRegistry")
def fappCreateRegistry(pathPrepareMetadata):
    from fastapi import FastAPI
    from vaibify.gui import browserSession
    from vaibify.gui.registryRoutes import fnRegisterRegistryRoutes
    app = FastAPI()
    app.state.dictContainerOwners = {}
    app.state.dictBrowserSessions = browserSession.fdictCreateBrowserSessionStore()
    app.state.iHubPort = 8137
    fnRegisterRegistryRoutes(app, {"require": lambda *args: None, "docker": None})
    return app


def testClaimContentionReturns409WithoutAnInventedOwner(pathPrepareMetadata, appRegistry):
    from starlette.testclient import TestClient

    with _fcontextHoldChildLock(_fnHoldCoordinator, (registryManager._S_LOCK_PATH,)):
        with TestClient(appRegistry) as client:
            fStart = time.monotonic()
            response = client.post("/api/registry/resource-name/claim")
            assert 0.8 <= time.monotonic() - fStart < 1.8
        assert response.status_code == 409
        dictDetail = response.json()["detail"]
        assert dictDetail["bCoordinationUnknown"] is True
        assert dictDetail["bBusy"] is True
        assert dictDetail["bClaimed"] is False
        assert "iLockedByPid" not in dictDetail and "iLockedByPort" not in dictDetail
        assert appRegistry.state.dictContainerOwners == {}
        assert not (pathPrepareMetadata / "resource-name.lock").exists()


def testListingSharesOneDeadlineAcrossCleanupAndReads(appRegistry, monkeypatch):
    from starlette.testclient import TestClient

    monkeypatch.setattr(registryManager, "flistGetAllProjectsWithStatus",
                        lambda: [{"sName": "resource-name", "sContainerName": "resource-name"}])
    with TestClient(appRegistry) as client, registryManager._ffileOpenRegistryLock():
        fStart = time.monotonic()
        response = client.get("/api/registry")
        assert 0.8 <= time.monotonic() - fStart < 1.8
    assert response.status_code == 409
    assert response.json()["detail"]["bCoordinationUnknown"] is True


@pytest.mark.asyncio
@pytest.mark.parametrize("sInterruption", ["cancel", "revoke", "queued-revocation"])
async def testInterruptedMetadataWaitCannotLeaveAnOwner(
    appRegistry, pathPrepareMetadata, monkeypatch, sInterruption,
):
    import httpx
    from tests.sessionTokenTestHelper import fsBootstrapCredential
    from vaibify.gui import browserSession, sessionLifecycle

    eventWaiting = asyncio.Event()
    eventRetry = asyncio.Event()
    loopHub = asyncio.get_running_loop()
    fnWait = registryManager.fnWaitForRegistryCoordinator
    ftClaim = sessionLifecycle.ftClaimWithCardinality

    async def ftReportAttempt(*args, **kwargs):
        if eventWaiting.is_set():
            eventRetry.set()
        return await ftClaim(*args, **kwargs)

    def fnNotifyThenWait():
        loopHub.call_soon_threadsafe(eventWaiting.set)
        fnWait()

    monkeypatch.setattr(registryManager, "fnWaitForRegistryCoordinator", fnNotifyThenWait)
    monkeypatch.setattr(sessionLifecycle, "ftClaimWithCardinality", ftReportAttempt)
    sCredential = fsBootstrapCredential(appRegistry)
    dictStore = appRegistry.state.dictBrowserSessions
    sSessionId = browserSession.fsSessionIdForCredential(dictStore, sCredential)
    lockDrain = sessionLifecycle.flockContainerMutationForAppState(appRegistry.state, "resource-name")
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=appRegistry), base_url="http://localhost",
        headers={"X-Session-Token": sCredential},
    ) as client:
        with registryManager._ffileOpenRegistryLock():
            taskClaim = asyncio.create_task(client.post("/api/registry/resource-name/claim"))
            await asyncio.wait_for(eventWaiting.wait(), 3)
            assert not sessionLifecycle.flockSessionCardinalityForAppState(appRegistry.state).locked()
            assert not lockDrain.locked()
            if sInterruption == "cancel":
                taskClaim.cancel()
            elif sInterruption == "revoke":
                assert browserSession.fbRevokeSessionById(dictStore, sSessionId)
        if sInterruption == "queued-revocation":
            async with lockDrain:
                await asyncio.wait_for(eventRetry.wait(), 3)
                assert browserSession.fbRevokeSessionById(dictStore, sSessionId)
        if sInterruption == "cancel":
            with pytest.raises(asyncio.CancelledError):
                await taskClaim
        else:
            assert (await taskClaim).status_code == 401
    assert not appRegistry.state.dictContainerOwners
    assert not (pathPrepareMetadata / "resource-name.lock").exists()


@pytest.mark.parametrize("sRead", ["one", "all"])
def testBusyMetadataNeverReportsAnAbsentHolder(pathPrepareMetadata, sRead):
    with _fcontextHoldChildLock(_fnHoldCoordinator, (registryManager._S_LOCK_PATH,)):
        fStart = time.monotonic()
        with pytest.raises(containerLock.ContainerCoordinationError) as error:
            if sRead == "one":
                containerLock.fdictReadLockHolder("resource-name")
            else:
                containerLock.flistReadAllLockHolders()
        assert 0.8 <= time.monotonic() - fStart < 1.8
        assert error.value.bBusy is True
        assert error.value.iHolderPid is None and error.value.iHolderPort is None


def _fnPauseCliOperation(pathLocks, sSessions, sJournal, sFirst, eventContended,
                         eventReady, eventRelease):
    from vaibify.cli import commandSessions, commandStart
    from vaibify.config import sessionRegistry

    sessionRegistry._S_SESSION_DIRECTORY = sSessions
    containerLock._S_LOCK_DIRECTORY = str(pathLocks)
    operationJournal._S_JOURNAL_DIRECTORY = sJournal
    registryManager._S_REGISTRY_DIRECTORY = str(pathLocks.parent)
    registryManager._S_REGISTRY_PATH = str(pathLocks.parent / "registry.json")
    registryManager._S_LOCK_PATH = str(pathLocks.parent / "registry.lock")
    contextOriginal = registryManager.fcontextHoldRegistryCoordinator

    @contextlib.contextmanager
    def contextPauseInsideCoordinator():
        with contextOriginal():
            eventReady.set()
            assert eventContended.wait(10)
            yield

    registryManager.fcontextHoldRegistryCoordinator = contextPauseInsideCoordinator
    if sFirst == "list":
        commandSessions.fnListSessionsCommand.main(args=[], standalone_mode=False)
        return
    fileClaim = commandStart._ffileAcquireProjectLockOrExit("resource-name", 8137)
    try:
        assert eventRelease.wait(15)
    finally:
        containerLock.fnReleaseContainerLock(fileClaim)


@pytest.mark.parametrize("sFirst", ["list", "claim"])
def testCliListingOverlapsAClaim(pathPrepareMetadata, monkeypatch, capsys, sFirst):
    from vaibify.cli import commandSessions, commandStart
    from vaibify.config import sessionRegistry

    eventContended = multiprocessing.get_context("spawn").Event()
    fnFlock = fcntl.flock

    def fnObserveRealContention(fileHandle, iFlags):
        try:
            fnFlock(fileHandle, iFlags)
        except BlockingIOError:
            if os.path.samestat(os.fstat(fileHandle.fileno()), os.stat(registryManager._S_LOCK_PATH)):
                eventContended.set()
            raise

    fileSlot = sessionRegistry.ffileAcquireSessionSlot("hub", 8137)
    try:
        with _fcontextHoldChildLock(_fnPauseCliOperation, (
            pathPrepareMetadata, sessionRegistry._S_SESSION_DIRECTORY,
            operationJournal._S_JOURNAL_DIRECTORY, sFirst, eventContended,
        )):
            monkeypatch.setattr(fcntl, "flock", fnObserveRealContention)
            if sFirst == "list":
                fileClaim = commandStart._ffileAcquireProjectLockOrExit("resource-name", 8137)
                containerLock.fnReleaseContainerLock(fileClaim)
            else:
                commandSessions.fnListSessionsCommand.main(args=[], standalone_mode=False)
                assert "containers=[resource-name]" in capsys.readouterr().out
                with pytest.raises(SystemExit, match="1"):
                    commandStart._ffileAcquireProjectLockOrExit("resource-name", 8138)
                assert "port=8137" in capsys.readouterr().err
            assert eventContended.is_set()
    finally:
        sessionRegistry.fnReleaseSessionSlot(fileSlot)


def testCouncilHoldsRecoveryWithoutInventingAPeer(pathPrepareMetadata, monkeypatch, caplog):
    from vaibify.gui import agentCouncilController, agentCouncilDockerGateway, agentCouncilRegistry

    dictCampaign = {"dictProjectIdentity": {"sResourceName": "resource-name",
                                            "sProjectRepoPath": "/repos/other"}}
    dictRegistry = agentCouncilRegistry.fdictCreateCouncilRegistry()
    dictSurvivor = {"sResourceName": "resource-name", "sContainerId": "runner-id",
                    "sReservationId": "reservation-id"}
    monkeypatch.setattr(agentCouncilDockerGateway, "flistDiscoverLabeledRunners",
                        lambda dockerCouncil: [dictSurvivor])
    monkeypatch.setattr(agentCouncilDockerGateway, "fdictDestroyRunnerAndProveAbsence",
                        lambda *args: pytest.fail("destroy attempted with ownership unknown"))
    with _fcontextHoldChildLock(_fnHoldCoordinator, (registryManager._S_LOCK_PATH,)):
        with pytest.raises(agentCouncilController.CouncilCommandError) as error:
            agentCouncilController._fnRefuseUnsettledCampaignWork(
                dictRegistry, dictCampaign, "campaign-id", "resume")
        assert "cannot verify project ownership" in str(error.value)
        assert "another live hub" not in str(error.value)
        assert isinstance(error.value.__cause__, containerLock.ContainerCoordinationError)
        assert agentCouncilRegistry.fbShouldDeferCampaignRecovery(dictCampaign)
        dictReport = agentCouncilRegistry.fdictReconcileLabeledRunnersOnRestart(dictRegistry, object())
        assert dictReport["listSparedToLivePeer"] == []
        assert dictReport["listOwnershipUnknown"] == ["reservation-id"]
        assert "Peer ownership unknown" in caplog.text
    assert not agentCouncilRegistry.fbShouldDeferCampaignRecovery(dictCampaign)
    agentCouncilController._fnRefuseUnsettledCampaignWork(
        dictRegistry, dictCampaign, "campaign-id", "resume")


def testContendedReapReportsHoldAndLeavesRealJournalUnchanged(pathPrepareMetadata, caplog):
    operationJournal.fsPrepareOperation("resource-name", "helper", "fixture work")
    pathJournal = Path(operationJournal.fsJournalPathFor("resource-name"))
    baBefore = pathJournal.read_bytes()
    with _fcontextHoldChildLock(_fnHoldCoordinator, (registryManager._S_LOCK_PATH,)):
        containerLock.fnReapStaleContainerLocks()
    assert pathJournal.read_bytes() == baBefore
    assert "Canonical metadata reap and journal probe held" in caplog.text


def _fnPauseAutomaticProbe(pathLocks, sJournalDirectory, eventReady, eventRelease):
    containerLock._S_LOCK_DIRECTORY = str(pathLocks)
    registryManager._S_LOCK_PATH = str(pathLocks.parent / "registry.lock")
    operationJournal._S_JOURNAL_DIRECTORY = sJournalDirectory

    def fnPauseBeforeResolution(sName, connectionDocker):
        assert sName == "resource-name"
        eventReady.set()
        if not eventRelease.wait(20):
            raise TimeoutError("Parent did not release the automatic probe")

    containerLock.fnReapStaleContainerLocks(fnTerminateOrphanedTerminals=fnPauseBeforeResolution)


@pytest.mark.falsification
def testAutomaticProbeExcludesClaimsEvenWithoutAPriorLockFile(pathPrepareMetadata):
    """Kills: resolving a journal without taking the flock when its file is missing."""
    operationJournal.fsPrepareOperation("resource-name", "exec", "old-work")
    pathJournal = Path(operationJournal.fsJournalPathFor("resource-name"))
    baBefore = pathJournal.read_bytes()
    assert not (pathPrepareMetadata / "resource-name.lock").exists()
    with _fcontextHoldChildLock(_fnPauseAutomaticProbe, (
        pathPrepareMetadata, operationJournal._S_JOURNAL_DIRECTORY,
    )) as processChild:
        with registryManager.fcontextHoldRegistryCoordinator():
            assert pathJournal.read_bytes() == baBefore
        try:
            fileClaim = containerLock.ffileAcquireContainerLock("resource-name", 8137)
        except containerLock.ContainerLockedError as error:
            assert error.iHolderPid == processChild.pid
            assert error.iHolderPort == 0
        else:
            containerLock.fnReleaseContainerLock(fileClaim)
            pytest.fail("A competing claim entered during automatic resolution")
        assert pathJournal.read_bytes() == baBefore
    assert not pathJournal.exists()
    fileClaim = containerLock.ffileAcquireContainerLock("resource-name", 8137)
    try:
        sNew = operationJournal.fsPrepareOperation("resource-name", "exec", "new-work")
        containerLock.fnReapStaleContainerLocks()
        assert list(json.loads(pathJournal.read_bytes())["dictOperations"]) == [sNew]
    finally:
        containerLock.fnReleaseContainerLock(fileClaim)


def testAutomaticProbeDefersIfCoordinatorBecameBusy(pathPrepareMetadata, caplog):
    operationJournal.fsPrepareOperation("resource-name", "exec", "old-work")
    pathJournal = Path(operationJournal.fsJournalPathFor("resource-name"))
    baBefore = pathJournal.read_bytes()
    with _fcontextHoldChildLock(_fnHoldCoordinator, (registryManager._S_LOCK_PATH,)):
        containerLock._fnAutoProbeOneJournaledContainer(
            "resource-name", None, lambda *_: pytest.fail("probe ran without coordination"),
        )
    assert "Automatic journal probe deferred" in caplog.text
    assert pathJournal.read_bytes() == baBefore
    assert not (pathPrepareMetadata / "resource-name.lock").exists()


def testAutomaticProbeReleasesItsLockAfterTerminationFails(pathPrepareMetadata):
    def fnFailTermination(sName, connectionDocker):
        raise OSError("orphan cleanup failed")

    operationJournal.fsPrepareOperation("resource-name", "exec", "old-work")
    pathJournal = Path(operationJournal.fsJournalPathFor("resource-name"))
    baBefore = pathJournal.read_bytes()
    with pytest.raises(OSError, match="orphan cleanup failed"):
        containerLock.fnReapStaleContainerLocks(fnTerminateOrphanedTerminals=fnFailTermination)
    assert pathJournal.read_bytes() == baBefore
    fileClaim = containerLock.ffileAcquireReconciliationLock("resource-name", 8137)
    containerLock.fnReleaseContainerLock(fileClaim)


def _fnExitImmediately():
    return


def _fiGetActualExitedPid():
    contextSpawn = multiprocessing.get_context("spawn")
    processChild = contextSpawn.Process(target=_fnExitImmediately)
    processChild.start()
    processChild.join(15)
    assert processChild.exitcode == 0
    return processChild.pid


@contextlib.contextmanager
def _fcontextRetainDeadHolder(pathLocks):
    pathLock = pathLocks / "resource-name.lock"
    with pathLock.open("w+", encoding="utf-8") as fileHandle:
        json.dump({"iPid": _fiGetActualExitedPid(), "iPort": 8138, "sProjectName": "resource-name"}, fileHandle)
        fileHandle.flush()
        fcntl.flock(fileHandle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield pathLock, fileHandle


@pytest.mark.parametrize("sFrontdoor", ["claim", "reap", "holder"])
def testAllThreeFrontdoorsReapARealDeadHolder(pathPrepareMetadata, sFrontdoor):
    with _fcontextRetainDeadHolder(pathPrepareMetadata) as (pathLock, fileLeaked):
        iOldInode = os.fstat(fileLeaked.fileno()).st_ino
        if sFrontdoor == "claim":
            fileClaim = containerLock.ffileAcquireReconciliationLock("resource-name", 8140)
            try:
                assert os.fstat(fileClaim.fileno()).st_ino != iOldInode
                assert os.stat(pathLock).st_ino == os.fstat(fileClaim.fileno()).st_ino
            finally:
                containerLock.fnReleaseContainerLock(fileClaim)
        elif sFrontdoor == "reap":
            containerLock.fnReapStaleContainerLocks()
            assert not pathLock.exists()
        else:
            assert containerLock.fdictReadLockHolder("resource-name") == {}
            assert not pathLock.exists()


@pytest.mark.parametrize("sFrontdoor", ["claim", "reap", "holder"])
def testOldStaleObservationCannotEraseLaterLivePublication(pathPrepareMetadata, sFrontdoor):
    pathLock = pathPrepareMetadata / "resource-name.lock"
    pathLock.write_text(json.dumps({"iPid": _fiGetActualExitedPid(), "iPort": 8138}), encoding="utf-8")
    dictStaleObservation = json.loads(pathLock.read_text())
    with _fcontextHoldChildLock(_fnHoldLiveClaim, (
        str(pathPrepareMetadata), registryManager._S_LOCK_PATH,
        operationJournal._S_JOURNAL_DIRECTORY,
        registryManager._S_REGISTRY_DIRECTORY, registryManager._S_REGISTRY_PATH,
    )) as processChild:
        iLiveInode = pathLock.stat().st_ino
        assert dictStaleObservation["iPid"] != processChild.pid
        if sFrontdoor == "claim":
            with pytest.raises(containerLock.ContainerLockedError) as error:
                containerLock.ffileAcquireReconciliationLock("resource-name", 8140)
            assert error.value.iHolderPid == processChild.pid
        elif sFrontdoor == "reap":
            containerLock.fnReapStaleContainerLocks()
        else:
            assert containerLock.fdictReadLockHolder("resource-name")["iPid"] == processChild.pid
        assert pathLock.stat().st_ino == iLiveInode
        assert json.loads(pathLock.read_text())["iPid"] == processChild.pid


@pytest.mark.parametrize("sKind", ["symlink", "fifo", "hardlink"])
def testInvalidCoordinatorNeverRedirectsOrTruncates(pathPrepareMetadata, sKind):
    pathCoordinator = Path(registryManager._S_LOCK_PATH)
    pathTarget = pathPrepareMetadata.parent / "unchanged-content"
    pathTarget.write_bytes(b"unrelated bytes remain exact")
    if sKind == "symlink":
        pathCoordinator.symlink_to(pathTarget)
    elif sKind == "fifo":
        os.mkfifo(pathCoordinator)
    else:
        os.link(pathTarget, pathCoordinator)
    with pytest.raises(containerLock.ContainerCoordinationError):
        containerLock.ffileAcquireReconciliationLock("resource-name", 8140)
    assert pathTarget.read_bytes() == b"unrelated bytes remain exact"
    assert not (pathPrepareMetadata / "resource-name.lock").exists()


def testCanonicalSymlinkNeverWritesOrUnlinksTarget(pathPrepareMetadata):
    pathTarget = pathPrepareMetadata.parent / "unrelated-holder"
    pathTarget.write_bytes(b"unchanged unrelated holder")
    pathLock = pathPrepareMetadata / "resource-name.lock"
    pathLock.symlink_to(pathTarget)
    with pytest.raises(containerLock.ContainerCoordinationError):
        containerLock.ffileAcquireReconciliationLock("resource-name", 8140)
    assert pathLock.is_symlink()
    assert pathTarget.read_bytes() == b"unchanged unrelated holder"


def testRootAliasRebindRefusesBeforeStaleUnlink(pathPrepareMetadata):
    with _fcontextRetainDeadHolder(pathPrepareMetadata) as (pathLock, fileLeaked):
        with pytest.raises(containerLock.ContainerCoordinationError):
            with containerLock._fcontextHoldCanonicalMetadata("resource-name") as iDirectory:
                pathMoved = pathPrepareMetadata.with_name("old-locks")
                pathPrepareMetadata.rename(pathMoved)
                pathPrepareMetadata.mkdir()
                pathSentinel = pathPrepareMetadata / "resource-name.lock"
                pathSentinel.write_bytes(b"replacement directory sentinel")
                containerLock._fdictReapOrReadCanonicalMetadata(fileLeaked, str(pathLock), iDirectory)
        assert pathSentinel.read_bytes() == b"replacement directory sentinel"
        assert (pathMoved / "resource-name.lock").exists()


def testWaitRefusesAnUnavailableMetadataDirectory(pathPrepareMetadata, monkeypatch):
    pathFile = pathPrepareMetadata.parent / "regular-file"
    pathFile.write_bytes(b"unrelated")
    monkeypatch.setattr(registryManager, "_S_LOCK_PATH", str(pathFile / "registry.lock"))
    with pytest.raises(registryManager.RegistryCoordinationError) as error:
        registryManager.fnWaitForRegistryCoordinator()
    assert not error.value.bBusy
    assert pathFile.read_bytes() == b"unrelated"


def testCoordinatorIsReleasedBeforeRealJournalResolution(pathPrepareMetadata, monkeypatch):
    fdictOriginalResolve = operationJournal.fdictResolveContainerJournal
    def fdictResolveWhileCheckingCoordinator(*args, **kwargs):
        with registryManager.fcontextHoldRegistryCoordinator():
            return fdictOriginalResolve(*args, **kwargs)
    monkeypatch.setattr(operationJournal, "fdictResolveContainerJournal", fdictResolveWhileCheckingCoordinator)
    fileClaim = containerLock.ffileAcquireContainerLock("resource-name", 8140)
    containerLock.fnReleaseContainerLock(fileClaim)


@pytest.mark.falsification
def testAnInheritedDescriptorCannotExtendTheMetadataLock(pathPrepareMetadata, monkeypatch):
    """Kills: relying on close alone to release the short coordinator flock."""
    fnCheckIdentity = registryManager._fnAssertCoordinatorCurrent
    listCopies = []

    def fnCheckAndDuplicate(fileHandle, iDirectory, sDirectory):
        fnCheckIdentity(fileHandle, iDirectory, sDirectory)
        if not listCopies:
            listCopies.append(os.dup(fileHandle.fileno()))

    monkeypatch.setattr(registryManager, "_fnAssertCoordinatorCurrent", fnCheckAndDuplicate)
    try:
        with registryManager.fcontextHoldRegistryCoordinator():
            assert len(listCopies) == 1
            with pytest.raises(containerLock.ContainerCoordinationError) as error:
                containerLock.fdictReadLockHolder("resource-name")
            assert error.value.bBusy
        assert os.path.samestat(os.fstat(listCopies[0]), os.stat(registryManager._S_LOCK_PATH))
        assert containerLock.fdictReadLockHolder("resource-name") == {}
    finally:
        for iDescriptor in listCopies:
            os.close(iDescriptor)


def testCoordinatorReadDoesNotTruncateExistingWriterBytes(pathPrepareMetadata):
    pathCoordinator = Path(registryManager._S_LOCK_PATH)
    pathCoordinator.write_bytes(b"existing coordinator bytes")
    with registryManager.fcontextHoldRegistryCoordinator():
        assert pathCoordinator.read_bytes() == b"existing coordinator bytes"
    assert pathCoordinator.read_bytes() == b"existing coordinator bytes"
    registryManager.fnSaveRegistry({"listProjects": []})
    assert json.loads(Path(registryManager._S_REGISTRY_PATH).read_text()) == {"listProjects": []}


@pytest.mark.parametrize("sCaller", ["open", "repair", "reconcile", "sessions"])
def testCliContentionExplainsUnknownWithoutRoutingOrLaunching(pathPrepareMetadata, capsys, sCaller):
    from vaibify.cli import commandOpen, commandRepair, commandReconcile, commandSessions
    from vaibify.config import sessionRegistry
    import click
    fileSlot = sessionRegistry.ffileAcquireSessionSlot("hub", 8137)
    try:
        with _fcontextHoldChildLock(_fnHoldCoordinator, (registryManager._S_LOCK_PATH,)):
            if sCaller == "open":
                assert commandOpen._fiResolveHubPortOrExplain("resource-name") == 0
            elif sCaller == "repair":
                assert commandRepair._fiRunRepair(None, "resource-name", "network") == 1
            elif sCaller == "reconcile":
                assert commandReconcile.fiRunReconcileCommand("resource-name", True) == 2
            else:
                with pytest.raises(click.ClickException, match="metadata is busy"):
                    commandSessions.fnListSessions()
                return
        assert "metadata is busy" in capsys.readouterr().err
    finally:
        sessionRegistry.fnReleaseSessionSlot(fileSlot)


def testCrashReconcileDoesNotInventALiveHubForCoordinatorContention(pathPrepareMetadata):
    from vaibify.config import reconciliation
    with _fcontextHoldChildLock(_fnHoldCoordinator, (registryManager._S_LOCK_PATH,)):
        with pytest.raises(reconciliation.ReconciliationRefusedError, match="metadata is busy") as error:
            reconciliation.fdictReconcileCrashTimeJournal("resource-name")
    assert "live vaibify process" not in str(error.value)


def _fnHoldClaimWithAnIsolatedImportDefault(
    sDecoyJournalDirectory, sLockDirectory, sCoordinatorPath,
    sJournalDirectory, sRegistryDirectory, sRegistryPath,
    eventReady, eventRelease,
):
    operationJournal._S_JOURNAL_DIRECTORY = sDecoyJournalDirectory
    _fnHoldLiveClaim(
        sLockDirectory, sCoordinatorPath, sJournalDirectory,
        sRegistryDirectory, sRegistryPath, eventReady, eventRelease,
    )


def testSpawnedClaimUsesParentJournalAndLeavesImportDefaultUntouched(pathPrepareMetadata):
    operationJournal.fsPrepareOperation("resource-name", "helper", "isolated prepared work")
    pathSelectedJournal = Path(operationJournal.fsJournalPathFor("resource-name"))
    baPrepared = pathSelectedJournal.read_bytes()
    pathDecoyDirectory = pathPrepareMetadata.parent / "isolated-import-default-journal"
    pathDecoyDirectory.mkdir()
    pathDecoyJournal = pathDecoyDirectory / pathSelectedJournal.name
    pathDecoyJournal.write_bytes(baPrepared)
    with _fcontextHoldChildLock(_fnHoldClaimWithAnIsolatedImportDefault, (
        str(pathDecoyDirectory), str(pathPrepareMetadata), registryManager._S_LOCK_PATH,
        operationJournal._S_JOURNAL_DIRECTORY,
        registryManager._S_REGISTRY_DIRECTORY, registryManager._S_REGISTRY_PATH,
    )) as processChild:
        assert not pathSelectedJournal.exists()
        assert pathDecoyJournal.read_bytes() == baPrepared
        dictHolder = containerLock.fdictReadLockHolder("resource-name")
        assert dictHolder["iPid"] == processChild.pid
        assert dictHolder["sProjectName"] == "resource-name"
