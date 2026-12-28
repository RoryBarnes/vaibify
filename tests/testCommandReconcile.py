"""Tests for the ``vaibify reconcile`` CLI (design §8, 3c).

Discovery picks the path: with no live flock holder the crash-time
transaction runs directly; with a live holder the request routes over
that hub's host control socket. The routing test here is real end to
end: a REAL child process holds the container flock, a REAL Unix
socket serves the REAL handlers, and the REAL CLI entry function
drives the round trip.
"""

from vaibify.config import registryManager as moduleRegistryCoordinator
from vaibify.config import operationJournal as moduleParentJournal

import asyncio
import multiprocessing
import os
import re
import shlex
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace

import click
import pytest
from click.testing import CliRunner

from vaibify.cli import commandReconcile
from vaibify.cli.commandReconcile import fiRunReconcileCommand
from vaibify.config import containerLock, operationJournal
from vaibify.gui import containerOwnership, hostControlChannel
from vaibify.gui.hostBusyOracle import fbHostProjectHasLiveRun

S_PROJECT = "demo"
I_HUB_PORT = 8123


# This file binds a real port or unix socket, so two of its tests
# on one machine contend however isolated their source trees are.
# The re-kill harness keeps them out of its parallel workers.
pytestmark = pytest.mark.exclusive


@pytest.fixture(autouse=True)
def fixtureIsolateJournalAndLockDirs(tmp_path, monkeypatch):
    """Redirect ~/.vaibify/journal and ~/.vaibify/locks to tmp_path."""
    monkeypatch.setattr(
        operationJournal, "_S_JOURNAL_DIRECTORY", str(tmp_path / "journal"),
    )
    monkeypatch.setattr(
        containerLock, "_S_LOCK_DIRECTORY", str(tmp_path / "locks"),
    )
    monkeypatch.setattr(moduleRegistryCoordinator, "_S_LOCK_PATH", str(tmp_path / "registry.lock"))
    monkeypatch.setattr(moduleRegistryCoordinator, "_S_REGISTRY_DIRECTORY", str(tmp_path))
    monkeypatch.setattr(moduleRegistryCoordinator, "_S_REGISTRY_PATH", str(tmp_path / "registry.json"))
    return tmp_path


@pytest.fixture(autouse=True)
def fixtureNeverTouchARealDockerDaemon(monkeypatch):
    """Keep the CLI hermetic: no test may reach a live Docker daemon."""
    monkeypatch.setattr(
        commandReconcile, "_fconnectionCreateDockerQuietly", lambda: None,
    )


@pytest.fixture
def fixtureShortControlDirectory(monkeypatch):
    """Point the control directory at a path short enough for AF_UNIX."""
    sDirectory = tempfile.mkdtemp(prefix="vaibifyCtl")
    if len(sDirectory) > 70:
        sDirectory = tempfile.mkdtemp(prefix="vaibifyCtl", dir="/tmp")
    monkeypatch.setattr(
        hostControlChannel, "_S_CONTROL_DIRECTORY", sDirectory,
    )
    yield sDirectory
    for sEntry in os.listdir(sDirectory):
        os.unlink(os.path.join(sDirectory, sEntry))
    os.rmdir(sDirectory)


def _fnJournalDeadHelperRecord():
    """Journal an IN_FLIGHT helper whose holder is dead; return its id."""
    processDead = subprocess.Popen(
        [sys.executable, "-c", "pass"], start_new_session=True,
    )
    processDead.wait()
    sOperationId = operationJournal.fsPrepareOperation(
        S_PROJECT, "helper", "an abandoned helper",
    )
    operationJournal.fnPromoteOperationToInFlight(
        S_PROJECT, sOperationId,
        {
            "iHolderPid": processDead.pid,
            "iHolderProcessGroup": processDead.pid,
        },
    )
    return sOperationId


def test_the_command_is_registered_with_the_cli_group():
    from vaibify.cli.main import main
    resultHelp = CliRunner().invoke(main, ["reconcile", "--help"])
    assert resultHelp.exit_code == 0
    assert "Prove a quarantined container" in resultHelp.output
    assert "--break-glass" in resultHelp.output
    assert "--force-abandon" in resultHelp.output


def test_an_invalid_container_name_exits_2(capsys):
    assert fiRunReconcileCommand("../escape", True) == 2
    assert "invalid container name" in capsys.readouterr().err


def test_no_journal_and_no_holder_reports_nothing_to_reconcile(capsys):
    assert fiRunReconcileCommand(S_PROJECT, True) == 0
    assert "nothing to reconcile" in capsys.readouterr().out


