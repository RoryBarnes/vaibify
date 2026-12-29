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
S_GENERATOR_WARNING = (
    "The reason this step has no quantitative tests is the test "
    "generator's, and nobody has checked it. If it is right, state it "
    "yourself from this category's menu. If it is wrong, add the tests.")
S_UNIT_GLYPH = S_UNIT_ROW + " .unit-tests-warning-glyph"
S_CATEGORY_NOTE = S_DETAIL + " .test-not-applicable-note"
S_BANNER_WARNING = S_STEP_ITEM + " .step-regression-cell"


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
    dictHolder = {"iProofLevel": 0,
                  "dictTestAnswersByStep": {
                      str(I_STEP): fdictStepTestAnswers("passed")}}
    # The hub says Level 1 only once the workflow is open, and the step
    # is left closed: reaching Level 1 for the first time collapses the
    # step list, which hid the step the open waits for whenever the
    # first poll landed before it looked (it did, under Firefox).
    _fnInterceptThePoll(pageDashboard, dictHolder)
    fnOpenTheSeededHostWorkflow(pageDashboard, serverHub)
    pageDashboard.evaluate(
        """() => {
            const dictStep = VaibifyApp.fdictGetWorkflow().listSteps[0];
            dictStep.saTestCommands = ["pytest tests/test_by_hand.py"];
            VaibifyApp.fnRenderStepList();
        }""")
    dictHolder["iProofLevel"] = 1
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


# ------------------------------------- a reason nobody has checked


_S_COLOR_OF = (
    "(sSelector) => getComputedStyle("
    "document.querySelector(sSelector)).color")
_S_WARNING_COLOR = """() => {
    const elProbe = document.createElement("span");
    elProbe.style.color = "var(--color-orange)";
    document.body.appendChild(elProbe);
    const sColor = getComputedStyle(elProbe).color;
    elProbe.remove();
    return sColor;
}"""


def _fdictHolderWithAGeneratorsReason():
    """Quantitative is answered only by the generator's reason, and warned about."""
    return {"dictTestAnswersByStep": {str(I_STEP): fdictStepTestAnswers(
        "passed", {"quantitative": fdictCategoryAnswer(
            "not-applicable", S_GENERATOR_REASON, "generator",
            sWarning=S_GENERATOR_WARNING)})}}


@pytest.mark.falsification
def test_a_reason_only_the_generator_stated_is_flagged_on_the_unit_tests_row(
    pageDashboard, serverHub,
):
    """Opening the step shows the glyph on Unit Tests, and the banner is not told.

    The researcher's ruling (2026-12-28): the alert belongs where the
    step is opened, not at the banner level.

    Kills: the Unit Tests row drawing no glyph for a warning on a category's answer.
    """
    _fnOpenTheStep(
        pageDashboard, serverHub, _fdictHolderWithAGeneratorsReason())
    pageDashboard.wait_for_selector(
        S_UNIT_GLYPH, state="visible", timeout=30000)
    elGlyph = pageDashboard.locator(S_UNIT_GLYPH)
    assert elGlyph.inner_text().strip() == "⚠"
    assert elGlyph.get_attribute("title") == S_GENERATOR_WARNING
    assert pageDashboard.evaluate(_S_COLOR_OF, S_UNIT_GLYPH) == (
        pageDashboard.evaluate(_S_WARNING_COLOR))
    assert pageDashboard.locator(_fsCategoryRow("quantitative")).count() == 0, (
        "the glyph must show with the Unit Tests row still closed")
    assert S_GENERATOR_WARNING not in (pageDashboard.locator(
        S_BANNER_WARNING).first.get_attribute("title") or "")
    assert pageDashboard.listPageErrors == []


@pytest.mark.falsification
def test_the_category_carries_the_warning_until_the_researcher_states_the_reason(
    pageDashboard, serverHub,
):
    """The category's note has the glyph and the hub's sentence; a researcher's has neither.

    Kills: the category's note drawing no glyph for the hub's warning.
    """
    dictHolder = _fdictHolderWithAGeneratorsReason()
    _fnOpenTheStep(pageDashboard, serverHub, dictHolder)
    _fnExpandTheUnitTests(pageDashboard)
    _fnWaitForText(pageDashboard, S_CATEGORY_NOTE, S_GENERATOR_WARNING)
    sNoteGlyph = S_CATEGORY_NOTE + " .test-category-warning-glyph"
    assert pageDashboard.locator(sNoteGlyph).inner_text().strip() == "⚠"
    assert pageDashboard.evaluate(_S_COLOR_OF, sNoteGlyph) == (
        pageDashboard.evaluate(_S_WARNING_COLOR))
    assert pageDashboard.locator(
        S_CATEGORY_NOTE + " .test-category-warning-text"
    ).inner_text() == S_GENERATOR_WARNING
    assert ("Not applicable (found by the test generator): "
            + S_GENERATOR_REASON) in pageDashboard.locator(
                S_CATEGORY_NOTE).inner_text()
    assert pageDashboard.locator(
        _fsCategoryRow("quantitative") + " .verification-badge"
    ).get_attribute("class") == "verification-badge state-unnecessary"
    dictHolder["dictTestAnswersByStep"][str(I_STEP)]["dictCategories"][
        "quantitative"] = fdictCategoryAnswer(
            "not-applicable", S_REASON, "researcher")
    _fnPollOnce(pageDashboard)
    _fnWaitForText(
        pageDashboard, S_CATEGORY_NOTE,
        "Not applicable (your reason): " + S_REASON)
    assert pageDashboard.locator(
        S_DETAIL + " .test-category-warning-glyph").count() == 0
    assert pageDashboard.locator(S_UNIT_GLYPH).count() == 0
    assert pageDashboard.listPageErrors == []


