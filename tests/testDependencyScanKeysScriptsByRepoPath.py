"""The scan files a script under the path the gate hashes it by.

A scan is current only while each script it read still holds the bytes
it recorded, and the Level 1 gate decides that by hashing the script
again under the key the scan filed it by. Three things have to agree for
that comparison to mean anything, and each failed alone:

* the key is the script's path inside the PROJECT REPOSITORY. A command
  that names its script by absolute path was keyed relative to the
  directory the repository sits in, so the gate hashed a path that does
  not exist, read "changed" for good, and the poll rescanned it forever;
* the poll hashes every script the scan recorded. Its one snapshot
  sampled only the Python scripts of the data and plot commands, so any
  other script the scan read was never hashed and read "could not be
  read" for good;
* a script outside the project repository is not scanned, and says so.
  Nothing rooted on the repository can hash it, so "scan again" was a
  remedy that could not work.

The repository here is a real directory that is not the workspace root,
the scanner reads its real files, and the gate judges them twice: live,
and through the poll's real one-exec snapshot program. The container
layout, whose root this machine lacks, is checked for the key alone.
"""

import asyncio

import pytest

from tests.snapshotProgramHarness import LocalSnapshotConnection
from tests.testDependencyReconciliationGatesLevelOne import (
    S_PLOT_SCRIPT,
    S_PLOT_SOURCE,
    _ScriptServingDocker,
    _fdictPlotEntry,
    _fdictWorkflow,
    _fsSha256,
)
from vaibify.gui import stepDependencyScan
from vaibify.gui.routes import pipelineRoutes
from vaibify.reproducibility import levelGates
from vaibify.reproducibility.repoFiles import HostRepoFiles, SnapshotRepoFiles


S_CONTAINER = "container-id-not-a-name"
S_CLEAN_SOURCE = "print('reads nothing from another step')\n"
S_OUTSIDE_SCRIPT = "../../outsideTools/plot.py"
S_OUTSIDE_REASON = (
    S_OUTSIDE_SCRIPT + " is outside the project repository, so vaibify "
    "cannot scan it")


class _RecordingDiskDocker:
    """Serves real files, and remembers which paths it was asked for."""

    def __init__(self):
        self.listFetched = []

    def fbaFetchFile(self, sContainerId, sPath, iMaxBytes=None):
        self.listFetched.append(sPath)
        with open(sPath, "rb") as fileIn:
            return fileIn.read()


@pytest.fixture
def sRepo(tmp_path):
    pathRepo = tmp_path / "workspaceRoot" / "projectRepo"
    (pathRepo / "PlotResults").mkdir(parents=True)
    (pathRepo / S_PLOT_SCRIPT).write_text(S_PLOT_SOURCE)
    pathOutside = tmp_path / "workspaceRoot" / "outsideTools"
    pathOutside.mkdir()
    (pathOutside / "plot.py").write_text(S_PLOT_SOURCE)
    return str(pathRepo)


def _fdictWorkflowRunning(sRepo, sPlotCommand):
    dictWorkflow = _fdictWorkflow(sRepo)
    dictWorkflow["listSteps"][2]["saDataCommands"] = [sPlotCommand]
    return dictWorkflow


def _fdictContext(dictWorkflow, connectionDocker=None):
    return {"docker": connectionDocker or _RecordingDiskDocker(),
            "sourceCodeDeps": {}, "workflows": {S_CONTAINER: dictWorkflow}}


def _fnScan(dictCtx, dictWorkflow):
    asyncio.run(stepDependencyScan.fnScanAndStoreUnlessSuperseded(
        dictCtx, S_CONTAINER, dictWorkflow))


def _fdictPlotScan(dictWorkflow):
    return dictWorkflow["listSteps"][2]["dictDependencyScan"]


def _ffilesPollSnapshot(dictWorkflow, sRepo):
    """Fetch what the poll fetches: its own hash list, the real program."""
    return SnapshotRepoFiles.ffilesFetch(
        LocalSnapshotConnection(), S_CONTAINER, sRepo,
        listScriptRelPaths=levelGates._flistAllStepScriptPaths(dictWorkflow),
        listHashRelPaths=pipelineRoutes._flistPollHashRelPaths(
            dictWorkflow, sRepo, "", None),
        bHashManifestEntries=True)


