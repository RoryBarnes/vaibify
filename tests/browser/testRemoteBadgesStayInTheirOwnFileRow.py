"""Every remote badge in an open step sits inside the file row it describes.

Researcher-reported, and not for the first time: with a step's Unit
Tests open, a GitHub and a Zenodo icon floated beside one of the step's
Test Standards files, one icon touching the real badge above it. The
badge row's stylesheet placed it absolutely in a file row's left
gutter, and the expanded test category drew a second row for its
standards file outside any file row. With no positioned ancestor of its
own it floated to the nearest one up the page. It also looked the file
up by a step-relative path the badge map does not key, and a click on
it found no file row to act on.

Two claims, each checked on every badge an open step draws with its
Unit Tests and both standards-bearing categories expanded:

* each badge belongs to a file row that names its file, so a click on
  it acts and its state is that file's;
* each badge row lies inside its file row's box, clear of the path text.

Drawn by the real page in a real browser; the step's tests are set in
the page so the standards rows exist.
"""

import pytest

from tests.browser.conftest import (
    S_HOST_STEP_NAME, fnOpenTheSeededHostWorkflow,
)
from tests.browser.testAVerificationIsFollowedOnTheProjectBlock import (
    fixtureDropClaimsBetweenTests,  # noqa: F401 -- autouse fixture
)


pytestmark = pytest.mark.browser

S_UNIT_TESTS_ROW = '.verification-row[data-approver="unitTest"][data-step="0"]'
S_STANDARDS_ROW = '.detail-item[data-array="saTestStandards"]'
LIST_STANDARDS_CATEGORIES = ["qualitative", "quantitative"]

_S_GIVE_THE_STEP_TWO_STANDARDS_FILES = """() => {
    const dictStep = VaibifyApp.fdictGetWorkflow().listSteps[0];
    const sDirectory = dictStep.sDirectory || "step01";
    const dictTests = {dictIntegrity: {saCommands: [
        "python3 -m pytest tests/test_integrity.py"]}};
    const listStandards = [];
    ["qualitative", "quantitative"].forEach((sCategory) => {
        const sName = sCategory.charAt(0).toUpperCase() + sCategory.slice(1);
        dictTests["dict" + sName] = {
            saCommands: ["python3 -m pytest tests/test_" + sCategory + ".py"],
            sStandardsPath: "tests/" + sCategory + "_standards.json"};
        listStandards.push(
            sDirectory + "/tests/" + sCategory + "_standards.json");
    });
    dictStep.dictTests = dictTests;
    dictStep.saTestCommands = ["python3 -m pytest tests/"];
    dictStep.saTestStandards = listStandards;
    VaibifyApp.fnRenderStepList();
}"""

_S_BADGES_WITHOUT_A_NAMED_FILE_ROW = """() => Array.from(
    document.querySelectorAll('#listSteps .remote-badge'))
    .filter((el) => el.offsetParent !== null)
    .filter((el) => {
        const elRow = el.closest('.detail-item');
        return !(elRow && elRow.dataset.resolved);
    })
    .map((el) => el.parentElement.parentElement.className)"""

_S_BADGE_ROWS_OUTSIDE_THEIR_FILE_ROW = """() => {
    const listOutside = [];
    document.querySelectorAll('#listSteps .remote-badges').forEach((el) => {
        if (el.offsetParent === null) return;
        const elRow = el.closest('.detail-item');
        const sWhere = elRow ? elRow.dataset.resolved : el.parentElement.className;
        if (!elRow) { listOutside.push('no file row: ' + sWhere); return; }
        const rectBadges = el.getBoundingClientRect();
        const rectRow = elRow.getBoundingClientRect();
        if (rectBadges.top < rectRow.top - 1 ||
                rectBadges.bottom > rectRow.bottom + 1 ||
                rectBadges.left < rectRow.left - 1 ||
                rectBadges.right > rectRow.right + 1) {
            listOutside.push('outside its row: ' + sWhere);
            return;
        }
        const elText = elRow.querySelector('.detail-text');
        if (elText &&
                rectBadges.right > elText.getBoundingClientRect().left + 1) {
            listOutside.push('over its path: ' + sWhere);
        }
    });
    return listOutside;
}"""


def _fnOpenTheStepWithItsTestsExpanded(pageDashboard, serverHub):
    """Open the step, its Unit Tests, and both standards-bearing categories."""
    fnOpenTheSeededHostWorkflow(pageDashboard, serverHub)
    pageDashboard.evaluate(_S_GIVE_THE_STEP_TWO_STANDARDS_FILES)
    pageDashboard.click(f'.step-item:has-text("{S_HOST_STEP_NAME}")')
    pageDashboard.wait_for_selector(S_UNIT_TESTS_ROW, timeout=15000)
    pageDashboard.click(S_UNIT_TESTS_ROW)
    for sCategory in LIST_STANDARDS_CATEGORIES:
        sRow = f'.sub-test-row[data-approver="{sCategory}"][data-step="0"]'
        pageDashboard.wait_for_selector(sRow, timeout=15000)
        pageDashboard.click(sRow)
    pageDashboard.wait_for_function(
        "() => document.querySelectorAll('.test-standards-link').length"
        " === 2", timeout=15000)
    assert pageDashboard.locator(S_STANDARDS_ROW).count() == 2, (
        "the step must list both standards files for the check to mean "
        "anything")
    assert pageDashboard.locator(
        S_STANDARDS_ROW + " .remote-badge").count() == 4


@pytest.mark.falsification
def test_every_badge_in_an_open_step_belongs_to_a_named_file_row(
    pageDashboard, serverHub,
):
    """Kills: drawing the standards file's badges inside its test category."""
    _fnOpenTheStepWithItsTestsExpanded(pageDashboard, serverHub)
    listStray = pageDashboard.evaluate(_S_BADGES_WITHOUT_A_NAMED_FILE_ROW)
    assert listStray == [], (
        f"badges drawn outside a file row that names their file: {listStray}")
    assert pageDashboard.listPageErrors == []


@pytest.mark.falsification
def test_every_badge_row_lies_inside_its_file_row(pageDashboard, serverHub):
    """Kills: a file row that stops anchoring the badge row it holds."""
    _fnOpenTheStepWithItsTestsExpanded(pageDashboard, serverHub)
    listOutside = pageDashboard.evaluate(_S_BADGE_ROWS_OUTSIDE_THEIR_FILE_ROW)
    assert listOutside == [], (
        f"badge rows drawn away from their own file row: {listOutside}")
    assert pageDashboard.listPageErrors == []
