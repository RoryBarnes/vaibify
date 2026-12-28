"""Exercise two independent tabs against the served hub and real project locks."""

import asyncio
import contextlib
import threading

import pytest

from tests.browser.conftest import fnOpenTheDashboardUntilItHoldsACredential
from tests.browser.fakeDockerAdapter import S_CONTAINER_ID, S_CONTAINER_NAME
from vaibify.config import containerLock
from vaibify.gui import browserSession

pytestmark = pytest.mark.browser


@contextlib.contextmanager
def _contextPauseListingUntilClaimYields(monkeypatch):
    """Only a callback on the claiming hub's loop can release the listing."""
    eventListing = threading.Event()
    eventRelease = threading.Event()
    contextOriginal = containerLock._fcontextHoldCanonicalMetadata

    @contextlib.contextmanager
    def contextObserveContention(sProjectName):
        try:
            with contextOriginal(sProjectName) as iDirectory:
                if not sProjectName and not eventListing.is_set():
                    eventListing.set()
                    assert eventRelease.wait(10), "Hub did not yield during contention"
                yield iDirectory
        except containerLock.ContainerCoordinationError as error:
            if sProjectName == S_CONTAINER_NAME and error.bBusy:
                asyncio.get_running_loop().call_later(0.05, eventRelease.set)
            raise

    monkeypatch.setattr(containerLock, "_fcontextHoldCanonicalMetadata", contextObserveContention)
    try:
        yield eventListing
    finally:
        eventRelease.set()


_S_REQUEST = """async (sPath) => {
    const headers = {};
    if (!sPath) {
        window.pendingListing = fetch('/api/registry', {headers}).then(response => response.status);
        return;
    }
    if (sPath.endsWith('/release')) headers['X-Vaibify-Lease'] = window.claimLease;
    const response = await fetch(sPath, {method: 'POST', headers});
    const body = await response.json();
    if (body.sLeaseId) window.claimLease = body.sLeaseId;
    return [response.status, body.bClaimed, body.bReleased, body.detail?.sMessage];
}"""


def testListingAndClaimFromSeparateTabs(pageDashboard, serverHub, monkeypatch):
    pageClaim = pageDashboard.context.new_page()
    fnOpenTheDashboardUntilItHoldsACredential(pageDashboard, serverHub)
    fnOpenTheDashboardUntilItHoldsACredential(pageClaim, serverHub)
    assert len(browserSession.fdictActiveSessionLifetimes(serverHub.app.state.dictBrowserSessions)) == 2
    sPath = f"/api/registry/{S_CONTAINER_NAME}"
    with _contextPauseListingUntilClaimYields(monkeypatch) as eventListing:
        pageDashboard.evaluate(_S_REQUEST, "")
        assert eventListing.wait(5)
        assert pageClaim.evaluate(_S_REQUEST, sPath + "/claim")[:2] == [200, True]
        assert pageDashboard.evaluate("() => window.pendingListing") == 200

    try:
        assert serverHub.fgenericCallOnTheHubLoop(
            lambda: serverHub.app.state.dictContainerOwners[S_CONTAINER_NAME].sContainerId
        ) == S_CONTAINER_ID
        listRefusal = pageDashboard.evaluate(_S_REQUEST, sPath + "/claim")
        assert listRefusal[:2] == [409, None]
        assert "another browser session" in listRefusal[3]
    finally:
        assert pageClaim.evaluate(_S_REQUEST, sPath + "/release")[2] is True
        pageClaim.close()
