"""A test run makes no claim about a file its commands could not have run.

A step holds Level 1. Its tests folder holds a test file that none of
the step's test commands names, whose last results still pass. The
researcher presses Run Tests. The run cannot execute that file, so it
holds no new result for it, and it holds no way to tell whether the
old result is still current: that judgment is the poll's, made against
the files' hashes.

The run used to answer anyway. It read the file as having no current
result, called its category untested, said the category "cannot pass",
and saved that. The step dropped below Level 1 until a poll or two had
compared the old result with the files and restored it. The interim
statement was false, and a run that the dashboard itself invites
produced it every time.

A run now answers for what it ran. A category holding a file the run's
commands are not known to name, with results from some earlier run, is
one the run cannot fully judge: its answer carries no state for it, no
exit status writes over it, and the hub keeps what the poll last said.
The one thing the run does know is a test of its own that failed, and
then the category reads failed. The poll that follows therefore finds
nothing to take back, in either direction: not a pass painted over an
out-of-date file, and not an "untested" painted over a result that
still stands.

The first groups of tests drive the real poll and the routes' own
functions, in each handler's order, with real pytest sessions writing
a real marker. The last two drive the HTTP handlers themselves over
the gate-faithful double, and read what each saved.
``tests/browser/testATestRunLeavesAnUnrunFilesCategoryToThePoll.py``
drives handlers, poll, files and page together.
"""

import json
import os

import pytest

from tests.perTestMarkerHarness import (
    S_ONE_FAILS, S_STEP, fnWrite,
)
from tests.testATestRunAnswersForItsOwnRuns import (
    S_DECLARED_FILE, S_MARKER_LISTING_MARK, DockerDoubleWhoseMarkerGainsARun,
    _contextClientOver, _fdictSavedAxes,
)
from tests.testCarrierMigratedRoutes import _fdictPublishedWorkflow
from tests.testDraftRoutes import (
    S_CONTAINER_ID as S_DOUBLE_CONTAINER_ID, S_WORKFLOW_PATH,
)
from tests.testAPipelineTestEventCarriesTheMarkersVerdict import (
    _fdictVariablesOfRun, _ftRunTheStepsTests,
)
from tests.testAnUnnamedTestFileThatStillPassesIsWarnedAbout import (
    S_OLD_INTEGRITY, S_WARNING, _fdictState,
    _fnAssertTheStepHoldsLevelOne, _fsBuildProjectWithOldPassingFiles,
    _ftPollASignedOffStep,
)
from tests.testPerTestMarkerEndToEnd import S_CONTAINER_ID, _fdictPoll
from vaibify.gui import testCategoryVerdict, workflowManager
from vaibify.gui.fileStatusManager import fsWorkflowSlugFromPath
from vaibify.gui.routes import testRoutes

T_AXES_ALL_PASSED = {
    "sUnitTest": "passed", "sIntegrity": "passed",
    "sQualitative": "passed", "sQuantitative": "passed"}


def _fdictRunTheStepAsTheRouteDoes(sRepo, dictWorkflow, dictCtx):
    """Whole step: the handler's own calls, in its order, real commands."""
    dictStep = dictWorkflow["listSteps"][0]
    dictResults, dictCategoryStates = (
        testCategoryVerdict.ftRunThenReadCategoryStates(
            dictCtx["docker"], S_CONTAINER_ID, dictWorkflow, dictStep,
            lambda: testRoutes._fdictRunAllTestCategories(
                dictCtx, S_CONTAINER_ID, dictStep, sRepoRoot=sRepo,
                sWorkflowSlug=fsWorkflowSlugFromPath(
                    workflowManager.fsWorkflowLoadedFromPath(dictWorkflow)))))
    listFailed = [
        dictResult["sOutput"] for dictResult in dictResults.values()
        if not dictResult["bPassed"]]
    testRoutes._fnRecordTestResult(
        dictStep, not listFailed, dictWorkflow, 0)
    dictVerdict = testCategoryVerdict.fdictApplyVerdictOfRun(
        dictWorkflow, 0, dictCategoryStates,
        testCategoryVerdict.flistCategoriesARunSpeaksFor(dictStep))
    return dict(dictVerdict, listFailedOutputs=listFailed)


