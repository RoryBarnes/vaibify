"""Tests for vaibify.config.processLiveness."""

import contextlib
import datetime
import multiprocessing
import os
import subprocess
import sys
import time

import pytest


def _fiSpawnDeadPid():
    """Return the PID of a forked child that has already exited."""
    contextFork = multiprocessing.get_context("fork")
    processChild = contextFork.Process(target=lambda: None)
    processChild.start()
    processChild.join(timeout=5)
    return processChild.pid


def test_fbIsProcessAlive_true_for_current_process():
    from vaibify.config.processLiveness import fbIsProcessAlive
    assert fbIsProcessAlive(os.getpid()) is True


def test_fbIsProcessAlive_false_for_exited_child():
    from vaibify.config.processLiveness import fbIsProcessAlive
    assert fbIsProcessAlive(_fiSpawnDeadPid()) is False


def test_fbIsProcessAlive_false_for_invalid_pids():
    from vaibify.config.processLiveness import fbIsProcessAlive
    assert fbIsProcessAlive(0) is False
    assert fbIsProcessAlive(-1) is False
    assert fbIsProcessAlive(None) is False
    assert fbIsProcessAlive("8050") is False
    assert fbIsProcessAlive(True) is False


def test_fbIsProcessAlive_true_on_permission_error(monkeypatch):
    """EPERM means the PID exists under another user: alive."""
    from vaibify.config import processLiveness

    def _fnRaisePermissionError(iPid, iSignal):
        raise PermissionError("operation not permitted")

    monkeypatch.setattr(processLiveness.os, "kill", _fnRaisePermissionError)
    assert processLiveness.fbIsProcessAlive(12345) is True


# ---------------------------------------------------------------------------
# fdatetimeParseClaimIso
# ---------------------------------------------------------------------------


def test_fdatetimeParseClaimIso_reads_a_naive_claim_as_local_time():
    from vaibify.config.processLiveness import fdatetimeParseClaimIso
    dtParsed = fdatetimeParseClaimIso("2026-06-25T12:30:00")
    dtLocal = datetime.datetime(2026, 6, 25, 12, 30, 0).astimezone()
    assert dtParsed == dtLocal
    assert dtParsed.utcoffset() == datetime.timedelta(0)


def test_fdatetimeParseClaimIso_normalizes_an_offset_claim_to_utc():
    from vaibify.config.processLiveness import fdatetimeParseClaimIso
    dtParsed = fdatetimeParseClaimIso("2026-06-25T17:30:00+05:00")
    assert dtParsed == datetime.datetime(
        2026, 6, 25, 12, 30, 0, tzinfo=datetime.timezone.utc)
    assert dtParsed.utcoffset() == datetime.timedelta(0)


def test_fdatetimeParseClaimIso_returns_none_for_empty_or_malformed():
    from vaibify.config.processLiveness import fdatetimeParseClaimIso
    assert fdatetimeParseClaimIso("") is None
    assert fdatetimeParseClaimIso(None) is None
    assert fdatetimeParseClaimIso("not-a-timestamp") is None


# ---------------------------------------------------------------------------
# fdatetimeReadProcessStartClock
# ---------------------------------------------------------------------------


def test_fdatetimeReadProcessStartClock_returns_datetime_for_self():
    from vaibify.config.processLiveness import fdatetimeReadProcessStartClock
    dtStart = fdatetimeReadProcessStartClock(os.getpid())
    assert isinstance(dtStart, datetime.datetime)


def test_fdatetimeReadProcessStartClock_returns_none_for_invalid_pid():
    from vaibify.config.processLiveness import fdatetimeReadProcessStartClock
    assert fdatetimeReadProcessStartClock(0) is None
    assert fdatetimeReadProcessStartClock(-1) is None


def test_fdatetimeReadProcessStartClock_returns_none_on_unparsable_output(
    monkeypatch,
):
    from vaibify.config import processLiveness
    monkeypatch.setattr(
        processLiveness,
        "_fsReadElapsedTimeFromProcessStatus",
        lambda iPid: "garbage start time",
    )
    assert processLiveness.fdatetimeReadProcessStartClock(os.getpid()) is None


