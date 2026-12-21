"""A changed script is rescanned by the hub, once, and never by a stale scan.

Rescanning a script for cross-step reads involves no judgment, so a poll
that sees a scanned script changed starts the scan itself rather than
leaving a chore that gates Level 1. Five properties keep that honest,
and each is a way to turn it into a storm or a lie:

* one scan of a Project file at a time, however many polls arrive;
* only a CHANGE starts one -- a failed scan and an unreadable script are
  unknowns a retry would only repeat;
* a step still reading "changed" after a completed scan is not rescanned
  again inside the spacing (a storm guard, never a performance budget);
* a scan abandoned as too old, or overtaken, that returns late neither
  replaces the newer result nor clears the newer scan's running flag;
* a scan of one Project file never writes another's entry, and its
  result lands on the workflow object the container holds when it
  finishes, which may not be the one it started from.

The gate runs over a REAL host repository and the scanner over the same
files, served by a double that reads them from disk as the container
would. Step ids, labels and positions are distinct (the fixture of
``testDependencyReconciliationGatesLevelOne``), and the two Project
files of the last test hold the same step ids on purpose: a result
filed by step id alone would cross between them.
"""

import asyncio
import copy
from unittest.mock import AsyncMock, patch

import pytest

from tests.testDependencyReconciliationGatesLevelOne import (
    S_PLOT_SCRIPT,
    S_PLOT_SOURCE,
    _fdictPlotEntry,
    _fdictWorkflow,
    _fsSha256,
)
from vaibify.gui import (
    fileStatusManager, pipelineServer, stepDependencyScan, workflowManager,
)
from vaibify.gui.routes import pipelineRoutes
from vaibify.reproducibility import dependencyFindings, levelGates
from vaibify.reproducibility.repoFiles import HostRepoFiles


S_CONTAINER = "container-id-not-a-name"
S_CLEAN_SOURCE = "print('reads nothing from another step')\n"
S_EDITED_SOURCE = S_PLOT_SOURCE + "# a later edit\n"


class _DiskServingDocker:
    """Serves a real directory's scripts, as the container would."""

    def fbaFetchFile(self, sContainerId, sPath, iMaxBytes=None):
        with open(sPath, "rb") as fileIn:
            return fileIn.read()


class _SteppedClock:
    """A monotonic clock the test moves by hand."""

    def __init__(self):
        self.fSeconds = 1000.0

    def __call__(self):
        return self.fSeconds


class _HeldScan:
    """The real scan, counted, and held until the test releases it."""

    def __init__(self):
        self.fdictRealScan = stepDependencyScan.fdictScanWorkflowDependencies
        self.listScopes = []
        self.listGates = []
        self.dictCannedByCall = {}

    async def __call__(self, dictCtx, sContainerId, dictWorkflow,
                       setStepIds=None):
        iCall = len(self.listScopes)
        self.listScopes.append(setStepIds)
        eventGate = asyncio.Event()
        self.listGates.append(eventGate)
        await eventGate.wait()
        if iCall in self.dictCannedByCall:
            return self.dictCannedByCall[iCall]
        return await self.fdictRealScan(
            dictCtx, sContainerId, dictWorkflow, setStepIds)


@pytest.fixture
def sRepo(tmp_path):
    return _fsMakeRepo(tmp_path / "repo", S_PLOT_SOURCE)


def _fsMakeRepo(pathRepo, sPlotSource):
    (pathRepo / "PlotResults").mkdir(parents=True)
    (pathRepo / S_PLOT_SCRIPT).write_text(sPlotSource)
    return str(pathRepo)


def _fnWriteScript(sRepo, sSource):
    with open(sRepo + "/" + S_PLOT_SCRIPT, "w") as fileOut:
        fileOut.write(sSource)


def _fdictContext(dictWorkflow):
    return {"docker": _DiskServingDocker(), "sourceCodeDeps": {},
            "workflows": {S_CONTAINER: dictWorkflow}, "pipelineTasks": {}}