def _fdictRunCategoryAsTheRouteDoes(
    dictWorkflow, dictCtx, sCategory="integrity",
):
    """One category: the handler's own calls, in its order, real commands."""
    dictStep = dictWorkflow["listSteps"][0]
    dictCategory = dictStep["dictTests"]["dict" + sCategory.capitalize()]
    (_tExec, bPassed, sOutput), dictCategoryStates = (
        testCategoryVerdict.ftRunThenReadCategoryStates(
            dictCtx["docker"], S_CONTAINER_ID, dictWorkflow, dictStep,
            lambda: testRoutes._ftRunCategoryCommands(
                dictCtx["docker"], S_CONTAINER_ID, dictStep, dictWorkflow,
                dictCategory["saCommands"], sCategory)))
    testRoutes._fnRecordCategoryOutcome(
        dictStep, dictCategory, "s" + sCategory.capitalize(), bPassed, sOutput)
    dictVerdict = testCategoryVerdict.fdictApplyVerdictOfRun(
        dictWorkflow, 0, dictCategoryStates, [sCategory])
    return dict(dictVerdict, listFailedOutputs=[] if bPassed else [sOutput])


def _fnAssertTheAnswerLeavesIntegrityToThePoll(dictVerdict):
    """No state and no sentence for the category; the axes are as they were."""
    assert dictVerdict.get("listFailedOutputs", []) == []
    assert "integrity" not in dictVerdict.get("dictCategoryStates", {})
    assert "cannot pass" not in json.dumps(dictVerdict)
    assert dictVerdict["dictTestAxes"] == T_AXES_ALL_PASSED


def _fnAssertThePollAgreesAtOnce(dictWorkflow, dictCtx):
    """The very next poll: passed, the warning, no blocker, Level 1 attained."""
    dictAnswer = _fdictPoll(dictCtx, dictWorkflow)
    dictState = _fdictState(dictAnswer, "integrity")
    assert dictState["sState"] == "passed"
    assert dictState["sUndeclaredPassingNote"] == S_WARNING
    assert dictState["sUnrunFilesNote"] == ""
    _fnAssertTheStepHoldsLevelOne(dictWorkflow, dictAnswer)


def _fdictPollAxes(dictCtx, dictWorkflow):
    """Poll, and return the step's test axes as the poll leaves them."""
    _fdictPoll(dictCtx, dictWorkflow)
    return testCategoryVerdict.fdictTestAxesOfStep(
        dictWorkflow["listSteps"][0])


def _ftAStepHoldingLevelOneWithAnOldPassingFile(tmp_path):
    sRepo = _fsBuildProjectWithOldPassingFiles(tmp_path, [S_OLD_INTEGRITY])
    dictWorkflow, dictCtx, dictAnswer = _ftPollASignedOffStep(sRepo)
    _fnAssertTheStepHoldsLevelOne(dictWorkflow, dictAnswer)
    return sRepo, dictWorkflow, dictCtx


# --------------------------------------- the three ways a step's tests run


@pytest.mark.falsification
def testRunningTheStepsTestsLeavesTheUnrunFilesCategoryAsThePollLeftIt(
    tmp_path,
):
    """Run Tests on the whole step: passed stays passed, and Level 1 stands.

    Kills: answering for a category that holds a file the run's
    commands could not have run.
    """
    sRepo, dictWorkflow, dictCtx = (
        _ftAStepHoldingLevelOneWithAnOldPassingFile(tmp_path))
    dictVerdict = _fdictRunTheStepAsTheRouteDoes(sRepo, dictWorkflow, dictCtx)
    _fnAssertTheAnswerLeavesIntegrityToThePoll(dictVerdict)
    assert sorted(dictVerdict["dictCategoryStates"]) == [
        "qualitative", "quantitative"]
    assert testCategoryVerdict.fdictTestAxesOfStep(
        dictWorkflow["listSteps"][0]) == T_AXES_ALL_PASSED
    _fnAssertThePollAgreesAtOnce(dictWorkflow, dictCtx)


