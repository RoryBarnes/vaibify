"""A test file no command names is warned about on screen, and Level 1 stays.

The hub knows of a test file that none of the step's test commands
names and whose last results still pass. Nothing is held back, so the
step holds Level 1. The hub writes one sentence about the file, and
the researcher must meet it in the two places they look:

* under the category's row, as a note, while the row still reads
  Passed;
* in the step's warning column, as an ORANGE glyph whose tooltip
  carries the same sentence. Red is for a failure, and this is none.

And the Level 1 cell beside that glyph still reads attained: a warning
that quietly cost the level would be a demotion nobody announced.

These are claims about the SCREEN. The real page runs against the real
hub; each poll's answer is altered in flight to what the hub sends for
such a step (``testAnUnnamedTestFileThatStillPassesIsWarnedAbout``
proves that answer against the real poll, the real gate and a real
marker). The page is given the hub's sentence and nothing to judge.
"""

import json

import pytest

from tests.browser.conftest import (
    S_HOST_STEP_NAME, fnOpenTheSeededHostWorkflow,
)
from tests.browser.testAVerificationIsFollowedOnTheProjectBlock import (
    fixtureDropClaimsBetweenTests,  # noqa: F401 -- autouse fixture
)


pytestmark = pytest.mark.browser

S_HUB_SENTENCE = (
    "test_integrity_old.py is in this step's tests folder but none of "
    "the step's test commands names it. Its last results still pass, "
    "but the step's test commands will not run it again, so when this "
    "step's outputs change its results will go out of date and the "
    "integrity tests will stop being current. Delete it if it is "
    "obsolete, or add it to the step's test commands.")
S_FIRST_STEP_ROW = '.step-item[data-index="0"]'
S_WARNING_CELL = S_FIRST_STEP_ROW + " .step-regression-cell"
S_LEVEL_ONE_CELL = S_FIRST_STEP_ROW + ' .step-level-cell[data-level="1"]'
S_INTEGRITY_ROW = '.sub-test-row[data-approver="integrity"]'
S_NOTE = ".test-undeclared-passing-note"
LIST_LEVEL_ONE_REQUIREMENTS = [
    "sUnitTest", "sIntegrity", "sQualitative", "sQuantitative",
    "user-attestation", "timing-clean", "input-data-declared"]


@pytest.fixture(autouse=True)
def fixtureStopInterceptingRequests(pageDashboard):
    """Drop every route before the page closes."""
    yield
    pageDashboard.unroute_all(behavior="ignoreErrors")


def _fdictState(sNote=""):
    return {
        "sState": "passed", "iTotalTests": 4, "iCurrentTests": 4,
        "iFailedTests": 0, "bHasMarkerInfo": True, "bLegacy": False,
        "sNotCurrentBecause": "", "listNeverRunFiles": [],
        "listUndeclaredFiles": [], "listCoverageUnknownFiles": [],
        "sUnrunFilesNote": "", "sUndeclaredPassingNote": sNote,
        "listUndeclaredPassingFiles": (
            ["test_integrity_old.py"] if sNote else []),
    }


def _fdictAlterThePoll(dictBody, sIntegrityNote):
    """Rewrite the poll to a step that holds Level 1 with every test passed."""
    dictBody["dictTestMarkers"] = {"0": {
        "dictMarker": {
            "sRunId": "run-one", "fTimestamp": 1.0, "bHubStarted": True,
            "sRunAtUtc": "2026-10-07T00:00:00Z", "iExitStatus": 0},
        "dictCategoryStates": {
            "integrity": _fdictState(sIntegrityNote),
            "qualitative": _fdictState(), "quantitative": _fdictState()},
        "bStale": False,
    }}
    dictBody.setdefault("dictStepLevels", {}).setdefault("0", {})["s1"] = {
        "sState": "attained", "bRegression": False,
        "iSatisfied": len(LIST_LEVEL_ONE_REQUIREMENTS),
        "iTotal": len(LIST_LEVEL_ONE_REQUIREMENTS),
        "listRequirements": [
            {"sName": sName, "bMet": True}
            for sName in LIST_LEVEL_ONE_REQUIREMENTS],
    }
    dictBody["listBlockers"] = [
        dictBlocker for dictBlocker in dictBody.get("listBlockers", [])
        if dictBlocker.get("iStepIndex") != 0]
    dictBody.get("dictStepLevelWarnings", {}).pop("0", None)
    return dictBody


_S_HOLD_THE_STEP_AT_PASSED = """() => {
    const dictStep = VaibifyApp.fdictGetWorkflow().listSteps[0];
    const dictTests = {};
    ["Integrity", "Qualitative", "Quantitative"].forEach((sName) => {
        dictTests["dict" + sName] = {saCommands: [
            "python3 -m pytest tests/test_" + sName.toLowerCase() + "_x.py"]};
    });
    dictStep.dictTests = dictTests;
    dictStep.saTestCommands = ["python3 -m pytest tests/"];
    dictStep.dictVerification = {
        sUnitTest: "passed", sIntegrity: "passed", sQualitative: "passed",
        sQuantitative: "passed", sUser: "passed"};
    VaibifyApp.fnRenderStepList();
}"""


