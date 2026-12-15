"""The page renders the server's modified-file list and keeps no copy of its own.

The server drops a step's modified-file entry once the poll measures the
bytes the step's newest test run recorded. The page learned a step's
verification only from the invalidation list, which names steps whose
state got WORSE, so a dropped entry stayed on screen ("Output files
changed after you verified") until the page was reloaded. The poll now
ships every step's stored list (``dictModifiedFilesByStep``) and the
page renders it, in both directions.

The real page loads the real poll, altered in flight to the case under
test, and the page's own state is read after it has applied two polls.
"""

import json

import pytest

from tests.browser.conftest import fnOpenTheSeededHostWorkflow
from tests.browser.testAVerificationIsFollowedOnTheProjectBlock import (
    fixtureDropClaimsBetweenTests,  # noqa: F401 -- autouse fixture
)

pytestmark = pytest.mark.browser

S_LEFTOVER = "StepOne/leftover.dat"
S_CHANGED = "StepOne/changed.dat"
I_POLLS_TO_APPLY = 2

_S_FLAG_STEP_ZERO = """(sPath) => {
    const dictStep = VaibifyApp.fdictGetWorkflow().listSteps[0];
    dictStep.dictVerification = Object.assign(
        {}, dictStep.dictVerification || {},
        {listModifiedFiles: [sPath]});
}"""

_S_STEP_ZERO_MODIFIED = """() => VaibifyApp.fdictGetWorkflow()
    .listSteps[0].dictVerification.listModifiedFiles || []"""


@pytest.fixture(autouse=True)
def fixtureStopInterceptingThePoll(pageDashboard):
    """Drop the poll route before the page closes."""
    yield
    pageDashboard.unroute_all(behavior="ignoreErrors")


def _flistModifiedAfterPollsSaying(pageDashboard, serverHub, listServer):
    """Answer every poll with the server's list for step 0; read the page's."""
    listPolls = []

    def fnHandle(routePoll):
        responsePoll = routePoll.fetch()
        dictBody = responsePoll.json()
        dictBody.setdefault("dictModifiedFilesByStep", {})["0"] = listServer
        listPolls.append(True)
        routePoll.fulfill(
            response=responsePoll, body=json.dumps(dictBody),
            headers={"content-type": "application/json"})

    fnOpenTheSeededHostWorkflow(pageDashboard, serverHub)
    pageDashboard.evaluate(_S_FLAG_STEP_ZERO, S_LEFTOVER)
    pageDashboard.route("**/file-status*", fnHandle)
    iTarget = I_POLLS_TO_APPLY + 1
    for _ in range(160):
        if len(listPolls) >= iTarget:
            break
        pageDashboard.wait_for_timeout(250)
    assert len(listPolls) >= iTarget, "the page stopped polling"
    pageDashboard.wait_for_timeout(500)
    return pageDashboard.evaluate(_S_STEP_ZERO_MODIFIED)


@pytest.mark.falsification
def testAnEntryTheServerDroppedLeavesThePage(pageDashboard, serverHub):
    """Kills: the page not applying the server's shipped modified-file list."""
    assert _flistModifiedAfterPollsSaying(
        pageDashboard, serverHub, []) == []
    assert pageDashboard.listPageErrors == []


def testAnEntryTheServerHoldsReachesThePage(pageDashboard, serverHub):
    assert _flistModifiedAfterPollsSaying(
        pageDashboard, serverHub, [S_CHANGED]) == [S_CHANGED]
    assert pageDashboard.listPageErrors == []