@pytest.mark.falsification
def testRunningOneCategoryLeavesItAsThePollLeftIt(tmp_path):
    """Run one category: the answer says nothing of it, and it stays passed.

    Kills: treating a file no command names as one the run was obliged
    to run.
    """
    _sRepo, dictWorkflow, dictCtx = (
        _ftAStepHoldingLevelOneWithAnOldPassingFile(tmp_path))
    dictVerdict = _fdictRunCategoryAsTheRouteDoes(dictWorkflow, dictCtx)
    _fnAssertTheAnswerLeavesIntegrityToThePoll(dictVerdict)
    assert dictVerdict["dictCategoryStates"] == {}
    assert testCategoryVerdict.fdictTestAxesOfStep(
        dictWorkflow["listSteps"][0]) == T_AXES_ALL_PASSED
    _fnAssertThePollAgreesAtOnce(dictWorkflow, dictCtx)


@pytest.mark.falsification
def testAPipelinesTestPhaseLeavesItAsThePollLeftIt(tmp_path):
    """A pipeline run's testResult event: no state for it, the axes unchanged.

    Kills: carrying a state on the event for a category the run cannot
    fully judge.
    """
    sRepo, dictWorkflow, dictCtx = (
        _ftAStepHoldingLevelOneWithAnOldPassingFile(tmp_path))
    iExit, dictEvent = _ftRunTheStepsTests(
        sRepo, dictWorkflow, _fdictVariablesOfRun(sRepo, dictWorkflow))
    assert iExit == 0 and dictEvent["sResult"] == "passed"
    assert sorted(dictEvent["dictCategoryStates"]) == [
        "qualitative", "quantitative"]
    assert "cannot pass" not in json.dumps(dictEvent)
    assert dictEvent["dictTestAxes"] == T_AXES_ALL_PASSED
    assert dictEvent["sUnitTest"] == "passed"
    _fnAssertThePollAgreesAtOnce(dictWorkflow, dictCtx)


# ------------------------------------------------ and never the other way


@pytest.mark.falsification
def testARunNeverPaintsPassedOverAFileThePollCallsOutOfDate(tmp_path):
    """The same file, out of date: the run leaves "untested" exactly as it was.

    The step's output changed after the old file last ran, and a poll
    has said so: the category is untested and names the file. Every
    command the run executes exits 0. The run cannot judge the old
    file here either, so it changes nothing, and the pass its exit
    status would have written is never saved.

    Kills: holding a pass, rather than the value the category had
    before the run, where the run makes no claim.
    """
    sRepo = _fsBuildProjectWithOldPassingFiles(tmp_path, [S_OLD_INTEGRITY])
    dictWorkflow, dictCtx, _dictAnswer = _ftPollASignedOffStep(sRepo)
    fnWrite(os.path.join(sRepo, S_STEP, "out.dat"), "v2 -- changed")
    _fdictPoll(dictCtx, dictWorkflow)
    dictStep = dictWorkflow["listSteps"][0]
    assert dictStep["dictVerification"]["sIntegrity"] == "untested"
    dictVerdict = _fdictRunTheStepAsTheRouteDoes(sRepo, dictWorkflow, dictCtx)
    assert dictVerdict["listFailedOutputs"] == []
    assert "integrity" not in dictVerdict["dictCategoryStates"]
    assert dictVerdict["dictTestAxes"]["sIntegrity"] == "untested"
    assert dictVerdict["sUnitTest"] == "untested"
    assert dictStep["dictVerification"]["sIntegrity"] == "untested"
    dictState = _fdictState(_fdictPoll(dictCtx, dictWorkflow), "integrity")
    assert dictState["sState"] == "untested"
    assert "cannot pass" in dictState["sUnrunFilesNote"]


