"""Each test-run route answers with the marker's verdict on the runs it made.

A test command that exits 0 says nothing about a test file it did not
run, and a category counts every file present. The three routes that
run tests used to write "passed" from the exit status and answer with
it; the dashboard painted that, and the next poll took it back.

Here the real handlers run over the gate-faithful double. The double's
step holds two integrity test files. One carries a pass from an
EARLIER run; the request's command produces a new run that covers only
the other. The command exits 0. The route must answer that the
category is untested -- it cannot vouch for the earlier run, having no
hash verdicts -- and must save the same thing, so that neither the
page nor an agent reading the step afterwards sees a pass.

``testATestFileNoCommandRunsIsNamed`` proves the derivation against
real pytest sessions and the real poll. This proves the three handlers
are wired to it, each one separately.
"""

import contextlib
import json
from unittest.mock import patch

import pytest

from tests.testCarrierMigratedRoutes import (
    S_PUBLISHED_FIGURE_RELPATH,
    S_PUBLISHED_FIGURE_SHA,
    DockerDoubleServingAPublishedWorkflow,
    _fdictPublishedWorkflow,
    _tConnectGatedClient,
)
from tests.testDraftRoutes import (
    S_CONTAINER_ID, S_PROJECT_REPO, S_WORKFLOW_PATH,
)
from vaibify.docker.dockerConnection import ExecResult
from vaibify.gui import testCategoryVerdict

S_EARLIER_FILE = "test_integrity_earlier.py"
S_DECLARED_FILE = "test_integrity_stepA.py"
S_MARKER_LISTING_MARK = 'R = {"markers": {}'
# The step's declared command, and the command save-and-run builds. Not
# the bare word: the marker plugin the routes restore first names it too.
T_TEST_RUN_MARKS = (" && pytest -q", " && python -m pytest ")


def _fdictFileRecord(sRunId):
    return {
        "listNodeIds": ["test_holds"],
        "dictOutcomes": {
            "test_holds": {"sOutcome": "passed", "sRunId": sRunId}},
        "dictCollectionError": None,
    }


def _fdictRun(fTimestamp):
    return {
        "fTimestamp": fTimestamp, "sRunAtUtc": "2026-01-01T00:00:00Z",
        "iExitStatus": 0, "dictOutputHashes": {}, "dictInputHashes": {},
    }


def _fdictMarkerListing(bTestsHaveRun):
    """The container's answer to the marker-and-test-file listing."""
    dictRuns = {"run-earlier": _fdictRun(100.0)}
    dictFiles = {S_EARLIER_FILE: _fdictFileRecord("run-earlier")}
    if bTestsHaveRun:
        dictRuns["run-of-this-request"] = _fdictRun(200.0)
        dictFiles[S_DECLARED_FILE] = _fdictFileRecord("run-of-this-request")
    return {
        "markers": {"A.json": {
            "sDirectory": "A", "sLabel": "A01", "dictRuns": dictRuns,
            "dictTestFiles": dictFiles, "dictLegacyCategories": {},
            "dictUnattributedFailure": None}},
        "testFiles": {"A": {
            "listFiles": [S_EARLIER_FILE, S_DECLARED_FILE],
            "dictMtimes": {S_EARLIER_FILE: 1.0, S_DECLARED_FILE: 1.0},
            "dictHashes": {}}},
        "missingConftest": [], "bTestFilesListed": True,
    }


class DockerDoubleWhoseMarkerGainsARun(DockerDoubleServingAPublishedWorkflow):
    """Serves a marker that gains one run when a pytest command executes."""

    def __init__(self):
        super().__init__()
        self.bTestsHaveRun = False

    def ftResultExecuteCommand(
        self, sContainerId, sCommand, sWorkdir=None, sLane=None
    ):
        tExec = super().ftResultExecuteCommand(
            sContainerId, sCommand, sWorkdir)
        if S_MARKER_LISTING_MARK in sCommand:
            return (0, json.dumps(_fdictMarkerListing(self.bTestsHaveRun)))
        if any(sMark in sCommand for sMark in T_TEST_RUN_MARKS):
            self.bTestsHaveRun = True
        return tExec


