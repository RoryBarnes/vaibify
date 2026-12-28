"""Run Tests on a step holding an unrun passing test file changes nothing on screen.

A step holds Level 1. Its tests folder holds a test file that none of
the step's test commands names, whose last results still pass, and the
dashboard says so in a warning. The researcher presses Run Tests. The
run cannot execute that file and cannot say whether its old result
still stands, so its answer once called the file's category untested,
said it "cannot pass", and cost the step Level 1 until a poll or two
put everything back. Every statement in that interval was false.

The first test stands in for nothing. The hub is the real hub over a
real project directory: real pytest runs the step's declared commands
through the real route, the marker is the one the plugin writes, the
sign-off goes through the real route, and every poll is the real poll.
The page is the real page. While the run and the polls after it go by,
every distinct state of three things a researcher looks at is recorded
from the DOM: the category's badge, its notes, and the Level 1 cell.

* the badge reads Passed in every recorded state;
* the Level 1 cell is attained in every recorded state;
* no note ever says "cannot pass", and the warning about the file is
  there in every recorded state.

The second test watches the same three things across the
``testResult`` event of a pipeline's test phase. It does stand in for
one thing: the event is delivered to the page's own dispatcher rather
than emitted by a pipeline run. Its content is what
``tests/testATestRunMakesNoClaimAboutAFileItCouldNotRun.py`` proves
the hub emits for such a step, where the runner itself is driven
against the real poll. The state it lands on and the polls that follow
it are real.
"""

import json
import os
import shlex
import subprocess
import sys

import pytest

from tests.browser.conftest import (
    S_HOST_PROJECT_READY, S_HOST_STEP_NAME, S_HOST_STEP_OUTPUT,
    S_HOST_WORKFLOW_NAME, fnOpenTheSeededHostWorkflow,
)
from tests.browser.testAVerificationIsFollowedOnTheProjectBlock import (
    fixtureDropClaimsBetweenTests,  # noqa: F401 -- autouse fixture
)
from tests.perTestMarkerHarness import S_PASS


pytestmark = pytest.mark.browser

LIST_CATEGORIES = ("integrity", "qualitative", "quantitative")
S_OLD_FILE = "test_integrity_old.py"
S_WARNING_START = (
    "test_integrity_old.py is in this step's tests folder but none of "
    "the step's test commands names it. Its last results still pass")
S_FIRST_STEP_ROW = '.step-item[data-index="0"]'
S_LEVEL_ONE_CELL = S_FIRST_STEP_ROW + ' .step-level-cell[data-level="1"]'
S_LEVEL_ONE_ATTAINED = S_LEVEL_ONE_CELL + ".level-cell-attained"
S_UNIT_TEST_ROW = '.verification-row[data-approver="unitTest"][data-step="0"]'
S_INTEGRITY_ROW = '.sub-test-row[data-approver="integrity"]'
I_POLLS_TO_WATCH_AFTER_A_RUN = 3


def _fsTestCommand(sCategory):
    """One category's command, run by the interpreter running this lane."""
    return (shlex.quote(sys.executable) + " -m pytest -p no:cacheprovider "
            "tests/test_" + sCategory + "_x.py")


def _fnDeclareTheStepsTests(sProjectDirectory):
    """Give the seeded step three declared test commands and no input data."""
    sDocumentPath = os.path.join(
        sProjectDirectory, ".vaibify", "projects",
        S_HOST_WORKFLOW_NAME + ".json")
    with open(sDocumentPath, encoding="utf-8") as fileDocument:
        dictDocument = json.load(fileDocument)
    dictStep = dictDocument["listSteps"][0]
    dictStep["bNoInputData"] = True
    dictStep["dictTests"] = {
        "dict" + sCategory.capitalize(): {
            "saCommands": [_fsTestCommand(sCategory)]}
        for sCategory in LIST_CATEGORIES}
    dictStep["saTestCommands"] = [
        _fsTestCommand(sCategory) for sCategory in LIST_CATEGORIES]
    with open(sDocumentPath, "w", encoding="utf-8") as fileDocument:
        json.dump(dictDocument, fileDocument)