def _flistBlockers(dictWorkflow, filesRepo=None):
    return levelGates.flistLevel1Blockers(
        dictWorkflow, {},
        filesRepo or HostRepoFiles(dictWorkflow["sProjectRepoPath"]))


def _fdictPoll(dictCtx, dictWorkflow, filesRepo=None):
    """One poll: the gate's blockers handed to the rescan, as the route does."""
    return stepDependencyScan.fdictRescanChangedSteps(
        dictCtx, S_CONTAINER, dictWorkflow,
        _flistBlockers(dictWorkflow, filesRepo))


def _fsPlotCause(dictWorkflow):
    dictEntry = _fdictPlotEntry(_flistBlockers(dictWorkflow))
    return (dictEntry or {}).get("sDependencyCause")


def _fdictCachedScan(dictCtx, dictWorkflow):
    return stepDependencyScan.fdictCachedScanByStepId(
        dictCtx, S_CONTAINER, dictWorkflow)


@pytest.fixture
def tHarness(monkeypatch):
    """Return ``(clock, listTasks)``: a hand-moved clock and the tasks kept."""
    clock = _SteppedClock()
    listTasks = []
    monkeypatch.setattr(stepDependencyScan, "_ffReadMonotonicSeconds", clock)
    monkeypatch.setattr(
        stepDependencyScan, "fnKeepTaskReferenced", listTasks.append)
    return clock, listTasks


def _fheldInstallHeldScan(monkeypatch):
    heldScan = _HeldScan()
    monkeypatch.setattr(
        stepDependencyScan, "fdictScanWorkflowDependencies", heldScan)
    return heldScan


async def _fnScanEverything(dictCtx, dictWorkflow):
    await stepDependencyScan.fnScanAndStoreUnlessSuperseded(
        dictCtx, S_CONTAINER, dictWorkflow)


# ----------------------------------------------- one scan, many polls


@pytest.mark.falsification
def testAChangedScriptStartsExactlyOneScanAcrossManyPolls(
    sRepo, tHarness, monkeypatch,
):
    """Kills: starting a scan without asking whether one is in flight."""
    clock, listTasks = tHarness
    dictWorkflow = _fdictWorkflow(sRepo)
    dictCtx = _fdictContext(dictWorkflow)

    async def fnDrive():
        await _fnScanEverything(dictCtx, dictWorkflow)
        _fnWriteScript(sRepo, S_EDITED_SOURCE)
        assert _fsPlotCause(dictWorkflow) == "changed"
        heldScan = _fheldInstallHeldScan(monkeypatch)
        assert _fdictPoll(dictCtx, dictWorkflow) == {
            "bDependencyScanRunning": True}
        await asyncio.sleep(0)
        # Past the spacing, well inside the abandonment bound: only the
        # in-flight check stands between these polls and a second scan.
        clock.fSeconds += stepDependencyScan.I_SECONDS_BETWEEN_AUTOMATIC_SCANS + 10
        for _ in range(5):
            assert _fdictPoll(dictCtx, dictWorkflow) == {
                "bDependencyScanRunning": True}
        assert heldScan.listScopes == [{"plot-results"}]
        assert len(listTasks) == 1
        heldScan.listGates[0].set()
        await asyncio.gather(*listTasks)
        assert _fdictPoll(dictCtx, dictWorkflow) == {
            "bDependencyScanRunning": False}
        assert len(listTasks) == 1

    asyncio.run(fnDrive())
    # The finding is still in the edited script, now found at its hash.
    assert _fsPlotCause(dictWorkflow) == ""
    assert _fdictPlotEntry(_flistBlockers(dictWorkflow))[
        "sCriterion"] == "dependency-unreconciled"
    assert set(_fdictCachedScan(dictCtx, dictWorkflow)) == {
        "fit-model", "make-data", "plot-results"}
    assert _fdictCachedScan(dictCtx, dictWorkflow)["plot-results"][
        "dictScriptSha256"] == {S_PLOT_SCRIPT: _fsSha256(S_EDITED_SOURCE)}


