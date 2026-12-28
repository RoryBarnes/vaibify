"""A test run shows the hub's verdict, and the tier says which file holds it back.

A test category counts every category-named file in the step's tests
folder. When one of them is run by no declared command, the command
exits 0 and the category is still untested. The page used to paint each
category from its command's exit status -- passed -- and the next poll
took that back, on every run. The row gave no reason either: the file
had old recorded results, so it was not in the never-run list.

These are claims about the SCREEN. The real page runs; the hub's
answers to the run and to the poll are replaced in flight with the
shapes the hub writes, and every value the page assigns to the
category is recorded, so a "passed" that lasted one frame is caught as
surely as one that stayed.

* a run that exits 0 never assigns "passed" to a category the hub's
  answer speaks for, and the row never shows it;
* where the hub's answer does not speak for the category, the exit
  status still decides, as before;
* the tier shows the hub's own sentence about the file no command
  runs, and does not also tell the researcher to "run it".
"""

import json

import pytest

from tests.browser.hubTestAnswers import fdictStepTestAnswers
from tests.browser.conftest import (
    S_HOST_STEP_NAME, fnOpenTheSeededHostWorkflow,
)


pytestmark = pytest.mark.browser

S_SERVER_SENTENCE = (
    "test_quantitative.py is in this step's tests folder but none of "
    "the step's test commands names it, so the quantitative tests "
    "cannot pass. Delete it if it is obsolete, or add it to the step's "
    "test commands.")
S_QUANTITATIVE_ROW = '.sub-test-row[data-approver="quantitative"]'
DICT_HELD_VERIFICATION = {
    "sUnitTest": "untested", "sIntegrity": "passed",
    "sQualitative": "passed", "sQuantitative": "untested",
    "sUser": "untested"}


@pytest.fixture(autouse=True)
def fixtureDropClaimsBetweenTests(serverHub):
    """Give every claim back after each test (the hub outlives the page)."""
    yield
    from vaibify.config.containerLock import fnReleaseContainerLock
    dictContainerOwners = serverHub.app.state.dictContainerOwners
    for _sName, recordOwner in list(dictContainerOwners.items()):
        fileHandle = getattr(recordOwner, "fileHandleLock", None)
        if fileHandle is not None:
            try:
                fnReleaseContainerLock(fileHandle)
            except OSError:
                pass
    dictContainerOwners.clear()
    serverHub.app.state.dictSessionOwner.clear()


@pytest.fixture(autouse=True)
def fixtureStopInterceptingRequests(pageDashboard):
    """Drop every route before the page closes (see the sibling tests)."""
    yield
    pageDashboard.unroute_all(behavior="ignoreErrors")


def _fdictState(sState, **dictExtra):
    dictState = {
        "sState": sState, "iTotalTests": 2, "bLegacy": False,
        "iCurrentTests": 2 if sState == "passed" else 1,
        "iFailedTests": 0, "bHasMarkerInfo": True,
        "sNotCurrentBecause": "", "listNeverRunFiles": [],
        "listUndeclaredFiles": [], "listCoverageUnknownFiles": [],
        "sUnrunFilesNote": "",
    }
    dictState.update(dictExtra)
    return dictState


def _fdictHeldBackQuantitative(**dictExtra):
    return _fdictState(
        "untested", listUndeclaredFiles=["test_quantitative.py"],
        sUnrunFilesNote=S_SERVER_SENTENCE, **dictExtra)


def _fdictPollMarkers(dictQuantitative):
    return {"0": {
        "dictMarker": {
            "sRunId": "run-one", "fTimestamp": 1.0,
            "sRunAtUtc": "2026-10-07T00:00:00Z", "iExitStatus": 0},
        "dictCategoryStates": {
            "integrity": _fdictState("passed"),
            "qualitative": _fdictState("passed"),
            "quantitative": dictQuantitative},
        "bStale": False,
    }}


def _fnAnswerEveryPollWith(pageDashboard, dictScript):
    """Alter each poll's answer to carry the markers the script holds."""
    def fnHandle(routePoll):
        responsePoll = routePoll.fetch()
        dictBody = responsePoll.json()
        dictBody["dictTestMarkers"] = dictScript["dictMarkers"]
        dictBody.setdefault("dictTestAnswersByStep", {})["0"] = (
            fdictStepTestAnswers("untested"))
        dictScript["iPolls"] += 1
        routePoll.fulfill(
            response=responsePoll, body=json.dumps(dictBody),
            headers={"content-type": "application/json"})
    pageDashboard.route("**/file-status*", fnHandle)