@pytest.fixture(scope="module")
def sStepDirectory(serverHub):
    """Lay the step's output and test files down in the real project."""
    sProjectDirectory = os.path.join(serverHub.sHome, S_HOST_PROJECT_READY)
    sStep = os.path.join(sProjectDirectory, S_HOST_STEP_NAME)
    os.makedirs(os.path.join(sStep, "tests"), exist_ok=True)
    with open(os.path.join(sStep, S_HOST_STEP_OUTPUT), "w") as fileOutput:
        json.dump({"listValues": [1, 2, 3]}, fileOutput)
    listTestFiles = [
        "test_" + sCategory + "_x.py" for sCategory in LIST_CATEGORIES]
    for sName in listTestFiles + [S_OLD_FILE]:
        with open(os.path.join(sStep, "tests", sName), "w") as fileTest:
            fileTest.write(S_PASS)
    _fnDeclareTheStepsTests(sProjectDirectory)
    return sStep


@pytest.fixture(autouse=True)
def fixtureStopInterceptingRequests(pageDashboard):
    """Drop every route before the page closes."""
    yield
    pageDashboard.unroute_all(behavior="ignoreErrors")


def _fnRunTheOldFileByHand(sStepDirectory):
    """Give the old file a passing result that no declared command will renew."""
    processRun = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider",
         "tests/" + S_OLD_FILE],
        cwd=sStepDirectory, capture_output=True, text=True, check=False,
        env=dict(os.environ, VAIBIFY_ACTIVE_WORKFLOW_SLUG=S_HOST_WORKFLOW_NAME))
    assert processRun.returncode == 0, processRun.stdout + processRun.stderr


# The step list repaints on the next animation frame, not inside the
# poll handler, so a poll is over only once two frames have passed.
_S_POLL_ONCE = """async () => {
    await VaibifyPolling.fnPollFileStatusOnce(VaibifyApp.fsGetContainerId());
    await new Promise(fnResolve => requestAnimationFrame(
        () => requestAnimationFrame(fnResolve)));
}"""


def _fnPoll(pageDashboard, iTimes=1):
    """Have the page make its own poll, of the real route, and apply it."""
    for _iPoll in range(iTimes):
        pageDashboard.evaluate(_S_POLL_ONCE)


_S_RECORD_EVERY_STATE = """() => {
    window.listRecordedStates = [];
    const fnSample = () => {
        const elBadge = document.querySelector(
            '.sub-test-row[data-approver="integrity"] .verification-badge');
        const elLevel = document.querySelector(
            '.step-item[data-index="0"] .step-level-cell[data-level="1"]');
        const sState = JSON.stringify({
            sBadge: elBadge ? elBadge.textContent.trim() : null,
            sLevelOne: elLevel ? elLevel.className : null,
            listNotes: Array.from(document.querySelectorAll(
                '.sub-test-note')).map((el) => (el.querySelector(
                    '.test-undeclared-passing-text') || el).textContent),
        });
        const listStates = window.listRecordedStates;
        if (listStates[listStates.length - 1] !== sState) {
            listStates.push(sState);
        }
    };
    fnSample();
    new MutationObserver(fnSample).observe(document.body, {
        subtree: true, childList: true, attributes: true,
        characterData: true});
}"""


_S_IS_THE_STEP_SIGNED_OFF = """() => {
    const dictStep = VaibifyApp.fdictGetWorkflow().listSteps[0];
    return (dictStep.dictVerification || {}).sUser === "passed";
}"""

# What the hub sends after the test phase of a pipeline run on this
# step: every command exited 0, the two categories the run could judge
# carry their states, and the third is left out.
_S_DELIVER_THE_PIPELINES_TEST_RESULT = """() => {
    const dictPassed = {
        sState: "passed", iTotalTests: 2, iCurrentTests: 2,
        iFailedTests: 0, bHasMarkerInfo: true, bLegacy: false,
        sNotCurrentBecause: "", listNeverRunFiles: [],
        listUndeclaredFiles: [], listCoverageUnknownFiles: [],
        sUnrunFilesNote: "", listUndeclaredPassingFiles: [],
        sUndeclaredPassingNote: ""};
    const dictExit = {sStatus: "passed", sOutput: "2 passed", iExitCode: 0};
    VaibifyPipelineRunner.fnHandlePipelineEvent({
        sType: "testResult", iStepNumber: 1, sResult: "passed",
        sOutput: "6 passed",
        dictCategoryResults: {
            dictIntegrity: dictExit, dictQualitative: dictExit,
            dictQuantitative: dictExit},
        dictCategoryStates: {
            qualitative: dictPassed, quantitative: dictPassed},
        sUnitTest: "passed",
        dictTestAxes: {
            sUnitTest: "passed", sIntegrity: "passed",
            sQualitative: "passed", sQuantitative: "passed"},
    });
}"""


def _flistRecordedStates(pageDashboard):
    return [json.loads(sState) for sState in pageDashboard.evaluate(
        "() => window.listRecordedStates")]


