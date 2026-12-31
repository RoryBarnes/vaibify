"""What the dependency scan found is shown where the researcher works.

The scan's verdict on a step is a Level 1 requirement, and the Level 1
section of a step is its workbench, not a list of requirement rows. The
row that carries the finding, its Dismiss button and the scan's own
state was once built on the requirement-row path, which Level 1 never
takes, so both controls existed in the source and on no screen. These
are claims about the SCREEN, and a Python test of the gate proves none
of them.

The real page loads the real poll, whose answer is altered in flight to
the shapes the server writes for each state, and the assertions read
what a researcher would see in the step's Level 1 section:

* an undeclared dependency is listed with its Dismiss button, and the
  click posts that finding;
* a scan that failed names the server's reason and offers the scan
  again;
* "Checking" is said only while the poll reports a scan in flight -- a
  changed script with no scan running names its reason instead;
* the unknown mark says what is unknown, never the stale-remote wording
  of a different requirement.

The page decides none of it: state, cause, reason and the running flag
all arrive on the poll.
"""

import json

import pytest

from tests.browser.conftest import fnOpenTheSeededHostWorkflow


pytestmark = pytest.mark.browser

I_STEP = 1
S_SCRIPT = "SecondStage/second.py"
S_DETAIL = f'.step-detail[data-index="{I_STEP}"]'
S_ROW = S_DETAIL + " .verification-block .undeclared-dependencies-row"
S_FAILED_REASON = (
    "the last dependency scan of this step failed (daemon unreachable)")
S_CHANGED_REASON = S_SCRIPT + " changed since the dependency scan"
S_CHECKING = (
    "Scanning this project's scripts for undeclared dependencies")


@pytest.fixture(autouse=True)
def fixtureDropClaimsBetweenTests(serverHub):
    """Give every claim back after each test.

    The hub is module-scoped and the page is not, so a test that
    claims the project and stops leaves it owned by a lease nobody
    holds; the symptom is a locked tile intercepting the next click.
    """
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
    """Drop every route before the page closes.

    A route callback still awaiting the real answer when its page is
    torn down raises ``TargetClosedError`` from inside Playwright's
    event loop, which reads like a product failure and is not one.
    """
    yield
    pageDashboard.unroute_all(behavior="ignoreErrors")


def _fdictFinding():
    return {
        "sUpstreamStepId": "make-numbers", "sMatchedOutput": "numbers.json",
        "sScannedPath": "../MakeNumbers/numbers.json",
        "sScriptPath": S_SCRIPT, "sScriptSha256": "0" * 64,
        "iLineNumber": 3, "sLoadFunction": "json.load"}


def _fdictBlocker(sCriterion, sState, sCause, sReason, listFindings):
    """A Level 1 blocker as the gate writes it for a dependency state."""
    return {
        "iLevel": 1, "iStepIndex": I_STEP, "sStepLabel": "A02",
        "sScope": "step", "sCriterion": sCriterion,
        "listOffendingFiles": [], "listOffendingUpstreamSteps": [],
        "sRemediationHint": "the server's sentence",
        "sDependencyState": sState, "sDependencyCause": sCause,
        "sDependencyReason": sReason,
        "listDependencyFindings": listFindings}


def _fnAlterThePoll(dictBody, dictState):
    """Rewrite the poll to carry one dependency state on the second step."""
    dictLevels = dictBody.setdefault("dictStepLevels", {}).setdefault(
        str(I_STEP), {})
    dictLevels["s1"] = {
        "sState": "partial", "iSatisfied": 2, "iTotal": 4,
        "bRegression": False, "listRequirements": [
            {"sName": "user-attestation", "bMet": False},
            {"sName": "timing-clean", "bMet": True},
            {"sName": "input-data-declared", "bMet": True},
            {"sName": "dependencies-reconciled",
             "bMet": dictState["bMet"]}]}
    dictBody["listBlockers"] = [
        dictEntry for dictEntry in dictBody.get("listBlockers", [])
        if dictEntry.get("iStepIndex") != I_STEP] + [dictState["dictBlocker"]]
    dictBody["bDependencyScanRunning"] = dictState["bRunning"]
    dictBody["iProofLevel"] = 0
    return dictBody


def _fdictUnreconciled():
    return {"bMet": False, "bRunning": False, "dictBlocker": _fdictBlocker(
        "dependency-unreconciled", "unreconciled", "", "",
        [_fdictFinding()])}


