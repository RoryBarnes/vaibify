"""Tests for the proving reconciliation transaction (design §8, 3c).

Covers the display projection (allowlisted fields only), the proving
core (dead-writer / live-writer / indeterminate / stale-id outcomes,
per record kind), the self-holder substitution the live hub uses, the
crash-time transaction under the reconciliation flock, and the
destructive break-glass for malformed markers.

The falsification (kill-confirmed) halves of cases 30, 34, 35, 42 and
46 live in ``testReconciliationMutationCoverage.py``.
"""

from vaibify.config import registryManager as moduleRegistryCoordinator

import json
import multiprocessing
import os
import signal
import subprocess
import sys

import pytest

from vaibify.config import containerLock, operationJournal, reconciliation
from vaibify.config.operationJournal import (
    fdictReadJournalOutcome,
    fnMarkOperationNeedsReconciliation,
    fnPromoteOperationToInFlight,
    fsComputeJournalFileSha256,
    fsJournalPathFor,
    fsPrepareOperation,
)
from vaibify.config.reconciliation import (
    ReconciliationRefusedError,
    fdictExecuteBreakGlass,
    fdictProveJournalRecordsSettled,
    fdictReconcileCrashTimeJournal,
    flistDescribeJournalRecords,
)

S_PROJECT = "demo"


@pytest.fixture(autouse=True)
def fixtureIsolateJournalAndLockDirs(tmp_path, monkeypatch):
    """Redirect ~/.vaibify/journal and ~/.vaibify/locks to tmp_path."""
    monkeypatch.setattr(
        operationJournal, "_S_JOURNAL_DIRECTORY", str(tmp_path / "journal"),
    )
    monkeypatch.setattr(
        containerLock, "_S_LOCK_DIRECTORY", str(tmp_path / "locks"),
    )
    return tmp_path


class FakeDockerConnectionExecSettled:
    """A Docker connection whose recorded execs have all exited."""

    def fdictInspectExec(self, sDockerExecId):
        del sDockerExecId
        return {"Running": False}


def _fiSpawnExitedProcessInOwnGroup():
    """Spawn a process as its own group leader and reap it; return its pid."""
    processHolder = subprocess.Popen(
        [sys.executable, "-c", "pass"], start_new_session=True,
    )
    processHolder.wait()
    return processHolder.pid


def _fsJournalDeadHelperRecord():
    """Journal an IN_FLIGHT helper whose holder is dead; return its id."""
    iDeadPid = _fiSpawnExitedProcessInOwnGroup()
    sOperationId = fsPrepareOperation(S_PROJECT, "helper", "a helper")
    fnPromoteOperationToInFlight(
        S_PROJECT, sOperationId,
        {"iHolderPid": iDeadPid, "iHolderProcessGroup": iDeadPid},
    )
    return sOperationId


def _fnWriteRawJournalBytes(sContainerName, byteContent):
    """Write raw bytes straight to a container's journal path."""
    sPath = fsJournalPathFor(sContainerName)
    os.makedirs(os.path.dirname(sPath), exist_ok=True)
    with open(sPath, "wb") as fileHandle:
        fileHandle.write(byteContent)


# ---------------------------------------------------------------------
# The display projection.
# ---------------------------------------------------------------------

def test_describe_returns_empty_list_for_an_absent_journal():
    assert flistDescribeJournalRecords(S_PROJECT) == []


def test_describe_shows_only_the_allowlisted_display_fields():
    """No journal content beyond the display allowlist may leave."""
    sOperationId = fsPrepareOperation(S_PROJECT, "helper", "a helper task")
    fnPromoteOperationToInFlight(
        S_PROJECT, sOperationId,
        {"iHolderPid": 12345, "iHolderProcessGroup": 12345},
    )
    listRecords = flistDescribeJournalRecords(S_PROJECT)
    assert len(listRecords) == 1
    setExpectedKeys = {"sOperationId"} | set(
        reconciliation._TUPLE_DISPLAY_FIELDS
    )
    assert set(listRecords[0]) == setExpectedKeys
    assert listRecords[0]["sOperationId"] == sOperationId
    assert listRecords[0]["sKind"] == "helper"
    # The pid must not leak through any display field. The operation
    # id is excluded from the substring check because it is random hex
    # and can legitimately contain the digits "12345" -- it did, once,
    # on a CI runner, and the test read its own fixture as a leak.
    dictWithoutId = {
        sKey: jsonValue for sKey, jsonValue in listRecords[0].items()
        if sKey != "sOperationId"
    }
    assert "12345" not in json.dumps(dictWithoutId)


