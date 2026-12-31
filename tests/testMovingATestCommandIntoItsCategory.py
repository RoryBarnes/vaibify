"""A test that runs outside the categories can be moved into its own.

A step's hand-added test command lives in ``saTestCommands``, outside
the three categories, and answers none of them: the Level 1 gate does
not attribute a command to a category by its file's name. So a step
whose only test is, say, ``tests/test_integrity.py`` run by hand read
"No tests" for Integrity beside a passing integrity test, and the only
remedy on the dashboard was to generate a second one (researcher's
project, 2026-12-27).

The hub now OFFERS the move, and the move is an explicit act: a route
that takes the command the step already holds, verbatim, and declares
it the category's test. It accepts no new command text, because test
commands are stored and run later.

Driven over HTTP through the real routes and carrier, with a container
double whose id and name differ, and an interactive step first so the
computing step's label is not its index.
"""

import copy
import json
import logging

import pytest

from tests import testAgentLaneEnforcement as agentLaneModule
from tests.testAgentUpdateStepAllowlist import (
    ClockedDockerDouble,
    S_CONTAINER_ID,
    ftBuildLanes,
)
from vaibify.gui import (
    testCategoryAnswers,
    testCommandCoverage,
    workflowManager,
)
from vaibify.gui.routes import pipelineRoutes
from vaibify.reproducibility import levelGates

I_COMPUTING_STEP = 1
S_HAND_COMMAND = "pytest tests/test_integrity.py"
S_OTHER_COMMAND = "pytest tests/test_by_hand.py"
S_MOVE_URL = (
    f"/api/steps/{S_CONTAINER_ID}/{I_COMPUTING_STEP}/move-test-command")


def _fdictStepWithHandAddedTests(listCommands=(S_HAND_COMMAND,
                                               S_OTHER_COMMAND)):
    return {
        "sName": "Fit Model", "sDirectory": "fitModel",
        "bRunEnabled": True, "bInteractive": False, "bNoInputData": True,
        "saDataCommands": ["python fit.py"],
        "saOutputDataFiles": ["fit.json"],
        "saTestCommands": list(listCommands),
        "saPlotCommands": [], "saPlotFiles": [],
        "dictTests": {
            "dictIntegrity": {"saCommands": [], "sFilePath": ""},
            "dictQualitative": {"saCommands": [], "sFilePath": ""},
            "dictQuantitative": {"saCommands": [], "sFilePath": ""},
        },
        "dictVerification": {"sUnitTest": "untested", "sUser": "untested"},
    }


def _fdictWorkflowWithHandAddedTests():
    dictWorkflow = copy.deepcopy(agentLaneModule.DICT_WORKFLOW)
    dictWorkflow["listSteps"] = [
        {
            "sName": "Pick Events", "sDirectory": "pickEvents",
            "bRunEnabled": True, "bInteractive": True, "bNoInputData": True,
            "saDataCommands": [], "saOutputDataFiles": ["picked.json"],
            "saTestCommands": [], "saPlotCommands": [], "saPlotFiles": [],
            "dictVerification": {"sUnitTest": "untested", "sUser": "untested"},
        },
        _fdictStepWithHandAddedTests(),
    ]
    return dictWorkflow


class HandAddedTestsDockerDouble(ClockedDockerDouble):
    """A container whose computing step runs tests outside the categories."""

    dictWorkflow = _fdictWorkflowWithHandAddedTests()

    def fbaFetchFile(self, sContainerId, sPath, iMaxBytes=None, sLane=None):
        if sPath not in self._dictFiles and sPath.endswith(".json"):
            return json.dumps(self.dictWorkflow).encode("utf-8")
        return super().fbaFetchFile(sContainerId, sPath, iMaxBytes, sLane)


@pytest.fixture
def tLanes():
    return ftBuildLanes(HandAddedTestsDockerDouble)


