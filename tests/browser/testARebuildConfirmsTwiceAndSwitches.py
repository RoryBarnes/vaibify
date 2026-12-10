"""A Rebuild asks twice, builds beside the container, and switches on success.

Three surfaces of the rebuild, driven through the production page with
the hub's answers held at the network edge (the browser lane's fake
adapter does not model ``docker build``):

* the two confirmations: the second always appears, renders the hub's
  sentences about each project's Level 1 state and Level 3 pin, and
  declining it sends no build;
* the failure card: one plain headline, the safety line, when it was
  tried and Try again, with the full sentence and the log collapsed
  under More details -- every word from the server's own outcome,
  ``fdictDescribeBuildOutcome``, never written here by hand;
* the switch: with no run live the page switches and says so; with a
  run live the hub refuses, the page offers Switch now, and nothing is
  stopped.
"""

import json

import pytest

from tests.browser.fakeDockerAdapter import S_CONTAINER_NAME
from tests.browser.testContainerizeFromPinnedImage import (
    _fnListTheTileAsBuiltWithAnObtainablePin,
    _fnWaitForPicker,
)
from vaibify.docker.dockerErrorDiagnosis import fdictDescribeBuildOutcome
from vaibify.gui import buildRoutes


pytestmark = pytest.mark.browser

S_TILE = f'.container-tile[data-name="{S_CONTAINER_NAME}"]'
S_PIN_SENTENCE = (
    "Its Level 3 envelope pins this environment. After the rebuild, "
    "verifications still grade the pinned image. To cover the new image "
    "you'll need to regenerate, rerun the Level 3 check, archive the image "
    "and publish again.")
LIST_CONSEQUENCES = [
    "Primary analysis has reached Level 1. " + S_PIN_SENTENCE,
]
S_OUTAGE_TAIL = (
    "#5 521.9 E: Failed to fetch https://snapshot.ubuntu.com/ubuntu/"
    "20261209T000000Z/pool/main/c/cmake/cmake-data_3.28.3-1build7_all.deb"
    "  503  Service Unavailable [IP: 185.125.189.37 443]\n"
)
S_ATTEMPTED = "2026-12-09T17:00:43+00:00"


def _flistAnswerTheRebuild(page, dictSwitchAnswers):
    """Answer every request a Rebuild makes; record them in order.

    ``dictSwitchAnswers`` maps the switch attempt's index to the answer
    (status, detail); attempts past the map succeed.
    """
    listRequests = []

    def fnFulfill(route, iStatus, dictBody):
        route.fulfill(status=iStatus, content_type="application/json",
                      body=json.dumps(dictBody))

    def fnBuild(route):
        sUrl = route.request.url
        listRequests.append(
            ("preflight" if "bPreflightOnly" in sUrl else "build", sUrl))
        if "bPreflightOnly" in sUrl:
            fnFulfill(route, 200, {"bReady": True, "dictBuildBeside": {
                "bBeside": True, "sMessage": "", "sRemedy": "",
                "sCommand": ""}})
            return
        fnFulfill(route, 200, {"bSuccess": True, "listDriftLines": []})

    def fnSwitch(route):
        iAttempt = sum(1 for tEntry in listRequests if tEntry[0] == "switch")
        listRequests.append(("switch", route.request.url))
        iStatus, dictDetail = dictSwitchAnswers.get(
            iAttempt, (200, {"bSwitched": True}))
        fnFulfill(route, iStatus, dictDetail if iStatus == 200
                  else {"detail": dictDetail})

    def fnRecordAndSucceed(sKind):
        def fnHandler(route):
            listRequests.append((sKind, route.request.url))
            fnFulfill(route, 200, {"bSuccess": True})
        return fnHandler

    page.route("**/api/containers/**/build?**", fnBuild)
    page.route("**/api/containers/**/rebuild-consequences", lambda route:
               fnFulfill(route, 200, {"bProjectsListed": True,
                                      "listProjects": [],
                                      "listSentences": LIST_CONSEQUENCES}))
    page.route("**/api/containers/**/switch-to-rebuilt-image", fnSwitch)
    page.route("**/api/containers/**/stop", fnRecordAndSucceed("stop"))
    page.route("**/api/containers/**/start", fnRecordAndSucceed("start"))
    page.route("**/api/containers/**/writable-layer-preview", lambda route:
               fnFulfill(route, 200, {"sState": "measured", "iTmpBytes": 0,
                                      "sSentence": "Nothing in /tmp."}))
    return listRequests