def test_describe_raises_with_the_read_state_for_a_damaged_journal():
    _fnWriteRawJournalBytes(S_PROJECT, b"not json at all")
    with pytest.raises(ReconciliationRefusedError) as excInfo:
        flistDescribeJournalRecords(S_PROJECT)
    assert excInfo.value.sReadState not in ("", "valid", "absent")


# ---------------------------------------------------------------------
# The proving core.
# ---------------------------------------------------------------------

def test_prove_reports_an_absent_journal_as_trivially_proven():
    dictProven = fdictProveJournalRecordsSettled(S_PROJECT, None, set())
    assert dictProven["bProven"] is True
    assert dictProven["listClearableOperationIds"] == []


def test_prove_refuses_a_newer_schema_version_requiring_upgrade():
    _fnWriteRawJournalBytes(S_PROJECT, json.dumps({
        "iSchemaVersion": 999,
        "sContainerName": S_PROJECT,
        "dictOperations": {},
    }).encode("utf-8"))
    dictProven = fdictProveJournalRecordsSettled(S_PROJECT, None, set())
    assert dictProven["bProven"] is False
    assert dictProven["sReadState"] == "requiresUpgrade"


def test_prove_refuses_a_malformed_journal_and_names_the_break_glass():
    _fnWriteRawJournalBytes(S_PROJECT, b"\x00garbage")
    dictProven = fdictProveJournalRecordsSettled(S_PROJECT, None, set())
    assert dictProven["bProven"] is False
    assert "break-glass" in dictProven["sRefusalReason"]


def test_prove_refuses_when_the_expected_id_set_does_not_match():
    """The ABA guard: subset, superset, and disjoint sets all refuse."""
    sOperationId = _fsJournalDeadHelperRecord()
    for setExpected in (set(), {sOperationId, "extra"}, {"other"}):
        dictProven = fdictProveJournalRecordsSettled(
            S_PROJECT, None, setExpected,
        )
        assert dictProven["bProven"] is False
        assert "changed since it was inspected" in (
            dictProven["sRefusalReason"]
        )
    assert fdictReadJournalOutcome(S_PROJECT)["dictOperations"], (
        "a refused proof must leave the journal untouched"
    )


def test_prove_clears_a_prepared_record_that_never_launched():
    sOperationId = fsPrepareOperation(S_PROJECT, "helper", "never launched")
    dictProven = fdictProveJournalRecordsSettled(
        S_PROJECT, None, {sOperationId},
    )
    assert dictProven["bProven"] is True
    assert dictProven["listClearableOperationIds"] == [sOperationId]


def test_prove_refuses_while_the_recorded_writer_is_still_alive():
    """A REAL live child holding the recorded process group refuses."""
    processLive = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(60)"],
        start_new_session=True,
    )
    try:
        sOperationId = fsPrepareOperation(S_PROJECT, "helper", "live")
        fnPromoteOperationToInFlight(
            S_PROJECT, sOperationId,
            {
                "iHolderPid": processLive.pid,
                "iHolderProcessGroup": processLive.pid,
            },
        )
        dictProven = fdictProveJournalRecordsSettled(
            S_PROJECT, None, {sOperationId},
        )
        assert dictProven["bProven"] is False
        assert "still alive" in dictProven["sRefusalReason"]
    finally:
        processLive.kill()
        processLive.wait()


def test_prove_accepts_a_dead_writer_with_a_settled_effect():
    sOperationId = _fsJournalDeadHelperRecord()
    dictProven = fdictProveJournalRecordsSettled(
        S_PROJECT, None, {sOperationId},
    )
    assert dictProven["bProven"] is True
    assert dictProven["listClearableOperationIds"] == [sOperationId]


