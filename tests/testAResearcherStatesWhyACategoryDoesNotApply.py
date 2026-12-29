"""Only the researcher and the test generator say a category does not apply.

A test category of a step that must be tested is answered by tests
that pass or by a stated reason (researcher ruling, 2026-12-27). A
reason lets a step hold Level 1 with no test in that category, so who
may give one is the whole of its worth: the researcher, through a route
of their own, and the test generator, when it finds nothing to check.
The in-container agent may not. It is refused both routes by the action
catalog the server enforces, and the step-update route, which it may
call, keeps the stored reason whatever an update carries.

Driven over HTTP through the real routes and the real carrier, with a
container double whose id and name differ. The workflow puts an
interactive step first, so the computing step is ``A01`` at index 1 and
its label cannot stand in for its index.
"""

import copy
import json
import re

import pytest

from tests import testAgentLaneEnforcement as agentLaneModule
from tests.testAgentUpdateStepAllowlist import (
    ClockedDockerDouble,
    S_CONTAINER_ID,
    ftBuildLanes,
)
from vaibify.gui import actionCatalog, deterministicTestWriter
from vaibify.gui import testCategoryAnswers
from vaibify.gui.routes import testRoutes

I_INTERACTIVE_STEP = 0
I_COMPUTING_STEP = 1
S_INTEGRITY_COMMAND = "python3 -m pytest tests/test_integrity_fitModel.py"
S_REASON = "The outputs are free text with no column names to check."
S_AGENT_REASON = "Nothing here needs testing."
S_DECLARE_URL = (
    f"/api/steps/{S_CONTAINER_ID}/{{iStep}}/test-category-not-applicable")
S_WITHDRAW_URL = S_DECLARE_URL + "/withdraw"


def _fdictWorkflowToAnswer():
    """An interactive step, then a computing step with two empty categories."""
    dictWorkflow = copy.deepcopy(agentLaneModule.DICT_WORKFLOW)
    dictWorkflow["listSteps"] = [
        {
            "sName": "Pick Events", "sDirectory": "pickEvents",
            "bRunEnabled": True, "bInteractive": True, "bNoInputData": True,
            "saDataCommands": [], "saOutputDataFiles": ["picked.json"],
            "saTestCommands": [], "saPlotCommands": [], "saPlotFiles": [],
            "dictVerification": {"sUnitTest": "untested", "sUser": "untested"},
        },
        {
            "sName": "Fit Model", "sDirectory": "fitModel",
            "bRunEnabled": True, "bInteractive": False, "bNoInputData": True,
            "saDataCommands": ["python fit.py"],
            "saOutputDataFiles": ["fit.json"],
            "saTestCommands": [S_INTEGRITY_COMMAND],
            "saPlotCommands": [], "saPlotFiles": [],
            "dictTests": {
                "dictIntegrity": {
                    "saCommands": [S_INTEGRITY_COMMAND],
                    "sFilePath": "fitModel/tests/test_integrity_fitModel.py"},
                "dictQualitative": {"saCommands": [], "sFilePath": ""},
                "dictQuantitative": {"saCommands": [], "sFilePath": ""},
            },
            "dictVerification": {"sUnitTest": "untested", "sUser": "untested"},
        },
    ]
    return dictWorkflow


class AnswerDockerDouble(ClockedDockerDouble):
    """A container whose project holds the workflow above."""

    dictWorkflow = _fdictWorkflowToAnswer()

    def fbaFetchFile(self, sContainerId, sPath, iMaxBytes=None, sLane=None):
        if sPath not in self._dictFiles and sPath.endswith(".json"):
            return json.dumps(self.dictWorkflow).encode("utf-8")
        return super().fbaFetchFile(sContainerId, sPath, iMaxBytes, sLane)


@pytest.fixture
def tLanes():
    return ftBuildLanes(AnswerDockerDouble)