def _fnAnswerTheRunWith(pageDashboard, sUrlGlob, dictAnswer):
    """Answer a test-run request with the hub's shape, and nothing slower."""
    def fnHandle(routeRun):
        routeRun.fulfill(
            status=200, body=json.dumps(dictAnswer),
            headers={"content-type": "application/json"})
    pageDashboard.route(sUrlGlob, fnHandle)


_S_HOLD_THE_STEP_AND_RECORD_ASSIGNMENTS = """(dictVerification) => {
    const dictStep = VaibifyApp.fdictGetWorkflow().listSteps[0];
    dictStep.saTestCommands = ["python3 -m pytest tests/held.py"];
    dictStep.dictTests = Object.assign({}, dictStep.dictTests, {
        dictQuantitative: {saCommands: ["python3 -m pytest tests/held.py"]},
    });
    window.listQuantitativeAssignments = [];
    let sHeld = dictVerification.sQuantitative;
    Object.defineProperty(dictVerification, "sQuantitative", {
        enumerable: true, configurable: true,
        get: function () { return sHeld; },
        set: function (sValue) {
            window.listQuantitativeAssignments.push(sValue);
            sHeld = sValue;
        },
    });
    dictStep.dictVerification = dictVerification;
}"""


def _fnOpenTheStepHeldBack(
    pageDashboard, serverHub, dictQuantitative, sQuantitativeHeld="untested",
):
    dictScript = {
        "dictMarkers": _fdictPollMarkers(dictQuantitative), "iPolls": 0}
    _fnAnswerEveryPollWith(pageDashboard, dictScript)
    fnOpenTheSeededHostWorkflow(pageDashboard, serverHub)
    pageDashboard.evaluate(
        _S_HOLD_THE_STEP_AND_RECORD_ASSIGNMENTS,
        dict(DICT_HELD_VERIFICATION, sQuantitative=sQuantitativeHeld))
    pageDashboard.click(f'.step-item:has-text("{S_HOST_STEP_NAME}")')
    pageDashboard.click(
        '.verification-row[data-approver="unitTest"][data-step="0"]')
    pageDashboard.wait_for_selector(S_QUANTITATIVE_ROW, timeout=15000)
    return dictScript


def _fdictRunAnswer(dictCategoryStates=None, sUnitTest=None):
    dictAnswer = {
        "bPassed": True, "iExitCode": 0, "sOutput": "",
        "dictCategoryResults": {"dictQuantitative": {
            "bPassed": True, "sOutput": "2 passed", "sStdout": "2 passed",
            "sStderr": "", "iExitCode": 0}},
    }
    if dictCategoryStates is not None:
        dictAnswer["dictCategoryStates"] = dictCategoryStates
        dictAnswer["sUnitTest"] = sUnitTest
    return dictAnswer


def _flistAssignments(pageDashboard):
    return pageDashboard.evaluate("() => window.listQuantitativeAssignments")


def _fsQuantitativeBadge(pageDashboard):
    return pageDashboard.locator(
        S_QUANTITATIVE_ROW + " .verification-badge").inner_text()


@pytest.mark.falsification
def test_a_run_that_exits_zero_never_paints_a_held_back_category_passed(
    pageDashboard, serverHub,
):
    """The whole-step run's exit status is not the category's verdict.

    Kills: painting each category from its command's exit status when
    the hub's answer speaks for the category.
    """
    _fnOpenTheStepHeldBack(
        pageDashboard, serverHub, _fdictHeldBackQuantitative())
    _fnAnswerTheRunWith(pageDashboard, "**/api/steps/*/0/run-tests", (
        _fdictRunAnswer(
            {"quantitative": _fdictHeldBackQuantitative()}, "untested")))
    pageDashboard.evaluate("() => VaibifyTestManager.fnRunStepTests(0)")
    # The tests that ran passed, and the toast says why the held tier
    # did not move, in the hub's words (researcher-reported 2026-12-23).
    elToast = pageDashboard.locator(
        "#toastContainer .toast", has_text="The tests that ran passed.").first
    elToast.wait_for(state="visible", timeout=15000)
    assert S_SERVER_SENTENCE in elToast.inner_text()
    assert "passed" not in _flistAssignments(pageDashboard), (
        _flistAssignments(pageDashboard))
    dictVerification = pageDashboard.evaluate(
        "() => VaibifyApp.fdictGetWorkflow().listSteps[0].dictVerification")
    assert dictVerification["sQuantitative"] == "untested"
    assert dictVerification["sUnitTest"] == "untested"
    assert "Passed" not in _fsQuantitativeBadge(pageDashboard)
    assert pageDashboard.listPageErrors == []