def test_prove_refuses_an_indeterminate_docker_probe_and_stays_quarantined():
    """An exec with no reachable verifier cannot be proven settled."""
    sOperationId = fsPrepareOperation(S_PROJECT, "exec", "container command")
    fnPromoteOperationToInFlight(
        S_PROJECT, sOperationId, {"sDockerExecId": "feedface"},
    )
    dictProven = fdictProveJournalRecordsSettled(
        S_PROJECT, None, {sOperationId},
    )
    assert dictProven["bProven"] is False
    assert "cannot be proven settled" in dictProven["sRefusalReason"]
    assert fdictReadJournalOutcome(S_PROJECT)["dictOperations"], (
        "the container must stay quarantined"
    )


class _StubApiError(Exception):
    """Mimic the Docker SDK error surface the probe classifies by code.

    A gone exec instance raises ``NotFound`` (``status_code == 404``);
    an unreachable daemon raises other ``APIError``\\s. The probe reads
    the code by attribute, so this bare stand-in is enough.
    """

    def __init__(self, iStatusCode, sMessage):
        super().__init__(sMessage)
        self.status_code = iStatusCode


class _FakeConnectionExecGoneContainerStopped:
    """A stopped container: its exec instance is gone, its group empty.

    Docker discards a container's exec instances when it stops, so
    ``fdictInspectExec`` 404s; the group probe answers as a stopped or
    absent container does — conclusive, with ``iMemberCount`` members
    (zero unless a test wants a surviving descendant).
    """

    def __init__(self, iMemberCount=0):
        self.iMemberCount = iMemberCount

    def fdictInspectExec(self, sDockerExecId):
        del sDockerExecId
        raise _StubApiError(404, "No such exec instance: deadbeef")

    def fdictProbeProcessGroupMembers(self, sContainerId, iProcessGroup):
        del sContainerId, iProcessGroup
        return {
            "bConclusive": True, "iMemberCount": self.iMemberCount,
            "sDetail": f"{self.iMemberCount} live member(s)",
        }


def _fsJournalReconciliationTerminalRecord():
    """Journal a NEEDS_RECONCILIATION terminal record; return its id.

    Mirrors the real wedge: a terminal whose containment could not be
    proven at session end is poisoned, then a machine restart kills the
    container out from under the record.
    """
    sOperationId = fsPrepareOperation(S_PROJECT, "terminal", "cid-stopped")
    fnPromoteOperationToInFlight(
        S_PROJECT, sOperationId, {
            "sDockerExecId": "deadbeef",
            "sDockerContainerId": "cid-stopped",
            "iHolderProcessGroup": 2126,
        },
    )
    fnMarkOperationNeedsReconciliation(
        S_PROJECT, sOperationId, "containment unproven at session end",
    )
    return sOperationId


def test_prove_settles_a_terminal_over_a_stopped_container():
    """The restart wedge: a gone exec must not refuse the whole record.

    Before the fix the exec-inspect 404 read as indeterminate and
    refused before the group-emptiness probe ran, so a container the
    machine restart had killed stayed quarantined forever. A stopped
    container hosts no live process, so its terminal record must prove
    settled through the group probe — the authority for a detached
    descendant.
    """
    sOperationId = _fsJournalReconciliationTerminalRecord()
    dictProven = fdictProveJournalRecordsSettled(
        S_PROJECT, _FakeConnectionExecGoneContainerStopped(), {sOperationId},
    )
    assert dictProven["bProven"] is True
    assert dictProven["listClearableOperationIds"] == [sOperationId]


def test_prove_still_refuses_a_terminal_whose_group_outlived_the_exec():
    """A gone exec never bypasses the group-emptiness authority.

    The exec being gone proves only that the exec-root shell ended; a
    detached descendant surviving in the recorded group must still
    refuse, so the fix cannot degrade into a blanket "404 means
    settled".
    """
    sOperationId = _fsJournalReconciliationTerminalRecord()
    dictProven = fdictProveJournalRecordsSettled(
        S_PROJECT,
        _FakeConnectionExecGoneContainerStopped(iMemberCount=1),
        {sOperationId},
    )
    assert dictProven["bProven"] is False
    assert fdictReadJournalOutcome(S_PROJECT)["dictOperations"], (
        "a surviving descendant keeps the container quarantined"
    )