@pytest.fixture
def clientOverAMarker():
    """The gated client over the double whose marker gains a run."""
    with patch(
        "vaibify.reproducibility.arxivClient.fdictFetchRemoteHashes",
        return_value={S_PUBLISHED_FIGURE_RELPATH: S_PUBLISHED_FIGURE_SHA},
    ), patch(
        "vaibify.reproducibility.arxivClient.fsResolveLatestVersion",
        return_value="v1",
    ):
        client, connectionDocker = _tConnectGatedClient(
            DockerDoubleWhoseMarkerGainsARun())
        assert connectionDocker.bTestsHaveRun is False
        client.connectionDockerDouble = connectionDocker
        yield client


def _fnAssertTheAnswerIsTheMarkersNotTheExitStatus(responseHttp):
    assert responseHttp.status_code == 200, responseHttp.text
    dictAnswer = responseHttp.json()
    assert dictAnswer["bPassed"] is True, dictAnswer
    dictState = dictAnswer["dictCategoryStates"]["integrity"]
    assert dictState["sState"] == "untested", dictState
    assert dictState["iCurrentTests"] == 1 and dictState["iTotalTests"] == 2
    assert sorted(dictAnswer["dictCategoryStates"]) == ["integrity"]
    assert dictAnswer["sUnitTest"] == "untested"


@pytest.mark.falsification
def testAWholeStepRunAnswersForItsOwnRuns(clientOverAMarker):
    """POST .../run-tests exits 0 and answers untested, not passed.

    Kills: recording a whole-step run from its exit status alone.
    """
    _fnAssertTheAnswerIsTheMarkersNotTheExitStatus(clientOverAMarker.post(
        f"/api/steps/{S_CONTAINER_ID}/0/run-tests"))


@pytest.mark.falsification
def testACategoryRunAnswersForItsOwnRuns(clientOverAMarker):
    """POST .../run-test-category exits 0 and answers untested, not passed.

    Kills: recording a category run from its exit status alone.
    """
    _fnAssertTheAnswerIsTheMarkersNotTheExitStatus(clientOverAMarker.post(
        f"/api/steps/{S_CONTAINER_ID}/0/run-test-category",
        json={"sCategory": "integrity"}))


@pytest.mark.falsification
def testASaveAndRunAnswersForItsOwnRuns(clientOverAMarker):
    """POST .../save-and-run-test exits 0 and answers untested, not passed.

    Kills: recording a saved test's run from its exit status alone.
    """
    _fnAssertTheAnswerIsTheMarkersNotTheExitStatus(clientOverAMarker.post(
        f"/api/steps/{S_CONTAINER_ID}/0/save-and-run-test",
        json={"sFilePath": "A/tests/" + S_DECLARED_FILE,
              "sContent": "def test_holds():\n    assert True\n"}))


def _flistSavedIntegrityAxes(jsonNode, sStepDirectory="a"):
    """Return every (sIntegrity, sUnitTest) saved under the step's state key."""
    listFound = []
    if isinstance(jsonNode, dict):
        dictVerification = (jsonNode.get(sStepDirectory) or {}).get(
            "dictVerification") if isinstance(
                jsonNode.get(sStepDirectory), dict) else None
        if isinstance(dictVerification, dict):
            listFound.append((dictVerification.get("sIntegrity"),
                              dictVerification.get("sUnitTest")))
        for jsonChild in jsonNode.values():
            listFound.extend(_flistSavedIntegrityAxes(jsonChild))
    return listFound


def testWhatTheRouteSavedIsWhatItAnswered(clientOverAMarker):
    """The state the route wrote for the step reads untested too.

    The page is not the only reader: an agent asking for the step's
    readiness after a run reads this, and no poll may ever run.
    """
    clientOverAMarker.post(f"/api/steps/{S_CONTAINER_ID}/0/run-tests")
    dictFiles = clientOverAMarker.connectionDockerDouble._dictFiles
    listSaved = [
        tAxes for sPath, baContent in sorted(dictFiles.items())
        if "/.vaibify/state.json" in sPath
        for tAxes in _flistSavedIntegrityAxes(json.loads(baContent))]
    assert listSaved, sorted(dictFiles)
    assert listSaved[-1] == ("untested", "untested"), listSaved