def _ftAStepWhoseOldFileThePollCallsOutOfDate(tmp_path):
    """The output changed after the old file ran, and a poll has said so."""
    sRepo = _fsBuildProjectWithOldPassingFiles(tmp_path, [S_OLD_INTEGRITY])
    dictWorkflow, dictCtx, _dictAnswer = _ftPollASignedOffStep(sRepo)
    fnWrite(os.path.join(sRepo, S_STEP, "out.dat"), "v2 -- changed")
    _fdictPoll(dictCtx, dictWorkflow)
    dictStep = dictWorkflow["listSteps"][0]
    assert dictStep["dictVerification"]["sIntegrity"] == "untested"
    return dictWorkflow, dictCtx, dictStep


@pytest.mark.falsification
def testTheGatesHintForSuchAFileOutlivesTheRun(tmp_path):
    """The poll named the file for the Level 1 hint; a run that says nothing keeps it.

    Kills: dropping the poll's naming of a file when the run says
    nothing of the file's category.
    """
    from vaibify.gui import testCommandCoverage
    dictWorkflow, dictCtx, dictStep = (
        _ftAStepWhoseOldFileThePollCallsOutOfDate(tmp_path))
    dictNamed = dictStep[testCommandCoverage.S_UNRUN_FILES_KEY]
    assert dictNamed["integrity"]["listUndeclaredFiles"] == [S_OLD_INTEGRITY]
    _fdictRunCategoryAsTheRouteDoes(dictWorkflow, dictCtx)
    assert dictStep[testCommandCoverage.S_UNRUN_FILES_KEY] == dictNamed


@pytest.mark.falsification
def testTheStepsOwnVerdictFollowsWhatWasKept(tmp_path):
    """A category run that judged nothing leaves the step's unit tests untested.

    The old file was edited after it last ran, so a poll calls its
    category untested and every other category passed. The category's
    command exits 0: the exit status writes a pass on the category and
    folds the step's unit tests to passed. The category gets its
    untested back, and the fold must be made again.

    Kills: folding the step's unit tests only when the run spoke for a
    category, and not when it left one to the poll.
    """
    sRepo = _fsBuildProjectWithOldPassingFiles(tmp_path, [S_OLD_INTEGRITY])
    dictWorkflow, dictCtx, _dictAnswer = _ftPollASignedOffStep(sRepo)
    sOldFile = os.path.join(sRepo, S_STEP, "tests", S_OLD_INTEGRITY)
    with open(sOldFile, "a", encoding="utf-8") as fileTest:
        fileTest.write("\n# edited after its last run\n")
    fTomorrow = os.path.getmtime(sOldFile) + 86400
    os.utime(sOldFile, (fTomorrow, fTomorrow))
    _fdictPoll(dictCtx, dictWorkflow)
    dictStep = dictWorkflow["listSteps"][0]
    dictAxesThePollLeft = dict(
        T_AXES_ALL_PASSED, sUnitTest="untested", sIntegrity="untested")
    assert testCategoryVerdict.fdictTestAxesOfStep(dictStep) == (
        dictAxesThePollLeft)
    dictVerdict = _fdictRunCategoryAsTheRouteDoes(dictWorkflow, dictCtx)
    assert dictVerdict["listFailedOutputs"] == []
    assert dictVerdict["dictCategoryStates"] == {}
    assert dictVerdict["sUnitTest"] == "untested"
    assert dictVerdict["dictTestAxes"] == dictAxesThePollLeft
    assert testCategoryVerdict.fdictTestAxesOfStep(dictStep) == (
        dictAxesThePollLeft)
    assert testCategoryVerdict.fdictTestAxesOfStep(dictStep) == {
        sKey: _fdictPollAxes(dictCtx, dictWorkflow)[sKey]
        for sKey in dictAxesThePollLeft}