@pytest.mark.falsification
def testThePollHandsItsOwnBlockersToTheRescan(sRepo, tHarness, monkeypatch):
    """Kills: computing a poll without starting the rescan it calls for."""
    clock, listTasks = tHarness
    dictWorkflow = _fdictWorkflow(sRepo)
    dictCtx = _fdictContext(dictWorkflow)

    async def fnDrive():
        await _fnScanEverything(dictCtx, dictWorkflow)
        _fnWriteScript(sRepo, S_CLEAN_SOURCE)
        dictPollWithoutTheScan = {
            "listBlockers": _flistBlockers(dictWorkflow), "dictModTimes": {}}
        with patch.object(
            pipelineRoutes, "_fdictFetchOutputStatus",
            AsyncMock(return_value=dictPollWithoutTheScan),
        ), patch.object(
            pipelineRoutes, "_fdictFetchTestStatus",
            AsyncMock(return_value={}),
        ):
            dictPoll = await pipelineRoutes.fdictComputeFileStatus(
                dictCtx, S_CONTAINER, dictWorkflow, {})
        assert dictPoll["bDependencyScanRunning"] is True
        await asyncio.gather(*listTasks)

    asyncio.run(fnDrive())
    assert len(listTasks) == 1
    assert _flistBlockers(dictWorkflow) == []


# --------------------------------------------- only a change starts one


class _FilesWhoseHashingRaises(HostRepoFiles):
    def fdictHashFiles(self, listPaths):
        raise OSError("the files could not be read")


@pytest.mark.falsification
@pytest.mark.parametrize("sUnknown", ["scan-failed", "unreadable"])
def testAFailedOrUnreadableScanStartsNone(sRepo, tHarness, sUnknown):
    """Kills: rescanning for any not-current state, whatever its cause."""
    clock, listTasks = tHarness
    dictWorkflow = _fdictWorkflow(sRepo)
    dictCtx = _fdictContext(dictWorkflow)
    filesRepo = None

    async def fnDrive():
        await _fnScanEverything(dictCtx, dictWorkflow)
        if sUnknown == "scan-failed":
            dictWorkflow["listSteps"][2]["dictDependencyScan"] = {
                "sState": "failed", "sError": "daemon unreachable",
                "listFindings": []}
        for _ in range(3):
            dictAnswer = _fdictPoll(dictCtx, dictWorkflow, filesRepo)
            assert dictAnswer == {"bDependencyScanRunning": False}
            clock.fSeconds += (
                stepDependencyScan.I_SECONDS_BETWEEN_AUTOMATIC_SCANS + 10)
            await asyncio.sleep(0)

    if sUnknown == "unreadable":
        filesRepo = _FilesWhoseHashingRaises(sRepo)
    asyncio.run(fnDrive())
    assert _fdictPlotEntry(_flistBlockers(dictWorkflow, filesRepo))[
        "sDependencyCause"] == sUnknown
    assert listTasks == []


# ---------------------------------------------------- the storm guard