def _fdictStoredStep(clientBrowser, iStep=I_COMPUTING_STEP):
    responseHttp = clientBrowser.get(f"/api/steps/{S_CONTAINER_ID}/{iStep}")
    assert responseHttp.status_code == 200, responseHttp.text
    return responseHttp.json()


def _fresponseDeclare(client, sCategory="qualitative", sReason=S_REASON,
                      iStep=I_COMPUTING_STEP):
    return client.post(
        S_DECLARE_URL.format(iStep=iStep),
        json={"sCategory": sCategory, "sReason": sReason})


def _fresponseWithdraw(client, sCategory="qualitative",
                       iStep=I_COMPUTING_STEP):
    return client.post(
        S_WITHDRAW_URL.format(iStep=iStep), json={"sCategory": sCategory})


# ------------------------------------------------- the researcher's reason


def testTheResearchersReasonIsStoredWithItsAuthorAndTheHubsClock(tLanes):
    """The reason, who gave it and when are saved in the step."""
    clientBrowser, _clientAgent, _app = tLanes
    responseHttp = _fresponseDeclare(clientBrowser)
    assert responseHttp.status_code == 200, responseHttp.text
    dictStep = _fdictStoredStep(clientBrowser)
    dictCategory = dictStep["dictTests"]["dictQualitative"]
    assert dictCategory["sNotApplicableReason"] == S_REASON
    assert dictCategory["sNotApplicableBy"] == "researcher"
    assert re.fullmatch(
        r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2} UTC",
        dictCategory["sNotApplicableRecordedUtc"])
    assert dictCategory["saCommands"] == []
    assert dictStep["dictVerification"]["sQualitative"] == "unnecessary"
    dictAnswer = responseHttp.json()["dictTestAnswers"]["dictCategories"]
    assert dictAnswer["qualitative"] == {
        "sAnswer": "not-applicable", "sReason": S_REASON,
        "sReasonBy": "researcher", "sNote": "", "sWarning": ""}
    assert dictAnswer["quantitative"]["sAnswer"] == "unanswered"
    assert responseHttp.json()["sWorkflowFingerprint"]


def testTheReasonIsTrimmedAndHeldToOneParagraph(tLanes):
    """One paragraph of 1 to 500 characters; anything else is refused."""
    clientBrowser, _clientAgent, _app = tLanes
    for sRefused in ("", "   ", "x" * 501, "line one\nline two",
                     "tab\tseparated"):
        responseHttp = _fresponseDeclare(clientBrowser, sReason=sRefused)
        assert responseHttp.status_code == 400, (sRefused, responseHttp.text)
    assert "sNotApplicableReason" not in _fdictStoredStep(
        clientBrowser)["dictTests"]["dictQualitative"]
    responseHttp = _fresponseDeclare(
        clientBrowser, sReason="  " + "x" * 500 + "  ")
    assert responseHttp.status_code == 200, responseHttp.text
    assert _fdictStoredStep(clientBrowser)["dictTests"]["dictQualitative"][
        "sNotApplicableReason"] == "x" * 500


def testAnUnknownCategoryIsRefused(tLanes):
    clientBrowser, _clientAgent, _app = tLanes
    responseHttp = _fresponseDeclare(clientBrowser, sCategory="unit")
    assert responseHttp.status_code == 400
    assert "integrity, qualitative, quantitative" in responseHttp.text


@pytest.mark.falsification
def testACategoryThatHasTestsTakesNoReason(tLanes):
    """Tests are the stronger answer, so they are never talked away.

    Kills: recording a reason over a category that has test commands.
    """
    clientBrowser, _clientAgent, _app = tLanes
    responseHttp = _fresponseDeclare(clientBrowser, sCategory="integrity")
    assert responseHttp.status_code == 409, responseHttp.text
    assert "delete-generated-tests" in responseHttp.json()["detail"]
    dictCategory = _fdictStoredStep(
        clientBrowser)["dictTests"]["dictIntegrity"]
    assert dictCategory["saCommands"] == [S_INTEGRITY_COMMAND]
    assert "sNotApplicableReason" not in dictCategory