def _fdictNotCurrent(sCause, sReason, bRunning):
    return {"bMet": None, "bRunning": bRunning, "dictBlocker": _fdictBlocker(
        "dependency-scan-not-current", "not-current", sCause, sReason, [])}


def _fnInterceptThePoll(pageDashboard, dictHolder):
    """Answer every poll with the state the holder names at that moment.

    The conditional header is withheld from the real hub, so it always
    answers in full: a 304 has no body to alter.
    """
    def fnHandle(routePoll):
        dictHeaders = {
            sName: sValue
            for sName, sValue in routePoll.request.headers.items()
            if sName.lower() != "if-none-match"}
        responsePoll = routePoll.fetch(headers=dictHeaders)
        dictBody = _fnAlterThePoll(
            responsePoll.json(), dictHolder["dictState"])
        routePoll.fulfill(
            status=200, body=json.dumps(dictBody),
            headers={"content-type": "application/json",
                     "cache-control": "no-store"})
    pageDashboard.route("**/file-status*", fnHandle)


def _fnOpenTheStepUnder(pageDashboard, serverHub, dictState):
    dictHolder = {"dictState": dictState}
    _fnInterceptThePoll(pageDashboard, dictHolder)
    fnOpenTheSeededHostWorkflow(pageDashboard, serverHub)
    pageDashboard.click(f'.step-item[data-index="{I_STEP}"] .step-name')
    pageDashboard.wait_for_selector(S_ROW, timeout=30000)
    return dictHolder


def _fnPollNowUnder(pageDashboard, dictHolder, dictState, sExpectedText):
    """Change what the server answers, poll once, wait for the row to say so."""
    dictHolder["dictState"] = dictState
    pageDashboard.evaluate(
        "() => VaibifyPolling.fnPollFileStatusOnce("
        "VaibifyApp.fsGetContainerId())")
    pageDashboard.wait_for_function(
        "([sSelector, sText]) => { const elRow = "
        "document.querySelector(sSelector); return Boolean(elRow) && "
        "elRow.textContent.indexOf(sText) !== -1; }",
        arg=[S_ROW, sExpectedText], timeout=30000)


def _flistRecordPosts(pageDashboard, sUrlGlob, dictAnswer):
    """Answer a POST locally and return the list its bodies are kept in."""
    listPosted = []

    def fnHandle(routePost):
        listPosted.append({
            "sUrl": routePost.request.url,
            "sMethod": routePost.request.method,
            "dictBody": routePost.request.post_data_json})
        routePost.fulfill(
            status=200, content_type="application/json",
            body=json.dumps(dictAnswer))
    pageDashboard.route(sUrlGlob, fnHandle)
    return listPosted


@pytest.mark.falsification
def test_an_undeclared_dependency_is_listed_with_its_dismiss(
    pageDashboard, serverHub,
):
    """The finding and its Dismiss are in the Level 1 section, and it posts.

    Kills: leaving the row off the Level 1 workbench (the finding and
    both controls then exist on no screen).
    """
    listPosted = _flistRecordPosts(
        pageDashboard, "**/dependencies/dismiss",
        {"listDismissedDependencyFindings": []})
    _fnOpenTheStepUnder(pageDashboard, serverHub, _fdictUnreconciled())
    elRow = pageDashboard.locator(S_ROW)
    assert elRow.count() == 1
    assert elRow.locator(
        ".step-level-requirement-label").inner_text() == (
        "Undeclared dependencies")
    assert elRow.locator(".envelope-warn").count() == 1
    sText = elRow.inner_text()
    assert (S_SCRIPT + " reads ../MakeNumbers/numbers.json "
            "(make-numbers's numbers.json)") in sText, sText
    assert elRow.locator(".wf-rescan-dependencies").count() == 0
    elRow.locator(".wf-dismiss-dependency").click()
    pageDashboard.wait_for_selector(
        "text=Finding dismissed.", timeout=10000)
    assert len(listPosted) == 1, listPosted
    assert listPosted[0]["sMethod"] == "POST"
    assert listPosted[0]["sUrl"].endswith(
        f"/{I_STEP}/dependencies/dismiss"), listPosted[0]["sUrl"]
    assert listPosted[0]["dictBody"] == {
        "sScannedPath": "../MakeNumbers/numbers.json",
        "sUpstreamStepId": "make-numbers"}
    assert pageDashboard.listPageErrors == []