@pytest.mark.falsification
def testAStepStillChangedAfterAScanIsNotRescannedInsideTheSpacing(
    sRepo, tHarness, monkeypatch,
):
    """Kills: rescanning a changed step on every poll once none is in flight."""
    clock, listTasks = tHarness
    dictWorkflow = _fdictWorkflow(sRepo)
    dictCtx = _fdictContext(dictWorkflow)
    listScopes = []

    async def fdictScanThatNeverCatchesUp(
        dictCtxGiven, sContainerId, dictWorkflowGiven, setStepIds=None,
    ):
        """A defective scan: it records bytes the script does not hold."""
        listScopes.append(setStepIds)
        dictPlot = dictWorkflowGiven["listSteps"][2]
        return {"plot-results": {
            "sState": "scanned", "sError": "", "listFindings": [],
            "dictScriptSha256": {S_PLOT_SCRIPT: _fsSha256("other bytes\n")},
            "sScanInputsFingerprint":
                dependencyFindings.fsScanInputsFingerprint(
                    dictWorkflowGiven, dictPlot)}}

    async def fnDrive():
        await _fnScanEverything(dictCtx, dictWorkflow)
        _fnWriteScript(sRepo, S_EDITED_SOURCE)
        monkeypatch.setattr(
            stepDependencyScan, "fdictScanWorkflowDependencies",
            fdictScanThatNeverCatchesUp)
        _fdictPoll(dictCtx, dictWorkflow)
        await asyncio.gather(*listTasks)
        assert len(listScopes) == 1
        iSpacing = stepDependencyScan.I_SECONDS_BETWEEN_AUTOMATIC_SCANS
        for fAdvance in (1.0, 10.0, iSpacing - 12.0):
            clock.fSeconds += fAdvance
            assert _fsPlotCause(dictWorkflow) == "changed"
            assert _fdictPoll(dictCtx, dictWorkflow) == {
                "bDependencyScanRunning": False}
        assert len(listScopes) == 1
        # A spacing, not a latch: once it has passed the scan is tried again.
        clock.fSeconds += 2.0
        assert _fdictPoll(dictCtx, dictWorkflow) == {
            "bDependencyScanRunning": True}
        await asyncio.gather(*listTasks)
        assert len(listScopes) == 2

    asyncio.run(fnDrive())


# ----------------------------------------------- a late result is dropped


@pytest.mark.falsification
def testAnAbandonedScanThatReturnsLateChangesNothing(
    sRepo, tHarness, monkeypatch,
):
    """Kills: storing a result, or clearing the flag, without comparing tokens."""
    clock, listTasks = tHarness
    dictWorkflow = _fdictWorkflow(sRepo)
    dictCtx = _fdictContext(dictWorkflow)
    dictAbandonedResult = {"plot-results": {
        "sState": "scanned", "sError": "", "listFindings": [],
        "dictScriptSha256": {S_PLOT_SCRIPT: "from-the-abandoned-scan"},
        "sScanInputsFingerprint": "from-the-abandoned-scan"}}

    async def fnDrive():
        await _fnScanEverything(dictCtx, dictWorkflow)
        _fnWriteScript(sRepo, S_EDITED_SOURCE)
        heldScan = _fheldInstallHeldScan(monkeypatch)
        heldScan.dictCannedByCall[0] = dictAbandonedResult
        _fdictPoll(dictCtx, dictWorkflow)
        await asyncio.sleep(0)
        # The first scan never returns, and ages out when read.
        clock.fSeconds += (
            stepDependencyScan.F_SCAN_ABANDONED_AFTER_SECONDS + 1.0)
        assert stepDependencyScan.fbScanIsRunning(
            dictCtx, S_CONTAINER, dictWorkflow) is False
        assert _fdictPoll(dictCtx, dictWorkflow) == {
            "bDependencyScanRunning": True}
        await asyncio.sleep(0)
        assert len(listTasks) == 2 and len(heldScan.listGates) == 2
        # Now the abandoned scan returns, while the second is in flight.
        heldScan.listGates[0].set()
        await listTasks[0]
        assert _fdictCachedScan(dictCtx, dictWorkflow)["plot-results"][
            "dictScriptSha256"] != {S_PLOT_SCRIPT: "from-the-abandoned-scan"}
        assert dictWorkflow["listSteps"][2]["dictDependencyScan"][
            "sScanInputsFingerprint"] != "from-the-abandoned-scan"
        assert stepDependencyScan.fbScanIsRunning(
            dictCtx, S_CONTAINER, dictWorkflow) is True
        heldScan.listGates[1].set()
        await listTasks[1]
        assert stepDependencyScan.fbScanIsRunning(
            dictCtx, S_CONTAINER, dictWorkflow) is False

    asyncio.run(fnDrive())
    assert _fdictCachedScan(dictCtx, dictWorkflow)["plot-results"][
        "dictScriptSha256"] == {S_PLOT_SCRIPT: _fsSha256(S_EDITED_SOURCE)}
    assert _fsPlotCause(dictWorkflow) == ""