# ------------------------------------- a test outside the categories


@pytest.mark.falsification
def test_a_test_outside_the_categories_is_offered_its_category(
    pageDashboard, serverHub,
):
    """The hub names a command; the menu leads with it and sends it verbatim.

    The page composes no command: the one it sends is the one the hub
    offered for that category. It sends the fingerprint of the workflow
    it held when the menu opened, which the hub compares before it
    writes: the route names the step by position.

    Kills: sending a category answer without the fingerprint the page
    read.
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
    sFingerprintHeld = pageDashboard.evaluate(
        "() => VaibifyApp.fsGetWorkflowFingerprint()")
    assert sFingerprintHeld
    pageDashboard.click("#rowOverflowMenu .picklist-item >> nth=0")
    pageDashboard.wait_for_selector(
        "text=Test moved into Integrity Tests.", timeout=15000)
    assert listPosted == [{
        "sCategory": "integrity", "sCommand": sCommand,
        "sBaseFingerprint": sFingerprintHeld}]
    assert pageDashboard.listPageErrors == []


# --------------------------------------- stating a reason, on the real hub


def _fnChooseFromTheCategoryMenu(pageDashboard, sCategory, sItem):
    pageDashboard.click(_fsCategoryRow(sCategory) + " .category-menu-btn")
    pageDashboard.wait_for_selector(
        "#rowOverflowMenu:not([hidden]) .picklist-item", timeout=10000)
    pageDashboard.click(
        f'#rowOverflowMenu .picklist-item:has-text("{sItem}")')


_S_REPLACE_THE_STEP = """() => {
    const listSteps = VaibifyApp.fdictGetWorkflow().listSteps;
    listSteps[0] = Object.assign({}, listSteps[0]);
}"""


@pytest.mark.falsification
def test_a_reason_typed_while_the_step_was_replaced_is_not_sent(
    pageDashboard, serverHub,
):
    """The reason dialog re-checks its step when the researcher saves.

    The dialog stays open for as long as the researcher types, and the
    route names the step by position. The step at that position is
    replaced while the dialog is open; Save sends nothing and says why.

    Kills: sending the reason without checking the step the menu was
    opened for.
    """
    listAnswerRequests = []
    pageDashboard.on("request", lambda request: (
        listAnswerRequests.append(request.method + " " + request.url)
        if S_ANSWER_ROUTE in request.url else None))
    _fnOpenTheStep(pageDashboard, serverHub)
    _fnWaitForText(pageDashboard, S_UNIT_BADGE, "No tests")
    _fnExpandTheUnitTests(pageDashboard)
    _fnChooseFromTheCategoryMenu(
        pageDashboard, "qualitative", "Not applicable")
    pageDashboard.wait_for_selector("#modalReason", timeout=10000)
    pageDashboard.evaluate(_S_REPLACE_THE_STEP)
    pageDashboard.fill("#inputReason", S_REASON)
    pageDashboard.click("#btnReasonConfirm")
    pageDashboard.wait_for_selector(
        "text=The project changed while this was open", timeout=15000)
    assert listAnswerRequests == []
    assert pageDashboard.listPageErrors == []


_S_READ_THE_VERDICT_HELD_FOR_POSITION_ZERO = (
    "(VaibifyApp.fdictStepTestAnswers(0) || {}).sTestVerdict || ''")
_S_REORDER_AND_READ_THE_VERDICT = """async () => {
    await VaibifyApp.fnReorderStep(0, 1);
    return %s;
}""" % _S_READ_THE_VERDICT_HELD_FOR_POSITION_ZERO


@pytest.mark.falsification
def test_a_reordered_page_draws_no_answer_keyed_by_the_old_position(
    pageDashboard, serverHub,
):
    """After the page moves a step, no row holds another step's verdict.

    The hub's answers are keyed by position. The page's reorder puts
    another step at position 0, and the verdict the page held for that
    position is read in the same task, before any poll can answer: it
    is gone, not the moved step's.

    Kills: keeping the hub's position-keyed answers after the page
    reorders its steps.
    """
    dictHolder = {"dictTestAnswersByStep": {
        str(I_STEP): fdictStepTestAnswers("passed")}}
    _fnOpenTheStep(pageDashboard, serverHub, dictHolder)
    _fnWaitForText(pageDashboard, S_UNIT_BADGE, "Passed")
    listSteps = pageDashboard.evaluate(
        "() => VaibifyApp.fdictGetWorkflow().listSteps")
    assert len(listSteps) >= 2
    pageDashboard.route(
        "**/api/steps/*/reorder", lambda routeReorder: routeReorder.fulfill(
            status=200, headers={"content-type": "application/json"},
            body=json.dumps({"listSteps": [
                listSteps[1], listSteps[0]] + listSteps[2:]})))
    assert pageDashboard.evaluate(
        "() => " + _S_READ_THE_VERDICT_HELD_FOR_POSITION_ZERO) == "passed"
    assert pageDashboard.evaluate(_S_REORDER_AND_READ_THE_VERDICT) == ""
    assert pageDashboard.listPageErrors == []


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
