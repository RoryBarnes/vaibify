"""The host's PROOF report scans for undeclared dependencies itself.

A hub keeps each step's dependency scan in its memory. ``vaibify status
--proof`` is another process: it loads the workflow from the container,
where no scan is stored, and a step with no scan makes no claim. The
report therefore said nothing about undeclared dependencies -- it could
read Level 1 where the dashboard read blocked -- and its list of what
it had not evaluated did not mention them.

The report now makes the scan. These tests load a workflow the way the
command does, over real script files on disk, and judge it with the
real gate. The expected verdicts come from the fixture itself: one
script reads another step's declared output through a path the workflow
never declares, and the others read nothing.
"""

from unittest.mock import patch

import pytest

from tests.testDependencyReconciliationGatesLevelOne import (
    S_PLOT_SCRIPT,
    S_PLOT_SOURCE,
    _fdictWorkflow,
)
from vaibify.cli import levelReport
from vaibify.config.mutationAdmission import MutationNotAdmittedError
from vaibify.gui import stepDependencyScan
from vaibify.reproducibility.repoFiles import HostRepoFiles


S_CONTAINER = "container-name-not-an-id"
S_CLEAN_SOURCE = "print('reads nothing from another step')\n"
S_WORKFLOW_PATH = ".vaibify/workflows/project.json"


class _DiskServingDocker:
    """Serves real files, as a container read would."""

    def fbaFetchFile(self, sContainerId, sPath, iMaxBytes=None):
        with open(sPath, "rb") as fileIn:
            return fileIn.read()


class _UnreadableDocker:
    """A container whose every read fails."""

    def fbaFetchFile(self, sContainerId, sPath, iMaxBytes=None):
        raise OSError("the container did not answer")


class _RefusingDocker:
    """A container the control plane declines to read."""

    def fbaFetchFile(self, sContainerId, sPath, iMaxBytes=None):
        raise MutationNotAdmittedError("the admission is stale")


@pytest.fixture
def sRepo(tmp_path):
    pathRepo = tmp_path / "workspaceRoot" / "projectRepo"
    for sDirectory, sScript, sSource in (
            ("FitModel", "fit.py", S_CLEAN_SOURCE),
            ("MakeData", "make.py", S_CLEAN_SOURCE),
            ("PlotResults", "plot.py", S_PLOT_SOURCE)):
        (pathRepo / sDirectory).mkdir(parents=True)
        (pathRepo / sDirectory / sScript).write_text(sSource)
    return str(pathRepo)


def _fdictLoadAsTheCommandDoes(sRepo, connectionDocker):
    """Load through the command's own loader; return the workflow."""
    dictFound = {"sPath": sRepo + "/" + S_WORKFLOW_PATH,
                 "sProjectRepoPath": sRepo}
    with patch("vaibify.gui.workflowManager.flistFindWorkflowsInContainer",
               return_value=[dictFound]), \
         patch("vaibify.gui.workflowManager.fdictLoadWorkflowFromContainer",
               return_value=_fdictWorkflow(sRepo)):
        dictWorkflow, _ = levelReport.ftLoadContainerLevelInputs(
            connectionDocker, S_CONTAINER)
    return dictWorkflow


def _fdictReport(sRepo, connectionDocker):
    return levelReport.fdictBuildLevelReport(
        _fdictLoadAsTheCommandDoes(sRepo, connectionDocker),
        HostRepoFiles(sRepo))


def _fdictScanOfStep(dictReport, iStepIndex):
    return dictReport["listSteps"][iStepIndex]["dictDependencyScan"]


def _fdictBlockerOfStep(dictReport, iStepIndex):
    return next((dictEntry for dictEntry in dictReport["listLevel1Blockers"]
                 if dictEntry["iStepIndex"] == iStepIndex), None)