# ---------------------------------------------------------------------------
# fbIsProcessAliveSince
# ---------------------------------------------------------------------------


def test_fbIsProcessAliveSince_false_for_dead_pid():
    from vaibify.config.processLiveness import fbIsProcessAliveSince
    sFuture = datetime.datetime.now().isoformat()
    assert fbIsProcessAliveSince(_fiSpawnDeadPid(), sFuture) is False


def test_fbIsProcessAliveSince_true_for_live_pid_past_claim():
    """A live process whose claim postdates its real start is genuine."""
    from vaibify.config.processLiveness import fbIsProcessAliveSince
    sNow = datetime.datetime.now().isoformat()
    assert fbIsProcessAliveSince(os.getpid(), sNow) is True


def test_fbIsProcessAliveSince_false_for_live_pid_ancient_claim():
    """A live PID started long after an ancient claim looks recycled."""
    from vaibify.config.processLiveness import fbIsProcessAliveSince
    assert fbIsProcessAliveSince(os.getpid(), "2000-01-01T00:00:00") is False


def test_fbIsProcessAliveSince_conservative_when_start_unreadable(
    monkeypatch,
):
    """Unreadable start time falls back to the PID-only check (alive)."""
    from vaibify.config import processLiveness
    monkeypatch.setattr(
        processLiveness, "fdatetimeReadProcessStartClock", lambda iPid: None,
    )
    assert processLiveness.fbIsProcessAliveSince(
        os.getpid(), "2000-01-01T00:00:00",
    ) is True


def test_fbIsProcessAliveSince_conservative_when_claim_empty():
    """An absent claim falls back to the PID-only check (alive)."""
    from vaibify.config.processLiveness import fbIsProcessAliveSince
    assert fbIsProcessAliveSince(os.getpid(), None) is True
    assert fbIsProcessAliveSince(os.getpid(), "") is True


# ---------------------------------------------------------------------------
# Time zones: a claim and a start are instants, not wall-clock readings
# ---------------------------------------------------------------------------

S_ZONE_WEST_OF_UTC = "UTC+12"
S_ZONE_EAST_OF_UTC = "UTC-14"


@contextlib.contextmanager
def contextTimeZone(sPosixZone):
    sPrevious = os.environ.get("TZ")
    os.environ["TZ"] = sPosixZone
    time.tzset()
    try:
        yield
    finally:
        if sPrevious is None:
            os.environ.pop("TZ", None)
        else:
            os.environ["TZ"] = sPrevious
        time.tzset()


@pytest.fixture
def processFreshHolder():
    """Use a live child old enough for ps to report a full elapsed second."""
    from vaibify.config import processLiveness
    processChild = subprocess.Popen(
        [sys.executable, "-c", "import time; time.sleep(60)"],
    )
    try:
        fDeadline = time.monotonic() + 5
        while time.monotonic() < fDeadline:
            sElapsed = processLiveness._fsReadElapsedTimeFromProcessStatus(processChild.pid)
            dSeconds = processLiveness.fdParseElapsedSeconds(sElapsed)
            if dSeconds is not None and 1 <= dSeconds <= 5:
                break
            time.sleep(0.05)
        else:
            pytest.fail("ps did not report a readable elapsed second for the live child")
        yield processChild
    finally:
        processChild.kill()
        processChild.wait()


@pytest.mark.falsification
def testAZoneChangeBetweenClaimAndCheckDoesNotMakeALiveHolderLookRecycled(
    processFreshHolder,
):
    """Kills: a claim written as naive local time, read in another zone."""
    from vaibify.config import processLiveness
    with contextTimeZone(S_ZONE_WEST_OF_UTC):
        sClaimIso = processLiveness.fsNowClaimIso()
    with contextTimeZone(S_ZONE_EAST_OF_UTC):
        assert processLiveness.fbIsProcessAliveSince(
            processFreshHolder.pid, sClaimIso) is True
    with contextTimeZone(S_ZONE_WEST_OF_UTC):
        assert processLiveness.fbIsProcessAliveSince(
            processFreshHolder.pid, sClaimIso) is True


