"""Every note about a step's test files ends at a control that acts on it.

Researcher-reported, on the way to Level 1 with a real project: a
warning said "Delete it if it is obsolete" with nothing to delete it
with; Run All Tests toasted "passed" while every badge stayed where it
was; a failed tier showed only an error toast and no output; and
Replace Tests left the earlier files it could not retire for the
researcher to find. The rule now: a glyph or note on a step leads to a
button that fixes it, or that records the judgment it needs.

* each file the hub proved no test command names gets a Delete button
  beside its note, and the button sends that name, after asking;
* a file whose coverage vaibify cannot read gets no button;
* a leftover in a tier the step does not need is named, as information;
* a run whose tests pass but cannot clear a held tier says why, in the
  hub's words;
* a failed tier offers its output and, where it compares outputs with
  recorded values, re-recording them; one tier's run shows its output;
* Replace Tests offers to delete the earlier files it kept.

Claims about the SCREEN: the real page runs against the real hub, each
poll's answer is altered in flight to what the hub sends for such a
step, and the routes the buttons call are answered here and recorded.
``testDeletingAnUnusedTestFile`` proves the hub's half.
"""

import json

import pytest

from tests.browser.hubTestAnswers import fdictAnswersTheHubGives
from tests.browser.conftest import (
    S_HOST_STEP_NAME, fnOpenTheSeededHostWorkflow,
)
from tests.browser.testAVerificationIsFollowedOnTheProjectBlock import (
    fixtureDropClaimsBetweenTests,  # noqa: F401 -- autouse fixture
)


pytestmark = pytest.mark.browser

S_OLD_INTEGRITY = "test_integrity_old.py"
S_OLD_QUALITATIVE = "test_qualitative_old.py"
S_PASSING_NOTE = (
    "test_integrity_old.py is in this step's tests folder but none of the "
    "step's test commands names it. Its last results still pass, but the "
    "step's test commands will not run it again, so when this step's "
    "outputs change its results will go out of date and the integrity "
    "tests will stop being current. Delete it if it is obsolete, or add "
    "it to the step's test commands.")
S_HELD_NOTE = (
    "test_integrity_old.py is in this step's tests folder but none of the "
    "step's test commands names it, so the integrity tests cannot pass. "
    "Delete it if it is obsolete, or add it to the step's test commands.")
S_UNKNOWN_NOTE = (
    "test_integrity_old.py has no current result, and vaibify cannot tell "
    "whether a test command runs it. Run the step's tests; if the "
    "integrity tests stay untested, delete the file if it is obsolete or "
    "add it to the step's test commands.")
S_UNNEEDED_NOTE = (
    "test_qualitative_old.py is in this step's tests folder, but this step "
    "does not need qualitative tests and none of its test commands names "
    "it. Delete it if it is left over.")
S_DELETED_MESSAGE = (
    "Deleted test_integrity_old.py and integrity_standards_old.json from "
    "step A01's tests folder.")
S_FAILED_OUTPUT = "E   AssertionError: fPeak: expected 1.5, got 2.25"
S_UNIT_TESTS_ROW = '.verification-row[data-approver="unitTest"][data-step="0"]'
S_DELETE_BUTTON = '.btn-delete-unused-test[data-file="%s"]'


@pytest.fixture(autouse=True)
def fixtureStopInterceptingRequests(pageDashboard):
    """Drop every route before the page closes."""
    yield
    pageDashboard.unroute_all(behavior="ignoreErrors")


def _fdictState(sState="passed", **dictOverrides):
    dictState = {
        "sState": sState, "iTotalTests": 4,
        "iCurrentTests": 4 if sState == "passed" else 0,
        "iFailedTests": 2 if sState == "failed" else 0,
        "bHasMarkerInfo": True, "bLegacy": False, "sNotCurrentBecause": "",
        "listNeverRunFiles": [], "listUndeclaredFiles": [],
        "listCoverageUnknownFiles": [], "sUnrunFilesNote": "",
        "listUndeclaredPassingFiles": [], "sUndeclaredPassingNote": "",
        "listUnneededTierFiles": [], "sUnneededTierNote": "",
    }
    dictState.update(dictOverrides)
    return dictState