class _FakeConnectionExecInspectErrors(_FakeConnectionExecGoneContainerStopped):
    """A daemon that errors non-404 on inspect: proves nothing settled."""

    def fdictInspectExec(self, sDockerExecId):
        del sDockerExecId
        raise _StubApiError(500, "server error")


def test_prove_keeps_a_non_404_exec_inspect_error_indeterminate():
    """Only a gone exec (404) settles; any other error must still refuse.

    A daemon that errors 500 on inspect has proven nothing about the
    exec, so the record must stay quarantined — the fix discriminates
    on the status code, not on the mere presence of an exception.
    """
    sOperationId = _fsJournalReconciliationTerminalRecord()
    dictProven = fdictProveJournalRecordsSettled(
        S_PROJECT, _FakeConnectionExecInspectErrors(), {sOperationId},
    )
    assert dictProven["bProven"] is False
    assert "cannot be proven settled" in dictProven["sRefusalReason"]


def test_prove_accepts_a_torn_file_write_whose_writer_is_proven_dead(
    tmp_path,
):
    """Dead writer + torn target bytes = the accepted human judgement."""
    iDeadPid = _fiSpawnExitedProcessInOwnGroup()
    sTargetPath = str(tmp_path / "torn.json")
    with open(sTargetPath, "w") as fileHandle:
        fileHandle.write("neither old nor new content")
    sOperationId = fsPrepareOperation(S_PROJECT, "file-write", sTargetPath)
    fnPromoteOperationToInFlight(
        S_PROJECT, sOperationId,
        {
            "iHolderPid": iDeadPid,
            "iHolderProcessGroup": iDeadPid,
            "sExpectedSha256": "0" * 64,
            "sPriorSha256": "1" * 64,
        },
    )
    dictProven = fdictProveJournalRecordsSettled(
        S_PROJECT, None, {sOperationId},
    )
    assert dictProven["bProven"] is True
    assert "accepts the target's current content" in (
        dictProven["listRecordNotes"][0]
    )


def test_self_holder_record_is_probed_without_identity_only_when_idle(
    tmp_path,
):
    """The live-hub substitution drops the hub's own PID only on proof.

    A mode-(b) worker journals the hub's own PID. While the supervisor
    registry still reports live guarded work the record must read as a
    live writer and refuse; once proven idle the identity is dropped so
    the kind-specific effect check decides.
    """
    sTargetPath = str(tmp_path / "written.json")
    with open(sTargetPath, "wb") as fileHandle:
        fileHandle.write(b"the committed content")
    sExpectedSha256 = operationJournal._fsComputeHostFileSha256(sTargetPath)
    sOperationId = fsPrepareOperation(S_PROJECT, "file-write", sTargetPath)
    fnPromoteOperationToInFlight(
        S_PROJECT, sOperationId,
        {
            "iHolderPid": os.getpid(),
            "iHolderProcessGroup": os.getpgrp(),
            "sExpectedSha256": sExpectedSha256,
        },
    )
    dictRefused = fdictProveJournalRecordsSettled(
        S_PROJECT, None, {sOperationId},
        fbSelfHolderProvenIdle=lambda: False,
    )
    assert dictRefused["bProven"] is False
    assert "still alive" in dictRefused["sRefusalReason"]
    dictProven = fdictProveJournalRecordsSettled(
        S_PROJECT, None, {sOperationId},
        fbSelfHolderProvenIdle=lambda: True,
    )
    assert dictProven["bProven"] is True