# -------------------------------------- where a finished scan may write


@pytest.mark.falsification
def testTheResultLandsOnTheWorkflowReloadedDuringTheScan(
    sRepo, tHarness, monkeypatch,
):
    """Kills: annotating only the object the scan started from."""
    clock, listTasks = tHarness
    dictWorkflow = _fdictWorkflow(sRepo)
    dictCtx = _fdictContext(dictWorkflow)

    async def fnDrive():
        await _fnScanEverything(dictCtx, dictWorkflow)
        _fnWriteScript(sRepo, S_CLEAN_SOURCE)
        heldScan = _fheldInstallHeldScan(monkeypatch)
        _fdictPoll(dictCtx, dictWorkflow)
        await asyncio.sleep(0)
        # A reload replaces the object while the scan is in flight, and
        # re-annotates it from the scan on file, as the reload path does.
        dictReloaded = copy.deepcopy(dictWorkflow)
        stepDependencyScan.fnReapplyCachedScan(
            dictCtx, S_CONTAINER, dictReloaded)
        dictCtx["workflows"][S_CONTAINER] = dictReloaded
        assert _fsPlotCause(dictReloaded) == "changed"
        heldScan.listGates[0].set()
        await asyncio.gather(*listTasks)
        return dictReloaded

    dictReloaded = asyncio.run(fnDrive())
    # No request from the page: the clean script now reads reconciled.
    assert _flistBlockers(dictReloaded) == []
    assert dictReloaded["listSteps"][2]["dictDependencyScan"][
        "listFindings"] == []


@pytest.mark.falsification
def testAScanOfOneProjectFileLeavesAnothersAlone(tmp_path, tHarness):
    """Kills: annotating whichever workflow the container holds, unasked."""
    sRepoFirst = _fsMakeRepo(tmp_path / "first", S_PLOT_SOURCE)
    sRepoOther = _fsMakeRepo(tmp_path / "other", S_CLEAN_SOURCE)
    dictFirst = _fdictWorkflow(sRepoFirst)
    dictFirst[workflowManager.S_LOADED_FROM_KEY] = "first/project.json"
    dictOther = _fdictWorkflow(sRepoOther)
    dictOther[workflowManager.S_LOADED_FROM_KEY] = "other/project.json"
    dictCtx = _fdictContext(dictOther)

    async def fnDrive():
        await _fnScanEverything(dictCtx, dictOther)
        dictOtherBefore = copy.deepcopy(_fdictCachedScan(dictCtx, dictOther))
        dictFlightsBefore = copy.deepcopy(
            dictCtx[stepDependencyScan.S_SCAN_FLIGHTS_KEY][S_CONTAINER][
                "other/project.json"])
        # The dashboard shows the OTHER project while the first is scanned.
        await _fnScanEverything(dictCtx, dictFirst)
        return dictOtherBefore, dictFlightsBefore

    dictOtherBefore, dictFlightsBefore = asyncio.run(fnDrive())
    assert _fdictCachedScan(dictCtx, dictOther) == dictOtherBefore
    assert dictCtx[stepDependencyScan.S_SCAN_FLIGHTS_KEY][S_CONTAINER][
        "other/project.json"] == dictFlightsBefore
    assert dictOther["listSteps"][2]["dictDependencyScan"][
        "listFindings"] == []
    assert _flistBlockers(dictOther) == []
    assert len(_fdictCachedScan(dictCtx, dictFirst)["plot-results"][
        "listFindings"]) == 1
    assert stepDependencyScan.fbScanIsRunning(
        dictCtx, S_CONTAINER, dictOther) is False


# ----------------------------------------------- what the flag claims


