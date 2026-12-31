"""A test run the dashboard started is followed by no refused save.

Running a step's tests moves the workflow on the hub: the route stores
each category's output in the step and saves it. The page did not know.
It kept the fingerprint it had read before the run and sent the verdict
back with it, and the hub refused that save as a stale edit -- after
every run. The researcher saw "The project changed since you loaded it
... Re-apply it if you still want it" for an edit they never made, and
the page reloaded the project.

Nothing here is stood in for. A real page drives the real hub over the
lane's host project, the step's test is a real file, and the hub runs
it with a real pytest session, so the workflow moves exactly as it does
for a researcher. Three claims, each about what the page then does:

* it sends no save after the run -- the hub has recorded the verdict;
* an edit made straight afterwards is accepted, because the page took
  the fingerprint of what the hub saved from the run's own answer. The
  poll is kept from carrying a fingerprint here, so nothing else could
  have brought the page up to date;
* a competing edit is still refused and still said to be one.
"""

import json
import os
import shlex
import sys

import pytest

from tests.browser.conftest import (
    S_HOST_PROJECT_READY, S_HOST_STEP_NAME, fnOpenTheSeededHostWorkflow,
)


pytestmark = pytest.mark.browser

S_TEST_FILE = "test_integrity_made.py"
S_CONFLICT_TOAST = "The project changed since you loaded it"
S_TEST_COMMAND = (
    shlex.quote(sys.executable) + " -m pytest tests/" + S_TEST_FILE)

_S_RECORD_EVERY_TOAST = """() => {
    window.listToastsSeen = [];
    new MutationObserver(function (listRecords) {
        listRecords.forEach(function (record) {
            record.addedNodes.forEach(function (elNode) {
                window.listToastsSeen.push(elNode.textContent);
            });
        });
    }).observe(document.getElementById("toastContainer"),
               {childList: true});
}"""

_S_DECLARE_THE_TEST = """async (sCommand) => {
    const dictTests = {dictIntegrity: {
        saCommands: [sCommand],
        sFilePath: "MakeNumbers/tests/test_integrity_made.py"}};
    const dictSaved = await VaibifyApp.fnSaveStepUpdate(
        0, {saTestCommands: [sCommand], dictTests: dictTests});
    const dictStep = VaibifyApp.fdictGetWorkflow().listSteps[0];
    dictStep.saTestCommands = [sCommand];
    dictStep.dictTests = dictTests;
    return dictSaved !== null;
}"""


@pytest.fixture(autouse=True)
def fixtureDropClaimsBetweenTests(serverHub):
    """Give every claim back after each test (the hub outlives the page)."""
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
    """Drop every route before the page closes (see the sibling tests)."""
    yield
    pageDashboard.unroute_all(behavior="ignoreErrors")


def _fnWriteARealTestFile(serverHub):
    sTestsDirectory = os.path.join(
        serverHub.sHome, S_HOST_PROJECT_READY, S_HOST_STEP_NAME, "tests")
    os.makedirs(sTestsDirectory, exist_ok=True)
    with open(os.path.join(sTestsDirectory, S_TEST_FILE), "w") as fileTest:
        fileTest.write("def test_made():\n    assert True\n")


def _fnKeepThePollFromCarryingAFingerprint(pageDashboard):
    """Answer each poll for real, without the workflow's fingerprint.

    A poll refreshes the page's fingerprint whenever it lands, so with
    it the second claim would pass by luck of timing.
    """
    def fnHandle(routePoll):
        responsePoll = routePoll.fetch()
        dictBody = responsePoll.json()
        dictBody.pop("sWorkflowFingerprint", None)
        routePoll.fulfill(
            response=responsePoll, body=json.dumps(dictBody),
            headers={"content-type": "application/json"})
    pageDashboard.route("**/file-status*", fnHandle)