def test_a_category_run_that_exits_zero_never_paints_it_passed_either(
    pageDashboard, serverHub,
):
    """The single-category run obeys the same rule."""
    _fnOpenTheStepHeldBack(
        pageDashboard, serverHub, _fdictHeldBackQuantitative())
    _fnAnswerTheRunWith(
        pageDashboard, "**/api/steps/*/0/run-test-category", dict(
            _fdictRunAnswer()["dictCategoryResults"]["dictQuantitative"],
            dictCategoryStates={
                "quantitative": _fdictHeldBackQuantitative()},
            sUnitTest="untested"))
    pageDashboard.evaluate(
        "() => VaibifyTestManager.fnRunCategoryTests(0, 'quantitative')")
    pageDashboard.wait_for_selector("text=Passed", timeout=15000)
    assert "passed" not in _flistAssignments(pageDashboard), (
        _flistAssignments(pageDashboard))
    assert "Passed" not in _fsQuantitativeBadge(pageDashboard)
    assert pageDashboard.listPageErrors == []


def test_where_the_hub_does_not_speak_for_the_category_the_exit_decides(
    pageDashboard, serverHub,
):
    """A category with no marker result keeps the exit status's verdict."""
    dictSilent = _fdictState("untested", bHasMarkerInfo=False)
    _fnOpenTheStepHeldBack(pageDashboard, serverHub, dictSilent)
    _fnAnswerTheRunWith(
        pageDashboard, "**/api/steps/*/0/run-tests", _fdictRunAnswer())
    pageDashboard.evaluate("() => VaibifyTestManager.fnRunStepTests(0)")
    pageDashboard.wait_for_selector("text=Tests passed", timeout=15000)
    assert _flistAssignments(pageDashboard) == ["passed"]
    assert pageDashboard.listPageErrors == []


@pytest.mark.falsification
def test_the_tier_shows_the_hubs_sentence_about_a_file_nothing_runs(
    pageDashboard, serverHub,
):
    """The row carries the hub's words, and no second note says "run it".

    The file is in the never-run list too: a file the marker never
    recorded can also be one no command runs, and "run it" is then no
    remedy. The hub's sentence is the only note.

    Kills: dropping the hub's unrun-files note from the tier row.
    """
    _fnOpenTheStepHeldBack(
        pageDashboard, serverHub, _fdictHeldBackQuantitative(
            listNeverRunFiles=["test_quantitative.py"]))
    pageDashboard.wait_for_selector(
        ".test-unrun-files-note", timeout=20000)
    assert pageDashboard.locator(
        ".test-unrun-files-note").inner_text() == S_SERVER_SENTENCE
    assert pageDashboard.locator(".sub-test-note").count() == 1
    assert pageDashboard.listPageErrors == []


def test_a_saved_and_run_test_shows_the_hubs_verdict_not_the_exit_status(
    pageDashboard, serverHub,
):
    """Accepting a test runs it; the step then reads what the hub answered.

    The viewer still says the test passed, which is what the command
    did. The step's unit-test verdict and its category come from the
    hub's answer, which knows another file of the category has no
    current result.
    """
    _fnOpenTheStepHeldBack(
        pageDashboard, serverHub, _fdictHeldBackQuantitative())
    _fnAnswerTheRunWith(
        pageDashboard, "**/api/steps/**/save-and-run-test", {
            "bPassed": True, "iExitCode": 0, "sOutput": "1 passed",
            "sStdout": "1 passed", "sStderr": "",
            "dictCategoryStates": {
                "quantitative": _fdictHeldBackQuantitative()},
            "sUnitTest": "untested"})
    pageDashboard.evaluate("""() => VaibifyFigureViewer.fnDisplayGeneratedTest(
        'MakeNumbers/tests/test_quantitative_new.py',
        'def testOne():\\n    assert True\\n', 0)""")
    pageDashboard.click("#viewportA .editor-toolbar .btn-primary")
    pageDashboard.wait_for_function(
        "() => document.getElementById('viewportA')"
        ".textContent.includes('All tests pass')", timeout=10000)
    assert "passed" not in _flistAssignments(pageDashboard), (
        _flistAssignments(pageDashboard))
    dictVerification = pageDashboard.evaluate(
        "() => VaibifyApp.fdictGetWorkflow().listSteps[0].dictVerification")
    assert dictVerification["sUnitTest"] == "untested"
    assert dictVerification["sQuantitative"] == "untested"
    assert pageDashboard.listPageErrors == []


