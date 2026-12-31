"""A tile opens its container once, however many times it is clicked.

Researcher-reported: opening a stopped container toasted "In use in
another browser session" while the container opened in that very tab.
The hub's log showed one browser session granted a claim and then
refused a second one 2.6 seconds later. A second click on the tile
(a double-click, or an impatient one) had started a second
start-claim-connect sequence beside the first; its claim carried no
lease while the first sequence held the container, so the hub refused
it as another tab's. The second sequence's release could also erase
the lease the first had just stored.

Driven in a real browser against the real hub. Only the Docker start
is substituted, and the listing reports the tile stopped until it runs.
"""

import json
import os

import pytest

from tests.browser.conftest import fnOpenTheDashboardUntilItHoldsACredential
from tests.browser.fakeDockerAdapter import S_CONTAINER_ID, S_CONTAINER_NAME


pytestmark = pytest.mark.browser


S_IN_USE_ELSEWHERE = "another browser session"


def _fnWriteStartableProjectConfig(serverHub):
    """Write a vaibify.yml a start accepts for the seeded project."""
    pathProject = os.path.join(serverHub.sHome, "browserLaneProject")
    os.makedirs(pathProject, exist_ok=True)
    with open(os.path.join(pathProject, "vaibify.yml"), "w") as fileHandle:
        fileHandle.write(
            f"projectName: {S_CONTAINER_NAME}\nnetworkMode: isolated\n")


def _fnListTheTileAsStoppedUntilStarted(page, dictStarted):
    """Report the seeded tile stopped, with its image built, until it runs."""
    def fnListing(route):
        dictListing = json.loads(route.fetch().text())
        for dictProject in dictListing.get("listContainers") or []:
            if dictProject.get("sName") == S_CONTAINER_NAME:
                dictProject["sStatus"] = (
                    "running" if dictStarted["bStarted"] else "stopped")
                dictProject["bImageExists"] = True
        route.fulfill(status=200, content_type="application/json",
                      body=json.dumps(dictListing))
    page.route("**/api/registry", fnListing)


def _fnReleaseBrowserLaneOwnership(stateApp):
    """Drop the owner record this journey created, freeing its flock."""
    from vaibify.gui import containerOwnership
    recordOwner = stateApp.dictContainerOwners.get(S_CONTAINER_NAME)
    if recordOwner is None:
        return
    containerOwnership.fbReleaseOwnership(
        stateApp.dictContainerOwners, S_CONTAINER_NAME,
        recordOwner.sLeaseId,
        sBrowserSessionId=recordOwner.sBrowserSessionId,
        dictSessionOwner=stateApp.dictSessionOwner,
    )


def _flistRecordLifecycleRequests(page):
    """Record each start, claim, release and readiness request, in order."""
    listRequests = []

    def fnRecord(request):
        for sAction in ("/start", "/claim", "/release", "/ready"):
            if request.url.endswith(sAction):
                listRequests.append(sAction)
    page.on("request", fnRecord)
    return listRequests


def _fnWaitUntil(page, fbCondition, sWhat, iTimeoutMilliseconds=20000):
    """Pump the page's events until a condition holds, or fail naming it."""
    iWaited = 0
    while not fbCondition():
        assert iWaited < iTimeoutMilliseconds, f"timed out waiting for {sWhat}"
        page.wait_for_timeout(50)
        iWaited += 50


@pytest.mark.falsification
def test_a_double_click_on_a_stopped_tile_starts_and_claims_once(
    pageDashboard, serverHub,
):
    """Kills: dropping the guard that ignores a click on a tile being opened."""
    from vaibify.gui import startReservation

    stateApp = serverHub.app.state
    _fnWriteStartableProjectConfig(serverHub)
    dictStarted = {"bStarted": False}
    fnRealExecutor = startReservation._fsExecuteReservedStart
    fnRealRunningList = serverHub.adapterDocker.flistGetRunningContainers

    def _fsStart(sName, reservation, configProject):
        serverHub.adapterDocker.flistGetRunningContainers = fnRealRunningList
        dictStarted["bStarted"] = True
        return S_CONTAINER_ID

    serverHub.adapterDocker.flistGetRunningContainers = lambda: []
    startReservation._fsExecuteReservedStart = _fsStart
    _fnListTheTileAsStoppedUntilStarted(pageDashboard, dictStarted)
    listRequests = _flistRecordLifecycleRequests(pageDashboard)
    try:
        fnOpenTheDashboardUntilItHoldsACredential(pageDashboard, serverHub)
        pageDashboard.locator(
            '.container-tile[data-name="%s"] .container-tile-main'
            % S_CONTAINER_NAME).first.dblclick()
        _fnWaitUntil(pageDashboard, lambda: "/ready" in listRequests,
                     "the opened container's readiness check")
        pageDashboard.wait_for_timeout(1500)
        listToasts = pageDashboard.locator(".toast").all_inner_texts()
        assert not any(S_IN_USE_ELSEWHERE in s for s in listToasts), (
            "the tab was told its own container is in use elsewhere: "
            f"{listToasts}")
        listLifecycle = [s for s in listRequests if s != "/ready"]
        assert listLifecycle == ["/start", "/release", "/claim"], (
            "a double-click must open the container once: "
            f"{listLifecycle}")
        recordOwner = stateApp.dictContainerOwners[S_CONTAINER_NAME]
        assert pageDashboard.evaluate(
            "() => VaibifyApp.fsGetLeaseId()") == recordOwner.sLeaseId, (
            "the tab must hold the lease the hub holds for it")
    finally:
        startReservation._fsExecuteReservedStart = fnRealExecutor
        serverHub.adapterDocker.flistGetRunningContainers = fnRealRunningList
        _fnReleaseBrowserLaneOwnership(stateApp)


S_RECORD_LEASE = """([sName, sLease]) => {
    VaibifyApp.fnRecordClaimedLease(sName, sLease);
}"""


@pytest.mark.falsification
def test_a_release_keeps_a_lease_claimed_while_it_was_in_flight(
    pageDashboard, serverHub,
):
    """Kills: a release forgetting whatever lease the tab holds when it ends."""
    stateApp = serverHub.app.state
    listHeldReleases = []
    pageDashboard.route(
        "**/api/registry/%s/release" % S_CONTAINER_NAME,
        lambda route: listHeldReleases.append(route))
    try:
        fnOpenTheDashboardUntilItHoldsACredential(pageDashboard, serverHub)
        pageDashboard.evaluate(
            "(sName) => VaibifyContainerManager.fdictClaimContainer(sName)",
            S_CONTAINER_NAME)
        sReleasedLease = pageDashboard.evaluate(
            "() => VaibifyApp.fsGetLeaseId()")
        assert sReleasedLease
        pageDashboard.evaluate(
            "(sName) => { window.__promiseRelease ="
            " VaibifyContainerManager.fnReleaseClaim(sName); }",
            S_CONTAINER_NAME)
        _fnWaitUntil(pageDashboard, lambda: len(listHeldReleases) == 1,
                     "the release to be on the wire")
        pageDashboard.evaluate(
            S_RECORD_LEASE, [S_CONTAINER_NAME, "aLeaseClaimedMeanwhile"])
        listHeldReleases[0].continue_()
        pageDashboard.evaluate("() => window.__promiseRelease")
        assert pageDashboard.evaluate(
            "() => VaibifyApp.fsGetLeaseId()") == "aLeaseClaimedMeanwhile", (
            "a release must forget only the lease it released")
    finally:
        _fnReleaseBrowserLaneOwnership(stateApp)