def _fdictStoredStep(clientBrowser):
    responseHttp = clientBrowser.get(
        f"/api/steps/{S_CONTAINER_ID}/{I_COMPUTING_STEP}")
    assert responseHttp.status_code == 200, responseHttp.text
    return responseHttp.json()


def _fresponseMove(client, sCommand=S_HAND_COMMAND, sCategory="integrity"):
    return client.post(
        S_MOVE_URL, json={"sCategory": sCategory, "sCommand": sCommand})


# ------------------------------------------------------------ the offer


@pytest.mark.falsification
@pytest.mark.parametrize("listCommands,tExpected", [
    ([S_HAND_COMMAND], (S_HAND_COMMAND, "tests/test_integrity.py")),
    (["python3 -m pytest tests/test_integrity_fitModel.py"],
     ("python3 -m pytest tests/test_integrity_fitModel.py",
      "tests/test_integrity_fitModel.py")),
    ([S_OTHER_COMMAND], ("", "")),
    (["pytest tests/test_integrity.py tests/test_by_hand.py"], ("", "")),
    (["pytest test_integrity.py"], ("", "")),
    (["pytest ../other/tests/test_integrity.py"], ("", "")),
    (["bash runTests.sh tests/test_integrity.py"], ("", "")),
    (["pytest tests/test_integrity*.py"], ("", "")),
    (["pytest tests/"], ("", "")),
])
def testTheHubOffersOnlyACommandWhoseOneFileIsNamedForTheCategory(
    listCommands, tExpected,
):
    """One file, in the step's tests folder, named ``test_<category>``.

    A command read word for word as plain pytest, naming that one file.
    A file named for nothing, two files, a file elsewhere, a script, a
    shell expansion and a whole directory are offered to no category.

    Kills: offering a command whose test file is not named for the
    category.
    """
    dictStep = _fdictStepWithHandAddedTests(listCommands)
    assert testCommandCoverage.ftMovableCommandOfCategory(
        dictStep, "integrity") == tExpected
    assert testCommandCoverage.ftMovableCommandOfCategory(
        dictStep, "quantitative") == ("", "")


def testACategoryThatHasCommandsIsOfferedNothing():
    dictStep = _fdictStepWithHandAddedTests()
    dictStep["dictTests"]["dictIntegrity"]["saCommands"] = [
        "python3 -m pytest tests/test_integrity_fitModel.py"]
    assert testCommandCoverage.ftMovableCommandOfCategory(
        dictStep, "integrity") == ("", "")


def testTheOfferRidesTheAnswerAndTheBlockersSentence():
    """The page is told what can be moved, and so is whoever reads the hint."""
    dictStep = _fdictStepWithHandAddedTests()
    dictCategories = testCategoryAnswers.fdictDescribeStepAnswers(
        dictStep)["dictCategories"]
    assert dictCategories["integrity"]["sMovableCommand"] == S_HAND_COMMAND
    assert dictCategories["integrity"]["sMovableFile"] == (
        "tests/test_integrity.py")
    assert "sMovableCommand" not in dictCategories["qualitative"]
    dictStep["dictVerification"] = {"sUnitTest": "passed", "sUser": "passed"}
    listBlockers = levelGates.flistLevel1Blockers(
        {"listSteps": [dictStep]}, {}, "/repo")
    assert listBlockers[0]["sCriterion"] == "test-category-unanswered"
    assert (
        "tests/test_integrity.py runs outside the test categories: move "
        "it into integrity") in listBlockers[0]["sRemediationHint"]


# ------------------------------------------------------------- the move