@pytest.mark.falsification
def test_self_held_helper_record_refusal_says_to_quit_the_hub():
    """A helper record the live hub holds is refused with advice that works.

    A helper's only proof is its holder process. When that holder is
    the running hub, the identity the live-hub substitution drops is
    the whole proof, and the probe used to answer "missing identity;
    remove the residue", which no researcher can act on. The hub's
    exit is the proof, so the refusal must say to quit it first.

    Kills: removing the self-held helper branch from
    ``reconciliation._ftReconcileRecordVerdict``.
    """
    sOperationId = fsPrepareOperation(
        S_PROJECT, "helper", "post-push-verify github",
    )
    fnPromoteOperationToInFlight(
        S_PROJECT, sOperationId,
        {"iHolderPid": os.getpid(), "iHolderProcessGroup": os.getpgrp()},
    )
    dictRefused = fdictProveJournalRecordsSettled(
        S_PROJECT, None, {sOperationId},
        fbSelfHolderProvenIdle=lambda: True,
    )
    assert dictRefused["bProven"] is False
    sReason = dictRefused["sRefusalReason"]
    assert "quit vaibify" in sReason, sReason
    assert "residue" not in sReason, sReason


def test_a_poisoned_helper_record_clears_once_its_hub_has_exited():
    """The advice the self-held refusal gives does clear the record.

    The field shape: a post-push verify's worker raised, so its record
    is NEEDS_RECONCILIATION, and its holder is the hub. Once the hub has
    exited, the crash-time proof must accept it, or "quit vaibify, then
    reconcile" would be advice that leads nowhere.
    """
    sOperationId = _fsJournalDeadHelperRecord()
    fnMarkOperationNeedsReconciliation(
        S_PROJECT, sOperationId, sNote="worker failed before settling",
    )
    dictProven = fdictProveJournalRecordsSettled(
        S_PROJECT, None, {sOperationId},
    )
    assert dictProven["bProven"] is True, dictProven


def test_self_holder_substitution_never_touches_a_foreign_pid_record():
    """The substitution is for the hub's OWN pid only; a dead foreign
    holder is proven by the ordinary recycle-proof probe."""
    sOperationId = _fsJournalDeadHelperRecord()
    dictProven = fdictProveJournalRecordsSettled(
        S_PROJECT, None, {sOperationId},
        fbSelfHolderProvenIdle=lambda: False,
    )
    assert dictProven["bProven"] is True


# ---------------------------------------------------------------------
# The crash-time transaction.
# ---------------------------------------------------------------------

def _fnCrashMidExecOperationInChildProcess(
    sLockDirectory, sJournalDirectory, sProjectName, sCoordinatorPath,
):
    """Child: claim the flock, journal an IN_FLIGHT exec, SIGKILL self."""
    import vaibify.config.containerLock as childLockModule
    import vaibify.config.operationJournal as childJournalModule
    childLockModule._S_LOCK_DIRECTORY = sLockDirectory
    from vaibify.config import registryManager as moduleRegistryCoordinator
    moduleRegistryCoordinator._S_LOCK_PATH = sCoordinatorPath
    childJournalModule._S_JOURNAL_DIRECTORY = sJournalDirectory
    childLockModule.ffileAcquireContainerLock(sProjectName, 8123)
    sOperationId = childJournalModule.fsPrepareOperation(
        sProjectName, "exec", "container-side command",
    )
    childJournalModule.fnPromoteOperationToInFlight(
        sProjectName, sOperationId, {"sDockerExecId": "feedface"},
    )
    os.kill(os.getpid(), signal.SIGKILL)


def _fnCrashChildMidOperation():
    """Run the crash fixture in a spawned child and wait for the kill."""
    contextSpawn = multiprocessing.get_context("spawn")
    processChild = contextSpawn.Process(
        target=_fnCrashMidExecOperationInChildProcess,
        args=(
            containerLock._S_LOCK_DIRECTORY,
            operationJournal._S_JOURNAL_DIRECTORY,
            S_PROJECT, moduleRegistryCoordinator._S_LOCK_PATH),
    )
    processChild.start()
    processChild.join(timeout=30)
    assert processChild.exitcode == -signal.SIGKILL