def testAStepThatNeedNotAnswerTakesNoReason(tLanes):
    """An interactive step owes no answer, so it has none to state."""
    clientBrowser, _clientAgent, _app = tLanes
    responseHttp = _fresponseDeclare(clientBrowser, iStep=I_INTERACTIVE_STEP)
    assert responseHttp.status_code == 409, responseHttp.text
    assert "need not answer" in responseHttp.json()["detail"]


def testWithdrawingAReasonLeavesTheCategoryUnanswered(tLanes):
    """Withdrawn, the category has no answer again, and says so."""
    clientBrowser, _clientAgent, _app = tLanes
    assert _fresponseWithdraw(clientBrowser).status_code == 409
    assert _fresponseDeclare(clientBrowser).status_code == 200
    responseHttp = _fresponseWithdraw(clientBrowser)
    assert responseHttp.status_code == 200, responseHttp.text
    dictStep = _fdictStoredStep(clientBrowser)
    assert dictStep["dictTests"]["dictQualitative"] == {
        "saCommands": [], "sFilePath": ""}
    assert dictStep["dictVerification"]["sQualitative"] == "untested"
    assert responseHttp.json()["dictTestAnswers"]["dictCategories"][
        "qualitative"]["sAnswer"] == "unanswered"


# ---------------------------------------------------- never the agent lane


@pytest.mark.falsification
def testTheAgentLaneMayNotStateAReason(tLanes):
    """An agent token is refused; the same request serves the researcher.

    Kills: the declare action's ``bAgentSafe: False`` flipped to True.
    """
    clientBrowser, clientAgent, _app = tLanes
    responseAgent = _fresponseDeclare(clientAgent, sReason=S_AGENT_REASON)
    assert responseAgent.status_code == 403, responseAgent.text
    assert "sNotApplicableReason" not in _fdictStoredStep(
        clientBrowser)["dictTests"]["dictQualitative"]
    assert _fresponseDeclare(clientBrowser).status_code == 200


@pytest.mark.falsification
def testTheAgentLaneMayNotWithdrawAReason(tLanes):
    """Kills: the withdraw action's ``bAgentSafe: False`` flipped to True."""
    clientBrowser, clientAgent, _app = tLanes
    assert _fresponseDeclare(clientBrowser).status_code == 200
    responseAgent = _fresponseWithdraw(clientAgent)
    assert responseAgent.status_code == 403, responseAgent.text
    assert _fdictStoredStep(clientBrowser)["dictTests"]["dictQualitative"][
        "sNotApplicableReason"] == S_REASON


def testBothActionsAreUserOnlyInTheCatalog():
    dictByName = {dictEntry["sName"]: dictEntry
                  for dictEntry in actionCatalog.LIST_AGENT_ACTIONS}
    for sName in ("declare-test-category-not-applicable",
                  "withdraw-test-category-not-applicable"):
        assert dictByName[sName]["bAgentSafe"] is False, sName


def _fdictTestsTheAgentSends(dictStep, dictQualitative):
    """The step's categories as an agent's update-step would resend them."""
    dictTests = copy.deepcopy(dictStep["dictTests"])
    dictTests["dictQualitative"] = dictQualitative
    return dictTests


@pytest.mark.falsification
def testAnUpdateCannotPlantAReason(tLanes):
    """The agent may write ``dictTests``; a reason inside it is dropped.

    Kills: storing the test categories a client's update carries without
    holding the stored reasons.
    """
    clientBrowser, clientAgent, _app = tLanes
    dictTests = _fdictTestsTheAgentSends(_fdictStoredStep(clientBrowser), {
        "saCommands": [], "sFilePath": "",
        "sNotApplicableReason": S_AGENT_REASON,
        "sNotApplicableBy": "researcher",
        "sNotApplicableRecordedUtc": "2026-01-01 00:00:00 UTC"})
    responseHttp = clientAgent.put(
        f"/api/steps/{S_CONTAINER_ID}/{I_COMPUTING_STEP}",
        json={"dictTests": dictTests})
    assert responseHttp.status_code == 200, responseHttp.text
    assert _fdictStoredStep(
        clientBrowser)["dictTests"]["dictQualitative"] == {
            "saCommands": [], "sFilePath": ""}