def _fnShowTheStepsTestRows(pageDashboard):
    """Open the step's detail onto its Level 1 section and its test rows.

    Through the step's Level 1 cell, which opens that section whatever
    was open before: the hub restores what was open in a project when
    it is entered, and a step that has attained Level 1 opens with the
    section closed.
    """
    pageDashboard.click(S_LEVEL_ONE_CELL)
    pageDashboard.wait_for_selector(S_UNIT_TEST_ROW, timeout=15000)
    if pageDashboard.locator(S_INTEGRITY_ROW).count() == 0:
        pageDashboard.click(S_UNIT_TEST_ROW)
    pageDashboard.wait_for_selector(S_INTEGRITY_ROW, timeout=15000)


def _fnOpenTheStepHoldingLevelOne(pageDashboard, serverHub, sStepDirectory):
    """Reach the state for real: tests run, old file run, signed off, L1."""
    fnOpenTheSeededHostWorkflow(pageDashboard, serverHub)
    pageDashboard.evaluate("() => VaibifyTestManager.fnRunStepTests(0)")
    _fnRunTheOldFileByHand(sStepDirectory)
    _fnPoll(pageDashboard, 2)
    _fnShowTheStepsTestRows(pageDashboard)
    pageDashboard.wait_for_selector(
        S_INTEGRITY_ROW + ' .verification-badge:has-text("Passed")',
        timeout=60000)
    if not pageDashboard.evaluate(_S_IS_THE_STEP_SIGNED_OFF):
        pageDashboard.evaluate(
            "() => VaibifyApp.fnSetUserVerification(0, 'passed')")
        _fnPoll(pageDashboard, 2)
    pageDashboard.wait_for_selector(S_LEVEL_ONE_ATTAINED, timeout=60000)
    pageDashboard.wait_for_selector(
        ".test-undeclared-passing-note", timeout=60000)


def _fnAssertNothingOnScreenEverSaidOtherwise(pageDashboard):
    listStates = _flistRecordedStates(pageDashboard)
    assert listStates, "nothing was recorded"
    for dictState in listStates:
        assert dictState["sBadge"] is not None, listStates
        assert "Passed" in dictState["sBadge"], listStates
        assert "level-cell-attained" in (dictState["sLevelOne"] or ""), (
            listStates)
        assert not any(
            "cannot pass" in sNote for sNote in dictState["listNotes"]), (
            listStates)
        assert any(
            sNote.startswith(S_WARNING_START)
            for sNote in dictState["listNotes"]), listStates


@pytest.mark.falsification
def test_run_tests_never_moves_the_badge_the_notes_or_the_level_one_cell(
    pageDashboard, serverHub, sStepDirectory,
):
    """Across a whole-step run, a category run and the polls after each.

    Kills: counting a file as the run's own when its recorded results
    come from an earlier run.
    """
    _fnOpenTheStepHoldingLevelOne(pageDashboard, serverHub, sStepDirectory)
    _fnPoll(pageDashboard)
    pageDashboard.evaluate(_S_RECORD_EVERY_STATE)
    pageDashboard.evaluate("() => VaibifyTestManager.fnRunStepTests(0)")
    _fnPoll(pageDashboard, I_POLLS_TO_WATCH_AFTER_A_RUN)
    pageDashboard.evaluate(
        "() => VaibifyTestManager.fnRunCategoryTests(0, 'integrity')")
    _fnPoll(pageDashboard, I_POLLS_TO_WATCH_AFTER_A_RUN)
    _fnAssertNothingOnScreenEverSaidOtherwise(pageDashboard)
    assert pageDashboard.listPageErrors == []


def test_a_pipelines_test_result_never_moves_them_either(
    pageDashboard, serverHub, sStepDirectory,
):
    """The event says nothing of the category, and the page changes nothing."""
    _fnOpenTheStepHoldingLevelOne(pageDashboard, serverHub, sStepDirectory)
    _fnPoll(pageDashboard)
    pageDashboard.evaluate(_S_RECORD_EVERY_STATE)
    pageDashboard.evaluate(_S_DELIVER_THE_PIPELINES_TEST_RESULT)
    pageDashboard.wait_for_selector("text=Tests passed", timeout=15000)
    _fnPoll(pageDashboard, I_POLLS_TO_WATCH_AFTER_A_RUN)
    _fnAssertNothingOnScreenEverSaidOtherwise(pageDashboard)
    assert pageDashboard.listPageErrors == []
