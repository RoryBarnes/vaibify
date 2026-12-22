"""A hub records foreign execs at exec_start and clears them only on a positive stop.

Source: ``vaibify/gui/execEventWatcher.py`` and
``vaibify/config/foreignExecRecords.py``. Driven with synthetic daemon
events shaped as Docker sends them (verified against a live daemon,
2026-12-17): ``Action`` is ``"exec_start: <command>"``, ``Actor.ID`` the
container id, ``Actor.Attributes`` carries ``execID`` and the container
``name``. The container name, its id and the environment name differ
throughout, so no test can pass by confusing them. The live lane is
``tests/testExecEventWatcherLive.py``.
"""

import json
import os
import threading
import time
from types import SimpleNamespace

import pytest

from vaibify.config import foreignExecRecords
from vaibify.docker import execRegistry
from vaibify.gui import execEventWatcher

S_ENVIRONMENT_NAME = "watchedEnvironment"
S_CONTAINER_NAME = "watchedBox"
S_CONTAINER_ID = "c0ffee" + "0" * 58
I_EPOCH_NANOSECONDS = 1_797_033_600_123_456_789  # 2026-12-12T00:00:00.123456789Z


@pytest.fixture(autouse=True)
def fnWatchOneContainer(monkeypatch):
    monkeypatch.setattr(
        execEventWatcher, "fsetReadWatchedContainerNames",
        lambda: {S_CONTAINER_NAME},
    )