def test_a_regeneration_says_which_earlier_file_it_kept(
    pageDashboard, serverHub,
):
    """The hub's sentence about a kept file reaches the researcher verbatim."""
    sNotice = (
        "Kept test_quantitative.py (it is not vaibify's unedited output). "
        "An earlier test file the regenerated tests replace stays in the "
        "tests folder; delete it if it is obsolete.")
    fnOpenTheSeededHostWorkflow(pageDashboard, serverHub)
    dictEmptyCategory = {"saCommands": [], "sFilePath": ""}
    pageDashboard.route(
        "**/api/steps/**/generate-test",
        lambda route: route.fulfill(
            status=200, content_type="application/json",
            body=json.dumps({
                "bGenerated": True, "sSupersededNotice": sNotice,
                "dictIntegrity": dict(dictEmptyCategory),
                "dictQualitative": dict(dictEmptyCategory),
                "dictQuantitative": dict(dictEmptyCategory)})))
    pageDashboard.evaluate(
        "() => { VaibifyApp.fdictGetWorkflow().listSteps[0]"
        ".saTestCommands = []; VaibifyTestManager.fnGenerateTests(0); }")
    sSelector = "#toastContainer .toast.warning"
    pageDashboard.wait_for_function(
        "(s) => Array.from(document.querySelectorAll(s)).some("
        "e => e.textContent.includes('Kept test_quantitative.py'))",
        arg=sSelector, timeout=10000)
    sToast = next(
        sText for sText in pageDashboard.locator(sSelector).all_text_contents()
        if "Kept test_quantitative.py" in sText)
    assert sNotice in sToast, sToast
    assert pageDashboard.listPageErrors == []


_S_DELIVER_A_PIPELINE_TEST_RESULT = """(dictVerdict) => {
    VaibifyPipelineRunner.fnHandlePipelineEvent(Object.assign({
        sType: "testResult", iStepNumber: 1, sResult: "passed",
        sOutput: "2 passed",
        dictCategoryResults: {
            dictQuantitative: {sStatus: "passed", sOutput: "2 passed"},
        },
    }, dictVerdict));
}"""


@pytest.mark.falsification
def test_a_pipeline_runs_event_never_paints_a_held_back_category_passed(
    pageDashboard, serverHub,
):
    """A Run Step's testResult event is applied like a route's answer.

    The event arrives through the page's own pipeline dispatcher. Its
    exit statuses say passed; the hub's states on the same event say
    the category is held back, and those are what the page applies.

    Kills: painting each category from the event's exit status when
    the event's states speak for the category.
    """
    _fnOpenTheStepHeldBack(
        pageDashboard, serverHub, _fdictHeldBackQuantitative())
    pageDashboard.evaluate(_S_DELIVER_A_PIPELINE_TEST_RESULT, {
        "dictCategoryStates": {"quantitative": _fdictHeldBackQuantitative()},
        "sUnitTest": "untested"})
    pageDashboard.wait_for_selector("text=Tests passed", timeout=15000)
    assert "passed" not in _flistAssignments(pageDashboard), (
        _flistAssignments(pageDashboard))
    dictVerification = pageDashboard.evaluate(
        "() => VaibifyApp.fdictGetWorkflow().listSteps[0].dictVerification")
    assert dictVerification["sQuantitative"] == "untested"
    assert dictVerification["sUnitTest"] == "untested"
    assert "Passed" not in _fsQuantitativeBadge(pageDashboard)
    assert pageDashboard.listPageErrors == []


