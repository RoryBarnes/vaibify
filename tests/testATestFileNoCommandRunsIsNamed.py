"""A test file no command runs is named, and a run never paints over it.

A test category counts every category-named file present in a step's
``tests/`` folder. When a regeneration left an earlier file beside its
replacement, the declared command ran only the replacement, so the
earlier file's results went out of date and stayed so. Three things
then went wrong at once, and each is reproduced here with real pytest
sessions writing a real marker, read by the real poll:

* the category read untested and nothing named the file: the never-run
  list holds only files the marker has never recorded, and this one had
  old results;
* the blocker said "Test category never run ... run tests", which was
  false twice -- it had run, and running could not clear it;
* a test run painted the category passed from its command's exit
  status, and the next poll took it back.

The fixture is the reported shape: an unsuffixed quantitative test file
with out-of-date results beside a suffixed one whose results are
current, and a declared command that runs only the suffixed file.

WHAT THIS DOES NOT COVER: the page (``tests/browser``), and the HTTP
routes' own wiring (``testATestRunAnswersForItsOwnRuns``).
"""

import os

import pytest

from tests.perTestMarkerHarness import (
    S_ONE_FAILS, S_PASS, S_STEP, fiRunPytest, fnWrite, fsBuildProject,
)
from tests.testPerTestMarkerEndToEnd import (
    LIST_CATEGORIES, S_CONTAINER_ID, LocalProjectConnection, _fdictPoll,
    _fdictPollContext, _fdictWorkflowFor,
)
from vaibify.gui import testCategoryVerdict, testCommandCoverage
from vaibify.gui.routes import testRoutes

S_LEFTOVER = "test_quantitative.py"
S_REPLACEMENT = "test_quantitative_x.py"
S_DEFINITE = (
    "test_quantitative.py is in this step's tests folder but none of "
    "the step's test commands names it, so the quantitative tests "
    "cannot pass. Delete it if it is obsolete, or add it to the step's "
    "test commands.")
S_UNCERTAIN = (
    "test_quantitative.py has no current result, and vaibify cannot tell "
    "whether a test command runs it. Run the step's tests; if the "
    "quantitative tests stay untested, delete the file if it is obsolete "
    "or add it to the step's test commands.")


def _fsBuildProjectWithALeftover(tmp_path, sLeftoverBody=S_ONE_FAILS):
    """The reported shape: the leftover ran once, then the data moved on."""
    sRepo = fsBuildProject(tmp_path, {
        "test_integrity_x.py": S_PASS, "test_qualitative_x.py": S_PASS,
        S_LEFTOVER: sLeftoverBody, S_REPLACEMENT: S_PASS})
    fiRunPytest(sRepo, ["tests/" + S_LEFTOVER], "quantitative")
    fnWrite(os.path.join(sRepo, S_STEP, "out.dat"), "v2 -- changed")
    return sRepo


def _fnRunEveryDeclaredCommand(sRepo):
    for sCategory in LIST_CATEGORIES:
        iExit, sOutput = fiRunPytest(
            sRepo, ["tests/test_%s_x.py" % sCategory], sCategory)
        assert iExit == 0, sOutput


def _ftPolledTwice(sRepo, dictWorkflow=None):
    """Return ``(dictWorkflow, dictCtx, dictAnswer)`` after two real polls.

    Two, because a poll computes its blockers before it reads the test
    marker: the second poll's blockers are the first ones to see what
    the first poll's marker read left on the step.
    """
    dictWorkflow = dictWorkflow or _fdictWorkflowFor(sRepo)
    dictCtx = _fdictPollContext(sRepo, dictWorkflow)
    _fdictPoll(dictCtx, dictWorkflow)
    return dictWorkflow, dictCtx, _fdictPoll(dictCtx, dictWorkflow)


def _fdictQuantitativeState(dictAnswer):
    return dictAnswer["dictTestMarkers"]["0"]["dictCategoryStates"][
        "quantitative"]


def _fsStepHint(dictAnswer):
    listHints = [
        dictBlocker["sRemediationHint"]
        for dictBlocker in dictAnswer["listBlockers"]
        if dictBlocker["iStepIndex"] == 0
        and dictBlocker["sCriterion"] == "axis-not-green"]
    assert len(listHints) == 1, dictAnswer["listBlockers"]
    return listHints[0]


# ------------------------------------------ the poll names the file