def _fiCountAutomaticScans(dictCtx, dictWorkflow, filesRepo, monkeypatch):
    """Poll eight times, each past the spacing; return the scans started."""
    listTasks = []
    listClock = [1000.0]
    monkeypatch.setattr(
        stepDependencyScan, "_ffReadMonotonicSeconds", lambda: listClock[0])
    monkeypatch.setattr(
        stepDependencyScan, "fnKeepTaskReferenced", listTasks.append)

    async def fnDrive():
        for _ in range(8):
            stepDependencyScan.fdictRescanChangedSteps(
                dictCtx, S_CONTAINER, dictWorkflow,
                levelGates.flistLevel1Blockers(dictWorkflow, {}, filesRepo))
            await asyncio.gather(*listTasks)
            listClock[0] += (
                stepDependencyScan.I_SECONDS_BETWEEN_AUTOMATIC_SCANS + 1)

    asyncio.run(fnDrive())
    return len(listTasks)


# ------------------------------------------- the key is the repo path


@pytest.mark.falsification
def testAScriptNamedByAbsolutePathIsKeyedByItsRepoPath(sRepo, monkeypatch):
    """Kills: keying a script relative to the directory the repository is in."""
    dictWorkflow = _fdictWorkflowRunning(
        sRepo, "python " + sRepo + "/" + S_PLOT_SCRIPT)
    dictCtx = _fdictContext(dictWorkflow)
    _fnScan(dictCtx, dictWorkflow)
    sSha256 = _fsSha256(S_PLOT_SOURCE)
    assert _fdictPlotScan(dictWorkflow)["dictScriptSha256"] == {
        S_PLOT_SCRIPT: sSha256}
    dictFinding = _fdictPlotScan(dictWorkflow)["listFindings"][0]
    assert (dictFinding["sScriptPath"], dictFinding["sScriptSha256"]) == (
        S_PLOT_SCRIPT, sSha256)
    filesRepo = HostRepoFiles(sRepo)
    dictEntry = _fdictPlotEntry(
        levelGates.flistLevel1Blockers(dictWorkflow, {}, filesRepo))
    # A current scan with a finding: a verdict, never "not current".
    assert dictEntry["sCriterion"] == "dependency-unreconciled"
    assert dictEntry["listOffendingFiles"] == [S_PLOT_SCRIPT]
    assert _fiCountAutomaticScans(
        dictCtx, dictWorkflow, filesRepo, monkeypatch) == 0
    # The dismissal binds the same key and hash, so it holds.
    dictWorkflow["listSteps"][2]["listDismissedDependencyFindings"] = [{
        sKey: dictFinding[sKey] for sKey in (
            "sScannedPath", "sUpstreamStepId", "sScriptPath",
            "sScriptSha256")}]
    assert levelGates.flistLevel1Blockers(dictWorkflow, {}, filesRepo) == []


def testAContainerScriptIsKeyedUnderItsRepositoryNotTheWorkspace():
    """A repository below the workspace root: the key drops the whole root."""
    sRepo = "/workspace/projectRepo"
    dictWorkflow = _fdictWorkflowRunning(
        sRepo, "python " + sRepo + "/" + S_PLOT_SCRIPT)
    dictCtx = _fdictContext(dictWorkflow, _ScriptServingDocker(
        {sRepo + "/" + S_PLOT_SCRIPT: S_PLOT_SOURCE}))
    _fnScan(dictCtx, dictWorkflow)
    assert _fdictPlotScan(dictWorkflow)["dictScriptSha256"] == {
        S_PLOT_SCRIPT: _fsSha256(S_PLOT_SOURCE)}
    assert _fdictPlotScan(dictWorkflow)["listFindings"][0][
        "sScriptPath"] == S_PLOT_SCRIPT


# --------------------------------- the poll hashes what the scan read