def testTheMoveDeclaresTheTestTheStepAlreadyRuns(tLanes):
    """The command joins its category; nothing else about the step moves."""
    clientBrowser, _clientAgent, _app = tLanes
    responseHttp = _fresponseMove(clientBrowser)
    assert responseHttp.status_code == 200, responseHttp.text
    dictStep = _fdictStoredStep(clientBrowser)
    assert dictStep["dictTests"]["dictIntegrity"] == {
        "saCommands": [S_HAND_COMMAND],
        "sFilePath": "fitModel/tests/test_integrity.py"}
    assert dictStep["saTestCommands"] == [S_HAND_COMMAND, S_OTHER_COMMAND]
    assert dictStep["dictVerification"]["sIntegrity"] == "untested"
    assert workflowManager.fdictResolveTestCommandGroups(dictStep) == {
        "dictIntegrity": [S_HAND_COMMAND],
        workflowManager.S_LEGACY_TEST_GROUP: [S_OTHER_COMMAND]}
    dictAnswer = responseHttp.json()["dictTestAnswers"]["dictCategories"]
    assert dictAnswer["integrity"]["sAnswer"] == "tested"
    assert "sMovableCommand" not in dictAnswer["integrity"]
    assert responseHttp.json()["dictStep"]["dictTests"] == dictStep[
        "dictTests"]


@pytest.mark.falsification
def testACommandTheStepDoesNotHoldIsRefused(tLanes):
    """The route takes no new command text, from either lane.

    Test commands are stored and run later, so a route that accepted
    the text it was sent would let its caller plant a command. Only the
    command the hub itself offers for the category is moved.

    Kills: moving whatever command text the request carries.
    """
    clientBrowser, clientAgent, _app = tLanes
    for client in (clientBrowser, clientAgent):
        for sCommand in (
                S_HAND_COMMAND + " ; touch /tmp/planted",
                "pytest tests/test_integrity_other.py",
                S_OTHER_COMMAND):
            responseHttp = _fresponseMove(client, sCommand)
            assert responseHttp.status_code == 409, (
                sCommand, responseHttp.text)
    assert _fresponseMove(
        clientBrowser, S_HAND_COMMAND, "qualitative").status_code == 409
    dictStep = _fdictStoredStep(clientBrowser)
    assert dictStep["dictTests"]["dictIntegrity"]["saCommands"] == []
    assert dictStep["saTestCommands"] == [S_HAND_COMMAND, S_OTHER_COMMAND]


def testTheAgentLaneMayMakeTheMove(tLanes):
    """Agent-safe: it writes no command text and excuses nothing."""
    clientBrowser, clientAgent, _app = tLanes
    responseHttp = _fresponseMove(clientAgent)
    assert responseHttp.status_code == 200, responseHttp.text
    assert _fdictStoredStep(clientBrowser)["dictTests"]["dictIntegrity"][
        "saCommands"] == [S_HAND_COMMAND]


# ---------------------------------------- the marker is applied, not refused


def testAMarkerPassForAnUnansweredCategoryIsAppliedWithoutAWarning(caplog):
    """The poll no longer refuses the marker every five seconds.

    The category's test file ran and passed, by the command outside the
    categories. Its field was once derived to ``unnecessary``, which
    the poll would not overwrite, and it logged a warning on every
    poll. The field of a category with no answer is ``untested`` now,
    so the marker's pass is simply applied, before the move and after.
    """
    dictStep = _fdictStepWithHandAddedTests()
    dictStep["dictVerification"].update(
        {"sIntegrity": "unnecessary", "sUnitTest": "passed"})
    workflowManager.fbDeriveUnnecessaryVerification({"listSteps": [dictStep]})
    assert dictStep["dictVerification"]["sIntegrity"] == "untested"
    with caplog.at_level(logging.WARNING, logger="vaibify"):
        assert pipelineRoutes._fbApplyCategoryState(
            dictStep["dictVerification"], "sIntegrity", "passed") is True
    assert dictStep["dictVerification"]["sIntegrity"] == "passed"
    assert [recordLog for recordLog in caplog.records
            if "Marker reports" in recordLog.getMessage()] == []


# --------------------------- the offer says everything the command does


