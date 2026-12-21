"""Why a sign-off went stale is said under the researcher's own row.

The Level 1 gate writes one sentence for a stale sign-off, naming the
script that changed when one did. That sentence rides on the step's
blocker, and a blocker is hidden whenever another criterion ranks above
it, so the poll ships the same sentence beside the sign-off and the
Level 1 workbench draws it under the badge it explains. These are
claims about the SCREEN, which no Python test of the gate proves.

The real page loads the real poll, whose answer is altered in flight to
carry a sign-off the server voided, and the assertions read the step's
Level 1 section:

* a stale sign-off shows the server's sentence, verbatim;
* a sign-off that stands shows no such line, and neither does a stale
  one the server sent no sentence for.

The sentence used is one no code composes, so a page that wrote its own
could not pass.
"""

import json

import pytest

from tests.browser.conftest import fnOpenTheSeededHostWorkflow


pytestmark = pytest.mark.browser

I_STEP = 1
S_DETAIL = f'.step-detail[data-index="{I_STEP}"]'
S_BLOCK = S_DETAIL + " .verification-block"
S_REASON = S_BLOCK + " .sign-off-stale-reason"
S_SERVER_SENTENCE = (
    "SecondStage/second.py changed since you signed off; this is the "
    "server's own sentence and no page composes it")
S_SIGNED_AT = "2026-01-02 03:04:05 UTC"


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


def _fdictSignOff(sUser, sStaleReason):
    return {"sUser": sUser, "sLastUserUpdate": S_SIGNED_AT,
            "sStaleReason": sStaleReason}


def _fnInterceptThePoll(pageDashboard, dictHolder):
    """Answer every poll with the sign-off the holder names at that moment.

    The conditional header is withheld from the real hub, so it always
    answers in full: a 304 has no body to alter.
    """
    def fnHandle(routePoll):
        dictHeaders = {
            sName: sValue
            for sName, sValue in routePoll.request.headers.items()
            if sName.lower() != "if-none-match"}
        dictBody = routePoll.fetch(headers=dictHeaders).json()
        dictBody.setdefault("dictSignOffByStep", {})[str(I_STEP)] = (
            dictHolder["dictSignOff"])
        routePoll.fulfill(
            status=200, body=json.dumps(dictBody),
            headers={"content-type": "application/json",
                     "cache-control": "no-store"})
    pageDashboard.route("**/file-status*", fnHandle)


def _fdictOpenTheStepUnder(pageDashboard, serverHub, dictSignOff):
    dictHolder = {"dictSignOff": dictSignOff}
    _fnInterceptThePoll(pageDashboard, dictHolder)
    fnOpenTheSeededHostWorkflow(pageDashboard, serverHub)
    pageDashboard.click(f'.step-item[data-index="{I_STEP}"] .step-name')
    pageDashboard.wait_for_selector(S_BLOCK, timeout=30000)
    return dictHolder


def _fnPollNowUnder(pageDashboard, dictHolder, dictSignOff, bLineExpected):
    """Change what the server answers, poll once, wait for the line to follow."""
    dictHolder["dictSignOff"] = dictSignOff
    pageDashboard.evaluate(
        "() => VaibifyPolling.fnPollFileStatusOnce("
        "VaibifyApp.fsGetContainerId())")
    pageDashboard.wait_for_function(
        "([sSelector, bExpected]) => "
        "Boolean(document.querySelector(sSelector)) === bExpected",
        arg=[S_REASON, bLineExpected], timeout=30000)


@pytest.mark.falsification
def test_a_stale_sign_off_shows_the_servers_sentence_under_its_row(
    pageDashboard, serverHub,
):
    """The line is in the Level 1 section and carries the server's words.

    Kills: leaving the server's sentence off the workbench, where the
    step's blocker is the only place it could be read.
    """
    _fdictOpenTheStepUnder(
        pageDashboard, serverHub, _fdictSignOff("stale", S_SERVER_SENTENCE))
    pageDashboard.wait_for_selector(S_REASON, timeout=30000)
    elLine = pageDashboard.locator(S_REASON)
    assert elLine.count() == 1
    assert elLine.inner_text().strip() == "⚠ " + S_SERVER_SENTENCE
    assert pageDashboard.listPageErrors == []


def test_a_sign_off_that_stands_or_has_no_sentence_shows_no_line(
    pageDashboard, serverHub,
):
    """The line follows the server: gone when the sign-off stands again."""
    dictHolder = _fdictOpenTheStepUnder(
        pageDashboard, serverHub, _fdictSignOff("stale", S_SERVER_SENTENCE))
    pageDashboard.wait_for_selector(S_REASON, timeout=30000)
    _fnPollNowUnder(
        pageDashboard, dictHolder, _fdictSignOff("passed", ""), False)
    assert pageDashboard.locator(S_REASON).count() == 0
    _fnPollNowUnder(
        pageDashboard, dictHolder,
        _fdictSignOff("stale", S_SERVER_SENTENCE), True)
    _fnPollNowUnder(
        pageDashboard, dictHolder, _fdictSignOff("stale", ""), False)
    assert pageDashboard.locator(S_REASON).count() == 0
    assert pageDashboard.listPageErrors == []