def test_a_pipeline_event_with_no_verdict_is_painted_from_its_exit_status(
    pageDashboard, serverHub,
):
    """Where the event carries no states, the exit status decides as before."""
    _fnOpenTheStepHeldBack(
        pageDashboard, serverHub,
        _fdictState("untested", bHasMarkerInfo=False))
    pageDashboard.evaluate(_S_DELIVER_A_PIPELINE_TEST_RESULT, {})
    pageDashboard.wait_for_selector("text=Tests passed", timeout=15000)
    assert _flistAssignments(pageDashboard) == ["passed"]
    dictVerification = pageDashboard.evaluate(
        "() => VaibifyApp.fdictGetWorkflow().listSteps[0].dictVerification")
    assert dictVerification["sUnitTest"] == "passed"
    assert pageDashboard.listPageErrors == []


# ------------------------------- the hub's verdict is stored as given


S_NO_MARKER_VERDICT = (
    "The test exited 0. No recorded result of this run counts toward "
    "the step's test categories, so it did not change the step's "
    "unit-test verdict. Run the step's tests to judge the step.")


def _fdictAxes(sQuantitative, sUnitTest):
    return {"sUnitTest": sUnitTest, "sIntegrity": "passed",
            "sQualitative": "passed", "sQuantitative": sQuantitative}


def _fdictSilentQuantitative():
    return _fdictState("untested", bHasMarkerInfo=False)


def _fbIsTheStepSave(requestSent):
    return requestSent.method == "PUT" and "/api/steps/" in requestSent.url


@pytest.mark.falsification
def test_a_category_the_hub_calls_error_is_stored_and_drawn_as_error(
    pageDashboard, serverHub,
):
    """A refused standards file is the hub's ``error``, not the page's ``failed``.

    The answer's category result says only that the category did not
    pass, and the marker says nothing of it. The hub's own axes say
    ``error``. The page stores that and draws that: it never infers a
    verdict from the result. It once sent the verdict back to the hub
    as well, which is how a ``failed`` of its own making was saved over
    the hub's ``error``; the hub has already recorded the run, and the
    page now sends nothing.

    Kills: painting a category from its result when the answer carries
    the hub's test axes.
    """
    _fnOpenTheStepHeldBack(
        pageDashboard, serverHub, _fdictSilentQuantitative())
    dictAnswer = _fdictRunAnswer()
    dictAnswer.update(
        bPassed=False, iExitCode=1, dictCategoryStates={},
        sUnitTest="failed", dictTestAxes=_fdictAxes("error", "failed"))
    dictAnswer["dictCategoryResults"]["dictQuantitative"].update(
        bPassed=False, iExitCode=1, sOutput="the standards file is not JSON")
    _fnAnswerTheRunWith(
        pageDashboard, "**/api/steps/*/0/run-tests", dictAnswer)
    listStepSaves = []
    pageDashboard.on("request", lambda requestSent: listStepSaves.append(
        requestSent.url) if _fbIsTheStepSave(requestSent) else None)
    pageDashboard.evaluate("() => VaibifyTestManager.fnRunStepTests(0)")
    pageDashboard.wait_for_selector("text=Tests FAILED", timeout=15000)
    assert _flistAssignments(pageDashboard) == ["error"]
    assert "Error" in _fsQuantitativeBadge(pageDashboard)
    assert "Failed" not in _fsQuantitativeBadge(pageDashboard)
    assert listStepSaves == []
    assert pageDashboard.listPageErrors == []


def test_a_category_runs_standards_refusal_is_stored_as_error_too(
    pageDashboard, serverHub,
):
    """The single-category run obeys the same rule, and takes the hub's aggregate."""
    _fnOpenTheStepHeldBack(
        pageDashboard, serverHub, _fdictSilentQuantitative())
    _fnAnswerTheRunWith(pageDashboard, "**/api/steps/*/0/run-test-category", {
        "bPassed": False, "iExitCode": 1, "sStdout": "",
        "sOutput": "the standards file is not JSON",
        "sStderr": "the standards file is not JSON",
        "dictTestAxes": _fdictAxes("error", "untested")})
    pageDashboard.evaluate(
        "() => VaibifyTestManager.fnRunCategoryTests(0, 'quantitative')")
    pageDashboard.wait_for_selector(
        '#toastContainer .toast:has-text("Quantitative Tests failed")',
        timeout=15000)
    assert _flistAssignments(pageDashboard) == ["error"]
    dictVerification = pageDashboard.evaluate(
        "() => VaibifyApp.fdictGetWorkflow().listSteps[0].dictVerification")
    assert dictVerification["sUnitTest"] == "untested"
    assert "Error" in _fsQuantitativeBadge(pageDashboard)
    assert pageDashboard.listPageErrors == []