def test_crash_time_reconcile_shows_the_records_and_restores_claim(capsys):
    """The happy crash-time path: display, prove, clear, claimable.

    The record is NEEDS_RECONCILIATION — the state the automatic tier
    never clears — so the claim refusal before and the grant after are
    both the reconcile command's doing.
    """
    sOperationId = _fnJournalDeadHelperRecord()
    operationJournal.fnMarkOperationNeedsReconciliation(
        S_PROJECT, sOperationId,
    )
    with pytest.raises(containerLock.ContainerQuarantinedError):
        containerLock.ffileAcquireContainerLock(S_PROJECT, 8200)
    assert fiRunReconcileCommand(S_PROJECT, True) == 0
    sOutput = capsys.readouterr().out
    assert sOperationId in sOutput
    assert "kind:      helper" in sOutput
    assert "prepared:" in sOutput
    assert "claimable again" in sOutput
    assert not os.path.exists(operationJournal.fsJournalPathFor(S_PROJECT))
    fileHandle = containerLock.ffileAcquireContainerLock(S_PROJECT, 8200)
    containerLock.fnReleaseContainerLock(fileHandle)


def test_a_declined_confirmation_leaves_the_quarantine_standing(
    capsys, monkeypatch,
):
    _fnJournalDeadHelperRecord()
    monkeypatch.setattr(click, "confirm", lambda *ta, **dictKw: False)
    assert fiRunReconcileCommand(S_PROJECT, False) == 1
    assert "quarantine stands" in capsys.readouterr().out
    assert os.path.exists(operationJournal.fsJournalPathFor(S_PROJECT))


def test_an_unprovable_operation_refuses_and_keeps_the_quarantine(capsys):
    """A Docker-identified record with no reachable verifier refuses."""
    sOperationId = operationJournal.fsPrepareOperation(
        S_PROJECT, "exec", "container command",
    )
    operationJournal.fnPromoteOperationToInFlight(
        S_PROJECT, sOperationId, {"sDockerExecId": "feedface"},
    )
    assert fiRunReconcileCommand(S_PROJECT, True) == 1
    assert "Reconciliation refused" in capsys.readouterr().err
    assert os.path.exists(operationJournal.fsJournalPathFor(S_PROJECT))


def test_a_malformed_journal_names_the_break_glass_with_the_real_hash(
    capsys,
):
    sJournalPath = operationJournal.fsJournalPathFor(S_PROJECT)
    os.makedirs(os.path.dirname(sJournalPath), exist_ok=True)
    with open(sJournalPath, "wb") as fileHandle:
        fileHandle.write(b"\x00malformed marker")
    assert fiRunReconcileCommand(S_PROJECT, True) == 1
    sErrorOutput = capsys.readouterr().err
    sMarkerSha256 = operationJournal.fsComputeJournalFileSha256(S_PROJECT)
    assert f"--break-glass {sMarkerSha256}" in sErrorOutput
    assert os.path.exists(sJournalPath)


def test_the_crash_time_break_glass_clears_the_hash_matched_marker(
    capsys, monkeypatch,
):
    listStopped = []

    def _fbRecordProvenStop(sContainerName):
        listStopped.append(sContainerName)
        return True

    monkeypatch.setattr(
        commandReconcile, "_fbStopContainerByName", _fbRecordProvenStop,
    )
    sJournalPath = operationJournal.fsJournalPathFor(S_PROJECT)
    os.makedirs(os.path.dirname(sJournalPath), exist_ok=True)
    with open(sJournalPath, "wb") as fileHandle:
        fileHandle.write(b"\x00malformed marker")
    sMarkerSha256 = operationJournal.fsComputeJournalFileSha256(S_PROJECT)
    assert fiRunReconcileCommand(
        S_PROJECT, True, sBreakGlassSha256="f" * 64,
    ) == 1
    assert os.path.exists(sJournalPath)
    assert listStopped == [], (
        "a hash-mismatched break-glass must stop nothing"
    )
    assert fiRunReconcileCommand(
        S_PROJECT, True, sBreakGlassSha256=sMarkerSha256,
    ) == 0
    assert listStopped == [S_PROJECT]
    assert not os.path.exists(sJournalPath)


def test_force_abandon_without_a_live_hub_exits_2(capsys):
    assert fiRunReconcileCommand(
        S_PROJECT, True, sForceAbandonOperationId="op-1",
    ) == 2
    assert "no live vaibify process" in capsys.readouterr().err