def test_crash_time_transaction_clears_the_quarantine_and_restores_claim():
    """A SIGKILLed hub's quarantine is cleared by the real transaction."""
    _fnCrashChildMidOperation()
    with pytest.raises(containerLock.ContainerQuarantinedError):
        containerLock.ffileAcquireContainerLock(S_PROJECT, 8200)
    setExpectedIds = set(
        fdictReadJournalOutcome(S_PROJECT)["dictOperations"]
    )
    dictProven = fdictReconcileCrashTimeJournal(
        S_PROJECT, FakeDockerConnectionExecSettled(), setExpectedIds,
    )
    assert dictProven["bProven"] is True
    assert not os.path.exists(fsJournalPathFor(S_PROJECT))
    fileHandle = containerLock.ffileAcquireContainerLock(S_PROJECT, 8200)
    containerLock.fnReleaseContainerLock(fileHandle)


def test_crash_time_transaction_refuses_and_keeps_the_marker_on_no_proof():
    _fnCrashChildMidOperation()
    setExpectedIds = set(
        fdictReadJournalOutcome(S_PROJECT)["dictOperations"]
    )
    with pytest.raises(ReconciliationRefusedError):
        fdictReconcileCrashTimeJournal(S_PROJECT, None, setExpectedIds)
    assert os.path.exists(fsJournalPathFor(S_PROJECT)), (
        "a refused transaction must leave the quarantine standing"
    )


def test_crash_time_transaction_routes_to_the_live_holder_instead():
    """While a live process holds the flock the crash path refuses."""
    fileHandleHolder = containerLock.ffileAcquireContainerLock(S_PROJECT, 8300)
    try:
        with pytest.raises(ReconciliationRefusedError) as excInfo:
            fdictReconcileCrashTimeJournal(S_PROJECT, None, set())
        assert "vaibify reconcile" in str(excInfo.value)
    finally:
        containerLock.fnReleaseContainerLock(fileHandleHolder)


def test_reconciliation_is_the_one_authority_that_clears_a_poisoned_record():
    """3a's ordinary settle refuses; the transaction clears (case 30/38)."""
    sOperationId = _fsJournalDeadHelperRecord()
    fnMarkOperationNeedsReconciliation(S_PROJECT, sOperationId)
    with pytest.raises(operationJournal.OperationJournalRecordError):
        operationJournal.fnSettleOperation(S_PROJECT, sOperationId)
    dictProven = fdictReconcileCrashTimeJournal(
        S_PROJECT, None, {sOperationId},
    )
    assert dictProven["bProven"] is True
    assert not os.path.exists(fsJournalPathFor(S_PROJECT))


# ---------------------------------------------------------------------
# The break-glass.
# ---------------------------------------------------------------------

def _fbRecordProvenStop(listStopped, bProven=True):
    """Return a stop callback that records the name and reports its proof.

    The break-glass contract is that its stop callback returns True only
    when the container was positively stopped or positively proven
    absent. A test double that records the call but reports nothing is
    reporting "not proven", which must refuse.
    """
    def _fbStop(sContainerName):
        listStopped.append(sContainerName)
        return bProven
    return _fbStop



def test_break_glass_refuses_a_valid_journal():
    _fsJournalDeadHelperRecord()
    sMarkerSha256 = fsComputeJournalFileSha256(S_PROJECT)
    with pytest.raises(ReconciliationRefusedError) as excInfo:
        fdictExecuteBreakGlass(S_PROJECT, sMarkerSha256)
    assert "ordinary reconciliation" in str(excInfo.value)
    assert os.path.exists(fsJournalPathFor(S_PROJECT))


def test_break_glass_refuses_a_newer_version_requiring_upgrade():
    _fnWriteRawJournalBytes(S_PROJECT, json.dumps({
        "iSchemaVersion": 999,
        "sContainerName": S_PROJECT,
        "dictOperations": {},
    }).encode("utf-8"))
    sMarkerSha256 = fsComputeJournalFileSha256(S_PROJECT)
    with pytest.raises(ReconciliationRefusedError) as excInfo:
        fdictExecuteBreakGlass(S_PROJECT, sMarkerSha256)
    assert "upgrade vaibify" in str(excInfo.value)
    assert os.path.exists(fsJournalPathFor(S_PROJECT))


