"""The rescan answers with each step's verdict, over HTTP, through the real route.

An agent that asks for a rescan reads the answer to decide what is left
to do. A raw count of what the scanner found does not say: a read the
workflow already declares, or one the researcher dismissed, is found
again on every scan and is not work. So the route answers what the
Level 1 gate would -- ``reconciled``, ``unreconciled`` or
``not-current`` -- with how many findings still need declaring or
dismissing, and why a scan is not current.

The scan here is the real scanner over a real directory; only the
container read is replaced, by one that reads those files from disk.
"""

import pytest
from unittest.mock import patch

from tests.testSyncRoutesCoverage import (  # noqa: F401 (fixture)
    S_CONTAINER_ID,
    _fnConnectToContainer,
    clientHttp,
)
from tests.testDependencyReconciliationGatesLevelOne import (
    S_PLOT_SCRIPT,
    S_PLOT_SOURCE,
    _fdictWorkflow,
)
from vaibify.reproducibility.repoFiles import HostRepoFiles


S_SCRIPT_ROUTES = "vaibify.gui.routes.scriptRoutes"
S_SCAN_MODULE = "vaibify.gui.stepDependencyScan"


def _fbaReadScriptFromDisk(connectionDocker, sContainerId, sPath):
    with open(sPath, "rb") as fileIn:
        return fileIn.read()


@pytest.fixture
def tRoute(tmp_path, clientHttp):  # noqa: F811
    sRepo = str(tmp_path / "repo")
    (tmp_path / "repo" / "PlotResults").mkdir(parents=True)
    (tmp_path / "repo" / S_PLOT_SCRIPT).write_text(S_PLOT_SOURCE)
    dictWorkflow = _fdictWorkflow(sRepo)
    _fnConnectToContainer(clientHttp)
    with patch(S_SCRIPT_ROUTES + ".fdictRequireWorkflow",
               return_value=dictWorkflow), \
            patch(S_SCRIPT_ROUTES + ".ffilesForWorkflow",
                  return_value=HostRepoFiles(sRepo)), \
            patch(S_SCAN_MODULE + "._fbaFetchScriptBytes",
                  _fbaReadScriptFromDisk):
        yield clientHttp, dictWorkflow, sRepo


def _fdictRescan(clientHttp):  # noqa: F811
    responseHttp = clientHttp.post(
        f"/api/workflow/{S_CONTAINER_ID}/dependencies/rescan", json={})
    assert responseHttp.status_code == 200, responseHttp.text
    return responseHttp.json()["dictSteps"]


def testEachScannedStepAnswersWithItsVerdict(tRoute):
    clientHttp, dictWorkflow, _ = tRoute
    dictClean = {"sVerdict": "reconciled", "iUnreconciledFindings": 0,
                 "sReason": ""}
    assert _fdictRescan(clientHttp) == {
        "fit-model": dictClean, "make-data": dictClean,
        "plot-results": {"sVerdict": "unreconciled",
                         "iUnreconciledFindings": 1, "sReason": ""}}


@pytest.mark.falsification
def testADeclaredReadIsNotCountedAsWorkLeftToDo(tRoute):
    """Kills: answering with the scanner's raw finding count."""
    clientHttp, dictWorkflow, _ = tRoute
    dictWorkflow["listSteps"][2]["saDataCommands"] = [
        "python plot.py {step:make-data.samples}"]
    dictPlot = _fdictRescan(clientHttp)["plot-results"]
    # The scanner still finds the read; the workflow now declares it.
    assert len(dictWorkflow["listSteps"][2]["dictDependencyScan"][
        "listFindings"]) == 1
    assert dictPlot == {"sVerdict": "reconciled",
                        "iUnreconciledFindings": 0, "sReason": ""}


def testAStepWhoseScanFailedSaysWhy(tRoute):
    clientHttp, dictWorkflow, _ = tRoute

    def fbaRaise(connectionDocker, sContainerId, sPath):
        raise RuntimeError("the read was cut off")

    with patch(S_SCAN_MODULE + "._fbaFetchScriptBytes", fbaRaise):
        dictPlot = _fdictRescan(clientHttp)["plot-results"]
    assert dictPlot == {
        "sVerdict": "not-current", "iUnreconciledFindings": 0,
        "sReason": "the last dependency scan of this step failed "
                   "(the read was cut off)"}