# ---------------------------------------------------------------------
# The live-hub routing path, end to end.
# ---------------------------------------------------------------------

def fnHoldContainerFlockInChild(
    sLockDirectory, sProjectName, iPort, eventRelease, sCoordinatorPath, sJournalDirectory, sRegistryDirectory, sRegistryPath,
):
    """Child: hold the container flock as a live foreign process."""
    import vaibify.config.containerLock as childLockModule
    childLockModule._S_LOCK_DIRECTORY = sLockDirectory
    from vaibify.config import registryManager as moduleRegistryCoordinator
    moduleRegistryCoordinator._S_LOCK_PATH = sCoordinatorPath
    moduleRegistryCoordinator._S_REGISTRY_DIRECTORY = sRegistryDirectory
    moduleRegistryCoordinator._S_REGISTRY_PATH = sRegistryPath
    from vaibify.config import operationJournal as moduleChildJournal
    moduleChildJournal._S_JOURNAL_DIRECTORY = sJournalDirectory
    fileHandleLock = childLockModule.ffileAcquireContainerLock(
        sProjectName, iPort,
    )
    eventRelease.wait(timeout=60)
    childLockModule.fnReleaseContainerLock(fileHandleLock)


def _fprocessStartForeignFlockHolder():
    """Start a real child holding the flock; return (process, event)."""
    contextSpawn = multiprocessing.get_context("spawn")
    eventRelease = contextSpawn.Event()
    processHolder = contextSpawn.Process(
        target=fnHoldContainerFlockInChild,
        args=(
            containerLock._S_LOCK_DIRECTORY, S_PROJECT, I_HUB_PORT,
            eventRelease, moduleRegistryCoordinator._S_LOCK_PATH,
              moduleParentJournal._S_JOURNAL_DIRECTORY,
              moduleRegistryCoordinator._S_REGISTRY_DIRECTORY, moduleRegistryCoordinator._S_REGISTRY_PATH),
    )
    processHolder.start()
    for _ in range(300):
        if containerLock.fdictReadLockHolder(S_PROJECT):
            return processHolder, eventRelease
        time.sleep(0.1)
    eventRelease.set()
    processHolder.join()
    raise AssertionError("the child never acquired the container flock")


def _fappBuildFakeHubApplication():
    """Return a SimpleNamespace app with the hub state the channel uses."""
    return SimpleNamespace(state=SimpleNamespace(
        iHubPort=I_HUB_PORT,
        listLifespanStartup=[],
        listLifespanShutdown=[],
        dictContainerOwners={},
        dictMutationSupervisors={},
        dictDurableTaskRecords={},
    ))


async def _fiServeHubAndRunCommand(app, tArguments, dictKeywordArguments):
    """Serve the real control socket while the real CLI entry runs."""
    hostControlChannel.fnRegisterHostControlChannel(app, {})
    for fnStartup in app.state.listLifespanStartup:
        await fnStartup(app)
    try:
        return await asyncio.to_thread(
            fiRunReconcileCommand, *tArguments, **dictKeywordArguments,
        )
    finally:
        for fnShutdown in app.state.listLifespanShutdown:
            await fnShutdown(app)


def _fnServeOwnedHubInChild(
    sLockDirectory, sJournalDirectory, sCoordinatorPath,
    sRegistryDirectory, sRegistryPath, sControlDirectory, eventReady, eventRelease,
):
    containerLock._S_LOCK_DIRECTORY = sLockDirectory
    operationJournal._S_JOURNAL_DIRECTORY = sJournalDirectory
    moduleRegistryCoordinator._S_LOCK_PATH = sCoordinatorPath
    moduleRegistryCoordinator._S_REGISTRY_DIRECTORY = sRegistryDirectory
    moduleRegistryCoordinator._S_REGISTRY_PATH = sRegistryPath
    hostControlChannel._S_CONTROL_DIRECTORY = sControlDirectory
    async def fnServe():
        fileHandle = containerLock.ffileAcquireReconciliationLock(S_PROJECT, I_HUB_PORT)
        app = _fappBuildFakeHubApplication()
        app.state.dictContainerOwners[S_PROJECT] = containerOwnership.OwnerRecord(
            sLeaseId="LEASE-A", fileHandleLock=fileHandle,
        )
        hostControlChannel.fnRegisterHostControlChannel(app, {})
        try:
            for fnStartup in app.state.listLifespanStartup:
                await fnStartup(app)
            eventReady.set()
            if not await asyncio.to_thread(eventRelease.wait, 30):
                raise TimeoutError("parent did not release actual child hub")
        finally:
            for fnShutdown in app.state.listLifespanShutdown:
                await fnShutdown(app)
            containerLock.fnReleaseContainerLock(fileHandle)
    asyncio.run(fnServe())