# ---------------------------- the hub's axes ride on every answer, as saved


class DockerDoubleWhoseStepIsNotYetTested(DockerDoubleWhoseMarkerGainsARun):
    """The same container, with step A's integrity tests never yet passed."""

    def __init__(self, iTestExitCode=0):
        super().__init__()
        self.iTestExitCode = iTestExitCode

    def fbaFetchFile(self, sContainerId, sPath, iMaxBytes=None, sLane=None):
        if sPath != S_WORKFLOW_PATH:
            return super().fbaFetchFile(sContainerId, sPath, iMaxBytes)
        dictWorkflow = _fdictPublishedWorkflow()
        dictWorkflow["listSteps"][0]["dictVerification"].update(
            sUnitTest="untested", sIntegrity="untested")
        return json.dumps(dictWorkflow).encode("utf-8")

    def ftRunInContainerStreamed(self, sContainerId, sCommand, **dictKeywords):
        tExecResult = super().ftRunInContainerStreamed(
            sContainerId, sCommand, **dictKeywords)
        if any(sMark in sCommand for sMark in T_TEST_RUN_MARKS):
            return ExecResult(
                iExitCode=self.iTestExitCode, sStdout=tExecResult.sStdout,
                sStderr=tExecResult.sStderr)
        return tExecResult


@contextlib.contextmanager
def _contextClientOver(connectionDocker):
    """Yield the gated client over one double, the arXiv client stubbed."""
    with patch(
        "vaibify.reproducibility.arxivClient.fdictFetchRemoteHashes",
        return_value={S_PUBLISHED_FIGURE_RELPATH: S_PUBLISHED_FIGURE_SHA},
    ), patch(
        "vaibify.reproducibility.arxivClient.fsResolveLatestVersion",
        return_value="v1",
    ):
        client, _connection = _tConnectGatedClient(connectionDocker)
        client.connectionDockerDouble = connectionDocker
        yield client


def _fdictSavedAxes(client):
    """Return step A's test axes from the state file the route wrote."""
    dictFiles = client.connectionDockerDouble._dictFiles
    listSaved = [
        dictState["dictWorkflowState"][sKey]["dictStepState"]["a"][
            "dictVerification"]
        for sPath, baContent in sorted(dictFiles.items())
        if "/.vaibify/state.json" in sPath
        for dictState in [json.loads(baContent)]
        for sKey in dictState["dictWorkflowState"]
        if "a" in dictState["dictWorkflowState"][sKey]["dictStepState"]]
    assert listSaved, sorted(dictFiles)
    return {sKey: listSaved[-1][sKey]
            for sKey in testCategoryVerdict.T_TEST_AXIS_KEYS}


S_UNCATEGORIZED_TEST = {
    "sFilePath": "A/tests/testOne.py",
    "sContent": "def testOne():\n    assert True\n"}


@pytest.mark.falsification
def testASavedTestInNoCategoryNeverWritesAPassFromItsExitStatus():
    """The command exits 0; the step's unit tests are still not passed.

    The saved file's name puts it in no test category, so the marker
    gives no verdict for it and the exit status is all there is. That
    proves nothing about the step's integrity tests, which have never
    passed. The aggregate must stay what the category axes fold to,
    the answer must say that no marker verdict exists, and what was
    saved must be what was answered.

    Kills: leaving the passing aggregate an exit status wrote in place
    when the marker gave no verdict for the saved test.
    """
    with _contextClientOver(DockerDoubleWhoseStepIsNotYetTested()) as client:
        responseHttp = client.post(
            f"/api/steps/{S_CONTAINER_ID}/0/save-and-run-test",
            json=S_UNCATEGORIZED_TEST)
        assert responseHttp.status_code == 200, responseHttp.text
        dictAnswer = responseHttp.json()
        assert dictAnswer["bPassed"] is True, dictAnswer
        assert dictAnswer["dictCategoryStates"] == {}
        assert dictAnswer["sUnitTest"] == "untested"
        assert dictAnswer["sNoMarkerVerdict"] == (
            testCategoryVerdict.S_NO_MARKER_VERDICT)
        assert dictAnswer["dictTestAxes"] == _fdictSavedAxes(client) == {
            "sUnitTest": "untested", "sIntegrity": "untested",
            "sQualitative": "passed", "sQuantitative": "passed"}