@pytest.mark.falsification
def test_a_pipeline_event_never_replaces_the_hubs_error_with_an_exit_status(
    pageDashboard, serverHub,
):
    """The step shows ``error``; a pipeline run's exit status does not unsay it.

    The event's exit statuses say the category passed. The axes on the
    same event are the hub's, and they still say ``error``.

    Kills: ignoring the hub's test axes on an event, which leaves the
    aggregate to the event's exit status.
    """
    _fnOpenTheStepHeldBack(
        pageDashboard, serverHub, _fdictSilentQuantitative(),
        sQuantitativeHeld="error")
    pageDashboard.evaluate(_S_DELIVER_A_PIPELINE_TEST_RESULT, {
        "dictTestAxes": _fdictAxes("error", "untested")})
    pageDashboard.wait_for_selector("text=Tests passed", timeout=15000)
    assert "passed" not in _flistAssignments(pageDashboard)
    dictVerification = pageDashboard.evaluate(
        "() => VaibifyApp.fdictGetWorkflow().listSteps[0].dictVerification")
    assert dictVerification["sQuantitative"] == "error"
    assert dictVerification["sUnitTest"] == "untested"
    assert "Error" in _fsQuantitativeBadge(pageDashboard)
    assert pageDashboard.listPageErrors == []


@pytest.mark.falsification
def test_an_event_with_no_hub_axes_still_leaves_an_error_alone(
    pageDashboard, serverHub,
):
    """Even with nothing from the hub, an exit status is not a hub verdict.

    Kills: letting the exit status replace an axis the hub left at
    error when the event carries no axes.
    """
    _fnOpenTheStepHeldBack(
        pageDashboard, serverHub, _fdictSilentQuantitative(),
        sQuantitativeHeld="error")
    pageDashboard.evaluate(_S_DELIVER_A_PIPELINE_TEST_RESULT, {})
    pageDashboard.wait_for_selector("text=Tests passed", timeout=15000)
    assert _flistAssignments(pageDashboard) == []
    assert "Error" in _fsQuantitativeBadge(pageDashboard)
    assert pageDashboard.listPageErrors == []


@pytest.mark.falsification
def test_a_saved_test_with_no_marker_verdict_says_so_under_its_result(
    pageDashboard, serverHub,
):
    """The command passed; the hub says that is not the step's verdict.

    The viewer reports the command, as it always did. Beneath it the
    hub's own sentence says no recorded result counted, and the step's
    unit-test verdict is the one the hub sent, not a pass.

    Kills: dropping the hub's sentence from the saved test's result.
    """
    _fnOpenTheStepHeldBack(
        pageDashboard, serverHub, _fdictSilentQuantitative())
    _fnAnswerTheRunWith(
        pageDashboard, "**/api/steps/**/save-and-run-test", {
            "bPassed": True, "iExitCode": 0, "sOutput": "1 passed",
            "sStdout": "1 passed", "sStderr": "",
            "dictCategoryStates": {}, "sUnitTest": "untested",
            "dictTestAxes": _fdictAxes("untested", "untested"),
            "sNoMarkerVerdict": S_NO_MARKER_VERDICT})
    pageDashboard.evaluate("""() => VaibifyFigureViewer.fnDisplayGeneratedTest(
        'MakeNumbers/tests/testOne.py',
        'def testOne():\\n    assert True\\n', 0)""")
    pageDashboard.click("#viewportA .editor-toolbar .btn-primary")
    pageDashboard.wait_for_selector(
        "#viewportA .test-no-marker-verdict", timeout=10000)
    assert pageDashboard.locator(
        "#viewportA .test-no-marker-verdict").inner_text() == (
            S_NO_MARKER_VERDICT)
    assert "All tests pass" in pageDashboard.locator(
        "#viewportA").inner_text()
    dictVerification = pageDashboard.evaluate(
        "() => VaibifyApp.fdictGetWorkflow().listSteps[0].dictVerification")
    assert dictVerification["sUnitTest"] == "untested"
    assert "passed" not in _flistAssignments(pageDashboard)
    assert pageDashboard.listPageErrors == []