def _fdictEvent(sAction, sExecId="", iOffsetSeconds=0,
                sContainerName=S_CONTAINER_NAME, sContainerId=S_CONTAINER_ID):
    dictAttributes = {"name": sContainerName, "image": "alpine:3.20"}
    if sExecId:
        dictAttributes["execID"] = sExecId
    iTimeNano = I_EPOCH_NANOSECONDS + iOffsetSeconds * 1_000_000_000
    return {"Type": "container", "Action": sAction, "id": sContainerId,
            "Actor": {"ID": sContainerId, "Attributes": dictAttributes},
            "time": iTimeNano // 1_000_000_000, "timeNano": iTimeNano}


def _fdictClaim(dictStatus=None):
    return execEventWatcher.fdictComposeExecWatchClaim(
        S_ENVIRONMENT_NAME,
        dictStatus or {"sStatus": execEventWatcher.S_WATCH_WATCHING,
                       "sWatchingSinceIso": "2026-12-17T00:00:00+00:00",
                       "sReason": ""},
        foreignExecRecords.fdictReadForeignExecs(S_CONTAINER_NAME),
    )


def test_an_unregistered_exec_start_is_recorded_with_its_time_and_command():
    execEventWatcher.fnHandleDaemonEvent(
        _fdictEvent("exec_start: sh -c echo hello", "e1" * 32))
    dictClaim = _fdictClaim()
    assert dictClaim["sState"] == execEventWatcher.S_CLAIM_UNPROVEN
    assert dictClaim["listForeignExecs"] == [{
        "sExecId": "e1" * 32, "sCommand": "sh -c echo hello",
        "sStartedIso": "2026-12-12T00:00:00.123456+00:00"}]
    assert dictClaim["sRemedy"] == f"vaibify reconcile {S_ENVIRONMENT_NAME}"
    assert "sh -c echo hello" in dictClaim["sReason"]


def test_a_registered_exec_start_is_vaibifys_own():
    execRegistry.fnRegisterExecId("e2" * 32)
    execEventWatcher.fnHandleDaemonEvent(_fdictEvent("exec_start: ls", "e2" * 32))
    assert _fdictClaim()["sState"] == execEventWatcher.S_CLAIM_NO_FOREIGN_EXEC_SEEN


def test_an_exec_in_a_container_the_registry_does_not_hold_is_ignored():
    execEventWatcher.fnHandleDaemonEvent(_fdictEvent(
        "exec_start: ls", "e3" * 32, sContainerName="someoneElsesBox"))
    assert not os.path.exists(os.path.join(
        foreignExecRecords.fsForeignExecDirectory(), "someoneElsesBox.json"))


def test_a_repeated_event_records_the_exec_once():
    for _ in range(2):
        execEventWatcher.fnHandleDaemonEvent(_fdictEvent("exec_start: ls", "e4" * 32))
    assert _fdictClaim()["iForeignExecCount"] == 1


@pytest.mark.falsification
def testAnExecDieNeverClearsAForeignExecButADieOfItsContainerDoes():
    """exec_die says the exec's first process exited, not what it started.

    Kills: treating exec_die as a positive stop.
    """
    execEventWatcher.fnHandleDaemonEvent(
        _fdictEvent("exec_start: sh -c 'nohup agent &'", "e5" * 32))
    execEventWatcher.fnHandleDaemonEvent(
        _fdictEvent("exec_die", "e5" * 32, iOffsetSeconds=1))
    assert _fdictClaim()["sState"] == execEventWatcher.S_CLAIM_UNPROVEN, (
        "an exec_die cleared a foreign exec whose children may still run")
    execEventWatcher.fnHandleDaemonEvent(_fdictEvent("die", iOffsetSeconds=2))
    dictClaim = _fdictClaim()
    assert dictClaim["sState"] == execEventWatcher.S_CLAIM_NO_FOREIGN_EXEC_SEEN
    assert dictClaim["sLastStopIso"] == "2026-12-12T00:00:02.123456+00:00"


def test_a_stop_clears_only_the_execs_that_started_before_it():
    execEventWatcher.fnHandleDaemonEvent(_fdictEvent("exec_start: a", "e6" * 32))
    execEventWatcher.fnHandleDaemonEvent(
        _fdictEvent("exec_start: b", "e7" * 32, iOffsetSeconds=5))
    execEventWatcher.fnHandleDaemonEvent(_fdictEvent("destroy", iOffsetSeconds=3))
    assert [dictExec["sExecId"] for dictExec in _fdictClaim()["listForeignExecs"]] == [
        "e7" * 32]


def test_a_stop_of_another_container_id_clears_nothing():
    execEventWatcher.fnHandleDaemonEvent(_fdictEvent("exec_start: a", "e8" * 32))
    execEventWatcher.fnHandleDaemonEvent(
        _fdictEvent("die", iOffsetSeconds=1, sContainerId="d" * 64))
    assert _fdictClaim()["iForeignExecCount"] == 1


def test_the_record_keeps_the_newest_execs_and_counts_the_rest():
    iTotal = foreignExecRecords.I_RECORDED_EXEC_CAP + 3
    for iIndex in range(iTotal):
        execEventWatcher.fnHandleDaemonEvent(_fdictEvent(
            f"exec_start: step {iIndex}", f"{iIndex:064x}", iOffsetSeconds=iIndex))
    dictClaim = _fdictClaim()
    assert dictClaim["iForeignExecCount"] == iTotal
    assert len(dictClaim["listForeignExecs"]) == foreignExecRecords.I_RECORDED_EXEC_CAP
    assert dictClaim["listForeignExecs"][-1]["sCommand"] == f"step {iTotal - 1}"
    execEventWatcher.fnHandleDaemonEvent(_fdictEvent("die", iOffsetSeconds=1))
    assert _fdictClaim()["iForeignExecCount"] == iTotal, (
        "a stop before the newest omitted exec cannot show any omitted one ended")
    execEventWatcher.fnHandleDaemonEvent(_fdictEvent("die", iOffsetSeconds=2))
    assert _fdictClaim()["iForeignExecCount"] == foreignExecRecords.I_RECORDED_EXEC_CAP


def test_a_command_is_redacted_before_it_is_cut_and_put_on_one_line():
    sToken = "ghp_" + "A1b2C3d4" * 5
    sCommand = "x" * 190 + " " + sToken
    sShown = foreignExecRecords.fsDisplayableCommand(sCommand)
    assert len(sShown) == foreignExecRecords.I_COMMAND_CHARACTER_CAP
    assert "ghp_" not in sShown
    assert foreignExecRecords.fsDisplayableCommand("a\nb\x1bc") == "a b c"


def test_an_unreadable_record_stays_unproven_until_the_container_is_found_stopped():
    os.makedirs(foreignExecRecords.fsForeignExecDirectory(), exist_ok=True)
    with open(os.path.join(foreignExecRecords.fsForeignExecDirectory(),
                           f"{S_CONTAINER_NAME}.json"), "w") as fileHandle:
        fileHandle.write("{not json")
    execEventWatcher.fnHandleDaemonEvent(_fdictEvent("die"))
    assert _fdictClaim()["sState"] == execEventWatcher.S_CLAIM_UNPROVEN
    dockerFake = _DockerInspectFake({"Id": S_CONTAINER_ID, "State": {"Running": False}})
    execEventWatcher.fnSettleRecordsByContainerState(dockerFake)
    assert _fdictClaim()["sState"] == execEventWatcher.S_CLAIM_NO_FOREIGN_EXEC_SEEN


class _NotFoundError(Exception):
    response = SimpleNamespace(status_code=404)


class _DockerInspectFake:
    """Answers inspect_container by name with one canned answer or a 404."""

    def __init__(self, dictInspect):
        self.listInspected = []
        self.api = self
        self.dictInspect = dictInspect

    def inspect_container(self, sName):
        self.listInspected.append(sName)
        if self.dictInspect is None:
            raise _NotFoundError()
        return self.dictInspect


@pytest.mark.parametrize("dictInspect, bCleared", [
    (None, True),
    ({"Id": "f" * 64, "State": {"Running": True,
                                "StartedAt": "2026-12-12T00:00:00Z"}}, True),
    ({"Id": S_CONTAINER_ID, "State": {"Running": False}}, True),
    ({"Id": S_CONTAINER_ID, "State": {
        "Running": True, "StartedAt": "2026-12-12T00:00:09.5Z"}}, True),
    ({"Id": S_CONTAINER_ID, "State": {
        "Running": True, "StartedAt": "2026-12-11T23:00:00.000000001Z"}}, False),
], ids=["gone", "replaced", "notRunning", "restartedSince", "runningThroughout"])
def test_settling_by_state_clears_only_a_positive_stop(dictInspect, bCleared):
    execEventWatcher.fnHandleDaemonEvent(_fdictEvent("exec_start: a", "e9" * 32))
    dockerFake = _DockerInspectFake(dictInspect)
    execEventWatcher.fnSettleRecordsByContainerState(dockerFake)
    assert dockerFake.listInspected == [S_CONTAINER_NAME]
    assert (_fdictClaim()["iForeignExecCount"] == 0) is bCleared


def test_the_claim_names_when_watching_began_and_nothing_before():
    dictClaim = _fdictClaim()
    assert dictClaim["sState"] == execEventWatcher.S_CLAIM_NO_FOREIGN_EXEC_SEEN
    assert dictClaim["sWatchingSinceIso"] == "2026-12-17T00:00:00+00:00"
    assert "2026-12-17T00:00:00+00:00" in dictClaim["sReason"]
    assert "Nothing is known about any time before then" in dictClaim["sReason"]
    assert dictClaim["sRemedy"] == ""


def test_a_recorded_foreign_exec_stays_unproven_while_watching_is_interrupted():
    execEventWatcher.fnHandleDaemonEvent(_fdictEvent("exec_start: a", "ea" * 32))
    dictClaim = _fdictClaim({"sStatus": execEventWatcher.S_WATCH_INTERRUPTED,
                             "sWatchingSinceIso": "", "sReason": "re-subscribing"})
    assert dictClaim["sState"] == execEventWatcher.S_CLAIM_UNPROVEN


class _EventClientFake:
    """A docker client whose event subscriptions are scripted lists."""

    def __init__(self, sBaseUrl, listSubscriptions=()):
        self.api = SimpleNamespace(base_url=sBaseUrl)
        self.listSubscriptions = list(listSubscriptions)
        self.listThreadNames = []
        self.bClosed = False

    def events(self, filters=None, decode=False):
        self.listThreadNames.append(threading.current_thread().name)
        if not self.listSubscriptions:
            return _BlockingStream()
        return iter(self.listSubscriptions.pop(0))

    def close(self):
        self.bClosed = True


class _BlockingStream:
    def __init__(self):
        self.eventClosed = threading.Event()

    def __iter__(self):
        self.eventClosed.wait(10)
        return iter(())

    def close(self):
        self.eventClosed.set()


def test_watching_is_unavailable_on_a_daemon_reached_off_this_machine(monkeypatch):
    clientFake = _EventClientFake("https://203.0.113.7:2376")
    monkeypatch.setattr(execEventWatcher, "_fdockerCreateEventClientOrNone",
                        lambda: clientFake)
    dictWatch = execEventWatcher.fdictCreateExecWatchState()
    execEventWatcher.fnStartWatching(dictWatch)
    assert dictWatch["threadFollower"] is None and clientFake.bClosed
    dictClaim = _fdictClaim(dictWatch["dictStatus"])
    assert dictClaim["sState"] == execEventWatcher.S_CLAIM_UNAVAILABLE
    assert "not reached through this machine's own socket" in dictClaim["sReason"]


def test_watching_is_unavailable_without_a_daemon(monkeypatch):
    monkeypatch.setattr(execEventWatcher, "_fdockerCreateEventClientOrNone",
                        lambda: None)
    dictWatch = execEventWatcher.fdictCreateExecWatchState()
    execEventWatcher.fnStartWatching(dictWatch)
    assert _fdictClaim(dictWatch["dictStatus"])["sState"] == (
        execEventWatcher.S_CLAIM_UNAVAILABLE)


def _fnWaitFor(fbCondition, fSeconds=5.0):
    fDeadline = time.monotonic() + fSeconds
    while not fbCondition():
        assert time.monotonic() < fDeadline, "the condition never held"
        time.sleep(0.01)


def test_the_follower_resubscribes_off_the_event_loop_with_a_new_watch_start(
    monkeypatch,
):
    monkeypatch.setattr(execEventWatcher, "F_RESUBSCRIBE_INITIAL_SECONDS", 0.05)
    listWatchStarts = []

    def fsNextWatchStart():
        listWatchStarts.append(f"2026-12-17T{len(listWatchStarts):02d}:00:00+00:00")
        return listWatchStarts[-1]

    monkeypatch.setattr(execEventWatcher, "fsNowClaimIso", fsNextWatchStart)
    clientFake = _EventClientFake(execEventWatcher._S_LOCAL_SOCKET_BASE_URL, [
        [], [_fdictEvent("exec_start: after restart", "eb" * 32)]])
    monkeypatch.setattr(execEventWatcher, "_fdockerCreateEventClientOrNone",
                        lambda: clientFake)
    dictWatch = execEventWatcher.fdictCreateExecWatchState()
    execEventWatcher.fnStartWatching(dictWatch)
    try:
        _fnWaitFor(lambda: len(listWatchStarts) == 3 and (
            dictWatch["dictStatus"]["sWatchingSinceIso"] == listWatchStarts[2]))
    finally:
        execEventWatcher.fnStopWatching(dictWatch)
    assert len(set(listWatchStarts)) == 3, "each subscription starts its own watch"
    assert set(clientFake.listThreadNames) == {"vaibify-exec-event-watcher"}
    assert _fdictClaim()["listForeignExecs"][0]["sCommand"] == "after restart"
    assert clientFake.bClosed


def test_the_listing_carries_the_claim_of_container_environments_only(monkeypatch):
    execEventWatcher.fnHandleDaemonEvent(_fdictEvent("exec_start: a", "ec" * 32))
    appFake = SimpleNamespace(state=SimpleNamespace(
        dictExecWatch=execEventWatcher.fdictCreateExecWatchState()))
    listContainers = [
        {"sName": S_ENVIRONMENT_NAME, "sContainerName": S_CONTAINER_NAME},
        {"sName": "hostProject", "sContainerName": "hostProject", "sMode": "host"},
        {"sName": "", "sContainerName": "unregisteredBox"},
    ]
    execEventWatcher.fnAnnotateListingWithExecWatch(listContainers, appFake)
    dictClaim = listContainers[0]["dictExecWatch"]
    assert dictClaim["sState"] == execEventWatcher.S_CLAIM_UNPROVEN
    assert dictClaim["sRemedy"] == f"vaibify reconcile {S_ENVIRONMENT_NAME}"
    assert "dictExecWatch" not in listContainers[1]
    assert "dictExecWatch" not in listContainers[2]
    json.dumps(listContainers)


def test_reconcile_refuses_while_a_foreign_exec_is_open_and_clears_after_a_stop(
    monkeypatch,
):
    from vaibify.config import registryManager
    monkeypatch.setattr(registryManager, "fdictGetProject", lambda sName: {
        "sName": sName, "sContainerName": S_CONTAINER_NAME})
    execEventWatcher.fnHandleDaemonEvent(_fdictEvent("exec_start: agent", "ed" * 32))
    dockerFake = _DockerInspectFake({"Id": S_CONTAINER_ID, "State": {
        "Running": True, "StartedAt": "2026-12-11T00:00:00Z"}})
    monkeypatch.setattr(execEventWatcher, "_fdockerCreateEventClientOrNone",
                        lambda: dockerFake)
    listEchoed = []
    assert execEventWatcher.fiSettleForeignExecsForReconcile(
        S_ENVIRONMENT_NAME, listEchoed.append) == 1
    assert any("agent" in sLine for sLine in listEchoed)
    assert any(f"vaibify stop {S_ENVIRONMENT_NAME}" in sLine for sLine in listEchoed)
    dockerFake.dictInspect = {"Id": S_CONTAINER_ID, "State": {"Running": False}}
    assert execEventWatcher.fiSettleForeignExecsForReconcile(
        S_ENVIRONMENT_NAME, listEchoed.append) == 0
