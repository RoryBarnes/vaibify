"""The page draws the hub's level and test verdicts, and judges none.

The dashboard once decided a step's Level 1 for itself: its tests by a
fold that read only the three categories, its dependencies by a fold of
its own, and the theme's level by lowering the hub's wherever that
check failed. A step whose one test ran outside the categories was
drawn untested, its files orange and the theme at level 0, beside a
Level 1 the hub had granted (researcher's project, 2026-12-27). The
status check now lives in one place, the hub, and these are claims
about the SCREEN that a Python test of the gate cannot make:

* the theme carries the hub's level, whatever the step's own state in
  the page would once have said;
* the Unit Tests badge is the hub's verdict for the step, and a step
  the hub says need not answer has no Unit Tests row;
* a category with neither tests nor a stated reason reads "No tests",
  muted and never green, with the hub's sentence; one with a stated
  reason reads N/A and says whose reason it is;
* the researcher states a reason from the category's menu and withdraws
  it there, against the real hub, and opening the menu sends nothing.

The first three alter the real poll in flight to carry the fields the
hub writes; the last drives the real routes.
"""

import json

import pytest

from tests.browser.conftest import (
    S_HOST_STEP_NAME,
    fnOpenTheSeededHostWorkflow,
)
from tests.browser.hubTestAnswers import (
    fdictCategoryAnswer,
    fdictStepTestAnswers,
)


pytestmark = pytest.mark.browser

I_STEP = 0
S_STEP_ITEM = f'.step-item[data-index="{I_STEP}"]'
S_DETAIL = f'.step-detail[data-index="{I_STEP}"]'
S_UNIT_ROW = S_DETAIL + ' .verification-row[data-approver="unitTest"]'
S_UNIT_BADGE = S_UNIT_ROW + " .verification-badge"
S_REASON = "The outputs are free text with no column names to check."
S_GENERATOR_REASON = "The outputs hold no numeric values to compare."
S_ANSWER_ROUTE = "/test-category-not-applicable"


@pytest.fixture(autouse=True)
def fixtureDropClaimsBetweenTests(serverHub):
    """Give every claim back after each test (the hub is module-scoped)."""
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
    """Drop every route before the page closes."""
    yield
    pageDashboard.unroute_all(behavior="ignoreErrors")


def _fnInterceptThePoll(pageDashboard, dictHolder):
    """Answer every poll with the fields the holder names at that moment."""
    def fnHandle(routePoll):
        dictHeaders = {
            sName: sValue
            for sName, sValue in routePoll.request.headers.items()
            if sName.lower() != "if-none-match"}
        dictBody = routePoll.fetch(headers=dictHeaders).json()
        dictBody.update(dictHolder)
        routePoll.fulfill(
            status=200, body=json.dumps(dictBody),
            headers={"content-type": "application/json",
                     "cache-control": "no-store"})
    pageDashboard.route("**/file-status*", fnHandle)


def _fnPollOnce(pageDashboard):
    pageDashboard.evaluate(
        "() => VaibifyPolling.fnPollFileStatusOnce("
        "VaibifyApp.fsGetContainerId())")


def _fnOpenTheStep(pageDashboard, serverHub, dictHolder=None):
    """Open the seeded workflow and its first step, under these poll fields."""
    if dictHolder is not None:
        _fnInterceptThePoll(pageDashboard, dictHolder)
    fnOpenTheSeededHostWorkflow(pageDashboard, serverHub)
    pageDashboard.click(f'.step-item:has-text("{S_HOST_STEP_NAME}")')
    pageDashboard.wait_for_selector(S_DETAIL, timeout=15000)
    _fnPollOnce(pageDashboard)


def _fnWaitForText(pageDashboard, sSelector, sExpectedText):
    pageDashboard.wait_for_function(
        "([sSelector, sText]) => { const elFound = "
        "document.querySelector(sSelector); return Boolean(elFound) && "
        "elFound.textContent.indexOf(sText) !== -1; }",
        arg=[sSelector, sExpectedText], timeout=30000)


def _fsCategoryRow(sCategory):
    return S_DETAIL + f' .sub-test-row[data-approver="{sCategory}"]'


def _fnExpandTheUnitTests(pageDashboard):
    pageDashboard.click(S_UNIT_ROW)
    pageDashboard.wait_for_selector(
        _fsCategoryRow("qualitative"), state="visible", timeout=15000)


# ------------------------------------------------------- the hub's level