def _fnClickRebuild(page, serverHub):
    _fnListTheTileAsBuiltWithAnObtainablePin(page, "running")
    _fnWaitForPicker(page, serverHub)
    page.click(f"{S_TILE} .container-tile-actions")
    page.click(f'{S_TILE} .container-menu-item[data-action="rebuild"]')


def _fnConfirmTheFirst(page):
    page.wait_for_selector("#modalConfirm h2:has-text('Rebuild Container')",
                           timeout=10000)
    page.wait_for_selector("#btnConfirmOk:enabled", timeout=5000)
    page.click("#btnConfirmOk")


def _fnAwaitTheSecond(page):
    page.wait_for_selector(
        "#modalConfirm h2:has-text('Rebuild the environment?')", timeout=5000)
    page.wait_for_selector("#btnConfirmOk:enabled", timeout=5000)


@pytest.mark.falsification
def testARebuildAsksTwiceAndTheSecondNamesWhatIsAtStake(
    pageDashboard, serverHub,
):
    """The second confirmation always follows the first; Cancel builds nothing.

    Kills: building from the first confirmation's callback.
    """
    listRequests = _flistAnswerTheRebuild(pageDashboard, {})
    _fnClickRebuild(pageDashboard, serverHub)
    _fnConfirmTheFirst(pageDashboard)
    _fnAwaitTheSecond(pageDashboard)
    sDialog = pageDashboard.text_content("#modalConfirm")
    assert "Rebuilding changes the environment" in sDialog
    assert "Primary analysis has reached Level 1." in sDialog
    assert S_PIN_SENTENCE in sDialog
    assert pageDashboard.text_content("#btnConfirmOk").strip() == (
        "Rebuild the environment")
    pageDashboard.click("#btnConfirmCancel")
    pageDashboard.wait_for_timeout(500)
    assert [sKind for sKind, _ in listRequests] == ["preflight"]
    assert pageDashboard.listPageErrors == []


def testAFailedConsequencesRequestSaysWhy(pageDashboard, serverHub):
    _flistAnswerTheRebuild(pageDashboard, {})
    pageDashboard.route(
        "**/api/containers/**/rebuild-consequences", lambda route:
        route.fulfill(status=500, content_type="application/json",
                      body=json.dumps({"detail": "the hub could not ask"})))
    _fnClickRebuild(pageDashboard, serverHub)
    _fnConfirmTheFirst(pageDashboard)
    _fnAwaitTheSecond(pageDashboard)
    assert "The consequences could not be determined" in (
        pageDashboard.text_content("#modalConfirm"))


# ---------------------------------------------------------------------
# Test 14: the failure card.
# ---------------------------------------------------------------------


class _OutageError(RuntimeError):
    def __init__(self):
        super().__init__("Docker command failed (exit 1)")
        self.sStderrTail = S_OUTAGE_TAIL


def _fdictServersFailureDetail():
    """The build route's own 500 detail, with its own outcome."""
    error = _OutageError()
    dictDetail = buildRoutes._fdictBuildFailureDetail(
        error, S_OUTAGE_TAIL, S_CONTAINER_NAME)
    dictDetail["dictOutcome"] = fdictDescribeBuildOutcome(
        S_CONTAINER_NAME, error, S_OUTAGE_TAIL,
        {"bContainerRunning": True, "bPreviousImagePresent": True,
         "bWorkspaceVolumePresent": True}, S_ATTEMPTED, S_ATTEMPTED)
    return dictDetail


def testTheFailureCardLeadsWithWhatHappenedAndWhatIsSafe(
    pageDashboard, serverHub,
):
    listBuilds = []
    dictDetail = _fdictServersFailureDetail()

    def fnFailTheBuild(route):
        listBuilds.append(route.request.url)
        route.fulfill(status=500, content_type="application/json",
                      body=json.dumps({"detail": dictDetail}))

    _fnWaitForPicker(pageDashboard, serverHub)
    pageDashboard.route("**/api/containers/*/build", fnFailTheBuild)
    pageDashboard.evaluate(
        "(sName) => VaibifyContainerManager.fnBuildContainer(sName, false)",
        S_CONTAINER_NAME)
    pageDashboard.wait_for_selector("#modalBuildFailure", state="visible")
    dictOutcome = dictDetail["dictOutcome"]
    assert pageDashboard.text_content("#buildFailureHeadline").strip() == (
        dictOutcome["sHeadline"])
    assert pageDashboard.text_content("#buildFailureSafety") == (
        dictOutcome["sSafety"])
    assert pageDashboard.text_content("#buildFailureTime").startswith(
        "Tried at ")
    assert pageDashboard.is_visible("#buttonBuildFailureRetry")
    assert not pageDashboard.is_visible("#buttonBuildFailureDiagnose")
    assert "Build Failed" not in pageDashboard.text_content(
        "#modalBuildFailure")
    assert not pageDashboard.is_visible("#buildFailureMessage")
    pageDashboard.click("#buildFailureDetails summary")
    assert pageDashboard.is_visible("#buildFailureMessage")
    assert "HTTP 503 Service Unavailable" in pageDashboard.text_content(
        "#buildFailureMessage")
    assert "cmake-data" in pageDashboard.text_content("#buildFailureTail")
    pageDashboard.click("#buttonBuildFailureRetry")
    pageDashboard.wait_for_function(
        "() => document.getElementById('modalBuildFailure').style.display"
        " === 'flex'", timeout=10000)
    assert len(listBuilds) == 2, "Try again did not build again"