@pytest.mark.falsification
def testAnUpdateCannotEraseOrRewordTheResearchersReason(tLanes):
    """An update that leaves the reason out, or rewrites it, changes nothing.

    Kills: letting an update that offers a category without its reason
    drop the stored one.
    """
    clientBrowser, clientAgent, _app = tLanes
    assert _fresponseDeclare(clientBrowser).status_code == 200
    dictBefore = _fdictStoredStep(
        clientBrowser)["dictTests"]["dictQualitative"]
    for dictOffered in ({"saCommands": [], "sFilePath": ""},
                        {"saCommands": [], "sFilePath": "",
                         "sNotApplicableReason": S_AGENT_REASON}):
        dictTests = _fdictTestsTheAgentSends(
            _fdictStoredStep(clientBrowser), dictOffered)
        responseHttp = clientAgent.put(
            f"/api/steps/{S_CONTAINER_ID}/{I_COMPUTING_STEP}",
            json={"dictTests": dictTests})
        assert responseHttp.status_code == 200, responseHttp.text
        assert _fdictStoredStep(clientBrowser)["dictTests"][
            "dictQualitative"] == dictBefore


def testAnUpdateThatGivesTheCategoryTestsReplacesTheReason():
    """Tests are the stronger answer: commands arrive, the reason goes."""
    dictStored = {
        "dictQualitative": testCategoryAnswers.fdictBuildReasonedCategory(
            S_REASON, "researcher", "2026-12-27 00:00:00 UTC")}
    dictOffered = {"dictQualitative": {
        "saCommands": ["python3 -m pytest tests/test_qualitative.py"],
        "sFilePath": "tests/test_qualitative.py"}}
    assert testCategoryAnswers.fdictCarryStatedReasons(
        dictStored, dictOffered) == dictOffered


# ------------------------------------------------- the generator's reason


class _NoFilesConnection:
    """A container in which neither of a plan's files exists."""

    def flistContainerPathsExist(self, sContainerId, listPaths):
        return [False for _sPath in listPaths]


def testTheGeneratorSignsTheReasonItStates():
    """A reason the generator derives says the generator gave it."""
    dictResult = deterministicTestWriter._fdictCarryOutPlan(
        _NoFilesConnection(), S_CONTAINER_ID, {
            "sNotApplicableReason": "The outputs hold no numeric values "
                                    "to compare.",
            "sTestPath": "/workspace/fitModel/tests/test_quantitative.py",
            "sStandardsPath": "/workspace/fitModel/tests/standards.json"})
    assert dictResult["sNotApplicableBy"] == "generator"
    assert dictResult["saCommands"] == []