@pytest.mark.falsification
def testATestOfTheRunsOwnThatFailsIsStillClaimed(tmp_path):
    """Failed beats every other state, so the run can say it alone.

    A file the category's command does run now fails. Whatever the old
    file's results turn out to be, the category is failed, and the
    poll says so too. The answer still carries no notes about the
    files: those are the poll's.

    Kills: holding the earlier value over a failure of the run's own
    tests.
    """
    sRepo, dictWorkflow, dictCtx = (
        _ftAStepHoldingLevelOneWithAnOldPassingFile(tmp_path))
    fnWrite(os.path.join(sRepo, S_STEP, "tests", "test_integrity_x.py"),
            S_ONE_FAILS)
    dictVerdict = _fdictRunCategoryAsTheRouteDoes(dictWorkflow, dictCtx)
    assert dictVerdict["listFailedOutputs"]
    assert dictVerdict["dictCategoryStates"] == {}
    assert "cannot pass" not in json.dumps(dictVerdict)
    assert dictVerdict["dictTestAxes"]["sIntegrity"] == "failed"
    assert dictVerdict["sUnitTest"] == "failed"
    dictState = _fdictState(_fdictPoll(dictCtx, dictWorkflow), "integrity")
    assert dictState["sState"] == "failed"
    assert dictState["sUnrunFilesNote"] == ""


def testACommandThatFailsWithNoFailedTestChangesNoCategory(tmp_path):
    """The command exits non-zero before any test runs; the poll's word stands.

    Nothing was recorded, so the run knows nothing new about any test.
    Its answer carries the command's output and its failure; the
    category keeps what the poll last said, which is what the poll
    says again.
    """
    _sRepo, dictWorkflow, dictCtx = (
        _ftAStepHoldingLevelOneWithAnOldPassingFile(tmp_path))
    dictCategory = dictWorkflow["listSteps"][0]["dictTests"]["dictIntegrity"]
    dictCategory["saCommands"] = [
        dictCategory["saCommands"][0] + " --an-option-pytest-does-not-have"]
    dictVerdict = _fdictRunCategoryAsTheRouteDoes(dictWorkflow, dictCtx)
    assert dictVerdict["listFailedOutputs"]
    assert dictVerdict["dictCategoryStates"] == {}
    assert dictVerdict["dictTestAxes"] == T_AXES_ALL_PASSED
    assert _fdictState(_fdictPoll(
        dictCtx, dictWorkflow), "integrity")["sState"] == "passed"


def testWhatThePollHasNotYetSeenTheRunDoesNotClaimEither(tmp_path):
    """The limit, stated: the run adds nothing to what the last poll knew.

    The output changes and Run Tests is pressed before any poll. The
    old file's results are out of date, and only a poll can find that.
    The run's answer says nothing of the category and leaves its axis
    as it stood; the poll then says untested.
    """
    sRepo, dictWorkflow, dictCtx = (
        _ftAStepHoldingLevelOneWithAnOldPassingFile(tmp_path))
    fnWrite(os.path.join(sRepo, S_STEP, "out.dat"), "v2 -- changed")
    dictVerdict = _fdictRunCategoryAsTheRouteDoes(dictWorkflow, dictCtx)
    assert dictVerdict["dictCategoryStates"] == {}
    assert dictVerdict["dictTestAxes"]["sIntegrity"] == "passed"
    dictState = _fdictState(_fdictPoll(dictCtx, dictWorkflow), "integrity")
    assert dictState["sState"] == "untested"


def testAFileNeverRunAtAllIsStillTheRunsToName(tmp_path):
    """No earlier result exists, so nothing is left to the poll: untested, and named."""
    sRepo, dictWorkflow, dictCtx = (
        _ftAStepHoldingLevelOneWithAnOldPassingFile(tmp_path))
    fnWrite(os.path.join(sRepo, S_STEP, "tests", "test_integrity_new.py"),
            "def test_never_run():\n    assert True\n")
    os.remove(os.path.join(sRepo, S_STEP, "tests", S_OLD_INTEGRITY))
    dictVerdict = _fdictRunCategoryAsTheRouteDoes(dictWorkflow, dictCtx)
    dictState = dictVerdict["dictCategoryStates"]["integrity"]
    assert dictState["sState"] == "untested"
    assert dictState["listNeverRunFiles"] == ["test_integrity_new.py"]
    assert dictVerdict["dictTestAxes"]["sIntegrity"] == "untested"
    assert _fdictState(_fdictPoll(
        dictCtx, dictWorkflow), "integrity")["sState"] == "untested"