# ---------------------------------------------------------------------
# Test 15: the switch, with and without a live run.
# ---------------------------------------------------------------------


def _fnConfirmBoth(page):
    _fnConfirmTheFirst(page)
    _fnAwaitTheSecond(page)
    page.click("#btnConfirmOk")


def testASuccessWithNoRunSwitchesAndSaysSo(pageDashboard, serverHub):
    listRequests = _flistAnswerTheRebuild(pageDashboard, {
        0: (409, {"sMessage": "Switching to the rebuilt image is refused "
                  "while the container exists (running).",
                  "sAction": "stop-first"}),
    })
    _fnClickRebuild(pageDashboard, serverHub)
    _fnConfirmBoth(pageDashboard)
    pageDashboard.wait_for_function(
        "() => Array.from(document.querySelectorAll('.toast')).some("
        "function (el) { return el.textContent.indexOf("
        "'Switching your container to it now') !== -1; })", timeout=10000)
    for _iTick in range(50):
        if ("start", ) == tuple(t[0] for t in listRequests[-1:]):
            break
        pageDashboard.wait_for_timeout(100)
    assert [sKind for sKind, _ in listRequests] == [
        "preflight", "build", "switch", "stop", "switch", "start"]
    assert "bStaged=true" in listRequests[1][1]


def testASuccessDuringALiveRunWaitsAndOffersSwitchNow(
    pageDashboard, serverHub,
):
    listRequests = _flistAnswerTheRebuild(pageDashboard, {
        0: (409, {"sMessage": "A run of Primary analysis is in progress in "
                  f"'{S_CONTAINER_NAME}'; switch when it finishes.",
                  "sRefusal": "run-in-progress"}),
    })
    _fnClickRebuild(pageDashboard, serverHub)
    _fnConfirmBoth(pageDashboard)
    pageDashboard.wait_for_selector(
        ".toast .toast-action:has-text('Switch now')", timeout=10000)
    sToast = pageDashboard.locator(
        ".toast:has(.toast-action)").first.inner_text()
    assert "vaibify will switch when your run finishes" in sToast
    assert "Primary analysis" in sToast
    pageDashboard.wait_for_timeout(1000)
    assert [sKind for sKind, _ in listRequests] == [
        "preflight", "build", "switch"], "the page stopped or switched"


# ---------------------------------------------------------------------
# Packages ticked in the first confirmation are written into vaibify.yml
# before the build, so the preflight is asked again about the new file.
# ---------------------------------------------------------------------


def testPickedPackagesAreCheckedByASecondPreflight(pageDashboard, serverHub):
    listRequests = _flistAnswerTheRebuild(pageDashboard, {})
    listPreflights = []

    def fnPreflight(route):
        listPreflights.append(route.request.url)
        listRequests.append(("preflight", route.request.url))
        if len(listPreflights) == 1:
            route.fulfill(status=200, content_type="application/json",
                          body=json.dumps({"bReady": True, "dictBuildBeside": {
                              "bBeside": True, "sMessage": "", "sRemedy": "",
                              "sCommand": ""}}))
            return
        route.fulfill(status=409, content_type="application/json",
                      body=json.dumps({"detail": {
                          "sMessage": "'fresh-pkg' does not exist on the "
                                      "package index.",
                          "sRefusal": "unknown-python-package"}}))

    pageDashboard.route(
        "**/api/containers/**/build?bPreflightOnly=true", fnPreflight)
    pageDashboard.route(
        "**/api/containers/*/ad-hoc-packages", lambda route: route.fulfill(
            status=200, content_type="application/json",
            body=json.dumps({"sState": "measured", "listTopLevel": ["fresh-pkg"],
                             "listTransitive": [], "sReason": ""})))
    pageDashboard.route(
        "**/api/containers/*/config-patch", lambda route: route.fulfill(
            status=200, content_type="application/json",
            body=json.dumps({"bApplied": True, "bChanged": True,
                             "listAddedPythonPackages": ["fresh-pkg"]})))
    _fnClickRebuild(pageDashboard, serverHub)
    pageDashboard.wait_for_selector(".adhoc-packages-box", timeout=10000)
    pageDashboard.click(".adhoc-select-top")
    pageDashboard.wait_for_selector("#btnConfirmOk:enabled", timeout=5000)
    pageDashboard.click("#btnConfirmOk")
    pageDashboard.wait_for_function(
        "() => Array.from(document.querySelectorAll('.toast.error')).some("
        "function (el) { return el.textContent.indexOf('fresh-pkg') !== -1; })",
        timeout=10000)
    assert len(listPreflights) == 2
    assert [sKind for sKind, _ in listRequests] == ["preflight", "preflight"]
    assert pageDashboard.locator(
        "#modalConfirm h2:has-text('Rebuild the environment?')").count() == 0