@pytest.mark.falsification
def testAGenerationThatFindsNothingKeepsTheResearchersReason(monkeypatch):
    """Only tests replace a researcher's reason.

    The generator finds nothing to check in one category and cannot
    read the outputs for another; both keep the researcher's reason. In
    the third it writes tests, and those replace the reason.

    Kills: a generation overwriting the researcher's reason with its
    own, or with an error.
    """
    monkeypatch.setattr(
        testRoutes, "fdictCommitWorkflowSave",
        lambda *tArgs, **dictKwargs: None)
    dictResearcher = testCategoryAnswers.fdictBuildReasonedCategory(
        S_REASON, "researcher", "2026-12-27 00:00:00 UTC")
    dictStep = {
        "sName": "Fit Model", "sDirectory": "fitModel",
        "dictTests": {
            "dictIntegrity": copy.deepcopy(dictResearcher),
            "dictQualitative": copy.deepcopy(dictResearcher),
            "dictQuantitative": copy.deepcopy(dictResearcher)},
        "dictVerification": {
            "sIntegrity": "unnecessary", "sQualitative": "unnecessary",
            "sQuantitative": "unnecessary"},
    }
    dictWorkflow = {"sProjectRepoPath": "/workspace", "listSteps": [
        {"sName": "Pick Events", "sDirectory": "pickEvents"}, dictStep]}
    dictWritten = {
        "saCommands": ["python3 -m pytest tests/test_integrity_fitModel.py"],
        "sFilePath": "/workspace/fitModel/tests/test_integrity_fitModel.py"}
    testRoutes._fnApplyGeneratedTests(
        {}, S_CONTAINER_ID, dictWorkflow, I_COMPUTING_STEP, {
            "dictIntegrity": copy.deepcopy(dictWritten),
            "dictQualitative": {
                "saCommands": [], "sFilePath": "",
                "sNotApplicableReason": "The outputs have no column names "
                                        "or JSON keys to check.",
                "sNotApplicableBy": "generator"},
            "dictQuantitative": {
                "saCommands": [], "sFilePath": "",
                "sError": "No quantitative standards could be derived."},
        }, None)
    dictTests = dictStep["dictTests"]
    assert dictTests["dictQualitative"] == dictResearcher
    assert dictTests["dictQuantitative"] == dictResearcher
    assert dictTests["dictIntegrity"]["saCommands"] == (
        dictWritten["saCommands"])
    assert "sNotApplicableReason" not in dictTests["dictIntegrity"]
    assert dictStep["dictVerification"]["sQualitative"] == "unnecessary"
    assert dictStep["dictVerification"]["sQuantitative"] == "unnecessary"
    assert dictStep["dictVerification"]["sIntegrity"] == "untested"


# ------------------------------------- the step the researcher read, or none


S_STEP_URL = f"/api/steps/{S_CONTAINER_ID}/{I_COMPUTING_STEP}"


def _fsFingerprintTheResearcherRead(clientBrowser):
    """Return the workflow fingerprint a page holds after its last save."""
    responseHttp = clientBrowser.put(S_STEP_URL, json={"sDescription": "read"})
    assert responseHttp.status_code == 200, responseHttp.text
    return responseHttp.json()["sWorkflowFingerprint"]


def _fnInsertAnAgentStepAtTheComputingPosition(clientAgent):
    responseHttp = clientAgent.post(
        f"/api/steps/{S_CONTAINER_ID}/insert/{I_COMPUTING_STEP}", json={
            "sName": "Agent Step", "sDirectory": "agentStep",
            "bNoInputData": True, "saDataCommands": ["python make.py"],
            "saOutputDataFiles": ["made.json"]})
    assert responseHttp.status_code == 200, responseHttp.text


@pytest.mark.falsification
def testAReasonSentForAWorkflowThatMovedIsRefused(tLanes):
    """The reason lands on the step the researcher read, or on none.

    The routes name a step by position. An agent inserts a step at
    that position after the page was drawn, so the position now holds
    the agent's step. The researcher's reason, sent with the
    fingerprint the page read, is refused and no step states it; sent
    for the step's new position with the current fingerprint, it lands
    on the step it was written for.

    Kills: answering a category without comparing the fingerprint the
    caller read.
    """
    clientBrowser, clientAgent, _app = tLanes
    sFingerprintRead = _fsFingerprintTheResearcherRead(clientBrowser)
    _fnInsertAnAgentStepAtTheComputingPosition(clientAgent)
    assert _fdictStoredStep(clientBrowser)["sName"] == "Agent Step"
    responseHttp = clientBrowser.post(
        S_DECLARE_URL.format(iStep=I_COMPUTING_STEP),
        json={"sCategory": "qualitative", "sReason": S_REASON,
              "sBaseFingerprint": sFingerprintRead})
    assert responseHttp.status_code == 409, responseHttp.text
    for iStep in (I_COMPUTING_STEP, I_COMPUTING_STEP + 1):
        assert "sNotApplicableReason" not in _fdictStoredStep(
            clientBrowser, iStep)["dictTests"]["dictQualitative"]
    sFingerprintNow = clientBrowser.put(
        f"/api/steps/{S_CONTAINER_ID}/{I_COMPUTING_STEP + 1}",
        json={"sDescription": "read again"}).json()["sWorkflowFingerprint"]
    responseHttp = clientBrowser.post(
        S_DECLARE_URL.format(iStep=I_COMPUTING_STEP + 1),
        json={"sCategory": "qualitative", "sReason": S_REASON,
              "sBaseFingerprint": sFingerprintNow})
    assert responseHttp.status_code == 200, responseHttp.text
    assert responseHttp.json()["dictStep"]["sName"] == "Fit Model"