@pytest.mark.falsification
def testTheStartClockDoesNotMoveWithTheLocalZone(processFreshHolder):
    """Kills: a start time read as local wall-clock text from ps."""
    from vaibify.config import processLiveness
    with contextTimeZone(S_ZONE_WEST_OF_UTC):
        datetimeWest = processLiveness.fdatetimeReadProcessStartClock(
            processFreshHolder.pid)
    with contextTimeZone(S_ZONE_EAST_OF_UTC):
        datetimeEast = processLiveness.fdatetimeReadProcessStartClock(
            processFreshHolder.pid)
    fSecondsApart = abs((datetimeWest - datetimeEast).total_seconds())
    assert fSecondsApart < 5.0


def testARecycledPidIsStillDetectedAfterAZoneChange(processFreshHolder):
    """The holder named by the claim died; a newer process wears its pid."""
    from vaibify.config import processLiveness
    datetimeAnHourAgo = (
        datetime.datetime.now(datetime.timezone.utc)
        - datetime.timedelta(hours=1)
    )
    sOldClaimIso = datetimeAnHourAgo.isoformat()
    for sZone in (S_ZONE_WEST_OF_UTC, S_ZONE_EAST_OF_UTC):
        with contextTimeZone(sZone):
            assert processLiveness.fbIsProcessAliveSince(
                processFreshHolder.pid, sOldClaimIso) is False


def testAClaimWithAnExplicitOffsetNamesTheSameInstant(processFreshHolder):
    from vaibify.config import processLiveness
    datetimeNow = datetime.datetime.now(datetime.timezone.utc)
    sClaimIso = datetimeNow.astimezone(
        datetime.timezone(datetime.timedelta(hours=5))).isoformat()
    assert processLiveness.fbIsProcessAliveSince(
        processFreshHolder.pid, sClaimIso) is True


@pytest.mark.parametrize("sElapsed, dExpectedSeconds", [
    ("05:07", 307.0),
    ("  00:00\n", 0.0),
    ("01:05:07", 3907.0),
    ("2-03:04:05", 2 * 86400 + 3 * 3600 + 4 * 60 + 5.0),
    ("123-00:00:01", 123 * 86400 + 1.0),
])
def testElapsedTimeFormatsOfPsAreParsed(sElapsed, dExpectedSeconds):
    from vaibify.config.processLiveness import fdParseElapsedSeconds
    assert fdParseElapsedSeconds(sElapsed) == dExpectedSeconds


@pytest.mark.parametrize("sElapsed", ["", None, "12", "1:2", "a:bc", "1-2"])
def testUnparseableElapsedTimeIsNone(sElapsed):
    from vaibify.config.processLiveness import fdParseElapsedSeconds
    assert fdParseElapsedSeconds(sElapsed) is None


def testTheStartClockIsNowMinusTheElapsedTime(monkeypatch):
    from vaibify.config import processLiveness
    monkeypatch.setattr(
        processLiveness, "_fsReadElapsedTimeFromProcessStatus",
        lambda iPid: "01:00:00",
    )
    datetimeBefore = datetime.datetime.now(datetime.timezone.utc)
    datetimeStart = processLiveness.fdatetimeReadProcessStartClock(os.getpid())
    datetimeAfter = datetime.datetime.now(datetime.timezone.utc)
    assert datetimeBefore - datetime.timedelta(hours=1) <= datetimeStart
    assert datetimeStart <= datetimeAfter - datetime.timedelta(hours=1)


@pytest.mark.falsification
def testImpossibleElapsedTimeCannotProveALiveProcessIdentity(monkeypatch):
    """Kills: substituting the observation time for an impossible start."""
    from vaibify.config import processLiveness
    monkeypatch.setattr(
        processLiveness, "_fsReadElapsedTimeFromProcessStatus",
        lambda iPid: "441077234-00:18:40",
    )
    iPid = os.getpid()
    sClaimIso = processLiveness.fsNowClaimIso()
    assert processLiveness.fdatetimeReadProcessStartClock(iPid) is None
    assert processLiveness.fbIsProcessAliveSince(iPid, sClaimIso) is True
    assert processLiveness.fbIsProcessProvenSince(iPid, sClaimIso) is False


