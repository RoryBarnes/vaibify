"""A script-stale step another blocker outranks says the hub's sentence.

A step carries one Level 1 blocker, the highest-ranking criterion, so a
step that is script-stale AND, say, has a modified output shows the
output's sentence and hides the script's. The page used to fill that
gap itself: whenever the script status read "modified" it added "You
edited this step's script after its outputs were made". But "modified"
has causes that are no edited script -- a data file newer than the last
test run, a script that changed while the step ran, a script no run of
vaibify's has a record of -- and for each of them the page's sentence
was false while the hub's true one stayed hidden.

The hub now ships its own script-stale sentence with the step's script
status, and the page shows that and composes none. These are claims
about the SCREEN:

* the dominated step's warning carries the hub's sentence, verbatim,
  beside the dominant blocker's;
* a step whose status reads "modified" with no sentence from the hub
  gets no script sentence at all.

The sentence used is one no code composes, so a page that wrote its own
could not pass.
"""

import json

import pytest

from tests.browser.conftest import fnOpenTheSeededHostWorkflow
from tests.browser.testAVerificationIsFollowedOnTheProjectBlock import (
    fixtureDropClaimsBetweenTests,  # noqa: F401 -- autouse fixture
)
from vaibify.reproducibility.levelGates import S_OUTPUTS_MODIFIED_HINT


pytestmark = pytest.mark.browser

I_STEP = 1
S_CHANGED = "SecondStage/out.dat"
S_HUB_SENTENCE = (
    "SecondStage/second.py changed while the step was running; this is "
    "the hub's own sentence and no page composes it")
S_PAGE_COMPOSED_LINE = "You edited this step's script"
S_STEP_CELL = f'.step-item[data-index="{I_STEP}"] .step-regression-cell'


@pytest.fixture(autouse=True)
def fixtureStopInterceptingThePoll(pageDashboard):
    """Drop the poll route before the page closes."""
    yield
    pageDashboard.unroute_all(behavior="ignoreErrors")


def _fnAlterThePoll(dictBody, sScriptStaleHint):
    """Rewrite the poll: outputs-modified dominates a script-stale step."""
    sStep = str(I_STEP)
    dictBody.setdefault("dictStepLevels", {}).setdefault(sStep, {})["s1"] = {
        "sState": "partial", "iSatisfied": 6, "iTotal": 7,
        "bRegression": False,
        "listRequirements": [{"sName": "timing", "bMet": False}],
    }
    dictBody["listBlockers"] = [
        dictEntry for dictEntry in dictBody.get("listBlockers", [])
        if dictEntry.get("iStepIndex") != I_STEP] + [{
            "iLevel": 1, "iStepIndex": I_STEP, "sStepLabel": "A02",
            "sScope": "step", "sCriterion": "outputs-modified",
            "listOffendingFiles": [S_CHANGED],
            "listOffendingUpstreamSteps": [],
            "sRemediationHint": S_OUTPUTS_MODIFIED_HINT,
            "dictOffendingFileMarks": {S_CHANGED: "stale"}}]
    dictBody.setdefault("dictModifiedFilesByStep", {})[sStep] = [S_CHANGED]
    dictBody.setdefault("dictSignOffByStep", {})[sStep] = {
        "sUser": "passed", "sLastUserUpdate": "2026-01-01 00:00:00 UTC",
        "sStaleReason": ""}
    dictEntry = {"sStatus": "modified", "listStaleArtifacts": [{
        "sValidator": "test", "sCategory": "dataFile", "sPath": S_CHANGED}]}
    if sScriptStaleHint:
        dictEntry["sScriptStaleHint"] = sScriptStaleHint
    dictBody.setdefault("dictScriptStatus", {})[sStep] = dictEntry
    dictBody["iProofLevel"] = 0
    return dictBody


def _fdictOpenUnder(pageDashboard, serverHub, sScriptStaleHint):
    """Open the page on the altered poll; return the holder that steers it."""
    dictHolder = {"sScriptStaleHint": sScriptStaleHint}

    def fnHandle(routePoll):
        dictHeaders = {
            sName: sValue
            for sName, sValue in routePoll.request.headers.items()
            if sName.lower() != "if-none-match"}
        dictBody = _fnAlterThePoll(
            routePoll.fetch(headers=dictHeaders).json(),
            dictHolder["sScriptStaleHint"])
        routePoll.fulfill(
            status=200, body=json.dumps(dictBody),
            headers={"content-type": "application/json",
                     "cache-control": "no-store"})
    pageDashboard.route("**/file-status*", fnHandle)
    fnOpenTheSeededHostWorkflow(pageDashboard, serverHub)
    return dictHolder


def _fsWarningOnceItSays(pageDashboard, sExpected, bPresent=True):
    """Wait for the step's warning to carry (or drop) a sentence; return it."""
    pageDashboard.wait_for_function(
        "([sSelector, sText, bPresent]) => { const elCell = "
        "document.querySelector(sSelector); const sTitle = "
        "(elCell && elCell.getAttribute('title')) || ''; return "
        "sTitle.indexOf(sText[0]) !== -1 && "
        "(sTitle.indexOf(sText[1]) !== -1) === bPresent; }",
        arg=[S_STEP_CELL, [S_OUTPUTS_MODIFIED_HINT, sExpected], bPresent],
        timeout=30000)
    return pageDashboard.locator(S_STEP_CELL).first.get_attribute(
        "title") or ""


@pytest.mark.falsification
def test_a_dominated_script_stale_step_shows_the_hubs_sentence(
    pageDashboard, serverHub,
):
    """The hub's sentence is in the warning, once, and the page adds none.

    Kills: the page dropping the hub's script-stale sentence when
    another blocker owns the step.
    """
    _fdictOpenUnder(pageDashboard, serverHub, S_HUB_SENTENCE)
    sWarning = _fsWarningOnceItSays(pageDashboard, S_HUB_SENTENCE)
    assert sWarning.count(S_HUB_SENTENCE) == 1, sWarning
    assert sWarning.count(S_OUTPUTS_MODIFIED_HINT) == 1, sWarning
    assert S_PAGE_COMPOSED_LINE not in sWarning, sWarning
    assert pageDashboard.listPageErrors == []


def test_a_modified_status_with_no_sentence_from_the_hub_adds_none(
    pageDashboard, serverHub,
):
    """The page follows the hub: no sentence shipped, no sentence shown."""
    dictHolder = _fdictOpenUnder(pageDashboard, serverHub, S_HUB_SENTENCE)
    _fsWarningOnceItSays(pageDashboard, S_HUB_SENTENCE)
    dictHolder["sScriptStaleHint"] = ""
    pageDashboard.evaluate(
        "() => VaibifyPolling.fnPollFileStatusOnce("
        "VaibifyApp.fsGetContainerId())")
    sWarning = _fsWarningOnceItSays(
        pageDashboard, S_HUB_SENTENCE, bPresent=False)
    assert S_PAGE_COMPOSED_LINE not in sWarning, sWarning
    assert "script" not in sWarning.lower(), sWarning
    assert pageDashboard.listPageErrors == []