@pytest.mark.falsification
def test_the_theme_carries_the_hubs_level_whatever_the_page_holds(
    pageDashboard, serverHub,
):
    """The hub says Level 1; the page's own copy of the step says nothing.

    The step's one test command sits outside the three categories and
    the page holds no test result for it: the state in which the page's
    own check held the theme at level 0.

    Kills: the page lowering the hub's level by a check of its own on
    each step's categories.
    """
    dictHolder = {"iProofLevel": 1,
                  "dictTestAnswersByStep": {
                      str(I_STEP): fdictStepTestAnswers("passed")}}
    # The step is left closed: reaching Level 1 for the first time
    # collapses the step list, and this is a claim about the theme.
    _fnInterceptThePoll(pageDashboard, dictHolder)
    fnOpenTheSeededHostWorkflow(pageDashboard, serverHub)
    pageDashboard.evaluate(
        """() => {
            const dictStep = VaibifyApp.fdictGetWorkflow().listSteps[0];
            dictStep.saTestCommands = ["pytest tests/test_by_hand.py"];
            VaibifyApp.fnRenderStepList();
        }""")
    _fnPollOnce(pageDashboard)
    pageDashboard.wait_for_function(
        "() => document.body.classList.contains('proof-level-1')",
        timeout=30000)
    dictHolder["iProofLevel"] = 0
    _fnPollOnce(pageDashboard)
    pageDashboard.wait_for_function(
        "() => !document.body.classList.contains('proof-level-1')",
        timeout=30000)
    assert pageDashboard.listPageErrors == []


# ------------------------------------------------- the Unit Tests badge


@pytest.mark.falsification
def test_the_unit_tests_badge_is_the_hubs_verdict(pageDashboard, serverHub):
    """Each verdict the hub can give is drawn as given, in turn.

    The page's own copy of the step never changes, so nothing the badge
    shows can have come from it.

    Kills: the Unit Tests badge reading anything but the hub's verdict.
    """
    dictHolder = {"dictTestAnswersByStep": {
        str(I_STEP): fdictStepTestAnswers("unanswered")}}
    _fnOpenTheStep(pageDashboard, serverHub, dictHolder)
    for sVerdict, sText, sClass in (
        ("unanswered", "No tests", "state-unanswered"),
        ("passed", "Passed", "state-passed"),
        ("failed", "Failed", "state-failed"),
        ("untested", "Untested", "state-untested"),
        ("not-applicable", "N/A", "state-unnecessary"),
    ):
        dictHolder["dictTestAnswersByStep"] = {
            str(I_STEP): fdictStepTestAnswers(sVerdict)}
        _fnPollOnce(pageDashboard)
        _fnWaitForText(pageDashboard, S_UNIT_BADGE, sText)
        assert pageDashboard.locator(S_UNIT_BADGE).get_attribute(
            "class") == "verification-badge " + sClass, sVerdict
    assert pageDashboard.listPageErrors == []


def test_a_step_that_need_not_answer_has_no_unit_tests_row(
    pageDashboard, serverHub,
):
    """The hub says the step owes no answer and has no test: no row."""
    dictHolder = {"dictTestAnswersByStep": {
        str(I_STEP): fdictStepTestAnswers("passed")}}
    _fnOpenTheStep(pageDashboard, serverHub, dictHolder)
    _fnWaitForText(pageDashboard, S_UNIT_BADGE, "Passed")
    dictHolder["dictTestAnswersByStep"] = {
        str(I_STEP): fdictStepTestAnswers("not-required")}
    _fnPollOnce(pageDashboard)
    pageDashboard.wait_for_selector(
        S_UNIT_ROW, state="detached", timeout=30000)
    assert pageDashboard.listPageErrors == []


# ---------------------------------------------------- the category rows


@pytest.mark.falsification
def test_each_category_row_draws_the_hubs_answer(pageDashboard, serverHub):
    """No tests, a researcher's reason, and tests: each row says which.

    Kills: a stated reason drawn without saying whose reason it is.
    """
    dictHolder = {"dictTestAnswersByStep": {str(I_STEP): fdictStepTestAnswers(
        "unanswered", {
            "qualitative": fdictCategoryAnswer(
                "unanswered", sNote="No tests and no stated reason."),
            "quantitative": fdictCategoryAnswer(
                "not-applicable", S_REASON, "researcher")})}}
    _fnOpenTheStep(pageDashboard, serverHub, dictHolder)
    _fnExpandTheUnitTests(pageDashboard)
    sQualitative = _fsCategoryRow("qualitative")
    _fnWaitForText(
        pageDashboard, sQualitative + " .verification-badge", "No tests")
    assert pageDashboard.locator(
        sQualitative + " .verification-badge").get_attribute("class") == (
            "verification-badge state-unanswered")
    sQuantitative = _fsCategoryRow("quantitative")
    assert pageDashboard.locator(
        sQuantitative + " .verification-badge").get_attribute("class") == (
            "verification-badge state-unnecessary")
    listNotes = pageDashboard.locator(
        S_DETAIL + " .test-not-applicable-note").all_text_contents()
    assert "No tests and no stated reason." in listNotes
    assert "Not applicable (your reason): " + S_REASON in listNotes
    # The menu is offered where the hub says there are no tests, and
    # is on the row itself rather than revealed on hover.
    for sCategory, iExpected in (
            ("qualitative", 1), ("quantitative", 1), ("integrity", 0)):
        assert pageDashboard.locator(
            _fsCategoryRow(sCategory) + " .category-menu-btn"
        ).count() == iExpected, sCategory
    assert pageDashboard.locator(
        sQualitative + " .category-menu-btn").is_visible()
    dictHolder["dictTestAnswersByStep"][str(I_STEP)]["dictCategories"][
        "quantitative"] = fdictCategoryAnswer(
            "not-applicable", S_GENERATOR_REASON, "generator")
    _fnPollOnce(pageDashboard)
    _fnWaitForText(
        pageDashboard, S_DETAIL,
        "Not applicable (found by the test generator): "
        + S_GENERATOR_REASON)
    assert pageDashboard.listPageErrors == []