def testTheLeftoverHoldsItsCategoryAtUntestedAndIsNotANeverRunFile(tmp_path):
    """The reported state: untested, with a file the never-run list omits.

    Every present file counts (the standing rule), so the category is
    untested however often the replacement passes. The leftover is KNOWN
    to the marker, which is why the list of never-recorded files could
    not name it.
    """
    sRepo = _fsBuildProjectWithALeftover(tmp_path)
    _fnRunEveryDeclaredCommand(sRepo)
    dictWorkflow, _dictCtx, dictAnswer = _ftPolledTwice(sRepo)
    dictState = _fdictQuantitativeState(dictAnswer)
    assert dictWorkflow["listSteps"][0]["dictVerification"][
        "sQuantitative"] == "untested"
    assert dictState["sState"] == "untested"
    assert dictState["listNeverRunFiles"] == []
    assert dictState["listUndeclaredFiles"] == [S_LEFTOVER]
    assert dictState["listCoverageUnknownFiles"] == []
    assert dictState["sUnrunFilesNote"] == S_DEFINITE


@pytest.mark.falsification
def testTheBlockerNamesTheFileAndNeverSaysNeverRun(tmp_path):
    """The Level 1 hint names the file no command runs, with both remedies.

    Kills: reverting the hint to the axis values alone, which told the
    researcher to run tests that could not clear the blocker.
    """
    sRepo = _fsBuildProjectWithALeftover(tmp_path)
    _fnRunEveryDeclaredCommand(sRepo)
    _dictWorkflow, _dictCtx, dictAnswer = _ftPolledTwice(sRepo)
    sHint = _fsStepHint(dictAnswer)
    assert sHint == S_DEFINITE
    assert "never run" not in sHint


def testACategoryWithNoSuchFileSaysNotCurrentNeverNeverRun(tmp_path):
    """The fallback sentence makes no claim that the category never ran."""
    sRepo = fsBuildProject(tmp_path, {
        "test_integrity_x.py": S_PASS, "test_qualitative_x.py": S_PASS,
        S_REPLACEMENT: S_PASS})
    for sCategory in ("integrity", "qualitative"):
        fiRunPytest(sRepo, ["tests/test_%s_x.py" % sCategory], sCategory)
    _dictWorkflow, _dictCtx, dictAnswer = _ftPolledTwice(sRepo)
    assert _fsStepHint(dictAnswer) == (
        "Tests not current (quantitative) — run tests, then verify")


@pytest.mark.falsification
def testAFileWhoseCoverageCannotBeReadGetsTheUncertainSentence(tmp_path):
    """A command vaibify cannot read earns no definite claim about a file.

    The step's quantitative command is a shell script, so nothing here
    can tell which files it runs. The leftover is named, in the words
    that admit that, and never in the definite sentence.

    Kills: filing a coverage-unknown file with the proven-undeclared.
    """
    sRepo = _fsBuildProjectWithALeftover(tmp_path)
    _fnRunEveryDeclaredCommand(sRepo)
    dictWorkflow = _fdictWorkflowFor(sRepo)
    dictWorkflow["listSteps"][0]["dictTests"]["dictQuantitative"][
        "saCommands"] = ["bash runQuantitative.sh"]
    _dictWorkflow, _dictCtx, dictAnswer = _ftPolledTwice(sRepo, dictWorkflow)
    dictState = _fdictQuantitativeState(dictAnswer)
    assert dictState["listUndeclaredFiles"] == []
    assert dictState["listCoverageUnknownFiles"] == [S_LEFTOVER]
    assert dictState["sUnrunFilesNote"] == S_UNCERTAIN
    assert _fsStepHint(dictAnswer) == S_UNCERTAIN


def testAFileNoCommandRunsIsNoObstacleWhileItsResultsStand(tmp_path):
    """A file whose results still stand holds nothing back, and the rule is unchanged.

    The leftover passed and nothing has changed since, so its results
    are current: the category passes, as the standing rule says, and no
    sentence claims it "cannot pass". It is named apart, as a warning
    about what will happen when the outputs change
    (``testAnUnnamedTestFileThatStillPassesIsWarnedAbout``), which is
    never a hint for the Level 1 gate.
    """
    sRepo = fsBuildProject(tmp_path, {
        "test_integrity_x.py": S_PASS, "test_qualitative_x.py": S_PASS,
        S_LEFTOVER: S_PASS, S_REPLACEMENT: S_PASS})
    fiRunPytest(sRepo, ["tests/" + S_LEFTOVER], "quantitative")
    _fnRunEveryDeclaredCommand(sRepo)
    dictWorkflow, _dictCtx, dictAnswer = _ftPolledTwice(sRepo)
    dictState = _fdictQuantitativeState(dictAnswer)
    assert dictState["sState"] == "passed"
    assert dictState["listUndeclaredFiles"] == []
    assert dictState["sUnrunFilesNote"] == ""
    assert dictState["listUndeclaredPassingFiles"] == [S_LEFTOVER]
    assert "cannot pass" not in dictState["sUndeclaredPassingNote"]
    assert testCommandCoverage.S_UNRUN_FILES_KEY not in (
        dictWorkflow["listSteps"][0])