@pytest.mark.falsification
@pytest.mark.parametrize("sCommand", [
    "LD_PRELOAD=/tmp/hook.so pytest tests/test_integrity.py",
    "PYTHONPATH=/tmp/shadow pytest tests/test_integrity.py",
    "/tmp/elsewhere/pytest tests/test_integrity.py",
    "pytest tests/test_integrity.py --basetemp=/workspace/project/data",
    "pytest tests/test_integrity.py --junitxml=/workspace/project/fit.json",
    "pytest tests/test_integrity.py -W error::shadowpackage.hook.Warn",
    "pytest -q tests/test_integrity.py",
    "pytest link/../tests/test_integrity.py",
    "pytest tests/test_integrity.py::test_always_true",
    'pytest "tests/test_integrity x.py"',
    "pytest tests/test_integrity.py\n",
    "pytest  tests/test_integrity.py",
])
def testACommandThatDoesMoreThanRunTheOneFileIsNotOffered(sCommand):
    """The menu shows a file name, so the command runs that file and no more.

    An environment assignment, another program path, an option, a node
    id and a path that leaves the folder were each offered under the
    file's name alone, by a reader that accepted any command it could
    parse.

    Kills: offering a command that merely contains a plain run of the
    file.
    """
    dictStep = _fdictStepWithHandAddedTests([sCommand])
    assert testCommandCoverage.ftMovableCommandOfCategory(
        dictStep, "integrity") == ("", "")


@pytest.mark.parametrize("sCommand", [
    "pytest tests/test_integrity.py",
    "python -m pytest tests/test_integrity.py",
    "python3 -m pytest ./tests/test_integrity.py",
])
def testEachPlainSpellingOfARunOfTheOneFileIsOffered(sCommand):
    dictStep = _fdictStepWithHandAddedTests([sCommand])
    assert testCommandCoverage.ftMovableCommandOfCategory(
        dictStep, "integrity") == (sCommand, "tests/test_integrity.py")


@pytest.mark.falsification
def testACategoryThatStatesAReasonIsOfferedNoMove(tLanes):
    """The move never replaces a stated reason.

    The dashboard offers a move only for a category with no answer,
    and the route once accepted one for a category holding the
    researcher's reason, which the agent lane could send.

    Kills: offering a move into a category that states a reason.
    """
    clientBrowser, clientAgent, _app = tLanes
    sReason = "The fit writes no file whose structure could change."
    responseHttp = clientBrowser.post(
        f"/api/steps/{S_CONTAINER_ID}/{I_COMPUTING_STEP}"
        "/test-category-not-applicable",
        json={"sCategory": "integrity", "sReason": sReason})
    assert responseHttp.status_code == 200, responseHttp.text
    dictStep = _fdictStoredStep(clientBrowser)
    assert testCommandCoverage.ftMovableCommandOfCategory(
        dictStep, "integrity") == ("", "")
    assert _fresponseMove(clientAgent).status_code == 409
    dictCategory = _fdictStoredStep(
        clientBrowser)["dictTests"]["dictIntegrity"]
    assert dictCategory["sNotApplicableReason"] == sReason
    assert dictCategory["saCommands"] == []


def testAMoveSentForAWorkflowThatMovedIsRefused(tLanes):
    """The move carries the fingerprint the caller read, as the others do."""
    clientBrowser, clientAgent, _app = tLanes
    sFingerprintRead = clientBrowser.put(
        f"/api/steps/{S_CONTAINER_ID}/{I_COMPUTING_STEP}",
        json={"sDescription": "read"}).json()["sWorkflowFingerprint"]
    assert clientAgent.put(
        f"/api/steps/{S_CONTAINER_ID}/{I_COMPUTING_STEP}",
        json={"sDescription": "changed since"}).status_code == 200
    responseHttp = clientBrowser.post(S_MOVE_URL, json={
        "sCategory": "integrity", "sCommand": S_HAND_COMMAND,
        "sBaseFingerprint": sFingerprintRead})
    assert responseHttp.status_code == 409, responseHttp.text
    assert _fdictStoredStep(
        clientBrowser)["dictTests"]["dictIntegrity"]["saCommands"] == []