@pytest.mark.falsification
def test_checking_is_said_only_while_a_scan_is_in_flight(
    pageDashboard, serverHub,
):
    """A changed script with no scan running names its reason instead.

    Kills: saying "Checking" for every changed script, whether or not
    the poll reports a scan in flight.
    """
    dictHolder = _fnOpenTheStepUnder(
        pageDashboard, serverHub,
        _fdictNotCurrent("changed", S_CHANGED_REASON, True))
    elRow = pageDashboard.locator(S_ROW)
    assert S_CHECKING in elRow.inner_text()
    assert elRow.locator(".wf-rescan-dependencies").count() == 0
    assert elRow.locator(".wf-dismiss-dependency").count() == 0
    _fnPollNowUnder(
        pageDashboard, dictHolder,
        _fdictNotCurrent("changed", S_CHANGED_REASON, False),
        S_CHANGED_REASON)
    sText = elRow.inner_text()
    assert S_CHECKING not in sText, sText
    assert "Dependency scan not current: " + S_CHANGED_REASON + "." in sText
    assert elRow.locator(".wf-rescan-dependencies").inner_text() == (
        "Scan again")
    assert pageDashboard.listPageErrors == []


def test_a_failed_scan_names_its_reason_and_offers_the_scan_again(
    pageDashboard, serverHub,
):
    """The server's reason, a Scan again that posts, and never "Checking"."""
    listPosted = _flistRecordPosts(
        pageDashboard, "**/dependencies/rescan", {"dictSteps": {}})
    _fnOpenTheStepUnder(
        pageDashboard, serverHub,
        _fdictNotCurrent("scan-failed", S_FAILED_REASON, True))
    elRow = pageDashboard.locator(S_ROW)
    sText = elRow.inner_text()
    assert "Dependency scan not current: " + S_FAILED_REASON + "." in sText
    assert S_CHECKING not in sText, sText
    assert elRow.locator(".envelope-light-unknown").get_attribute(
        "title") == "Not checked against the current scripts yet"
    elRow.locator(".wf-rescan-dependencies").click()
    pageDashboard.wait_for_selector(
        "text=Dependencies rescanned.", timeout=10000)
    assert len(listPosted) == 1, listPosted
    assert listPosted[0]["sMethod"] == "POST"
    assert listPosted[0]["sUrl"].endswith("/dependencies/rescan")
    assert pageDashboard.listPageErrors == []


@pytest.mark.falsification
def test_a_script_outside_the_repository_is_offered_no_scan(
    pageDashboard, serverHub,
):
    """The reason is named, and the row offers no scan that cannot work.

    Kills: offering "Scan again" for a script no scan can ever read.
    """
    sReason = ("../../outsideTools/plot.py is outside the project "
               "repository, so vaibify cannot scan it")
    _fnOpenTheStepUnder(
        pageDashboard, serverHub,
        _fdictNotCurrent("outside-repository", sReason, False))
    elRow = pageDashboard.locator(S_ROW)
    sText = elRow.inner_text()
    assert "Dependency scan not current: " + sReason + "." in sText, sText
    assert elRow.locator(".wf-rescan-dependencies").count() == 0
    assert "Scan again" not in sText, sText
    assert pageDashboard.listPageErrors == []


@pytest.mark.falsification
def test_the_unknown_mark_says_what_is_unknown(pageDashboard, serverHub):
    """The requirement list names the scan, never a stale remote verify.

    Kills: giving this requirement's unknown mark the wording of a
    remote verify that has aged out.
    """
    _fnOpenTheStepUnder(
        pageDashboard, serverHub,
        _fdictNotCurrent("scan-failed", S_FAILED_REASON, False))
    pageDashboard.click(S_DETAIL + ' .step-level-info[data-level="1"]')
    pageDashboard.wait_for_selector(
        "#modalInfo .step-level-requirement-row", timeout=10000)
    listRows = pageDashboard.locator(
        "#modalInfo .step-level-requirement-row")
    dictMeaningByLabel = {}
    for iRow in range(listRows.count()):
        elRow = listRows.nth(iRow)
        dictMeaningByLabel[elRow.locator(
            ".step-level-requirement-label").inner_text()] = elRow.locator(
            ".step-level-requirement-meaning").inner_text()
    sMeaning = dictMeaningByLabel["No undeclared dependencies"]
    assert sMeaning == (
        "(hollow circle = not checked against the current scripts yet)")
    assert "remote verify" not in sMeaning
    assert pageDashboard.listPageErrors == []