def _ftStartOwnedControlHub():
    contextSpawn = multiprocessing.get_context("spawn")
    eventReady = contextSpawn.Event()
    eventRelease = contextSpawn.Event()
    processHub = contextSpawn.Process(target=_fnServeOwnedHubInChild, args=(
        containerLock._S_LOCK_DIRECTORY, operationJournal._S_JOURNAL_DIRECTORY,
        moduleRegistryCoordinator._S_LOCK_PATH,
        moduleRegistryCoordinator._S_REGISTRY_DIRECTORY, moduleRegistryCoordinator._S_REGISTRY_PATH,
        hostControlChannel._S_CONTROL_DIRECTORY, eventReady, eventRelease,
    ))
    processHub.start()
    if not eventReady.wait(15):
        eventRelease.set()
        processHub.join(10)
        if processHub.is_alive():
            processHub.kill()
            processHub.join(10)
        raise AssertionError("actual child hub never held its canonical flock and served control")
    return processHub, eventRelease


def test_a_live_holder_routes_over_its_host_control_socket(
    fixtureShortControlDirectory, capsys,
):
    """The child hub holds its own real flock and serves the actual private socket."""
    sOperationId = _fnJournalDeadHelperRecord()
    processHolder, eventRelease = _ftStartOwnedControlHub()
    try:
        iExitCode = fiRunReconcileCommand(S_PROJECT, True)
    finally:
        eventRelease.set()
        processHolder.join(timeout=30)
        if processHolder.is_alive():
            processHolder.terminate()
            processHolder.join(timeout=10)
            if processHolder.is_alive():
                processHolder.kill()
                processHolder.join(timeout=10)
            raise AssertionError("actual child hub did not settle; forced fixture cleanup is not success")
        assert processHolder.exitcode == 0
    assert iExitCode == 0
    sOutput = capsys.readouterr().out
    assert "routing over" in sOutput
    assert f"proven: {sOperationId}" in sOutput
    assert not os.path.exists(operationJournal.fsJournalPathFor(S_PROJECT))


def test_a_hub_refusal_is_reported_and_the_quarantine_stands(
    fixtureShortControlDirectory, capsys,
):
    """A stale force-abandon reaches the actual child owner and retains its journal."""
    _fnJournalDeadHelperRecord()
    processHolder, eventRelease = _ftStartOwnedControlHub()
    try:
        iExitCode = fiRunReconcileCommand(
            S_PROJECT, True, sForceAbandonOperationId="a-stale-id",
        )
    finally:
        eventRelease.set()
        processHolder.join(timeout=30)
        if processHolder.is_alive():
            processHolder.terminate()
            processHolder.join(timeout=10)
            if processHolder.is_alive():
                processHolder.kill()
                processHolder.join(timeout=10)
            raise AssertionError("actual child hub did not settle; forced fixture cleanup is not success")
        assert processHolder.exitcode == 0
    assert iExitCode == 1
    assert "Refused by the hub" in capsys.readouterr().err
    assert os.path.exists(operationJournal.fsJournalPathFor(S_PROJECT))


def test_a_live_holder_with_no_control_socket_reports_it_honestly(
    fixtureShortControlDirectory, capsys,
):
    """A holder whose hub never bound a socket is a clear error, not a
    hang."""
    processHolder, eventRelease = _fprocessStartForeignFlockHolder()
    _fnJournalDeadHelperRecord()
    try:
        iExitCode = fiRunReconcileCommand(S_PROJECT, True)
    finally:
        eventRelease.set()
        processHolder.join(timeout=30)
    assert iExitCode == 1
    assert "still running" in capsys.readouterr().err