@pytest.mark.falsification
@pytest.mark.parametrize("sShape", ["absolute-path", "shell-script"])
def testThePollHashesEveryScriptTheScanRecorded(sRepo, sShape, monkeypatch):
    """Kills: leaving the scan's own scripts out of the poll's hash list."""
    if sShape == "absolute-path":
        with open(sRepo + "/" + S_PLOT_SCRIPT, "w") as fileOut:
            fileOut.write(S_CLEAN_SOURCE)
        sCommand = "python " + sRepo + "/" + S_PLOT_SCRIPT
        sKey = S_PLOT_SCRIPT
    else:
        with open(sRepo + "/PlotResults/prepare.sh", "w") as fileOut:
            fileOut.write("echo prepared\n")
        sCommand = "bash prepare.sh"
        sKey = "PlotResults/prepare.sh"
    dictWorkflow = _fdictWorkflowRunning(sRepo, sCommand)
    dictCtx = _fdictContext(dictWorkflow)
    _fnScan(dictCtx, dictWorkflow)
    assert sKey in _fdictPlotScan(dictWorkflow)["dictScriptSha256"]
    filesPoll = _ffilesPollSnapshot(dictWorkflow, sRepo)
    assert filesPoll.fdictHashFiles([sKey])[sKey]["sSha256"]
    # A clean, current scan: the poll's own snapshot raises no blocker.
    assert _fdictPlotEntry(
        levelGates.flistLevel1Blockers(dictWorkflow, {}, filesPoll)) is None
    assert _fiCountAutomaticScans(
        dictCtx, dictWorkflow, filesPoll, monkeypatch) == 0


# ---------------------------------- outside the repository, and said so


@pytest.mark.falsification
@pytest.mark.parametrize("sNamedAs", ["relative", "absolute"])
def testAScriptOutsideTheRepositoryIsNotScannedAndSaysSo(
    sRepo, sNamedAs, monkeypatch,
):
    """Kills: reading and keying a script the repository does not hold."""
    sOutsideAbsolute = sRepo.rsplit("/", 1)[0] + "/outsideTools/plot.py"
    sScript = S_OUTSIDE_SCRIPT if sNamedAs == "relative" else sOutsideAbsolute
    dictWorkflow = _fdictWorkflowRunning(sRepo, "python " + sScript)
    connectionDocker = _RecordingDiskDocker()
    dictCtx = _fdictContext(dictWorkflow, connectionDocker)
    _fnScan(dictCtx, dictWorkflow)
    assert all("outsideTools" not in sPath
               for sPath in connectionDocker.listFetched)
    assert _fdictPlotScan(dictWorkflow)["listFindings"] == []
    for filesRepo in (HostRepoFiles(sRepo),
                      _ffilesPollSnapshot(dictWorkflow, sRepo)):
        dictEntry = _fdictPlotEntry(
            levelGates.flistLevel1Blockers(dictWorkflow, {}, filesRepo))
        assert dictEntry["sCriterion"] == "dependency-scan-not-current"
        assert dictEntry["sDependencyCause"] == "outside-repository"
        assert dictEntry["sDependencyReason"] == (
            sScript + " is outside the project repository, so vaibify "
            "cannot scan it")
        assert dictEntry["sRemediationHint"] == (
            "Dependency scan not current: " + dictEntry["sDependencyReason"]
            + ". Move the script into the project repository, or name "
            "one inside it in the step's command.")
        for sImpossible in ("Scan again", "rescan-dependencies"):
            assert sImpossible not in dictEntry["sRemediationHint"]
    assert _fiCountAutomaticScans(
        dictCtx, dictWorkflow, HostRepoFiles(sRepo), monkeypatch) == 0


def testNamingAScriptInsideTheRepositoryClearsTheOutsideState(
    sRepo, monkeypatch,
):
    """The command is part of what a scan read, so fixing it is a change.

    The row offers no scan for a script outside the repository, so the
    state must clear by itself once the command names one inside it.
    """
    dictWorkflow = _fdictWorkflowRunning(sRepo, "python " + S_OUTSIDE_SCRIPT)
    dictCtx = _fdictContext(dictWorkflow)
    _fnScan(dictCtx, dictWorkflow)
    filesRepo = HostRepoFiles(sRepo)
    assert _fdictPlotEntry(levelGates.flistLevel1Blockers(
        dictWorkflow, {}, filesRepo))["sDependencyReason"] == S_OUTSIDE_REASON
    dictWorkflow["listSteps"][2]["saDataCommands"] = ["python plot.py"]
    assert _fdictPlotEntry(levelGates.flistLevel1Blockers(
        dictWorkflow, {}, filesRepo))["sDependencyCause"] == "changed"
    assert _fiCountAutomaticScans(
        dictCtx, dictWorkflow, filesRepo, monkeypatch) == 1
    assert _fdictPlotEntry(levelGates.flistLevel1Blockers(
        dictWorkflow, {}, filesRepo))["sCriterion"] == (
        "dependency-unreconciled")
