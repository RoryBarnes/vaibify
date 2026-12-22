"""The poll says, of each step's newest test run, whether the hub started it.

A step's marker records every pytest session over its tests. The
dashboard announced any run the poll named that it had not announced
before as "external", and that included the hub's own: a poll can read
the marker while the hub's run is still going, before any answer has
reached the page. Pressing Replace Tests therefore drew "tests failed
(external run detected)" for a run the dashboard had started itself.

Only the hub knows which runs were its own, so the poll now says so.
Here the hub's run entry points are driven over a real project, with
real pytest sessions writing a real marker that the real poll reads.
Whether a session was the hub's is known from how each test starts it:
through the hub's own run function, or straight from a subprocess as a
terminal would.
"""

import asyncio

import pytest

from tests.perTestMarkerHarness import (
    S_PASS, fdictReadMarker, fiRunPytest, fsBuildProject,
)
from tests.testPerTestMarkerEndToEnd import (
    S_CONTAINER_ID, LocalProjectConnection, _fdictPoll, _fdictPollContext,
    _fdictWorkflowFor,
)
from vaibify.gui import pipelineTestRunner, testCategoryVerdict, workflowManager
from vaibify.gui.determinismEnvironment import S_WORKFLOW_PATH_KEY


@pytest.fixture
def sRepo(tmp_path):
    return fsBuildProject(tmp_path, {
        "test_integrity_x.py": S_PASS, "test_qualitative_x.py": S_PASS,
        "test_quantitative_x.py": S_PASS})


def _fnRunFromATerminal(sRepo, sCategory="integrity"):
    """A pytest session nobody asked the hub for."""
    iExit, sOutput = fiRunPytest(
        sRepo, ["tests/test_%s_x.py" % sCategory], sCategory)
    assert iExit == 0, sOutput


def _fnRunThroughTheHub(sRepo, dictWorkflow, fnDuringTheRun=None):
    """The route worker's own function around a real pytest session."""
    def fnRunTheTests():
        _fnRunFromATerminal(sRepo, "qualitative")
        if fnDuringTheRun is not None:
            fnDuringTheRun()

    testCategoryVerdict.ftRunThenReadCategoryStates(
        LocalProjectConnection(), S_CONTAINER_ID, dictWorkflow,
        dictWorkflow["listSteps"][0], fnRunTheTests)


def _fsNewestRunId(sRepo):
    dictRuns = fdictReadMarker(sRepo)["dictRuns"]
    return max(dictRuns, key=lambda sRunId: dictRuns[sRunId]["fTimestamp"])


def _fdictNewestRunOfPoll(sRepo, dictWorkflow):
    """Poll for real; return the newest-run summary the poll ships."""
    dictAnswer = _fdictPoll(_fdictPollContext(sRepo, dictWorkflow), dictWorkflow)
    dictRun = dictAnswer["dictTestMarkers"]["0"]["dictMarker"]
    assert dictRun["sRunId"] == _fsNewestRunId(sRepo)
    return dictRun


@pytest.mark.falsification
def testARunTheHubStartedIsSaidToBeTheHubs(sRepo):
    """A run made through the hub's run function is the hub's, poll after poll.

    Kills: closing the hub's watch without recording the run ids the
    marker gained under it.
    """
    dictWorkflow = _fdictWorkflowFor(sRepo)
    _fnRunThroughTheHub(sRepo, dictWorkflow)
    assert _fdictNewestRunOfPoll(sRepo, dictWorkflow)["bHubStarted"] is True
    assert _fdictNewestRunOfPoll(sRepo, dictWorkflow)["bHubStarted"] is True


@pytest.mark.falsification
def testARunFromATerminalIsSaidNotToBeTheHubs(sRepo):
    """A session the hub never asked for is not the hub's, and the poll says so.

    Kills: shipping the newest run without the hub's word on who
    started it.
    """
    dictWorkflow = _fdictWorkflowFor(sRepo)
    _fnRunFromATerminal(sRepo)
    assert _fdictNewestRunOfPoll(sRepo, dictWorkflow).get(
        "bHubStarted") is False


@pytest.mark.falsification
def testAPollDuringTheHubsRunAlreadyKnowsItIsTheHubs(sRepo):
    """The marker gains the run before the hub's function returns.

    This is the reported order: the poll read the marker mid-run, and
    the page announced the hub's own run as external.

    Kills: knowing a run as the hub's only once the hub's run function
    has finished.
    """
    dictWorkflow = _fdictWorkflowFor(sRepo)
    listSeenMidRun = []
    _fnRunThroughTheHub(
        sRepo, dictWorkflow, lambda: listSeenMidRun.append(
            _fdictNewestRunOfPoll(sRepo, dictWorkflow)["bHubStarted"]))
    assert listSeenMidRun == [True]


@pytest.mark.falsification
def testATerminalRunAfterTheHubsIsNotTheHubs(sRepo):
    """The watch ends with the hub's run; what comes later is someone else's.

    Kills: leaving the hub's watch open after its run was read, so
    every later run on the step counts as the hub's.
    """
    dictWorkflow = _fdictWorkflowFor(sRepo)
    _fnRunThroughTheHub(sRepo, dictWorkflow)
    _fnRunFromATerminal(sRepo)
    assert _fdictNewestRunOfPoll(sRepo, dictWorkflow)["bHubStarted"] is False


@pytest.mark.falsification
def testAHubRunThatDiesLeavesNoWatchBehind(sRepo):
    """A run function that raises is not followed by a second reading.

    Kills: leaving the watch open when the hub's run raises, so the
    next terminal run on the step counts as the hub's.
    """
    dictWorkflow = _fdictWorkflowFor(sRepo)

    def fnDie():
        raise RuntimeError("the run died")

    with pytest.raises(RuntimeError, match="the run died"):
        testCategoryVerdict.ftRunThenReadCategoryStates(
            LocalProjectConnection(), S_CONTAINER_ID, dictWorkflow,
            dictWorkflow["listSteps"][0], fnDie)
    _fnRunFromATerminal(sRepo)
    assert _fdictNewestRunOfPoll(sRepo, dictWorkflow)["bHubStarted"] is False


@pytest.mark.falsification
def testAPipelinesTestPhaseIsTheHubsToo(sRepo):
    """The pipeline runner's two marker readings bracket a hub run as well.

    Kills: reading the marker before a pipeline's tests without opening
    the hub's watch on it.
    """
    dictWorkflow = _fdictWorkflowFor(sRepo)
    tMarkerReader = pipelineTestRunner._ftMarkerReaderOfRun(
        LocalProjectConnection(), S_CONTAINER_ID,
        dictWorkflow["listSteps"][0], {
            "sRepoRoot": sRepo,
            S_WORKFLOW_PATH_KEY: workflowManager.fsWorkflowLoadedFromPath(
                dictWorkflow)})
    setRunIdsBefore = asyncio.run(
        pipelineTestRunner._fsetRunIdsBeforeTheTests(tMarkerReader))
    _fnRunFromATerminal(sRepo, "quantitative")
    asyncio.run(pipelineTestRunner._fdictVerdictOfTheTests(
        tMarkerReader, setRunIdsBefore, {"dictQuantitative": {"iExitCode": 0}}))
    assert _fdictNewestRunOfPoll(sRepo, dictWorkflow)["bHubStarted"] is True
