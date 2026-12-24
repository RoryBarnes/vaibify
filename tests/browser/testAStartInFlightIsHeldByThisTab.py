"""A container this tab is starting reads as held by this tab, never as another session's.

A start reserves the container under the tab's browser session and
mints its lease at once, but the page learns the lease only when the
start succeeds. For the minutes a long start takes (an entrypoint
cloning repositories), every listing used to compare leases alone,
grey the tile and answer a click with "In use in another browser
session" (researcher-reported, 2026-11-05). The server now attributes a
record bound to the caller's own browser session to the caller, so the
tile wears the held chip and stays clickable. Driven on the real page
against the real hub, with an owner record bound to the page's own
session and a lease the page has never seen.
"""

import pytest

from tests.browser.conftest import (
    S_CONTAINER_NAME, S_STORED_CREDENTIAL_SCRIPT,
)


pytestmark = pytest.mark.browser

S_TILE = f'.container-tile[data-name="{S_CONTAINER_NAME}"]'
S_HELD_CHIP = f"{S_TILE} .containment-chip--held"


@pytest.fixture
def fixtureDropTheOwnerRecord(serverHub):
    yield
    serverHub.app.state.dictContainerOwners.pop(S_CONTAINER_NAME, None)


@pytest.mark.falsification
def testATileThisTabIsStartingWearsTheHeldChipAndIsNotLocked(
    pageDashboard, serverHub, fixtureDropTheOwnerRecord,
):
    """Kills: the listing attributing a held record by its lease only."""
    from vaibify.gui import browserSession, containerOwnership
    pageDashboard.goto(serverHub.fsBootstrapUrl(), wait_until="load")
    pageDashboard.wait_for_selector(S_TILE, timeout=15000)
    sCredential = pageDashboard.evaluate(S_STORED_CREDENTIAL_SCRIPT)
    sSessionId = browserSession.fsSessionIdForCredential(
        serverHub.app.state.dictBrowserSessions, sCredential)
    assert sSessionId
    serverHub.app.state.dictContainerOwners[S_CONTAINER_NAME] = (
        containerOwnership.OwnerRecord(
            sLeaseId="lease-minted-at-reservation", fileHandleLock=None,
            sBrowserSessionId=sSessionId))
    pageDashboard.evaluate("() => VaibifyContainerManager.fnLoadContainers()")
    pageDashboard.wait_for_selector(S_HELD_CHIP, timeout=10000)
    assert pageDashboard.locator(f"{S_TILE}.container-tile--locked").count() == 0
    assert pageDashboard.locator(S_TILE).get_attribute("data-locked") is None
    assert pageDashboard.listPageErrors == []


@pytest.mark.falsification
def testLateCancellationReportsSuccessWithoutAcknowledgingAFailure(pageDashboard, serverHub):
    """Kills: sending a successful reservation back as an acknowledged failure."""
    from vaibify.gui import startReservation, startResultStore

    recordResult = startResultStore.StartResultRecord(
        "completed-start", S_CONTAINER_NAME, "initiating-tab", sState="SUCCEEDED",
    )
    dictCancel = startReservation._fdictCancelOutcome(
        S_CONTAINER_NAME, recordResult.sReservationId, recordResult, True,
    )
    pageDashboard.goto(serverHub.fsBootstrapUrl(), wait_until="load")
    pageDashboard.wait_for_selector(S_TILE, timeout=15000)
    sStart = f"**/api/containers/{S_CONTAINER_NAME}/start"
    pageDashboard.route(sStart + "/cancel", lambda route: route.fulfill(json=dictCancel))
    pageDashboard.evaluate(
        "sName => VaibifyContainerManager.fnCancelStartContainer(sName)", S_CONTAINER_NAME,
    )
    pageDashboard.wait_for_selector('.toast.warning:has-text("too late")', timeout=5000)
    assert not pageDashboard.get_by_text("Start cancelled", exact=True).count()

    pageDashboard.route(sStart, lambda route: route.fulfill(status=202, json={}))
    pageDashboard.route(sStart + "-status", lambda route: route.fulfill(json={
        "sState": "FAILED", "sReservationId": "later-start", "sError": "Start refused",
    }))
    with pageDashboard.expect_request(sStart) as requestStart:
        pageDashboard.evaluate(
            "sName => VaibifyContainerManager.fbStartContainer(sName)", S_CONTAINER_NAME,
        )
    assert "sAcknowledgeReservationId" not in requestStart.value.post_data_json
    assert pageDashboard.listPageErrors == []