# ------------------------- a file a command does name is the run's own business


@pytest.mark.falsification
def testAFileACommandNamesIsStillJudgedByTheRunsOwnResultsOnly(tmp_path):
    """The earlier rule stands where the run was obliged to run the file.

    The quantitative command selects one test of a file that holds two.
    The whole file passed once, and the step's output changed after
    that. The run answers one test now; the other test's only result
    is from the earlier run, which the run cannot call current. The
    file is one a command names, so the run answers for it: untested,
    never passed, and the poll says the same.

    Kills: judging every recorded run current when a route names the
    runs it made.
    """
    sRepo = _fsBuildProjectWithOldPassingFiles(tmp_path, [])
    dictWorkflow, dictCtx, _dictAnswer = _ftPollASignedOffStep(sRepo)
    dictStep = dictWorkflow["listSteps"][0]
    dictStep["dictTests"]["dictQuantitative"]["saCommands"] = [
        "python -m pytest tests/test_quantitative_x.py::test_one"]
    fnWrite(os.path.join(sRepo, S_STEP, "out.dat"), "v2 -- changed")
    _fdictPoll(dictCtx, dictWorkflow)
    assert dictStep["dictVerification"]["sQuantitative"] == "untested"
    dictVerdict = _fdictRunCategoryAsTheRouteDoes(
        dictWorkflow, dictCtx, "quantitative")
    assert dictVerdict["listFailedOutputs"] == []
    dictState = dictVerdict["dictCategoryStates"]["quantitative"]
    assert dictState["sState"] == "untested"
    assert (dictState["iCurrentTests"], dictState["iTotalTests"]) == (1, 2)
    assert dictVerdict["dictTestAxes"]["sQuantitative"] == "untested"
    assert _fdictState(_fdictPoll(
        dictCtx, dictWorkflow), "quantitative")["sState"] == "untested"


# ------------------------------ the three HTTP handlers, each one separately


S_COMMAND_NAMING_ONE_FILE = "pytest -q tests/" + S_DECLARED_FILE
T_HANDLERS = [
    ("run-tests", None),
    ("run-test-category", {"sCategory": "integrity"}),
    ("save-and-run-test", {
        "sFilePath": "A/tests/" + S_DECLARED_FILE,
        "sContent": "def test_holds():\n    assert True\n"}),
]


class DockerDoubleWhoseCommandNamesOneFile(DockerDoubleWhoseMarkerGainsARun):
    """The same container, with step A's commands naming one integrity file.

    The step's other integrity file carries a pass from an earlier run
    and is named by no command. ``sIntegrityBefore`` is what the step
    holds for the category when the request arrives.
    """

    def __init__(self, sIntegrityBefore):
        super().__init__()
        self.sIntegrityBefore = sIntegrityBefore

    def fbaFetchFile(self, sContainerId, sPath, iMaxBytes=None, sLane=None):
        if sPath != S_WORKFLOW_PATH:
            return super().fbaFetchFile(sContainerId, sPath, iMaxBytes)
        dictWorkflow = _fdictPublishedWorkflow()
        dictStep = dictWorkflow["listSteps"][0]
        dictStep["saTestCommands"] = [S_COMMAND_NAMING_ONE_FILE]
        dictStep["dictTests"]["dictIntegrity"]["saCommands"] = [
            S_COMMAND_NAMING_ONE_FILE]
        dictStep["dictVerification"].update(
            sUnitTest=self.sIntegrityBefore, sIntegrity=self.sIntegrityBefore)
        return json.dumps(dictWorkflow).encode("utf-8")