# ------------------------------------- a test outside the categories


def test_a_test_outside_the_categories_is_offered_its_category(
    pageDashboard, serverHub,
):
    """The hub names a command; the menu leads with it and sends it verbatim.

    The page composes no command: the one it sends is the one the hub
    offered for that category.
    """
    sCommand = "pytest tests/test_integrity.py"
    dictHolder = {"dictTestAnswersByStep": {str(I_STEP): fdictStepTestAnswers(
        "unanswered", {"integrity": dict(
            fdictCategoryAnswer(
                "unanswered", sNote="No tests and no stated reason."),
            sMovableCommand=sCommand,
            sMovableFile="tests/test_integrity.py")})}}
    listPosted = []

    def fnHandleMove(routeMove):
        listPosted.append(routeMove.request.post_data_json)
        routeMove.fulfill(
            status=200, body=json.dumps({
                "dictStep": {},
                "dictTestAnswers": fdictStepTestAnswers("untested")}),
            headers={"content-type": "application/json"})
    pageDashboard.route("**/api/steps/*/0/move-test-command", fnHandleMove)
    _fnOpenTheStep(pageDashboard, serverHub, dictHolder)
    _fnExpandTheUnitTests(pageDashboard)
    pageDashboard.click(_fsCategoryRow("integrity") + " .category-menu-btn")
    pageDashboard.wait_for_selector(
        "#rowOverflowMenu:not([hidden]) .picklist-item", timeout=10000)
    assert pageDashboard.locator(
        "#rowOverflowMenu .picklist-item").all_text_contents() == [
            "Move tests/test_integrity.py into Integrity Tests",
            "Not applicable\u2026"]
    assert listPosted == []
    pageDashboard.click("#rowOverflowMenu .picklist-item >> nth=0")
    pageDashboard.wait_for_selector(
        "text=Test moved into Integrity Tests.", timeout=15000)
    assert listPosted == [{"sCategory": "integrity", "sCommand": sCommand}]
    assert pageDashboard.listPageErrors == []


# --------------------------------------- stating a reason, on the real hub


def _fnChooseFromTheCategoryMenu(pageDashboard, sCategory, sItem):
    pageDashboard.click(_fsCategoryRow(sCategory) + " .category-menu-btn")
    pageDashboard.wait_for_selector(
        "#rowOverflowMenu:not([hidden]) .picklist-item", timeout=10000)
    pageDashboard.click(
        f'#rowOverflowMenu .picklist-item:has-text("{sItem}")')


def test_the_researcher_states_a_reason_and_withdraws_it(
    pageDashboard, serverHub,
):
    """Through the real routes: No tests, then N/A in their words, then back.

    The seeded step declares a data output and no tests, so the hub
    answers that each category has no tests and no reason. Opening the
    menu sends nothing; only the dialog's Save does.
    """
    listAnswerRequests = []
    pageDashboard.on("request", lambda request: (
        listAnswerRequests.append(request.method + " " + request.url)
        if S_ANSWER_ROUTE in request.url else None))
    _fnOpenTheStep(pageDashboard, serverHub)
    _fnWaitForText(pageDashboard, S_UNIT_BADGE, "No tests")
    _fnExpandTheUnitTests(pageDashboard)
    sBadge = _fsCategoryRow("qualitative") + " .verification-badge"
    _fnWaitForText(pageDashboard, sBadge, "No tests")
    _fnChooseFromTheCategoryMenu(
        pageDashboard, "qualitative", "Not applicable")
    pageDashboard.wait_for_selector("#modalReason", timeout=10000)
    assert "saved in the Project file and published" in (
        pageDashboard.locator("#modalReason").text_content())
    assert listAnswerRequests == []
    pageDashboard.fill("#inputReason", S_REASON)
    pageDashboard.click("#btnReasonConfirm")
    _fnWaitForText(pageDashboard, sBadge, "N/A")
    _fnWaitForText(
        pageDashboard, S_DETAIL, "Not applicable (your reason): " + S_REASON)
    assert len(listAnswerRequests) == 1
    assert listAnswerRequests[0].startswith("POST ")
    # Two categories still have no answer, so the step's badge does too.
    _fnWaitForText(pageDashboard, S_UNIT_BADGE, "No tests")
    _fnChooseFromTheCategoryMenu(
        pageDashboard, "qualitative", "Withdraw reason")
    _fnWaitForText(pageDashboard, sBadge, "No tests")
    assert len(listAnswerRequests) == 2
    assert listAnswerRequests[1].endswith(S_ANSWER_ROUTE + "/withdraw")
    assert pageDashboard.listPageErrors == []
    assert pageDashboard.listConsoleErrors == []