_S_GIVE_THE_STEP_ITS_TESTS = """(dictVerification) => {
    const dictStep = VaibifyApp.fdictGetWorkflow().listSteps[0];
    const dictTests = {};
    ["Integrity", "Qualitative", "Quantitative"].forEach((sName) => {
        dictTests["dict" + sName] = {saCommands: [
            "python3 -m pytest tests/test_" + sName.toLowerCase() + "_x.py"]};
    });
    dictTests.dictQuantitative.sLastOutput = "%s";
    if (dictVerification.sQualitative === "unnecessary") {
        dictTests.dictQualitative = {saCommands: [],
            sNotApplicableReason: "The outputs have no column names."};
    }
    dictStep.dictTests = dictTests;
    dictStep.saTestCommands = ["python3 -m pytest tests/"];
    dictStep.dictVerification = dictVerification;
    VaibifyApp.fnRenderStepList();
}""" % S_FAILED_OUTPUT


def _fnOpenTheStepWithTheseTiers(pageDashboard, serverHub, dictStates,
                                 dictVerification=None):
    """Open the step with its Unit Tests showing, each poll carrying the states."""
    dictAllStates = {"integrity": _fdictState(), "qualitative": _fdictState(),
                     "quantitative": _fdictState()}
    dictAllStates.update(dictStates)
    dictHeld = dictVerification or {
        "sUnitTest": "passed", "sIntegrity": "passed",
        "sQualitative": "passed", "sQuantitative": "passed",
        "sUser": "passed"}
    # The reason is the researcher's own: the hub warns about one only
    # the generator stated, and these journeys are about the file notes.
    dictAnswers = fdictAnswersTheHubGives(
        dictHeld, ["qualitative"] if dictHeld.get(
            "sQualitative") == "unnecessary" else [],
        "The outputs have no column names.", "researcher")

    def fnHandle(routePoll):
        responsePoll = routePoll.fetch()
        dictBody = responsePoll.json()
        dictBody.setdefault("dictTestAnswersByStep", {})["0"] = dictAnswers
        dictBody["dictTestMarkers"] = {"0": {
            "dictMarker": {"sRunId": "run-one", "fTimestamp": 1.0,
                           "bHubStarted": True, "iExitStatus": 0,
                           "sRunAtUtc": "2026-10-07T00:00:00Z"},
            "dictCategoryStates": dictAllStates, "bStale": False}}
        routePoll.fulfill(response=responsePoll, body=json.dumps(dictBody),
                          headers={"content-type": "application/json"})
    pageDashboard.route("**/file-status*", fnHandle)
    fnOpenTheSeededHostWorkflow(pageDashboard, serverHub)
    pageDashboard.evaluate(_S_GIVE_THE_STEP_ITS_TESTS, dictHeld)
    pageDashboard.click(f'.step-item:has-text("{S_HOST_STEP_NAME}")')
    pageDashboard.wait_for_selector(S_UNIT_TESTS_ROW, timeout=15000)
    pageDashboard.click(S_UNIT_TESTS_ROW)
    pageDashboard.wait_for_selector(
        '.sub-test-row[data-approver="integrity"]', timeout=15000)


def _flistRecordPosts(pageDashboard, sPathEnd, dictAnswer):
    """Answer POSTs to one route here, and record each body."""
    listBodies = []

    def fnHandle(routeRequest):
        listBodies.append(json.loads(routeRequest.request.post_data or "{}"))
        routeRequest.fulfill(status=200, body=json.dumps(dictAnswer),
                             headers={"content-type": "application/json"})
    pageDashboard.route("**" + sPathEnd, fnHandle)
    return listBodies


def _fnWaitForPosts(pageDashboard, listBodies, iCount=1):
    for _ in range(200):
        if len(listBodies) >= iCount:
            return
        pageDashboard.wait_for_timeout(50)
    raise AssertionError(f"expected {iCount} request(s), saw {listBodies}")


# ------------------------------------------------ delete, from the note