def _fnRunCommandInChild(
    sLockDirectory, sJournalDirectory, sCoordinatorPath,
    sRegistryDirectory, sRegistryPath, sControlDirectory, listArguments,
    queueResults,
):
    """Child: run one vaibify command as a researcher's terminal would.

    Importing the command line runs the first-time setup, which writes to
    the home folder. So the child gets a home of its own first, and this
    module, which every spawned child imports, does not import it.
    """
    os.environ["HOME"] = sRegistryDirectory
    from vaibify.cli.main import main
    containerLock._S_LOCK_DIRECTORY = sLockDirectory
    operationJournal._S_JOURNAL_DIRECTORY = sJournalDirectory
    moduleRegistryCoordinator._S_LOCK_PATH = sCoordinatorPath
    moduleRegistryCoordinator._S_REGISTRY_DIRECTORY = sRegistryDirectory
    moduleRegistryCoordinator._S_REGISTRY_PATH = sRegistryPath
    hostControlChannel._S_CONTROL_DIRECTORY = sControlDirectory
    resultRun = CliRunner().invoke(main, listArguments)
    queueResults.put((resultRun.exit_code, resultRun.output))


def _ftRunCommandInAnotherProcess(sCommand, *saExtra):
    """Run a printed ``vaibify ...`` command; return ``(iExit, sOutput)``."""
    contextSpawn = multiprocessing.get_context("spawn")
    queueResults = contextSpawn.Queue()
    processCommand = contextSpawn.Process(target=_fnRunCommandInChild, args=(
        containerLock._S_LOCK_DIRECTORY, operationJournal._S_JOURNAL_DIRECTORY,
        moduleRegistryCoordinator._S_LOCK_PATH,
        moduleRegistryCoordinator._S_REGISTRY_DIRECTORY,
        moduleRegistryCoordinator._S_REGISTRY_PATH,
        hostControlChannel._S_CONTROL_DIRECTORY,
        shlex.split(sCommand)[1:] + list(saExtra), queueResults,
    ))
    processCommand.start()
    try:
        return queueResults.get(timeout=60)
    finally:
        processCommand.join(timeout=30)
        if processCommand.is_alive():
            processCommand.kill()
            processCommand.join(timeout=10)


@pytest.mark.falsification
def test_the_command_a_locked_host_project_names_frees_it(
    fixtureShortControlDirectory, tmp_path,
):
    """The refusal's own words are run, beside the hub that said them.

    The hub holds the project's lock for a session that is gone, and
    cannot read its journal, so it cannot rule out a live run.

    Kills: naming the command without the project it needs
    """
    moduleRegistryCoordinator.fnSaveRegistry({"listProjects": [{
        "sName": S_PROJECT, "sDirectory": str(tmp_path / "project"),
        "sMode": "host",
    }]})
    app = _fappBuildFakeHubApplication()
    dictOwners = app.state.dictContainerOwners
    dictOwners[S_PROJECT] = containerOwnership.OwnerRecord(
        sLeaseId="LEASE-A", sContainerId=S_PROJECT,
        fileHandleLock=containerLock.ffileAcquireContainerLock(
            S_PROJECT, I_HUB_PORT),
    )
    dictOwners[S_PROJECT].fLastSeenMonotonic = time.monotonic() - 100000
    operationJournal.fnEnsureDirectory(operationJournal._S_JOURNAL_DIRECTORY)
    with open(operationJournal.fsJournalPathFor(S_PROJECT), "w",
              encoding="utf-8") as fileJournal:
        fileJournal.write("not json at all")

    def ftTakeOver():
        return containerOwnership.ftClaim(
            dictOwners, S_PROJECT, None, I_HUB_PORT,
            fbPipelineRunning=lambda sName: fbHostProjectHasLiveRun(
                app.state, sName))

    async def fnFollowTheRefusal():
        hostControlChannel.fnRegisterHostControlChannel(app, {})
        for fnStartup in app.state.listLifespanStartup:
            await fnStartup(app)
        try:
            iStatus, dictBody = ftTakeOver()
            assert iStatus == 409
            matchCommand = re.search(
                r"'(vaibify [^']+)'", dictBody["sMessage"])
            assert matchCommand, dictBody["sMessage"]
            _iExit, sOutput = await asyncio.to_thread(
                _ftRunCommandInAnotherProcess, matchCommand.group(1))
            assert "held by a live vaibify hub" in sOutput
            matchNext = re.search(
                r"vaibify reconcile \S+ --abandon-host-journal \S+", sOutput)
            assert matchNext, sOutput
            iExit, sOutput = await asyncio.to_thread(
                _ftRunCommandInAnotherProcess, matchNext.group(0), "--yes")
            assert iExit == 0, sOutput
            assert ftTakeOver()[0] == 200
        finally:
            for fnShutdown in app.state.listLifespanShutdown:
                await fnShutdown(app)

    try:
        asyncio.run(fnFollowTheRefusal())
    finally:
        containerOwnership._fnForceReleaseOwnership(dictOwners, S_PROJECT)