@pytest.mark.falsification
def testAFailingFileNoCommandRunsIsNamedBesideTheFailure(tmp_path):
    """Re-running cannot clear a failure in a file nothing runs either.

    The remedy and the sentence naming the file are two sentences. Run
    together they read "then verify <file> is in this step's tests
    folder", an instruction nobody wrote.

    Kills: joining the remedy and the file's sentence with a bare space.
    """
    sRepo = fsBuildProject(tmp_path, {
        "test_integrity_x.py": S_PASS, "test_qualitative_x.py": S_PASS,
        S_LEFTOVER: S_ONE_FAILS, S_REPLACEMENT: S_PASS})
    fiRunPytest(sRepo, ["tests/" + S_LEFTOVER], "quantitative")
    _fnRunEveryDeclaredCommand(sRepo)
    _dictWorkflow, _dictCtx, dictAnswer = _ftPolledTwice(sRepo)
    assert _fdictQuantitativeState(dictAnswer)["sState"] == "failed"
    assert _fsStepHint(dictAnswer) == (
        "Re-run failing tests (quantitative), then verify. " + S_DEFINITE)


def testTheAnnotationIsNeverSavedWithTheWorkflow(tmp_path):
    """The names ride on the step in memory and stay out of the Project file."""
    from vaibify.gui import workflowManager
    sRepo = _fsBuildProjectWithALeftover(tmp_path)
    _fnRunEveryDeclaredCommand(sRepo)
    dictWorkflow, _dictCtx, _dictAnswer = _ftPolledTwice(sRepo)
    assert dictWorkflow["listSteps"][0][
        testCommandCoverage.S_UNRUN_FILES_KEY] == {"quantitative": {
            "listUndeclaredFiles": [S_LEFTOVER],
            "listCoverageUnknownFiles": []}}
    dictSaved = workflowManager._fdictStripComputedFields(dictWorkflow)
    assert testCommandCoverage.S_UNRUN_FILES_KEY not in (
        dictSaved["listSteps"][0])


# --------------------------------- a run answers for its own runs only


def _fdictRunQuantitativeAsTheRouteDoes(sRepo, dictWorkflow):
    """Run the declared quantitative command and record it as the route does.

    The run and both marker reads are the route worker's own function;
    the exit-status write and the verdict application are the handler's,
    in the handler's order.
    """
    dictStep = dictWorkflow["listSteps"][0]

    def ftRunTheCommand():
        iExit, sOutput = fiRunPytest(
            sRepo, ["tests/" + S_REPLACEMENT], "quantitative")
        return iExit, sOutput

    (iExit, sOutput), dictCategoryStates = (
        testCategoryVerdict.ftRunThenReadCategoryStates(
            LocalProjectConnection(), S_CONTAINER_ID, dictWorkflow, dictStep,
            ftRunTheCommand))
    assert iExit == 0, sOutput
    testRoutes._fnRecordCategoryOutcome(
        dictStep, dictStep["dictTests"]["dictQuantitative"],
        "sQuantitative", True, sOutput)
    return testCategoryVerdict.fdictApplyVerdictOfRun(
        dictWorkflow, 0, dictCategoryStates, ["quantitative"])


@pytest.mark.falsification
def testAPassingRunNeverPaintsACategoryThePollWouldTakeBack(tmp_path):
    """The command exits 0 and the category still reads untested, then stays.

    The declared command ran only the replacement. Its exit status says
    nothing of the file it did not run, and no command names that file,
    so the run cannot judge it at all: the answer makes no claim about
    the category, the pass the exit status wrote is taken back, and the
    step keeps the untested the poll gave it with the file still named
    for the Level 1 hint. The poll that follows agrees, in its own
    words, which is the whole point.

    Kills: skipping the step that puts back what a category held where
    the run makes no claim about it.
    """
    sRepo = _fsBuildProjectWithALeftover(tmp_path)
    _fnRunEveryDeclaredCommand(sRepo)
    dictWorkflow, dictCtx, _dictAnswer = _ftPolledTwice(sRepo)
    dictStep = dictWorkflow["listSteps"][0]
    dictNamedByThePoll = dictStep[testCommandCoverage.S_UNRUN_FILES_KEY]
    dictVerdict = _fdictRunQuantitativeAsTheRouteDoes(sRepo, dictWorkflow)
    dictVerification = dictStep["dictVerification"]
    assert dictVerification["sQuantitative"] == "untested"
    assert dictVerification["sUnitTest"] != "passed"
    assert dictVerdict["sUnitTest"] == dictVerification["sUnitTest"]
    assert dictVerdict["dictTestAxes"]["sQuantitative"] == "untested"
    assert "quantitative" not in dictVerdict["dictCategoryStates"]
    assert dictStep[testCommandCoverage.S_UNRUN_FILES_KEY] == (
        dictNamedByThePoll)
    dictAnswer = _fdictPoll(dictCtx, dictWorkflow)
    assert dictVerification["sQuantitative"] == "untested"
    assert _fdictQuantitativeState(dictAnswer)["sUnrunFilesNote"] == S_DEFINITE