@pytest.mark.falsification
def test_each_file_the_hub_names_gets_a_delete_button_that_sends_its_name(
    pageDashboard, serverHub,
):
    """Kills: drawing the notes without the Delete buttons beneath them."""
    _fnOpenTheStepWithTheseTiers(pageDashboard, serverHub, {
        "integrity": _fdictState(
            listUndeclaredPassingFiles=[S_OLD_INTEGRITY],
            sUndeclaredPassingNote=S_PASSING_NOTE)})
    listBodies = _flistRecordPosts(
        pageDashboard, "/delete-unused-test-files", {
            "listRemoved": [S_OLD_INTEGRITY, "integrity_standards_old.json"],
            "listKept": [], "sMessage": S_DELETED_MESSAGE})
    sButton = S_DELETE_BUTTON % S_OLD_INTEGRITY
    pageDashboard.wait_for_selector(sButton, timeout=20000)
    assert pageDashboard.locator(sButton).inner_text() == (
        "Delete " + S_OLD_INTEGRITY)
    pageDashboard.click(sButton)
    pageDashboard.wait_for_selector("#modalConfirm", timeout=10000)
    assert listBodies == [], "the button must ask before it deletes"
    pageDashboard.click("#btnConfirmOk")
    _fnWaitForPosts(pageDashboard, listBodies)
    assert listBodies == [{"listTestFileNames": [S_OLD_INTEGRITY]}]
    pageDashboard.locator(".toast", has_text=S_DELETED_MESSAGE).first.wait_for(
        state="visible", timeout=10000)
    assert pageDashboard.listPageErrors == []


def test_a_file_whose_coverage_is_unknown_gets_no_button(
    pageDashboard, serverHub,
):
    """The control: a file a command might run is named, never offered."""
    _fnOpenTheStepWithTheseTiers(pageDashboard, serverHub, {
        "integrity": _fdictState(
            "untested", listCoverageUnknownFiles=[S_OLD_INTEGRITY],
            sUnrunFilesNote=S_UNKNOWN_NOTE)}, {
        "sUnitTest": "untested", "sIntegrity": "untested",
        "sQualitative": "passed", "sQuantitative": "passed", "sUser": "passed"})
    pageDashboard.wait_for_selector(".test-unrun-files-note", timeout=20000)
    assert pageDashboard.locator(".btn-delete-unused-test").count() == 0
    assert pageDashboard.listPageErrors == []


@pytest.mark.falsification
def test_an_unneeded_tiers_leftover_is_named_and_offered(
    pageDashboard, serverHub,
):
    """Information, without a glyph, and a way to remove it.

    Kills: leaving the not-applicable tier's leftover note off its row.
    """
    _fnOpenTheStepWithTheseTiers(pageDashboard, serverHub, {
        "qualitative": _fdictState(
            listUnneededTierFiles=[S_OLD_QUALITATIVE],
            sUnneededTierNote=S_UNNEEDED_NOTE)}, {
        "sUnitTest": "passed", "sIntegrity": "passed",
        "sQualitative": "unnecessary", "sQuantitative": "passed",
        "sUser": "passed"})
    pageDashboard.wait_for_selector(".test-unneeded-tier-note", timeout=20000)
    elNote = pageDashboard.locator(".test-unneeded-tier-note").first
    assert elNote.inner_text() == S_UNNEEDED_NOTE
    assert elNote.locator(".test-undeclared-passing-glyph").count() == 0
    assert pageDashboard.locator(".unit-tests-warning-glyph").count() == 0
    assert pageDashboard.locator(
        S_DELETE_BUTTON % S_OLD_QUALITATIVE).count() == 1
    assert pageDashboard.listPageErrors == []


# ------------------------------------------ a run that cannot clear a tier


@pytest.mark.falsification
def test_a_run_that_cannot_clear_a_held_tier_says_why(
    pageDashboard, serverHub,
):
    """Kills: toasting a bare pass while a tier stays held by an unrun file."""
    _fnOpenTheStepWithTheseTiers(pageDashboard, serverHub, {
        "integrity": _fdictState(
            "untested", listUndeclaredFiles=[S_OLD_INTEGRITY],
            sUnrunFilesNote=S_HELD_NOTE)}, {
        "sUnitTest": "untested", "sIntegrity": "untested",
        "sQualitative": "passed", "sQuantitative": "passed", "sUser": "passed"})
    pageDashboard.wait_for_selector(".test-unrun-files-note", timeout=20000)
    _flistRecordPosts(pageDashboard, "/0/run-tests", {
        "bPassed": True, "iExitCode": 0, "sOutput": "3 passed",
        "dictCategoryResults": {}, "dictCategoryStates": {}})
    pageDashboard.evaluate("() => VaibifyTestManager.fnRunStepTests(0)")
    elToast = pageDashboard.locator(
        ".toast", has_text="The tests that ran passed.").first
    elToast.wait_for(state="visible", timeout=15000)
    assert S_HELD_NOTE in elToast.inner_text()
    assert pageDashboard.listPageErrors == []