def _flistOpenTheStepWithARealTest(pageDashboard, serverHub):
    """Open the project and declare the test; return the step requests seen."""
    _fnWriteARealTestFile(serverHub)
    listStepRequests = []
    pageDashboard.on("request", lambda request: listStepRequests.append(
        (request.method, request.url.split("/api/")[-1]))
        if "/api/steps/" in request.url else None)
    _fnKeepThePollFromCarryingAFingerprint(pageDashboard)
    fnOpenTheSeededHostWorkflow(pageDashboard, serverHub)
    pageDashboard.evaluate(_S_RECORD_EVERY_TOAST)
    assert pageDashboard.evaluate(_S_DECLARE_THE_TEST, S_TEST_COMMAND)
    return listStepRequests


def _fnRunTheStepsTestsForReal(pageDashboard):
    """Run the tests through the hub and wait for the page's own verdict."""
    with pageDashboard.expect_response(
            lambda response: response.url.endswith("/run-tests"),
            timeout=120000) as infoRun:
        pageDashboard.evaluate(
            "() => { VaibifyTestManager.fnRunStepTests(0); }")
    assert infoRun.value.status == 200, infoRun.value.text()
    pageDashboard.wait_for_function(
        "() => window.listToastsSeen.some("
        "sToast => sToast.includes('Tests passed'))", timeout=30000)


def _flistConflictToasts(pageDashboard):
    return [sToast for sToast in pageDashboard.evaluate(
        "() => window.listToastsSeen") if S_CONFLICT_TOAST in sToast]


@pytest.mark.falsification
def test_a_test_run_is_followed_by_no_save_from_the_page(
    pageDashboard, serverHub,
):
    """The hub recorded the run; the page sends the verdict nowhere.

    Kills: sending the step's verification back to the hub after a
    test run the hub has already recorded.
    """
    listStepRequests = _flistOpenTheStepWithARealTest(pageDashboard, serverHub)
    listStepRequests.clear()
    _fnRunTheStepsTestsForReal(pageDashboard)
    pageDashboard.wait_for_timeout(1500)
    assert [tRequest for tRequest in listStepRequests
            if tRequest[0] == "PUT"] == [], listStepRequests
    assert _flistConflictToasts(pageDashboard) == []
    assert pageDashboard.listPageErrors == []


@pytest.mark.falsification
def test_an_edit_made_right_after_a_test_run_is_accepted(
    pageDashboard, serverHub,
):
    """The run's answer brought the page up to date with what the hub saved.

    Kills: leaving the page on the fingerprint it read before the run,
    so the next edit is refused as stale.
    """
    _flistOpenTheStepWithARealTest(pageDashboard, serverHub)
    _fnRunTheStepsTestsForReal(pageDashboard)
    assert pageDashboard.evaluate(
        "async () => (await VaibifyApp.fnSaveStepUpdate("
        "0, {fWallClockBudgetSeconds: 60})) !== null")
    assert _flistConflictToasts(pageDashboard) == []
    assert pageDashboard.listPageErrors == []


@pytest.mark.falsification
def test_a_competing_edit_after_a_test_run_is_still_refused_and_said(
    pageDashboard, serverHub,
):
    """Another writer moved the step; the page's edit must not land on top.

    The other writer here saves through the same route with no
    fingerprint of its own, and the page is not told.

    Kills: sending the page's edits with no fingerprint, which lets
    them overwrite a change the page never saw.
    """
    _flistOpenTheStepWithARealTest(pageDashboard, serverHub)
    _fnRunTheStepsTestsForReal(pageDashboard)
    pageDashboard.evaluate(
        "async () => { await VaibifyApi.fdictPut('/api/steps/' + "
        "VaibifyApp.fsGetContainerId() + '/0', "
        "{fWallClockBudgetSeconds: 77}); }")
    assert pageDashboard.evaluate(
        "async () => (await VaibifyApp.fnSaveStepUpdate("
        "0, {fWallClockBudgetSeconds: 60})) === null")
    pageDashboard.wait_for_function(
        "(sToast) => window.listToastsSeen.some("
        "sSeen => sSeen.includes(sToast))", arg=S_CONFLICT_TOAST,
        timeout=10000)
    assert len(_flistConflictToasts(pageDashboard)) == 1
