"""A step whose own files changed shows the server's sentence, once.

The ``outputs-modified`` blocker names the files a step's record says
changed. The step's warning renders the blocker's sentence only when the
page knows the criterion, and the page also composed its own "Output
files changed after you verified" line from the same record. So the
page must know the criterion -- or the warning vanishes -- and must not
add its own line beside the server's -- or the screen says it twice, in
words the server did not choose.

The real page loads the real poll, altered in flight to what the server
sends for a step whose own output changed.
"""

import json

import pytest

from tests.browser.conftest import fnOpenTheSeededHostWorkflow
from tests.browser.testAVerificationIsFollowedOnTheProjectBlock import (
    fixtureDropClaimsBetweenTests,  # noqa: F401 -- autouse fixture
)
from vaibify.reproducibility.levelGates import S_OUTPUTS_MODIFIED_HINT

pytestmark = pytest.mark.browser

S_CHANGED = "StepOne/out.dat"
S_PAGE_COMPOSED_LINE = "Output files changed"
S_FIRST_STEP_CELL = '.step-item[data-index="0"] .step-regression-cell'


@pytest.fixture(autouse=True)
def fixtureStopInterceptingThePoll(pageDashboard):
    """Drop the poll route before the page closes."""
    yield
    pageDashboard.unroute_all(behavior="ignoreErrors")


def _fnAlterThePollToAChangedOutput(dictBody):
    """Rewrite the poll to what a step with one changed output answers."""
    dictBody.setdefault("dictStepLevels", {}).setdefault("0", {})["s1"] = {
        "sState": "partial", "iSatisfied": 6, "iTotal": 7,
        "bRegression": False,
        "listRequirements": [{"sName": "timing", "bMet": False}],
    }
    dictBody["listBlockers"] = [{
        "iLevel": 1, "iStepIndex": 0, "sStepLabel": "A01",
        "sScope": "step", "sCriterion": "outputs-modified",
        "listOffendingFiles": [S_CHANGED], "listOffendingUpstreamSteps": [],
        "sRemediationHint": S_OUTPUTS_MODIFIED_HINT,
        "dictOffendingFileMarks": {S_CHANGED: "stale"},
    }]
    dictBody.setdefault("dictModifiedFilesByStep", {})["0"] = [S_CHANGED]
    dictBody.setdefault("dictSignOffByStep", {})["0"] = {
        "sUser": "passed", "sLastUserUpdate": "2026-01-01 00:00:00 UTC"}
    dictBody["iProofLevel"] = 0
    return dictBody


def _fsWarningOfTheChangedStep(pageDashboard, serverHub):
    """Open the page on the altered poll; return step 0's warning text."""
    def fnHandle(routePoll):
        responsePoll = routePoll.fetch()
        dictBody = _fnAlterThePollToAChangedOutput(responsePoll.json())
        routePoll.fulfill(
            response=responsePoll, body=json.dumps(dictBody),
            headers={"content-type": "application/json"})
    pageDashboard.route("**/file-status*", fnHandle)
    fnOpenTheSeededHostWorkflow(pageDashboard, serverHub)
    pageDashboard.wait_for_function(
        "(sFile) => ((VaibifyApp.fdictGetWorkflow().listSteps[0]"
        ".dictVerification || {}).listModifiedFiles || []).includes(sFile)",
        arg=S_CHANGED, timeout=20000,
    )
    pageDashboard.wait_for_timeout(500)
    elCell = pageDashboard.locator(S_FIRST_STEP_CELL).first
    return elCell.get_attribute("title") or ""


@pytest.mark.falsification
def testTheServersSentenceIsTheStepsWarning(pageDashboard, serverHub):
    """Kills: a page that does not know the outputs-modified criterion."""
    sWarning = _fsWarningOfTheChangedStep(pageDashboard, serverHub)
    assert sWarning.count(S_OUTPUTS_MODIFIED_HINT) == 1, sWarning
    assert pageDashboard.listPageErrors == []


@pytest.mark.falsification
def testThePageAddsNoLineOfItsOwn(pageDashboard, serverHub):
    """Kills: the page composing its own line beside the server's."""
    sWarning = _fsWarningOfTheChangedStep(pageDashboard, serverHub)
    assert S_PAGE_COMPOSED_LINE not in sWarning, sWarning
    assert pageDashboard.listPageErrors == []