def testAWithdrawalSentForAWorkflowThatMovedIsRefused(tLanes):
    """The withdrawal carries the same fingerprint, and the same refusal."""
    clientBrowser, clientAgent, _app = tLanes
    responseDeclared = _fresponseDeclare(clientBrowser)
    assert responseDeclared.status_code == 200
    sFingerprintRead = responseDeclared.json()["sWorkflowFingerprint"]
    _fnInsertAnAgentStepAtTheComputingPosition(clientAgent)
    responseHttp = clientBrowser.post(
        S_WITHDRAW_URL.format(iStep=I_COMPUTING_STEP),
        json={"sCategory": "qualitative",
              "sBaseFingerprint": sFingerprintRead})
    assert responseHttp.status_code == 409, responseHttp.text
    assert _fdictStoredStep(clientBrowser, I_COMPUTING_STEP + 1)[
        "dictTests"]["dictQualitative"]["sNotApplicableReason"] == S_REASON


def testACallerThatSendsNoFingerprintIsNotCompared(tLanes):
    """The command line names a step when it sends, so it sends none."""
    clientBrowser, _clientAgent, _app = tLanes
    assert _fresponseDeclare(clientBrowser).status_code == 200
    assert _fresponseWithdraw(clientBrowser).status_code == 200


# ----------------------------- what an agent's update may do to a reason


@pytest.mark.falsification
@pytest.mark.parametrize("listCommands", [[""], ["   "]])
def testABlankCommandFromTheAgentLeavesTheResearchersReason(
    tLanes, listCommands,
):
    """A blank command is not a test, so it replaces no reason.

    Tests replace a reason, and ``[""]`` once counted as tests: one
    update from the agent lane dropped the researcher's statement.

    Kills: letting any truthy ``saCommands`` an update offers replace
    the stored reason.
    """
    clientBrowser, clientAgent, _app = tLanes
    assert _fresponseDeclare(clientBrowser).status_code == 200
    dictTests = _fdictTestsTheAgentSends(
        _fdictStoredStep(clientBrowser),
        {"saCommands": listCommands, "sFilePath": ""})
    responseHttp = clientAgent.put(S_STEP_URL, json={"dictTests": dictTests})
    assert responseHttp.status_code == 200, responseHttp.text
    dictStep = _fdictStoredStep(clientBrowser)
    dictCategory = dictStep["dictTests"]["dictQualitative"]
    assert dictCategory["sNotApplicableReason"] == S_REASON
    assert dictCategory["sNotApplicableBy"] == "researcher"
    assert testCategoryAnswers.fdictDescribeStepAnswers(dictStep)[
        "dictCategories"]["qualitative"]["sAnswer"] == "not-applicable"


@pytest.mark.falsification
@pytest.mark.parametrize("malformedCategory", [
    None, "x", ["x"], {"saCommands": "x"}, {"saCommands": [None]}])