def testImpossibleElapsedTimeAffectsOnlyItsOwnProcessRow(monkeypatch):
    from vaibify.config import processLiveness
    iUid = os.getuid()

    def fprocessReadListing(listCommand, **kwargs):
        sListing = {
            "pid=,etime=": "41 00:05\n42 441077234-00:18:40\n43 00:07\n",
            "pid=,ppid=,uid=,etime=,command=": (
                f"41 1 {iUid} 00:05 /bin/cat\n"
                f"42 1 {iUid} 441077234-00:18:40 /bin/cat\n"
                f"43 1 {iUid} 00:07 /bin/cat\n"
            ),
        }[listCommand[-1]]
        return subprocess.CompletedProcess(listCommand, 0, sListing)

    monkeypatch.setattr(processLiveness.subprocess, "run", fprocessReadListing)
    listRows = processLiveness.flistEnumerateProcessesNamed("cat")
    for dictClocks in (
        processLiveness.fdictEnumerateStartClocks(),
        {dictRow["iPid"]: dictRow["datetimeStart"] for dictRow in listRows},
    ):
        assert set(dictClocks) == {41, 42, 43}
        assert dictClocks[42] is None
        assert dictClocks[41] - dictClocks[43] == datetime.timedelta(seconds=2)


def testStartClockHonorsTheFirstRepresentableUtcInstant():
    from vaibify.config import processLiveness
    datetimeEpoch = datetime.datetime(1970, 1, 1, tzinfo=datetime.timezone.utc)
    datetimeFirst = datetime.datetime.min.replace(tzinfo=datetime.timezone.utc)
    assert processLiveness._fdatetimeStartFromElapsed(
        datetimeEpoch, "719162-00:00:00",
    ) == datetimeFirst
    for sElapsed in ("719162-00:00:01", "1000000000-00:00:00", "9" * 5000 + ":00"):
        assert processLiveness._fdatetimeStartFromElapsed(datetimeEpoch, sElapsed) is None


def _fnInstallProcessLister(tmp_path, monkeypatch, sListing):
    """Put a ``ps`` that prints this listing first on the search path."""
    pathListing = tmp_path / "listing.txt"
    pathListing.write_text(sListing, encoding="utf-8")
    pathLister = tmp_path / "ps"
    pathLister.write_text(
        f"#!/bin/sh\nexec /bin/cat '{pathListing}'\n", encoding="utf-8")
    pathLister.chmod(0o755)
    monkeypatch.setenv("PATH", str(tmp_path))


@pytest.mark.falsification
@pytest.mark.parametrize("sListing", [
    "", "\n\n", "PID PGID STAT\n", "12 x S\n", "0 42 Z\n", "-7 42 S\n"])
def testAListingThatNamesNoProcessProvesNothing(
    tmp_path, monkeypatch, sListing,
):
    """A host always has a process, so an empty answer is a failed one.

    Reading it as "nobody is left" would let a terminal's record settle
    while its programs still run.

    Kills: treating every listing that exits 0 as conclusive
    """
    from vaibify.config.processLiveness import ftEnumerateSessionMembers
    _fnInstallProcessLister(tmp_path, monkeypatch, sListing)
    assert ftEnumerateSessionMembers(os.getpid()) == (False, [])


@pytest.mark.parametrize("sState", ["S", "Z"])
def testAListingWithOneReadableProcessIsAnAnswer(
    tmp_path, monkeypatch, sState,
):
    """One readable row is enough, beside others that are not."""
    from vaibify.config.processLiveness import ftEnumerateSessionMembers
    iLeader = 2 ** 22 + 12345
    _fnInstallProcessLister(
        tmp_path, monkeypatch, f"garbage\n{os.getpid()} {iLeader} {sState}\n")
    listExpected = [os.getpid()] if sState == "S" else []
    assert ftEnumerateSessionMembers(iLeader) == (True, listExpected)