# -------------------------------------------------------- a failed tier


@pytest.mark.falsification
def test_a_failed_tier_offers_its_output_and_rerecording(
    pageDashboard, serverHub,
):
    """Kills: a failed tier row with nothing under it but the red badge."""
    _fnOpenTheStepWithTheseTiers(pageDashboard, serverHub, {
        "quantitative": _fdictState("failed")}, {
        "sUnitTest": "failed", "sIntegrity": "passed",
        "sQualitative": "passed", "sQuantitative": "failed", "sUser": "passed"})
    sShow = '.btn-show-tier-output[data-category="quantitative"]'
    pageDashboard.wait_for_selector(sShow, timeout=20000)
    assert pageDashboard.locator(
        '.btn-rerecord-tier[data-category="quantitative"]').count() == 1
    assert pageDashboard.locator(
        '.btn-rerecord-tier[data-category="integrity"]').count() == 0
    pageDashboard.click(sShow)
    pageDashboard.locator("pre", has_text=S_FAILED_OUTPUT).first.wait_for(
        state="visible", timeout=10000)
    assert pageDashboard.listPageErrors == []


@pytest.mark.falsification
def test_running_one_tier_shows_its_output_in_the_viewer(
    pageDashboard, serverHub,
):
    """Kills: answering one tier's run with a toast and no output."""
    _fnOpenTheStepWithTheseTiers(pageDashboard, serverHub, {})
    sOutput = "E   AssertionError: fTail: expected 3.0, got 4.5 (single run)"
    _flistRecordPosts(pageDashboard, "/0/run-test-category", {
        "bPassed": False, "iExitCode": 1, "sOutput": sOutput,
        "dictCategoryStates": {}})
    pageDashboard.evaluate(
        "() => VaibifyTestManager.fnRunCategoryTests(0, 'quantitative')")
    pageDashboard.locator("pre", has_text=sOutput).first.wait_for(
        state="visible", timeout=15000)
    pageDashboard.locator(
        ".toast", has_text="The test output is in the viewer").first.wait_for(
            state="visible", timeout=10000)
    assert pageDashboard.listPageErrors == []


# ------------------------------------------------------- Replace Tests


@pytest.mark.falsification
def test_replace_tests_offers_to_delete_the_files_it_kept(
    pageDashboard, serverHub,
):
    """Kills: Replace Tests ending with kept files and only a toast."""
    _fnOpenTheStepWithTheseTiers(pageDashboard, serverHub, {})
    dictStep = pageDashboard.evaluate(
        "() => VaibifyApp.fdictGetWorkflow().listSteps[0]")
    _flistRecordPosts(pageDashboard, "/0/generate-test", {
        "bGenerated": True, "dictStep": dictStep,
        "dictIntegrity": {}, "dictQualitative": {}, "dictQuantitative": {},
        "sSupersededNotice": (
            "Kept test_integrity_old.py (it carries no vaibify stamp, so "
            "vaibify cannot tell whether it was edited). An earlier test "
            "file the regenerated tests replace stays in the tests folder; "
            "delete it if it is obsolete."),
        "listSupersededKeptFiles": [
            S_OLD_INTEGRITY, "integrity_standards_old.json"]})
    listDeletes = _flistRecordPosts(
        pageDashboard, "/delete-unused-test-files", {
            "listRemoved": [S_OLD_INTEGRITY], "listKept": [],
            "sMessage": S_DELETED_MESSAGE})
    _flistRecordPosts(pageDashboard, "/0/run-tests", {
        "bPassed": True, "iExitCode": 0, "sOutput": "3 passed",
        "dictCategoryResults": {}, "dictCategoryStates": {}})
    pageDashboard.evaluate("() => { VaibifyTestManager.fnGenerateTests(0); }")
    pageDashboard.wait_for_selector("#modalConfirm", timeout=10000)
    pageDashboard.click("#btnConfirmOk")
    pageDashboard.locator(
        "#modalConfirm h2", has_text="Delete the earlier test files too?"
    ).first.wait_for(state="visible", timeout=15000)
    pageDashboard.click("#btnConfirmOk")
    _fnWaitForPosts(pageDashboard, listDeletes)
    assert listDeletes == [{"listTestFileNames": [S_OLD_INTEGRITY]}]
    assert pageDashboard.listPageErrors == []