@pytest.mark.falsification
def testTheReportFindsAnUndeclaredReadWithNoHubToAsk(sRepo):
    """The plot script reads make-data's output; the report says so.

    Kills: loading the workflow without scanning it, which leaves every
    step unclaimed and the report silent.
    """
    dictReport = _fdictReport(sRepo, _DiskServingDocker())
    dictScan = _fdictScanOfStep(dictReport, 2)
    assert dictScan["sState"] == "unreconciled"
    assert [dictFinding["sUpstreamStepId"]
            for dictFinding in dictScan["listFindings"]] == ["make-data"]
    assert dictScan["listFindings"][0]["sScriptPath"] == S_PLOT_SCRIPT
    assert _fdictBlockerOfStep(dictReport, 2)["sCriterion"] == (
        "dependency-unreconciled")
    assert dictReport["iProofLevel"] == 0
    assert [_fdictScanOfStep(dictReport, iStep)["sState"]
            for iStep in (0, 1)] == ["reconciled", "reconciled"]
    assert dictReport["listUnevaluatedCriteria"] == ["script-stale"]


def _fnAssertEveryStepIsNotCurrent(dictReport, sWords):
    for iStep in (0, 1, 2):
        dictScan = _fdictScanOfStep(dictReport, iStep)
        assert dictScan["sState"] == "not-current"
        assert dictScan["sCause"] == "scan-failed"
        assert sWords in dictScan["sReason"]
        assert _fdictBlockerOfStep(dictReport, iStep)["sCriterion"] == (
            "dependency-scan-not-current")
    assert dictReport["iProofLevel"] == 0


def testAnUnreadableContainerLeavesEveryStepNotCurrent(sRepo):
    """Each step's own failed read is recorded by the scanner, with why."""
    _fnAssertEveryStepIsNotCurrent(
        _fdictReport(sRepo, _UnreadableDocker()),
        "the container did not answer")


@pytest.mark.falsification
def testAScanThatDiesIsNeverReportedClean(sRepo, monkeypatch):
    """A scan that raises as a whole leaves every step not current.

    Kills: dropping a scan that died, which leaves every step
    unclaimed and the report with no word about the failure.
    """
    async def fnDie(dictCtx, sContainerId, dictWorkflow, setStepIds=None):
        raise RuntimeError("the scan died")

    monkeypatch.setattr(
        stepDependencyScan, "fdictScanWorkflowDependencies", fnDie)
    _fnAssertEveryStepIsNotCurrent(
        _fdictReport(sRepo, _DiskServingDocker()), "the scan died")


@pytest.mark.falsification
def testARefusedScanStopsTheReportInTheRefusalsWords(sRepo):
    """A control-plane refusal is not recorded as a failed read.

    Kills: recording a refusal as a failed scan and reporting on, so
    every later read of the report answers a refusal conservatively.
    """
    with pytest.raises(MutationNotAdmittedError, match="admission is stale"):
        _fdictLoadAsTheCommandDoes(sRepo, _RefusingDocker())


@pytest.mark.falsification
def testAnUnscannedWorkflowListsTheCriterionAsUnevaluated(sRepo):
    """A workflow that reaches the report unscanned is said to be so.

    Kills: listing only script staleness as unevaluated whatever the
    workflow carries, which lets silence about the scan read as a pass.
    """
    dictReport = levelReport.fdictBuildLevelReport(
        _fdictWorkflow(sRepo), HostRepoFiles(sRepo))
    assert dictReport["listUnevaluatedCriteria"] == [
        "script-stale", "dependency-unreconciled"]
    assert [_fdictScanOfStep(dictReport, iStep)["sState"]
            for iStep in (0, 1, 2)] == ["not-scanned"] * 3
    assert _fdictBlockerOfStep(dictReport, 2) is None


def testThePrintedReportTalliesTheScanAndNamesEachException(sRepo, capsys):
    levelReport.fnPrintLevelReport(_fdictReport(sRepo, _DiskServingDocker()))
    sPrinted = capsys.readouterr().out
    assert ("Undeclared-dependency scan, made now: "
            "2 reconciled, 1 unreconciled") in sPrinted
    assert "A03" in sPrinted
    assert S_PLOT_SCRIPT + ":2 reads ../MakeData/samples.csv" in sPrinted
    assert "(step make-data)" in sPrinted
    assert "Not evaluated by this command: script-stale" in sPrinted
