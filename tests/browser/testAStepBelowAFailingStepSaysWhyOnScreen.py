"""A step held back by an upstream step says so, and does not show Level 1.

The hub gives a step below one that does not hold Level 1 its own
blocker (``upstream-below-level-one``) and fails its upstream
requirement (``testAStepIsNoMoreSelfConsistentThanItsInputs`` proves
that against the real gate). These are claims about the SCREEN:

* the step's warning column carries an orange glyph whose tooltip is
  the hub's sentence naming the upstream step;
* its Level 1 cell does not read attained;
* its Dependencies row reads failed, so the glyph can be followed to
  the row that names the step holding it back;
* when the step's own blocker wins the glyph (awaiting sign-off), the
  hub's upstream sentence is still in the tooltip.

The real page runs against the real hub; each poll's answer is altered
in flight to what the hub sends for such a step.
"""

import json

import pytest

from vaibify.gui import dependencyEdges
from tests.browser.conftest import fnOpenTheSeededHostWorkflow
from tests.browser.testAVerificationIsFollowedOnTheProjectBlock import (
    fixtureDropClaimsBetweenTests,  # noqa: F401 -- autouse fixture
)


pytestmark = pytest.mark.browser

I_STEP = 1
S_ROW = f'.step-item[data-index="{I_STEP}"]'
S_WARNING_CELL = S_ROW + " .step-regression-cell"
S_LEVEL_ONE_CELL = S_ROW + ' .step-level-cell[data-level="1"]'
S_DEPS_ROW = (f'.verification-row[data-approver="deps"]'
              f'[data-step="{I_STEP}"] .verification-badge')
S_HUB_SENTENCE = (
    "A01 does not hold Level 1, and this step uses its outputs: it "
    "cannot hold Level 1 until that step does. Open A01 to see what "
    "holds it back.")


@pytest.fixture(autouse=True)
def fixtureStopInterceptingRequests(pageDashboard):
    """Drop every route before the page closes."""
    yield
    pageDashboard.unroute_all(behavior="ignoreErrors")


def _fdictBlocker(sCriterion):
    """The step's Level 1 blocker as the gate writes it."""
    dictBlocker = {
        "iLevel": 1, "iStepIndex": I_STEP, "sStepLabel": "A02",
        "sScope": "step", "sCriterion": sCriterion,
        "listOffendingFiles": [], "listOffendingUpstreamSteps": [0],
        "sRemediationHint": S_HUB_SENTENCE,
        "sUpstreamLevelOneCriterion": "upstream-below-level-one",
        "listUpstreamBelowLevelOne": [0],
        "sUpstreamLevelOneHint": S_HUB_SENTENCE}
    if sCriterion == "user-not-approved":
        dictBlocker["sRemediationHint"] = "Sign off on this step."
    return dictBlocker


def _fnAlterThePoll(dictBody, sCriterion):
    """Rewrite the poll to the hub's answer for a step held back upstream."""
    dictBody.setdefault("dictStepLevels", {})[str(I_STEP)] = {
        "s1": {"sState": "partial", "iSatisfied": 5, "iTotal": 6,
               "bRegression": False, "listRequirements": [
                   {"sName": "user-attestation",
                    "bMet": sCriterion != "user-not-approved"},
                   {"sName": "timing-clean", "bMet": True},
                   {"sName": "input-data-declared", "bMet": True},
                   {"sName": "upstream-at-level-one", "bMet": False}]}}
    dictBody["dictDependencyEdgesByStep"] = {str(I_STEP): [{
        "iUpstreamStep": 0, "sUpToDate": "current", "sReason": "",
        "sUpstreamStatus": "failed"}]}
    dictBody["dictDependencyVerdictByStep"] = (
        dependencyEdges.fdictFoldVerdictsByStep(
            dictBody["dictDependencyEdgesByStep"]))
    dictBody["listBlockers"] = [
        dictEntry for dictEntry in dictBody.get("listBlockers", [])
        if dictEntry.get("iStepIndex") != I_STEP] + [_fdictBlocker(sCriterion)]
    dictBody.get("dictStepLevelWarnings", {}).pop(str(I_STEP), None)
    return dictBody


def _fnOpenUnder(pageDashboard, serverHub, sCriterion):
    def fnHandle(routePoll):
        dictHeaders = {
            sName: sValue
            for sName, sValue in routePoll.request.headers.items()
            if sName.lower() != "if-none-match"}
        responsePoll = routePoll.fetch(headers=dictHeaders)
        routePoll.fulfill(
            status=200,
            body=json.dumps(_fnAlterThePoll(responsePoll.json(), sCriterion)),
            headers={"content-type": "application/json",
                     "cache-control": "no-store"})
    pageDashboard.route("**/file-status*", fnHandle)
    fnOpenTheSeededHostWorkflow(pageDashboard, serverHub)
    pageDashboard.wait_for_function(
        "([sSelector, sText]) => { const el = document.querySelector("
        "sSelector); return Boolean(el) && (el.getAttribute('title') || "
        "'').indexOf(sText) !== -1; }",
        arg=[S_WARNING_CELL, S_HUB_SENTENCE], timeout=30000)


@pytest.mark.falsification
def test_the_glyph_names_the_upstream_step_and_level_one_is_not_shown(
    pageDashboard, serverHub,
):
    """Orange glyph with the hub's sentence, no Level 1, Dependencies failed.

    Kills: the page drawing no glyph for the upstream blocker.
    """
    _fnOpenUnder(pageDashboard, serverHub, "upstream-below-level-one")
    elWarning = pageDashboard.locator(S_WARNING_CELL).first
    assert "regression-warning-red" not in (
        elWarning.get_attribute("class") or "")
    assert S_HUB_SENTENCE in (elWarning.get_attribute("title") or "")
    assert "level-cell-attained" not in (pageDashboard.locator(
        S_LEVEL_ONE_CELL).first.get_attribute("class") or "")
    pageDashboard.click(f'{S_ROW} .step-name')
    pageDashboard.wait_for_selector(S_DEPS_ROW, timeout=15000)
    assert "Failed" in pageDashboard.locator(S_DEPS_ROW).inner_text()
    assert pageDashboard.listPageErrors == []


@pytest.mark.falsification
def test_a_step_awaiting_sign_off_still_names_the_upstream_step(
    pageDashboard, serverHub,
):
    """The step's own blocker wins the glyph, and the upstream sentence stays.

    Kills: dropping the hub's upstream sentence when another blocker wins.
    """
    _fnOpenUnder(pageDashboard, serverHub, "user-not-approved")
    sTitle = pageDashboard.locator(S_WARNING_CELL).first.get_attribute(
        "title") or ""
    assert S_HUB_SENTENCE in sTitle, sTitle
    assert pageDashboard.listPageErrors == []