def test_break_glass_refuses_a_hash_mismatch_and_clears_on_the_match():
    """The raw-bytes hash is the ABA guard for an id-less record."""
    _fnWriteRawJournalBytes(S_PROJECT, b"\x00the malformed marker")
    with pytest.raises(ReconciliationRefusedError) as excInfo:
        fdictExecuteBreakGlass(S_PROJECT, "f" * 64)
    assert "replaced" in str(excInfo.value)
    assert os.path.exists(fsJournalPathFor(S_PROJECT))
    listStopped = []
    fdictExecuteBreakGlass(
        S_PROJECT, fsComputeJournalFileSha256(S_PROJECT),
        fnStopContainerByName=_fbRecordProvenStop(listStopped),
    )
    assert listStopped == [S_PROJECT], (
        "the possibly-relevant container must be stopped first"
    )
    assert not os.path.exists(fsJournalPathFor(S_PROJECT))


def test_break_glass_refuses_while_a_live_process_holds_the_flock():
    fileHandleHolder = containerLock.ffileAcquireContainerLock(S_PROJECT, 8300)
    _fnWriteRawJournalBytes(S_PROJECT, b"\x00the malformed marker")
    try:
        with pytest.raises(ReconciliationRefusedError):
            fdictExecuteBreakGlass(
                S_PROJECT, fsComputeJournalFileSha256(S_PROJECT),
            )
    finally:
        containerLock.fnReleaseContainerLock(fileHandleHolder)
    assert os.path.exists(fsJournalPathFor(S_PROJECT))




@pytest.mark.falsification
def test_break_glass_refuses_when_the_stop_is_not_proven():
    """A failed stop must leave the quarantine standing.

    The break-glass stops the container BECAUSE a malformed record names
    no parseable helper identity: the container bearing the journal's
    name is the whole reachable blast surface, and stopping it is what
    makes deleting the marker safe. The stop failing is therefore the
    one case the quarantine exists for, and it used to be the case that
    logged a warning and deleted the marker anyway.

    Both unproven shapes are driven: the callback raising (the daemon
    refused, the CLI is absent) and the callback returning False (it ran
    but could prove neither a stop nor an absence). Neither may clear.

    Kills: reconciliation._fnStopContainerOrRefuse swallowing the
    failure -- `except Exception: logger.warning(...)` in place of the
    raise -- which is the pre-fix behaviour verbatim.
    """
    _fnWriteRawJournalBytes(S_PROJECT, b"\x00the malformed marker")
    sMarkerSha256 = fsComputeJournalFileSha256(S_PROJECT)

    def _fbStopRaises(sContainerName):
        raise RuntimeError("docker stop failed: daemon unreachable")

    with pytest.raises(ReconciliationRefusedError) as excInfoRaise:
        fdictExecuteBreakGlass(
            S_PROJECT, sMarkerSha256,
            fnStopContainerByName=_fbStopRaises,
        )
    assert "quarantine stands" in str(excInfoRaise.value)
    assert os.path.exists(fsJournalPathFor(S_PROJECT)), (
        "a break-glass whose stop failed must not delete the marker"
    )

    listAttempted = []
    with pytest.raises(ReconciliationRefusedError) as excInfoUnproven:
        fdictExecuteBreakGlass(
            S_PROJECT, sMarkerSha256,
            fnStopContainerByName=_fbRecordProvenStop(
                listAttempted, bProven=False,
            ),
        )
    assert "quarantine stands" in str(excInfoUnproven.value)
    assert listAttempted == [S_PROJECT]
    assert os.path.exists(fsJournalPathFor(S_PROJECT)), (
        "an unprovable stop must not delete the marker either"
    )

    listProven = []
    fdictExecuteBreakGlass(
        S_PROJECT, sMarkerSha256,
        fnStopContainerByName=_fbRecordProvenStop(listProven),
    )
    assert listProven == [S_PROJECT]
    assert not os.path.exists(fsJournalPathFor(S_PROJECT)), (
        "a PROVEN stop is what earns the clear"
    )
