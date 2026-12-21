"""A scan that is not current says WHY, and never says more than it knows.

A step whose dependency scan no longer describes its scripts reads
"dependency scan not current". Three different things produce that
state, and they are not interchangeable:

* ``changed`` -- a script's bytes are known to differ from the ones the
  scan read, or what the scan matched them against has moved. That is
  evidence a rescan would answer differently.
* ``unreadable`` -- the script could not be hashed now. Nothing was
  compared, so "changed" would be a claim nobody earned.
* ``scan-failed`` -- the last scan of the step raised.

The cause rides on the Level 1 blocker beside the reason, and the remedy
in the blocker's sentence follows it. The gate never says a scan is
running: it cannot know.

Every expected sentence here is written from the specification of the
three causes, never read back out of the code under test. The gate runs
over a REAL host repository; only the hashing call is replaced, with the
two shapes an unreadable file really takes (the adapter raising, and the
adapter answering without a digest).
"""

import pytest

from tests.testDependencyReconciliationGatesLevelOne import (
    S_PLOT_SCRIPT,
    S_PLOT_SOURCE,
    _fdictFinding,
    _fdictPlotEntry,
    _fdictScanned,
    _fdictWorkflow,
    _flistLevel1,
    _fnRecordScan,
    _fsSha256,
)
from vaibify.reproducibility import levelGates
from vaibify.reproducibility.repoFiles import HostRepoFiles


S_SECOND_SCRIPT = "PlotResults/label.py"


@pytest.fixture
def sRepo(tmp_path):
    pathRepo = tmp_path / "repo"
    (pathRepo / "PlotResults").mkdir(parents=True)
    (pathRepo / S_PLOT_SCRIPT).write_text(S_PLOT_SOURCE)
    (pathRepo / S_SECOND_SCRIPT).write_text("print('a label')\n")
    return str(pathRepo)


class _FilesWhoseHashingRaises(HostRepoFiles):
    """A repository whose scripts cannot be hashed at all."""

    def fdictHashFiles(self, listPaths):
        raise OSError("the files could not be read")


class _FilesThatAnswerWithoutADigest(HostRepoFiles):
    """A repository that names the given paths and hashes none of them."""

    def __init__(self, sRepoRoot, setUnanswered):
        super().__init__(sRepoRoot)
        self.setUnanswered = set(setUnanswered)

    def fdictHashFiles(self, listPaths):
        dictHashed = super().fdictHashFiles(listPaths)
        for sPath in self.setUnanswered:
            dictHashed[sPath] = {}
        return dictHashed


def _fdictPlotBlocker(dictWorkflow, filesRepo):
    return _fdictPlotEntry(
        levelGates.flistLevel1Blockers(dictWorkflow, {}, filesRepo))


# ------------------------------------------------- unreadable is unknown


@pytest.mark.falsification
@pytest.mark.parametrize("sShape", ["raises", "no-digest"])
def testAnUnreadableScriptIsNeverCalledChanged(sRepo, sShape):
    """Kills: comparing a hash that was never read as if it were a change."""
    dictWorkflow = _fdictWorkflow(sRepo, _fdictScanned(sRepo))
    filesRepo = (
        _FilesWhoseHashingRaises(sRepo) if sShape == "raises"
        else _FilesThatAnswerWithoutADigest(sRepo, {S_PLOT_SCRIPT}))
    dictEntry = _fdictPlotBlocker(dictWorkflow, filesRepo)
    assert dictEntry["sCriterion"] == "dependency-scan-not-current"
    assert dictEntry["sDependencyState"] == "not-current"
    assert dictEntry["sDependencyCause"] == "unreadable"
    assert dictEntry["sDependencyReason"] == (
        f"vaibify could not read {S_PLOT_SCRIPT} to compare it with the "
        "dependency scan")
    assert "changed" not in dictEntry["sRemediationHint"]
    assert dictEntry["sDependencyReason"] in dictEntry["sRemediationHint"]


def testAKnownChangeOutranksAnUnreadableScript(sRepo):
    """One script proven changed is evidence, whatever else was unread."""
    dictWorkflow = _fdictWorkflow(sRepo)
    dictWorkflow["listSteps"][2]["saPlotCommands"] = ["python label.py"]
    _fnRecordScan(dictWorkflow, {
        "sState": "scanned", "sError": "", "listFindings": [],
        "dictScriptSha256": {
            S_SECOND_SCRIPT: _fsSha256("print('a label')\n"),
            S_PLOT_SCRIPT: _fsSha256("an older script\n")}})
    dictEntry = _fdictPlotBlocker(
        dictWorkflow,
        _FilesThatAnswerWithoutADigest(sRepo, {S_SECOND_SCRIPT}))
    assert dictEntry["sDependencyCause"] == "changed"
    assert dictEntry["sDependencyReason"] == (
        f"{S_PLOT_SCRIPT} changed since the dependency scan")