def testTheFlagIsTrueOnlyWhileAScanIsInFlight(sRepo, tHarness, monkeypatch):
    clock, listTasks = tHarness
    dictWorkflow = _fdictWorkflow(sRepo)
    dictCtx = _fdictContext(dictWorkflow)

    async def fnDrive():
        assert _fdictPoll(dictCtx, dictWorkflow) == {
            "bDependencyScanRunning": False}
        heldScan = _fheldInstallHeldScan(monkeypatch)
        taskScan = asyncio.ensure_future(
            _fnScanEverything(dictCtx, dictWorkflow))
        await asyncio.sleep(0)
        assert stepDependencyScan.fbScanIsRunning(
            dictCtx, S_CONTAINER, dictWorkflow) is True
        heldScan.listGates[0].set()
        await taskScan
        assert stepDependencyScan.fbScanIsRunning(
            dictCtx, S_CONTAINER, dictWorkflow) is False

    asyncio.run(fnDrive())


@pytest.mark.falsification
def testAConnectScanIsInFlightBeforeItsTaskFirstRuns(
    sRepo, tHarness, monkeypatch,
):
    """The poll that follows a connect finds a scan in flight and starts none.

    A connect schedules its scan and computes a poll in the same breath,
    before the scheduled task has run a line. A flight opened inside the
    task would leave that poll free to start a second scan of its own.

    Kills: opening the connect scan's flight inside its task.
    """
    clock, listTasks = tHarness
    dictWorkflow = _fdictWorkflow(sRepo)
    dictCtx = _fdictContext(dictWorkflow)
    listConnectTasks = []
    monkeypatch.setattr(
        pipelineServer, "fnKeepTaskReferenced", listConnectTasks.append)

    async def fnDrive():
        await _fnScanEverything(dictCtx, dictWorkflow)
        _fnWriteScript(sRepo, S_EDITED_SOURCE)
        heldScan = _fheldInstallHeldScan(monkeypatch)
        pipelineServer._fnLaunchDependencyScan(
            dictCtx, S_CONTAINER, dictWorkflow)
        assert heldScan.listScopes == []
        assert _fdictPoll(dictCtx, dictWorkflow) == {
            "bDependencyScanRunning": True}
        await asyncio.sleep(0)
        heldScan.listGates[0].set()
        await asyncio.gather(*listConnectTasks)
        return heldScan.listScopes

    assert asyncio.run(fnDrive()) == [None]
    assert listTasks == []
    assert stepDependencyScan.fbScanIsRunning(
        dictCtx, S_CONTAINER, dictWorkflow) is False


def testACancelledScanClearsItsFlagAndStoresNothing(
    sRepo, tHarness, monkeypatch,
):
    """A scan cut off mid-flight leaves no result and no standing claim."""
    clock, listTasks = tHarness
    dictWorkflow = _fdictWorkflow(sRepo)
    dictCtx = _fdictContext(dictWorkflow)

    async def fnDrive():
        _fheldInstallHeldScan(monkeypatch)
        taskScan = asyncio.ensure_future(
            _fnScanEverything(dictCtx, dictWorkflow))
        await asyncio.sleep(0)
        taskScan.cancel()
        with pytest.raises(asyncio.CancelledError):
            await taskScan

    asyncio.run(fnDrive())
    assert stepDependencyScan.fbScanIsRunning(
        dictCtx, S_CONTAINER, dictWorkflow) is False
    assert _fdictCachedScan(dictCtx, dictWorkflow) is None


def testAScanInFlightRegistersNothingARunDispatchReads(
    sRepo, tHarness, monkeypatch,
):
    """A Run Step is refused over a live pipeline action, and a scan is none.

    The scan is a plain background task: it takes no run slot, so the
    dispatch check that guards one run per project does not see it.
    """
    clock, listTasks = tHarness
    dictWorkflow = _fdictWorkflow(sRepo)
    dictCtx = _fdictContext(dictWorkflow)

    async def fnDrive():
        await _fnScanEverything(dictCtx, dictWorkflow)
        _fnWriteScript(sRepo, S_EDITED_SOURCE)
        heldScan = _fheldInstallHeldScan(monkeypatch)
        assert _fdictPoll(dictCtx, dictWorkflow) == {
            "bDependencyScanRunning": True}
        await asyncio.sleep(0)
        bRefused = pipelineServer._fbRefuseWhilePipelineTaskLive(
            dictCtx["pipelineTasks"], S_CONTAINER, sRepo)
        heldScan.listGates[0].set()
        await asyncio.gather(*listTasks)
        return bRefused

    assert asyncio.run(fnDrive()) is False
    assert dictCtx["pipelineTasks"] == {}