@pytest.mark.falsification
def testARunVouchesOnlyForTheRunsItMade(tmp_path):
    """An earlier run's pass is not this run's to count.

    The leftover PASSED before the data changed. A route holds no hash
    verdicts, so it cannot know that pass is out of date; it must not
    count it either. It makes no claim about the category, so the
    category keeps the untested the poll -- which does know -- gave it.

    Kills: leaving the exit status's pass in place of the value the
    category held before the run.
    """
    sRepo = _fsBuildProjectWithALeftover(tmp_path, sLeftoverBody=S_PASS)
    _fnRunEveryDeclaredCommand(sRepo)
    dictWorkflow, dictCtx, _dictAnswer = _ftPolledTwice(sRepo)
    _fdictRunQuantitativeAsTheRouteDoes(sRepo, dictWorkflow)
    dictVerification = dictWorkflow["listSteps"][0]["dictVerification"]
    assert dictVerification["sQuantitative"] == "untested"
    _fdictPoll(dictCtx, dictWorkflow)
    assert dictVerification["sQuantitative"] == "untested"


def testARunOfEveryPresentFileReadsPassedAndThePollAgrees(tmp_path):
    """With nothing left over, the run's own answer is the poll's answer."""
    sRepo = fsBuildProject(tmp_path, {
        "test_integrity_x.py": S_PASS, "test_qualitative_x.py": S_PASS,
        S_REPLACEMENT: S_PASS})
    for sCategory in ("integrity", "qualitative"):
        fiRunPytest(sRepo, ["tests/test_%s_x.py" % sCategory], sCategory)
    dictWorkflow, dictCtx, _dictAnswer = _ftPolledTwice(sRepo)
    dictVerdict = _fdictRunQuantitativeAsTheRouteDoes(sRepo, dictWorkflow)
    dictVerification = dictWorkflow["listSteps"][0]["dictVerification"]
    assert dictVerification["sQuantitative"] == "passed"
    assert dictVerdict["sUnitTest"] == "passed"
    _fdictPoll(dictCtx, dictWorkflow)
    assert dictVerification["sQuantitative"] == "passed"
    assert dictVerification["sUnitTest"] == "passed"


def testWhereNoMarkerSpeaksTheExitStatusStands():
    """A category the marker says nothing of keeps what the run's exit gave it."""
    dictWorkflow = {"listSteps": [{
        "sName": "Step A", "sDirectory": "StepA",
        "dictTests": {"dictQuantitative": {"saCommands": ["bash run.sh"]}},
        "dictVerification": {"sQuantitative": "passed"}}]}
    dictVerdict = testCategoryVerdict.fdictApplyVerdictOfRun(
        dictWorkflow, 0, {}, ["quantitative"])
    assert dictWorkflow["listSteps"][0]["dictVerification"][
        "sQuantitative"] == "passed"
    assert dictVerdict["dictCategoryStates"] == {}


def testARunOfOneCategoryLeavesTheOthersAlone(tmp_path):
    """Only the categories whose commands ran are answered for."""
    sRepo = fsBuildProject(tmp_path, {
        "test_integrity_x.py": S_PASS, "test_qualitative_x.py": S_PASS,
        S_REPLACEMENT: S_PASS})
    _fnRunEveryDeclaredCommand(sRepo)
    dictWorkflow, _dictCtx, _dictAnswer = _ftPolledTwice(sRepo)
    dictVerification = dictWorkflow["listSteps"][0]["dictVerification"]
    dictBefore = {
        sKey: dictVerification[sKey]
        for sKey in ("sIntegrity", "sQualitative")}
    dictVerdict = _fdictRunQuantitativeAsTheRouteDoes(sRepo, dictWorkflow)
    assert sorted(dictVerdict["dictCategoryStates"]) == ["quantitative"]
    assert dictBefore == {"sIntegrity": "passed", "sQualitative": "passed"}
    assert {sKey: dictVerification[sKey] for sKey in dictBefore} == dictBefore


def testACategoryShowingAnErrorIsNotAnsweredFor():
    """A category whose standards were refused keeps its error on screen."""
    dictStep = {"dictVerification": {
        "sIntegrity": "passed", "sQualitative": "error",
        "sQuantitative": "untested"}}
    assert testCategoryVerdict.flistCategoriesARunSpeaksFor(dictStep) == [
        "integrity", "quantitative"]