def _fnOpenTheStepHoldingLevelOne(pageDashboard, serverHub, sIntegrityNote):
    """Open the step as the hub describes it, with its test rows showing."""
    def fnHandle(routePoll):
        responsePoll = routePoll.fetch()
        dictBody = _fdictAlterThePoll(responsePoll.json(), sIntegrityNote)
        routePoll.fulfill(
            response=responsePoll, body=json.dumps(dictBody),
            headers={"content-type": "application/json"})
    pageDashboard.route("**/file-status*", fnHandle)
    fnOpenTheSeededHostWorkflow(pageDashboard, serverHub)
    pageDashboard.evaluate(_S_HOLD_THE_STEP_AT_PASSED)
    pageDashboard.wait_for_selector(
        S_LEVEL_ONE_CELL + ".level-cell-attained", timeout=20000)
    pageDashboard.click(f'.step-item:has-text("{S_HOST_STEP_NAME}")')
    pageDashboard.click(
        '.verification-row[data-approver="unitTest"][data-step="0"]')
    pageDashboard.wait_for_selector(S_INTEGRITY_ROW, timeout=15000)


@pytest.mark.falsification
def test_the_categorys_row_shows_the_hubs_sentence_and_still_reads_passed(
    pageDashboard, serverHub,
):
    """The note is the hub's words, under a row that has not changed its badge.

    Kills: dropping the hub's warning note from the category's row.
    """
    _fnOpenTheStepHoldingLevelOne(pageDashboard, serverHub, S_HUB_SENTENCE)
    pageDashboard.wait_for_selector(S_NOTE, timeout=20000)
    assert pageDashboard.locator(S_NOTE).count() == 1
    assert pageDashboard.locator(S_NOTE).inner_text() == S_HUB_SENTENCE
    assert "Passed" in pageDashboard.locator(
        S_INTEGRITY_ROW + " .verification-badge").inner_text()
    assert pageDashboard.listPageErrors == []


@pytest.mark.falsification
def test_the_warning_column_is_orange_with_the_sentence_and_level_one_stands(
    pageDashboard, serverHub,
):
    """Told in the warning column, in orange, beside an attained Level 1 cell.

    Kills: leaving the hub's warning out of the step's warning column.
    """
    _fnOpenTheStepHoldingLevelOne(pageDashboard, serverHub, S_HUB_SENTENCE)
    pageDashboard.wait_for_selector(
        S_WARNING_CELL + ".regression-warning-orange", timeout=20000)
    elWarning = pageDashboard.locator(S_WARNING_CELL).first
    sClasses = elWarning.get_attribute("class") or ""
    assert "regression-warning-red" not in sClasses, sClasses
    assert elWarning.inner_text().strip() == "⚠"
    assert S_HUB_SENTENCE in (elWarning.get_attribute("title") or "")
    sLevelClasses = pageDashboard.locator(
        S_LEVEL_ONE_CELL).first.get_attribute("class") or ""
    assert "level-cell-attained" in sLevelClasses, sLevelClasses
    assert pageDashboard.locator(
        S_LEVEL_ONE_CELL + " .level-cell-favicon").count() == 1
    assert pageDashboard.listPageErrors == []


def test_without_the_hubs_sentence_there_is_no_note_and_no_glyph(
    pageDashboard, serverHub,
):
    """The control: the same step, with nothing from the hub, shows nothing."""
    _fnOpenTheStepHoldingLevelOne(pageDashboard, serverHub, "")
    assert pageDashboard.locator(S_NOTE).count() == 0
    sClasses = pageDashboard.locator(
        S_WARNING_CELL).first.get_attribute("class") or ""
    assert "regression-warning" not in sClasses, sClasses
    assert "level-cell-attained" in (pageDashboard.locator(
        S_LEVEL_ONE_CELL).first.get_attribute("class") or "")
    assert pageDashboard.listPageErrors == []


def test_a_test_runs_answer_puts_the_same_note_on_the_row(
    pageDashboard, serverHub,
):
    """The sentence rides a run's answer too, and the row draws it from there."""
    _fnOpenTheStepHoldingLevelOne(pageDashboard, serverHub, "")
    pageDashboard.unroute_all(behavior="ignoreErrors")
    pageDashboard.route(
        "**/api/steps/*/0/run-test-category",
        lambda routeRun: routeRun.fulfill(
            status=200, headers={"content-type": "application/json"},
            body=json.dumps({
                "bPassed": True, "iExitCode": 0, "sOutput": "4 passed",
                "sStdout": "4 passed", "sStderr": "",
                "dictCategoryStates": {
                    "integrity": _fdictState(S_HUB_SENTENCE)},
                "sUnitTest": "passed", "dictTestAxes": {
                    "sUnitTest": "passed", "sIntegrity": "passed",
                    "sQualitative": "passed", "sQuantitative": "passed"}})))
    pageDashboard.route(
        "**/file-status*", lambda routePoll: routePoll.abort())
    pageDashboard.evaluate(
        "() => VaibifyTestManager.fnRunCategoryTests(0, 'integrity')")
    pageDashboard.wait_for_selector(S_NOTE, timeout=20000)
    assert pageDashboard.locator(S_NOTE).inner_text() == S_HUB_SENTENCE
    assert pageDashboard.listPageErrors == []