def testCheckWhetherItsBackAsksTheHubAboutTheFailedHost(
    pageDashboard, serverHub,
):
    """The card asks only on the click, and shows the hub's summary."""
    dictDetail = _fdictServersFailureDetail()
    listChecks = []

    def fnSources(route):
        listChecks.append(route.request.url)
        route.fulfill(status=200, content_type="application/json",
                      body=json.dumps({"listSources": [
                          {"sHost": "pypi.org", "sState": "answering",
                           "sSummary": "answering normally",
                           "sCheckedIso": S_ATTEMPTED},
                          {"sHost": "snapshot.ubuntu.com", "sState": "errors",
                           "sSummary": "still answering 503",
                           "sCheckedIso": S_ATTEMPTED}]}))

    _fnWaitForPicker(pageDashboard, serverHub)
    pageDashboard.route("**/api/containers/*/build-sources", fnSources)
    pageDashboard.route("**/api/containers/*/build", lambda route: route.fulfill(
        status=500, content_type="application/json",
        body=json.dumps({"detail": dictDetail})))
    pageDashboard.evaluate(
        "(sName) => VaibifyContainerManager.fnBuildContainer(sName, false)",
        S_CONTAINER_NAME)
    pageDashboard.wait_for_selector("#modalBuildFailure", state="visible")
    assert listChecks == [], "the hub was asked before the click"
    pageDashboard.click("#buttonBuildFailureCheckSources")
    pageDashboard.wait_for_function(
        "() => document.getElementById('buildFailureSourcesCheck')"
        ".textContent.indexOf('still answering 503') !== -1", timeout=5000)
    sLine = pageDashboard.text_content("#buildFailureSourcesCheck")
    assert sLine.startswith("Checked snapshot.ubuntu.com at ")
    assert "pypi.org" not in sLine
    assert len(listChecks) == 1


# ---------------------------------------------------------------------
# Update vaibify tools: one confirmation, no level warnings, the switch.
# ---------------------------------------------------------------------


def testUpdateVaibifyToolsAsksOnceAndSwitches(pageDashboard, serverHub):
    listRequests = _flistAnswerTheRebuild(pageDashboard, {})

    def fnUpdate(route):
        listRequests.append(("update-tools", route.request.url))
        route.fulfill(status=200, content_type="application/json",
                      body=json.dumps({"bSuccess": True, "listDriftLines": []}))

    pageDashboard.route("**/api/containers/**/update-tools", fnUpdate)
    _fnListTheTileAsBuiltWithAnObtainablePin(pageDashboard, "running")
    _fnWaitForPicker(pageDashboard, serverHub)
    pageDashboard.click(f"{S_TILE} .container-tile-actions")
    pageDashboard.click(
        f'{S_TILE} .container-menu-item[data-action="update-tools"]')
    pageDashboard.wait_for_selector(
        "#modalConfirm h2:has-text('Update vaibify tools')", timeout=5000)
    sDialog = pageDashboard.text_content("#modalConfirm")
    assert "Your environment and Level 3 are kept." in sDialog
    assert "Level 1" not in sDialog
    pageDashboard.click("#btnConfirmOk")
    for _iTick in range(50):
        if any(sKind == "start" for sKind, _ in listRequests):
            break
        pageDashboard.wait_for_timeout(100)
    assert [sKind for sKind, _ in listRequests] == [
        "update-tools", "switch", "start"]
    assert pageDashboard.locator(
        "#modalConfirm h2:has-text('Rebuild the environment?')").count() == 0
