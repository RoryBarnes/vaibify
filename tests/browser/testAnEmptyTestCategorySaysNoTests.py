"""A category with no tests and no reason reads "No tests", never N/A.

Every test category of a step that must be tested is answered: by
tests that pass, or by a stated reason it does not apply (researcher
ruling, 2026-12-27). Before that ruling a category with no commands was
derived to ``unnecessary`` and drawn as a grey N/A, and counted toward
Level 1, so a computing step with no test at all read as having
nothing to test. This file once asserted exactly that of the seeded
step.

The seeded host workflow's first step declares a data output and no
tests, so the hub answers that each of its three categories has
neither tests nor a reason. The row says "No tests", in the muted
colour of something not done and never the green of something
verified, and the hub's sentence sits under it.

N/A still exists, and still must not read "Untested" or wear green: it
is what a category with a stated reason reads. The second test holds
that, with the hub's answer carried on the poll.

Kills (confirmed, not assumed): removing the ``unanswered`` entry from
``fsVerificationStateLabel`` -> the badge reads "Untested", which is
the opposite claim: a test that exists and has not run.
"""

import json

import pytest

from tests.browser.conftest import (
    fnOpenTheSeededHostWorkflow,
    S_HOST_STEP_NAME,
)
from tests.browser.hubTestAnswers import (
    fdictCategoryAnswer,
    fdictStepTestAnswers,
)


pytestmark = pytest.mark.browser

T_CATEGORIES = ("qualitative", "quantitative", "integrity")
S_HUB_SENTENCE = "No tests and no stated reason."
S_REASON = "The outputs have no column names or JSON keys to check."


def _fnExpandTheStepsTestCategories(pageDashboard):
    """Expand the step, then its Tests row, so the sub-rows render."""
    pageDashboard.click(f'.step-item:has-text("{S_HOST_STEP_NAME}")')
    pageDashboard.wait_for_selector(
        '.verification-row[data-approver="unitTest"]',
        state="visible", timeout=15000,
    )
    pageDashboard.click(
        '.verification-row[data-approver="unitTest"][data-step="0"]',
    )
    pageDashboard.wait_for_selector(
        '.sub-test-row[data-approver="qualitative"]',
        state="visible", timeout=15000,
    )


def _fsBadgeOf(sCategory):
    return (f'.sub-test-row[data-approver="{sCategory}"] '
            '.verification-badge')


def test_a_category_with_no_tests_and_no_reason_reads_no_tests(
    pageDashboard, serverHub,
):
    """All three categories, against the real hub's own answer.

    Asserting only the qualitative row would pass just as well against
    a page that special-cased one category.
    """
    fnOpenTheSeededHostWorkflow(pageDashboard, serverHub)
    _fnExpandTheStepsTestCategories(pageDashboard)
    pageDashboard.wait_for_selector(
        _fsBadgeOf("qualitative") + ".state-unanswered", timeout=20000)
    for sCategory in T_CATEGORIES:
        elBadge = pageDashboard.locator(_fsBadgeOf(sCategory)).first
        sBadge = elBadge.text_content().strip()
        assert "No tests" in sBadge, (
            f"the {sCategory} category has neither tests nor a stated "
            f"reason, but the dashboard reported {sBadge!r}"
        )
        for sFalseClaim in ("N/A", "Untested", "Passed"):
            assert sFalseClaim not in sBadge, (sCategory, sBadge)
        assert elBadge.get_attribute("class") == (
            "verification-badge state-unanswered")
    assert pageDashboard.locator(
        ".test-not-applicable-note").all_text_contents() == [
            S_HUB_SENTENCE] * 3
    assert pageDashboard.listPageErrors == []


def test_a_category_with_a_stated_reason_reads_grey_not_applicable(
    pageDashboard, serverHub,
):
    """N/A is for a reason, and it is grey: nothing was proven."""
    def fnHandle(routePoll):
        responsePoll = routePoll.fetch()
        dictBody = responsePoll.json()
        dictBody.setdefault("dictTestAnswersByStep", {})["0"] = (
            fdictStepTestAnswers("unanswered", {
                "qualitative": fdictCategoryAnswer(
                    "not-applicable", S_REASON, "generator"),
                "quantitative": fdictCategoryAnswer(
                    "unanswered", sNote=S_HUB_SENTENCE),
                "integrity": fdictCategoryAnswer(
                    "unanswered", sNote=S_HUB_SENTENCE)}))
        routePoll.fulfill(
            response=responsePoll, body=json.dumps(dictBody),
            headers={"content-type": "application/json"})
    pageDashboard.route("**/file-status*", fnHandle)
    fnOpenTheSeededHostWorkflow(pageDashboard, serverHub)
    _fnExpandTheStepsTestCategories(pageDashboard)
    pageDashboard.wait_for_selector(
        _fsBadgeOf("qualitative") + ".state-unnecessary", timeout=20000)
    sBadge = pageDashboard.locator(
        _fsBadgeOf("qualitative")).first.text_content().strip()
    assert "N/A" in sBadge
    assert "Untested" not in sBadge and "Passed" not in sBadge
    assert pageDashboard.listPageErrors == []
    pageDashboard.unroute_all(behavior="ignoreErrors")
