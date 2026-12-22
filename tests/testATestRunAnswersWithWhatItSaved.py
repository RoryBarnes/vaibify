"""A test-run route tells the page what it saved, so the page need not ask.

Each route that runs a step's tests records the run and saves the step
before it answers. The save moves the workflow: every category's output
is stored in the step, and the output of two runs is rarely the same
text. The answers did not say so. The dashboard kept the fingerprint it
had read before the run, sent the verdict back to the hub with it, and
the hub refused that save as a stale edit -- after every run, with a
toast telling the researcher that the project had changed and their
edit should be re-applied.

Each answer now carries the fingerprint of the workflow as the route
left it. Here the real handlers run over the gate-faithful double, whose
test command prints a different line each time, and the fingerprint in
the answer is checked against the bytes the route wrote to the project
file: the fingerprint is defined as the digest of exactly those bytes.
"""

import hashlib
from unittest.mock import patch

import pytest

from tests.testATestRunAnswersForItsOwnRuns import (
    S_DECLARED_FILE, T_TEST_RUN_MARKS, DockerDoubleWhoseMarkerGainsARun,
)
from tests.testCarrierMigratedRoutes import (
    S_PUBLISHED_FIGURE_RELPATH, S_PUBLISHED_FIGURE_SHA, _tConnectGatedClient,
)
from tests.testDraftRoutes import S_CONTAINER_ID, S_WORKFLOW_PATH


class DockerDoubleWhoseTestsPrintANewLine(DockerDoubleWhoseMarkerGainsARun):
    """The same container; each test command prints a line never seen before."""

    def __init__(self):
        super().__init__()
        self.iTestCommands = 0

    def ftResultExecuteCommand(
        self, sContainerId, sCommand, sWorkdir=None, sLane=None
    ):
        tExec = super().ftResultExecuteCommand(
            sContainerId, sCommand, sWorkdir, sLane)
        if any(sMark in sCommand for sMark in T_TEST_RUN_MARKS):
            self.iTestCommands += 1
            return (0, "1 passed in 0.%02ds" % self.iTestCommands)
        return tExec


@pytest.fixture
def clientWhoseTestsPrint():
    with patch(
        "vaibify.reproducibility.arxivClient.fdictFetchRemoteHashes",
        return_value={S_PUBLISHED_FIGURE_RELPATH: S_PUBLISHED_FIGURE_SHA},
    ), patch(
        "vaibify.reproducibility.arxivClient.fsResolveLatestVersion",
        return_value="v1",
    ):
        client, connectionDocker = _tConnectGatedClient(
            DockerDoubleWhoseTestsPrintANewLine())
        client.connectionDockerDouble = connectionDocker
        yield client


def _fsDigestOfTheSavedProjectFile(client):
    """Return the sha256 of the project file as the hub last wrote it."""
    baSaved = client.connectionDockerDouble._dictFiles[S_WORKFLOW_PATH]
    return hashlib.sha256(baSaved).hexdigest()


def _flistFingerprintsOfTwoRuns(client, fresponsePost):
    """Run twice; each answer's fingerprint must be that run's saved bytes."""
    listFingerprints = []
    for _ in range(2):
        responseHttp = fresponsePost()
        assert responseHttp.status_code == 200, responseHttp.text
        dictAnswer = responseHttp.json()
        assert dictAnswer["sWorkflowFingerprint"] == (
            _fsDigestOfTheSavedProjectFile(client))
        assert "sExactSourceFingerprint" in dictAnswer
        listFingerprints.append(dictAnswer["sWorkflowFingerprint"])
    return listFingerprints


@pytest.mark.falsification
def testAWholeStepRunAnswersWithTheFingerprintItSaved(clientWhoseTestsPrint):
    """POST .../run-tests names the workflow it left behind.

    The second run stores other output in the step, so the workflow
    moves between the two answers: the fingerprint the page held
    before a run is stale after it.

    Kills: answering a whole-step run without the fingerprint of the
    workflow the route saved.
    """
    listFingerprints = _flistFingerprintsOfTwoRuns(
        clientWhoseTestsPrint, lambda: clientWhoseTestsPrint.post(
            f"/api/steps/{S_CONTAINER_ID}/0/run-tests"))
    assert listFingerprints[0] != listFingerprints[1]


@pytest.mark.falsification
def testACategoryRunAnswersWithTheFingerprintItSaved(clientWhoseTestsPrint):
    """POST .../run-test-category names the workflow it left behind.

    Kills: answering a category run without the fingerprint of the
    workflow the route saved.
    """
    listFingerprints = _flistFingerprintsOfTwoRuns(
        clientWhoseTestsPrint, lambda: clientWhoseTestsPrint.post(
            f"/api/steps/{S_CONTAINER_ID}/0/run-test-category",
            json={"sCategory": "integrity"}))
    assert listFingerprints[0] != listFingerprints[1]


@pytest.mark.falsification
def testASaveAndRunAnswersWithTheFingerprintItSaved(clientWhoseTestsPrint):
    """POST .../save-and-run-test names the workflow it left behind.

    Kills: answering a saved test's run without the fingerprint of the
    workflow the route saved.
    """
    _flistFingerprintsOfTwoRuns(
        clientWhoseTestsPrint, lambda: clientWhoseTestsPrint.post(
            f"/api/steps/{S_CONTAINER_ID}/0/save-and-run-test",
            json={"sFilePath": "A/tests/" + S_DECLARED_FILE,
                  "sContent": "def test_holds():\n    assert True\n"}))
