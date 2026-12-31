"""The Dependencies badge shows the hub's verdict, and none of its own.

The page once decided for itself whether a step was up to date against
the step above it, by a rule the Level 1 gate never had: the upstream
step's TEST files being newer than this step's outputs. Rewriting an
upstream step's tests, from unchanged data, then failed the Dependencies
badge of every step below it, while the gate, which compares the bytes
the step consumed, said nothing was wrong. These are claims about the
SCREEN; a Python test of the judgment proves none of them.

The real page loads the real poll, whose answer is altered in flight to
carry the edge verdicts the hub writes, together with file times that
would fail the page's old comparison:

* an edge the hub calls current reads passed, whatever those times say;
* an edge the hub calls stale reads failed, and the row and the warning
  column carry the hub's sentence, not one composed in the page;
* an upstream step that does not hold Level 1 fails the badge on the
  Step Status row, which is kept beside "Up to date";
* before the hub has answered, both rows draw the dash: never passed,
  never failed;
* an edge the hub could not judge, because the step has no output to
  compare, draws the dash with the hub's sentence beneath it as a note,
  so a step that is flagged all the same is not left unexplained;
* the dependencies listed are the hub's, whether or not the page's own
  reading of the commands agrees.
"""

import json

import pytest

from tests.browser.conftest import fnOpenTheSeededHostWorkflow
from vaibify.gui import dependencyEdges


pytestmark = pytest.mark.browser

I_STEP = 1
I_UPSTREAM = 0
S_DETAIL = f'.step-detail[data-index="{I_STEP}"]'
S_DEPS_ROW = S_DETAIL + ' .verification-row[data-approver="deps"]'
S_DEPS_BADGE = S_DEPS_ROW + " .verification-badge"
S_DEP_ITEM = S_DETAIL + " .deps-expanded .dep-item"
S_WARNING_CELL = f'.step-item[data-index="{I_STEP}"] .step-regression-cell'
S_HUB_SENTENCE = (
    "A01 wrote MakeNumbers/numbers.json after this step last ran, and it "
    "differs from what this step used — re-run this step.")
S_HUB_SENTENCE_FOR_NO_OUTPUT = (
    "This step has no output to compare with A01's files. It is still "
    "flagged for a re-run, from an earlier change in a step it depends "
    "on — run this step.")

# The upstream step's outputs AND its test files are newer than this
# step's outputs: the times the page's own comparison failed on.
DICT_TIMES_THE_PAGE_ONCE_FAILED_ON = {
    "dictMaxMtimeByStep": {str(I_UPSTREAM): "300", str(I_STEP): "200"},
    "dictTestSourceMtimeByStep": {str(I_UPSTREAM): "400"},
}

_S_DECLARE_THE_DEPENDENCY_IN_THE_PAGE = """() => {
    const listSteps = VaibifyApp.fdictGetWorkflow().listSteps;
    VaibifyApp._fnInvalidateAllRenderCaches();
    listSteps[1].saDataCommands = [
        "python3 second.py {step:make-numbers.numbers}"];
    listSteps[1].saSourceCodeDeps = [];
    return VaibifyApp.flistGetStepDependencies(1);
}"""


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
    """Drop every route before the page closes (see the scan-row tests)."""
    yield
    pageDashboard.unroute_all(behavior="ignoreErrors")


def _fdictEdge(sUpToDate, sUpstreamStatus="passed", sReason=""):
    """One edge as ``dependencyEdges.fdictDescribeEdgesByStep`` writes it."""
    return {"iUpstreamStep": I_UPSTREAM, "sUpToDate": sUpToDate,
            "sUpstreamStatus": sUpstreamStatus, "sReason": sReason}


def _fnAlterThePoll(dictBody, dictHolder):
    """Carry the holder's edges, and the times the page once failed on.

    The badge's verdict rides beside the edges, folded by the hub's own
    function, as the real poll sends it; with no edges it is absent too.
    """
    dictBody.update(DICT_TIMES_THE_PAGE_ONCE_FAILED_ON)
    dictBody.pop("dictDependencyEdgesByStep", None)
    dictBody.pop("dictDependencyVerdictByStep", None)
    if dictHolder["listEdges"] is not None:
        dictBody["dictDependencyEdgesByStep"] = {
            str(I_STEP): dictHolder["listEdges"]}
        dictBody["dictDependencyVerdictByStep"] = {
            str(I_STEP): dependencyEdges.fsFoldEdgeVerdicts(
                dictHolder["listEdges"])}
    return dictBody


def _fnInterceptThePoll(pageDashboard, dictHolder):
    """Answer every poll with the edges the holder names at that moment."""
    def fnHandle(routePoll):
        dictHeaders = {
            sName: sValue
            for sName, sValue in routePoll.request.headers.items()
            if sName.lower() != "if-none-match"}
        responsePoll = routePoll.fetch(headers=dictHeaders)
        routePoll.fulfill(
            status=200,
            body=json.dumps(_fnAlterThePoll(
                responsePoll.json(), dictHolder)),
            headers={"content-type": "application/json",
                     "cache-control": "no-store"})
    pageDashboard.route("**/file-status*", fnHandle)