# ------------------------------------------- each cause is told apart


def testAnEditedScriptIsChanged(sRepo):
    dictWorkflow = _fdictWorkflow(sRepo, _fdictScanned(sRepo))
    with open(sRepo + "/" + S_PLOT_SCRIPT, "a") as fileOut:
        fileOut.write("# a later edit\n")
    dictEntry = _fdictPlotEntry(_flistLevel1(dictWorkflow, sRepo))
    assert dictEntry["sDependencyCause"] == "changed"


def testAMovedUpstreamDeclarationIsChanged(sRepo):
    dictWorkflow = _fdictWorkflow(sRepo, _fdictScanned(sRepo))
    dictWorkflow["listSteps"][1]["saOutputDataFiles"] = ["draws.csv"]
    dictEntry = _fdictPlotEntry(_flistLevel1(dictWorkflow, sRepo))
    assert dictEntry["sDependencyCause"] == "changed"


def testAFailedScanIsScanFailed(sRepo):
    dictWorkflow = _fdictWorkflow(sRepo, {
        "sState": "failed", "sError": "daemon unreachable",
        "listFindings": []})
    dictEntry = _fdictPlotEntry(_flistLevel1(dictWorkflow, sRepo))
    assert dictEntry["sDependencyCause"] == "scan-failed"


def testAnUnreconciledFindingCarriesNoCause(sRepo):
    """A current scan with a finding is a verdict, not an unknown."""
    dictWorkflow = _fdictWorkflow(sRepo, _fdictScanned(sRepo))
    dictEntry = _fdictPlotEntry(_flistLevel1(dictWorkflow, sRepo))
    assert dictEntry["sDependencyState"] == "unreconciled"
    assert dictEntry["sDependencyCause"] == ""


# ------------------------------------------------ the remedy it names


S_COMMAND = "`vaibify do rescan-dependencies`"


def testAChangedScriptsHintNeverClaimsAScanIsRunning(sRepo):
    """The gate cannot know whether the hub is scanning, so it does not say."""
    dictWorkflow = _fdictWorkflow(sRepo, _fdictScanned(sRepo))
    with open(sRepo + "/" + S_PLOT_SCRIPT, "a") as fileOut:
        fileOut.write("# a later edit\n")
    sHint = _fdictPlotEntry(_flistLevel1(dictWorkflow, sRepo))[
        "sRemediationHint"]
    assert sHint == (
        f"Dependency scan not current: {S_PLOT_SCRIPT} changed since the "
        "dependency scan. The dashboard rescans a changed script by "
        f"itself; to scan now, run {S_COMMAND}.")
    for sClaim in ("is scanning", "scanning it", "is checking"):
        assert sClaim not in sHint


def testAFailedScansHintNamesTheRowAndTheCommand(sRepo):
    dictWorkflow = _fdictWorkflow(sRepo, {
        "sState": "failed", "sError": "daemon unreachable",
        "listFindings": []})
    sHint = _fdictPlotEntry(_flistLevel1(dictWorkflow, sRepo))[
        "sRemediationHint"]
    assert sHint == (
        "Dependency scan not current: the last dependency scan of this "
        "step failed (daemon unreachable). Scan again from the step's "
        f"Undeclared dependencies row, or run {S_COMMAND}.")


def testAnUnreconciledFindingIsCalledAnUndeclaredDependency(sRepo):
    dictWorkflow = _fdictWorkflow(sRepo, {
        "sState": "scanned", "sError": "",
        "listFindings": [_fdictFinding(_fsSha256(S_PLOT_SOURCE))]})
    sHint = _fdictPlotEntry(_flistLevel1(dictWorkflow, sRepo))[
        "sRemediationHint"]
    assert sHint == (
        f"Undeclared dependency: {S_PLOT_SCRIPT} reads "
        "../MakeData/samples.csv (make-data's samples.csv). Declare it "
        "with a {step:<id>.<stem>} token or saDependencies, or dismiss "
        "it.")