# ------------------------------------ a step the first scan never saw


def _fdictWorkflowWithoutItsLastStep(dictFull):
    return dict(dictFull, listSteps=copy.deepcopy(dictFull["listSteps"][:2]))


S_EVERY_STEP = {"fit-model", "make-data", "plot-results"}


def _fdictReloadWithEveryStep(dictCtx, dictFull):
    """Reload the Project file with its new step, as the reload path does.

    The fresh object is annotated from the scan on file, which holds no
    entry for a step it never saw. The steps it did see now read
    "changed", because the list of declared outputs a read is matched
    against has grown; the new step reads nothing at all.
    """
    dictReloaded = copy.deepcopy(dictFull)
    stepDependencyScan.fnReapplyCachedScan(dictCtx, S_CONTAINER, dictReloaded)
    dictCtx["workflows"][S_CONTAINER] = dictReloaded
    return dictReloaded


@pytest.mark.falsification
def testAStepAddedAfterTheFirstScanIsScanned(sRepo, tHarness, monkeypatch):
    """A step the scan has never seen joins the automatic rescan, once.

    An unscanned step makes no dependency claim, so no blocker names
    it: left to the blockers alone, a step added to an open project
    whose script reads another step's output is never scanned.

    Kills: rescanning only the steps a blocker reports as changed.
    """
    clock, listTasks = tHarness
    dictFull = _fdictWorkflow(sRepo)
    dictWorkflow = _fdictWorkflowWithoutItsLastStep(dictFull)
    dictCtx = _fdictContext(dictWorkflow)
    iSpacing = stepDependencyScan.I_SECONDS_BETWEEN_AUTOMATIC_SCANS

    async def fnDrive():
        await _fnScanEverything(dictCtx, dictWorkflow)
        dictReloaded = _fdictReloadWithEveryStep(dictCtx, dictFull)
        assert "dictDependencyScan" not in dictReloaded["listSteps"][2]
        assert _fdictPlotEntry(_flistBlockers(dictReloaded)) is None
        heldScan = _fheldInstallHeldScan(monkeypatch)
        assert _fdictPoll(dictCtx, dictReloaded) == {
            "bDependencyScanRunning": True}
        await asyncio.sleep(0)
        assert heldScan.listScopes == [S_EVERY_STEP]
        heldScan.listGates[0].set()
        await asyncio.gather(*listTasks)
        # Every step is annotated now, so nothing is left to start.
        for _ in range(3):
            clock.fSeconds += iSpacing + 10
            assert _fdictPoll(dictCtx, dictReloaded) == {
                "bDependencyScanRunning": False}
        return dictReloaded

    dictReloaded = asyncio.run(fnDrive())
    assert len(listTasks) == 1
    assert dictReloaded["listSteps"][2]["dictDependencyScan"][
        "sState"] == "scanned"
    assert _fdictPlotEntry(_flistBlockers(dictReloaded))[
        "sCriterion"] == "dependency-unreconciled"
    assert set(_fdictCachedScan(dictCtx, dictReloaded)) == S_EVERY_STEP


def testAnUnscannedStepWaitsForAFirstScanToLand(sRepo, tHarness):
    """With no scan of the Project file on record, a poll starts none."""
    clock, listTasks = tHarness
    dictWorkflow = _fdictWorkflow(sRepo)
    dictCtx = _fdictContext(dictWorkflow)

    async def fnDrive():
        for _ in range(3):
            assert _fdictPoll(dictCtx, dictWorkflow) == {
                "bDependencyScanRunning": False}
            clock.fSeconds += (
                stepDependencyScan.I_SECONDS_BETWEEN_AUTOMATIC_SCANS + 10)

    asyncio.run(fnDrive())
    assert listTasks == []