def _fnWaitForTheBadgeToRead(pageDashboard, sExpectedText):
    pageDashboard.wait_for_function(
        "([sSelector, sText]) => { const elBadge = "
        "document.querySelector(sSelector); return Boolean(elBadge) && "
        "elBadge.textContent.indexOf(sText) !== -1; }",
        arg=[S_DEPS_BADGE, sExpectedText], timeout=30000)


def _fnOpenTheStepUnder(
    pageDashboard, serverHub, listEdges, sExpectedBadge,
    bDeclareInPage=True,
):
    """Open the second step with the poll carrying these edges; expand them."""
    dictHolder = {"listEdges": listEdges}
    _fnInterceptThePoll(pageDashboard, dictHolder)
    fnOpenTheSeededHostWorkflow(pageDashboard, serverHub)
    if bDeclareInPage:
        assert pageDashboard.evaluate(
            _S_DECLARE_THE_DEPENDENCY_IN_THE_PAGE) == [I_UPSTREAM]
    pageDashboard.click(f'.step-item[data-index="{I_STEP}"] .step-name')
    pageDashboard.evaluate(
        "() => VaibifyPolling.fnPollFileStatusOnce("
        "VaibifyApp.fsGetContainerId())")
    _fnWaitForTheBadgeToRead(pageDashboard, sExpectedBadge)
    pageDashboard.click(S_DEPS_ROW)
    pageDashboard.wait_for_selector(S_DEP_ITEM, timeout=10000)
    return dictHolder


def _fdictAxisRows(pageDashboard):
    """Return ``{label: {sBadge, sClass, sWarning, sNote}}`` for the edge."""
    return pageDashboard.evaluate(
        """(sSelector) => {
            const elItem = document.querySelector(sSelector);
            const dictRows = {};
            let sLast = "";
            for (const elChild of elItem.children) {
                if (elChild.classList.contains("dep-axis-row")) {
                    sLast = elChild.querySelector(
                        ".dep-axis-label").textContent;
                    const elBadge = elChild.querySelector(
                        ".verification-badge");
                    dictRows[sLast] = {
                        sBadge: elBadge.textContent.trim(),
                        sClass: elBadge.className, sWarning: "",
                        sNote: ""};
                } else if (elChild.classList.contains(
                        "dep-axis-warning")) {
                    dictRows[sLast].sWarning = elChild.textContent;
                } else if (elChild.classList.contains("dep-axis-note")) {
                    dictRows[sLast].sNote = elChild.textContent;
                }
            }
            return dictRows;
        }""", S_DEP_ITEM)


@pytest.mark.falsification
def test_an_edge_the_hub_calls_current_reads_passed(pageDashboard, serverHub):
    """Upstream tests newer than this step's outputs fail nothing.

    Kills: the page setting the hub's edge verdicts aside for its own
    reading of the dependencies and their file times.
    """
    _fnOpenTheStepUnder(
        pageDashboard, serverHub, [_fdictEdge("current")], "Passed")
    assert pageDashboard.locator(S_DEPS_BADGE).get_attribute("class") == (
        "verification-badge state-passed")
    dictRows = _fdictAxisRows(pageDashboard)
    assert sorted(dictRows) == ["Step Status", "Up to date"]
    assert dictRows["Up to date"]["sClass"] == (
        "verification-badge state-passed")
    assert dictRows["Up to date"]["sWarning"] == ""
    assert dictRows["Step Status"]["sClass"] == (
        "verification-badge state-passed")
    assert "re-run" not in (pageDashboard.locator(
        S_WARNING_CELL).get_attribute("title") or "")
    assert pageDashboard.listPageErrors == []


@pytest.mark.falsification
def test_an_edge_the_hub_calls_stale_fails_the_badge(
    pageDashboard, serverHub,
):
    """A stale edge reads failed on the row and on the badge above it.

    Kills: drawing a stale edge as anything but failed.
    """
    _fnOpenTheStepUnder(
        pageDashboard, serverHub,
        [_fdictEdge("stale", sReason=S_HUB_SENTENCE)], "Failed")
    assert pageDashboard.locator(S_DEPS_BADGE).get_attribute("class") == (
        "verification-badge state-failed")
    dictRows = _fdictAxisRows(pageDashboard)
    assert dictRows["Up to date"]["sClass"] == (
        "verification-badge state-failed")
    assert dictRows["Step Status"]["sClass"] == (
        "verification-badge state-passed")
    assert pageDashboard.listPageErrors == []


@pytest.mark.falsification
def test_a_stale_edge_carries_the_hubs_sentence(pageDashboard, serverHub):
    """The row says which step wrote which file, in the hub's words.

    Kills: dropping the hub's sentence from the "Up to date" row.
    """
    _fnOpenTheStepUnder(
        pageDashboard, serverHub,
        [_fdictEdge("stale", sReason=S_HUB_SENTENCE)], "Failed")
    sWarning = _fdictAxisRows(pageDashboard)["Up to date"]["sWarning"]
    assert S_HUB_SENTENCE in sWarning, sWarning
    assert "Unit tests edited" not in sWarning
    assert "after my output" not in sWarning
    assert pageDashboard.listPageErrors == []