def testATestDeclarationThatIsNotOneIsRefusedBeforeTheSave(
    tLanes, malformedCategory,
):
    """400, nothing stored, and the researcher's next save still works.

    A category that was not a dictionary was stored as sent and raised
    inside the save. That left a journal record to reconcile, and every
    later save of the project was refused until someone reconciled it
    from the host: one request locked the researcher out.

    Kills: saving a ``dictTests`` category that is not a declaration.
    """
    clientBrowser, clientAgent, _app = tLanes
    dictBefore = _fdictStoredStep(clientBrowser)["dictTests"]
    responseHttp = clientAgent.put(S_STEP_URL, json={
        "dictTests": dict(dictBefore, dictQualitative=malformedCategory)})
    assert responseHttp.status_code == 400, responseHttp.text
    assert "dictQualitative" in responseHttp.text
    assert _fdictStoredStep(clientBrowser)["dictTests"] == dictBefore
    responseNext = clientBrowser.put(
        S_STEP_URL, json={"sDescription": "an ordinary edit"})
    assert responseNext.status_code == 200, responseNext.text


# ------------------------------------ writers that reset the declarations


@pytest.mark.falsification
def testDeletingTheGeneratedTestsKeepsTheResearchersReason(tLanes):
    """The researcher's statement is not a generated test.

    Deleting a step's generated tests reset all three categories, the
    researcher's reason with them, and it is the action a refusal sends
    the researcher to.

    Kills: resetting the step's test declarations without carrying the
    researcher's reasons.
    """
    clientBrowser, _clientAgent, _app = tLanes
    assert _fresponseDeclare(clientBrowser).status_code == 200
    responseHttp = clientBrowser.delete(S_STEP_URL + "/generated-test")
    assert responseHttp.status_code == 200, responseHttp.text
    dictStep = _fdictStoredStep(clientBrowser)
    dictCategory = dictStep["dictTests"]["dictQualitative"]
    assert dictCategory["sNotApplicableReason"] == S_REASON
    assert dictCategory["sNotApplicableBy"] == "researcher"
    assert dictStep["dictTests"]["dictIntegrity"]["saCommands"] == []
    assert dictStep["dictVerification"]["sQualitative"] == "unnecessary"
    assert dictStep["dictVerification"]["sIntegrity"] == "untested"


def testDeletingTheGeneratedTestsDropsTheGeneratorsReason():
    """The generator's reasons go with its tests."""
    dictGenerators = testCategoryAnswers.fdictBuildReasonedCategory(
        S_REASON, "generator")
    dictEmpty = testCategoryAnswers.fdictBuildEmptyCategory()
    assert testCategoryAnswers.fdictCarryResearcherReasons(
        {"dictQualitative": dictGenerators},
        {"dictQualitative": dict(dictEmpty)}) == {
            "dictQualitative": dictEmpty}


def testAGenerationOnAStepWithNoOutputsStoresNoReason(monkeypatch):
    """A step that owes no answer keeps no sentence about its old self."""
    monkeypatch.setattr(
        testRoutes, "fdictCommitWorkflowSave",
        lambda *tArgs, **dictKwargs: None)
    dictStep = {"sName": "Fit Model", "sDirectory": "fitModel",
                "saOutputDataFiles": [], "dictTests": {},
                "dictVerification": {}}
    dictWorkflow = {"sProjectRepoPath": "/workspace", "listSteps": [
        {"sName": "Pick Events", "sDirectory": "pickEvents"}, dictStep]}
    dictGenerated = {"saCommands": [], "sFilePath": "",
                     "sNotApplicableReason": "This step declares no "
                                             "output data files to check.",
                     "sNotApplicableBy": "generator"}
    testRoutes._fnApplyGeneratedTests(
        {}, S_CONTAINER_ID, dictWorkflow, I_COMPUTING_STEP, {
            sKey: copy.deepcopy(dictGenerated) for sKey in (
                "dictIntegrity", "dictQualitative", "dictQuantitative")},
        None)
    for sKey in ("dictIntegrity", "dictQualitative", "dictQuantitative"):
        assert dictStep["dictTests"][sKey] == {
            "saCommands": [], "sFilePath": ""}
    dictStep["saOutputDataFiles"] = ["fit.json"]
    assert testCategoryAnswers.fdictDescribeStepAnswers(
        dictStep)["sTestVerdict"] == "unanswered"