def testANewStepWhoseScanDiesIsRecordedFailedAndNotRetried(
    sRepo, tHarness, monkeypatch,
):
    """A scan that dies still annotates the step, so the poll cannot loop."""
    clock, listTasks = tHarness
    dictFull = _fdictWorkflow(sRepo)
    dictWorkflow = _fdictWorkflowWithoutItsLastStep(dictFull)
    dictCtx = _fdictContext(dictWorkflow)
    listScopes = []

    async def fdictScanThatDies(
        dictCtxGiven, sContainerId, dictWorkflowGiven, setStepIds=None,
    ):
        listScopes.append(setStepIds)
        raise RuntimeError("the read was cut off")

    async def fnDrive():
        await _fnScanEverything(dictCtx, dictWorkflow)
        dictReloaded = _fdictReloadWithEveryStep(dictCtx, dictFull)
        monkeypatch.setattr(
            stepDependencyScan, "fdictScanWorkflowDependencies",
            fdictScanThatDies)
        for _ in range(4):
            _fdictPoll(dictCtx, dictReloaded)
            await asyncio.gather(*listTasks)
            clock.fSeconds += (
                stepDependencyScan.I_SECONDS_BETWEEN_AUTOMATIC_SCANS + 10)
        return dictReloaded

    dictReloaded = asyncio.run(fnDrive())
    assert listScopes == [S_EVERY_STEP]
    assert dictReloaded["listSteps"][2]["dictDependencyScan"] == {
        "sState": "failed", "listFindings": [],
        "sError": "the read was cut off"}
    assert _fsPlotCause(dictReloaded) == "scan-failed"


# ------------------------------------- a token no eviction can reissue


@pytest.mark.falsification
def testASweptFlightRecordNeverLendsItsTokenToALaterScan(
    sRepo, tHarness, monkeypatch,
):
    """A scan that outlives a cache sweep cannot pass for the next one.

    The flight records are swept with every other per-container cache.
    Numbered per record, the first flight after a sweep carries the
    token of the scan the sweep outlived, and that scan's late result
    then lands and clears the new scan's running flag.

    Kills: numbering flights from a counter the cache sweep resets.
    """
    clock, listTasks = tHarness
    dictOld = _fdictWorkflow(sRepo)
    dictCtx = _fdictContext(dictOld)
    dictOutlived = {"plot-results": {
        "sState": "failed", "listFindings": [],
        "sError": "from the scan the sweep outlived"}}

    async def fnDrive():
        heldScan = _fheldInstallHeldScan(monkeypatch)
        heldScan.dictCannedByCall[0] = dictOutlived
        taskOld = asyncio.ensure_future(
            _fnScanEverything(dictCtx, dictOld))
        await asyncio.sleep(0)
        # One listing without this container evicts every cache keyed
        # by it, the flight record among them, mid-scan.
        fileStatusManager._fsetSweepPlainDicts(dictCtx, set())
        assert S_CONTAINER not in dictCtx[
            stepDependencyScan.S_SCAN_FLIGHTS_KEY]
        # The reconnect: a fresh workflow object and a fresh scan.
        dictNew = _fdictWorkflow(sRepo)
        dictCtx["workflows"][S_CONTAINER] = dictNew
        taskNew = asyncio.ensure_future(
            _fnScanEverything(dictCtx, dictNew))
        await asyncio.sleep(0)
        heldScan.listGates[0].set()
        await taskOld
        assert stepDependencyScan.fbScanIsRunning(
            dictCtx, S_CONTAINER, dictNew) is True
        assert "dictDependencyScan" not in dictNew["listSteps"][2]
        assert _fdictCachedScan(dictCtx, dictNew) is None
        heldScan.listGates[1].set()
        await taskNew
        return dictNew

    dictNew = asyncio.run(fnDrive())
    assert dictNew["listSteps"][2]["dictDependencyScan"][
        "sState"] == "scanned"
    assert stepDependencyScan.fbScanIsRunning(
        dictCtx, S_CONTAINER, dictNew) is False