@pytest.mark.falsification
def test_the_warning_column_says_the_hubs_sentence(pageDashboard, serverHub):
    """The step's warning names the stale dependency as the hub did.

    Kills: the warning column saying a sentence of the page's own for a
    stale dependency.
    """
    _fnOpenTheStepUnder(
        pageDashboard, serverHub,
        [_fdictEdge("stale", sReason=S_HUB_SENTENCE)], "Failed")
    sTitle = pageDashboard.locator(S_WARNING_CELL).get_attribute("title")
    assert S_HUB_SENTENCE in (sTitle or ""), sTitle
    assert "An earlier step's outputs changed" not in sTitle
    assert pageDashboard.listPageErrors == []


@pytest.mark.falsification
def test_an_upstream_step_below_level_one_fails_the_badge(
    pageDashboard, serverHub,
):
    """Step Status is kept beside "Up to date", and it counts.

    Kills: folding the badge from the "Up to date" row alone.
    """
    _fnOpenTheStepUnder(
        pageDashboard, serverHub,
        [_fdictEdge("current", sUpstreamStatus="failed")], "Failed")
    dictRows = _fdictAxisRows(pageDashboard)
    assert dictRows["Step Status"]["sClass"] == (
        "verification-badge state-failed")
    assert dictRows["Up to date"]["sClass"] == (
        "verification-badge state-passed")
    assert pageDashboard.listPageErrors == []


@pytest.mark.falsification
def test_before_the_hub_answers_nothing_reads_passed_or_failed(
    pageDashboard, serverHub,
):
    """With no verdict delivered, both rows draw the dash.

    Kills: a default verdict of the page's own while the hub's has not
    arrived.
    """
    _fnOpenTheStepUnder(pageDashboard, serverHub, None, "Untested")
    dictRows = _fdictAxisRows(pageDashboard)
    assert sorted(dictRows) == ["Step Status", "Up to date"]
    for sLabel in ("Step Status", "Up to date"):
        assert dictRows[sLabel]["sBadge"] == "—", dictRows
        assert dictRows[sLabel]["sClass"] == (
            "verification-badge state-untested")
        assert dictRows[sLabel]["sWarning"] == ""
        assert dictRows[sLabel]["sNote"] == ""
    assert pageDashboard.locator(S_DEPS_BADGE).get_attribute("class") == (
        "verification-badge state-untested")
    assert pageDashboard.listPageErrors == []


@pytest.mark.falsification
def test_an_edge_the_hub_could_not_judge_carries_its_sentence(
    pageDashboard, serverHub,
):
    """The dash is explained in the hub's words, as a note and no warning.

    Kills: the page keeping the hub's sentence only for an edge it
    called stale.
    """
    _fnOpenTheStepUnder(
        pageDashboard, serverHub,
        [_fdictEdge("unknown", sReason=S_HUB_SENTENCE_FOR_NO_OUTPUT)],
        "Untested")
    dictRow = _fdictAxisRows(pageDashboard)["Up to date"]
    assert dictRow["sBadge"] == "—", dictRow
    assert dictRow["sClass"] == "verification-badge state-untested"
    assert dictRow["sNote"] == S_HUB_SENTENCE_FOR_NO_OUTPUT
    assert dictRow["sWarning"] == ""
    assert pageDashboard.listPageErrors == []


def test_the_dependencies_listed_are_the_hubs(pageDashboard, serverHub):
    """An edge the hub lists is drawn though the page's commands name none."""
    _fnOpenTheStepUnder(
        pageDashboard, serverHub, [_fdictEdge("current")], "Passed",
        bDeclareInPage=False)
    assert pageDashboard.evaluate(
        "() => VaibifyApp.flistGetStepDependencies(1)") == []
    assert pageDashboard.locator(S_DEP_ITEM).count() == 1
    assert "MakeNumbers" in pageDashboard.locator(
        S_DEP_ITEM + " .dep-label").inner_text()
    assert pageDashboard.listPageErrors == []


def test_a_step_the_hub_lists_no_edge_for_shows_no_row(
    pageDashboard, serverHub,
):
    """The page's own reading of a command draws no dependency by itself."""
    dictHolder = _fnOpenTheStepUnder(
        pageDashboard, serverHub, [_fdictEdge("current")], "Passed")
    dictHolder["listEdges"] = []
    pageDashboard.evaluate(
        "() => VaibifyPolling.fnPollFileStatusOnce("
        "VaibifyApp.fsGetContainerId())")
    pageDashboard.wait_for_selector(S_DEPS_ROW, state="detached",
                                    timeout=30000)
    assert pageDashboard.evaluate(
        "() => VaibifyApp.flistGetStepDependencies(1)") == [I_UPSTREAM]
    assert pageDashboard.listPageErrors == []