@pytest.mark.falsification
@pytest.mark.parametrize("sIntegrityBefore", ["passed", "untested"])
@pytest.mark.parametrize("sRoute,dictBody", T_HANDLERS)
def testEachHandlerLeavesTheCategoryAsItFoundIt(
    sRoute, dictBody, sIntegrityBefore,
):
    """Every command exits 0; each handler answers and saves what it found.

    Passed stays passed, with no word that the category cannot pass.
    Untested stays untested, though the whole-step handler writes each
    exit status onto the step while it runs: the value put back is the
    one read before the run.

    Kills: reading the value a category held only after the run's exit
    statuses were written.
    """
    connectionDocker = DockerDoubleWhoseCommandNamesOneFile(sIntegrityBefore)
    with _contextClientOver(connectionDocker) as client:
        responseHttp = client.post(
            f"/api/steps/{S_DOUBLE_CONTAINER_ID}/0/{sRoute}", json=dictBody)
        assert responseHttp.status_code == 200, responseHttp.text
        dictAnswer = responseHttp.json()
        assert dictAnswer["bPassed"] is True, dictAnswer
        assert dictAnswer["dictCategoryStates"] == {}
        assert "cannot pass" not in responseHttp.text
        assert "sNoMarkerVerdict" not in dictAnswer
        assert dictAnswer["sUnitTest"] == sIntegrityBefore
        assert dictAnswer["dictTestAxes"] == _fdictSavedAxes(client) == {
            "sUnitTest": sIntegrityBefore, "sIntegrity": sIntegrityBefore,
            "sQualitative": "passed", "sQuantitative": "passed"}


# ------------------------------------- an old-format marker's category counts


S_OLD_FORMAT_FILE = "test_qualitative_old.py"


class DockerDoubleWithOldFormatCounts(DockerDoubleWhoseCommandNamesOneFile):
    """The same container, whose marker also holds old-format counts.

    The qualitative category passed under a marker written before runs
    were recorded per test. Its counts name no file, and they come from
    the earlier run. No command names the category's one file.
    """

    def ftResultExecuteCommand(
        self, sContainerId, sCommand, sWorkdir=None, sLane=None
    ):
        iExitCode, sOutput = super().ftResultExecuteCommand(
            sContainerId, sCommand, sWorkdir)
        if S_MARKER_LISTING_MARK not in sCommand:
            return (iExitCode, sOutput)
        dictListing = json.loads(sOutput)
        dictListing["markers"]["A.json"]["dictLegacyCategories"] = {
            "qualitative": {
                "iPassed": 2, "iFailed": 0, "sRunId": "run-earlier"}}
        dictListing["testFiles"]["A"]["listFiles"].append(S_OLD_FORMAT_FILE)
        dictListing["testFiles"]["A"]["dictMtimes"][S_OLD_FORMAT_FILE] = 1.0
        return (iExitCode, json.dumps(dictListing))


@pytest.mark.falsification
def testCountsFromAnOldFormatMarkerAreLeftToThePollToo():
    """Counts an earlier run left, naming no file, are not this run's to judge.

    Every command exits 0 and the run recorded nothing for the
    qualitative category. Its old-format counts are from an earlier
    run, so only a poll can say whether they still stand. The answer
    says nothing of the category and it stays passed.

    Kills: answering untested for a category whose only results are an
    earlier run's old-format counts.
    """
    with _contextClientOver(DockerDoubleWithOldFormatCounts("passed")) as client:
        responseHttp = client.post(
            f"/api/steps/{S_DOUBLE_CONTAINER_ID}/0/run-tests")
        assert responseHttp.status_code == 200, responseHttp.text
        dictAnswer = responseHttp.json()
        assert dictAnswer["bPassed"] is True, dictAnswer
        assert dictAnswer["dictCategoryStates"] == {}
        assert dictAnswer["dictTestAxes"] == _fdictSavedAxes(client) == {
            "sUnitTest": "passed", "sIntegrity": "passed",
            "sQualitative": "passed", "sQuantitative": "passed"}