def testASavedTestThatFailsStillRecordsTheFailure():
    """An exit status proves a failure; only a pass needs the marker."""
    with _contextClientOver(
            DockerDoubleWhoseStepIsNotYetTested(iTestExitCode=1)) as client:
        dictAnswer = client.post(
            f"/api/steps/{S_CONTAINER_ID}/0/save-and-run-test",
            json=S_UNCATEGORIZED_TEST).json()
        assert dictAnswer["bPassed"] is False, dictAnswer
        assert dictAnswer["sUnitTest"] == "failed"
        assert "sNoMarkerVerdict" not in dictAnswer
        assert _fdictSavedAxes(client)["sUnitTest"] == "failed"


def testASavedTestTheMarkerSpeaksForCarriesNoSuchNote(clientOverAMarker):
    """Where the marker gave a verdict, nothing is said about a missing one."""
    dictAnswer = clientOverAMarker.post(
        f"/api/steps/{S_CONTAINER_ID}/0/save-and-run-test",
        json={"sFilePath": "A/tests/" + S_DECLARED_FILE,
              "sContent": "def test_holds():\n    assert True\n"}).json()
    assert "sNoMarkerVerdict" not in dictAnswer
    assert sorted(dictAnswer["dictCategoryStates"]) == ["integrity"]


def _fnRefuseStepAsIntegrityStandards(client):
    """Put text that is not JSON where step A's integrity standards live."""
    from vaibify.gui import standardsFiles
    sStandardsPath = standardsFiles.flistStepStandardsPaths(
        S_PROJECT_REPO + "/A")[0]
    client.connectionDockerDouble._dictFiles[sStandardsPath] = b"{not json"


@pytest.mark.falsification
@pytest.mark.parametrize("sRoute,dictBody", [
    ("run-tests", None),
    ("run-test-category", {"sCategory": "integrity"}),
])
def testACategoryItsStandardsRefuseIsAnsweredAsErrorNeverFailed(
    clientOverAMarker, sRoute, dictBody,
):
    """The hub's word for a refused standards file reaches the caller as given.

    The category's result says only that it did not pass. ``error`` is
    the hub's verdict, and a caller that had to infer the verdict from
    that result could only write ``failed``. The answer carries the
    axes the hub saved, the refused category at ``error`` among them.

    Kills: answering a test run without the test axes the hub saved.
    """
    _fnRefuseStepAsIntegrityStandards(clientOverAMarker)
    responseHttp = clientOverAMarker.post(
        f"/api/steps/{S_CONTAINER_ID}/0/{sRoute}", json=dictBody)
    assert responseHttp.status_code == 200, responseHttp.text
    dictAnswer = responseHttp.json()
    assert dictAnswer["bPassed"] is False, dictAnswer
    assert dictAnswer["dictTestAxes"]["sIntegrity"] == "error"
    assert dictAnswer["dictTestAxes"] == _fdictSavedAxes(clientOverAMarker)


@pytest.mark.parametrize("sRoute,dictBody", [
    ("run-tests", None),
    ("run-test-category", {"sCategory": "integrity"}),
    ("save-and-run-test", {
        "sFilePath": "A/tests/" + S_DECLARED_FILE,
        "sContent": "def test_holds():\n    assert True\n"}),
])
def testEveryAnswerCarriesTheAxesTheHubSaved(
    clientOverAMarker, sRoute, dictBody,
):
    dictAnswer = clientOverAMarker.post(
        f"/api/steps/{S_CONTAINER_ID}/0/{sRoute}", json=dictBody).json()
    assert dictAnswer["dictTestAxes"] == _fdictSavedAxes(clientOverAMarker) == {
        "sUnitTest": "untested", "sIntegrity": "untested",
        "sQualitative": "passed", "sQuantitative": "passed"}
