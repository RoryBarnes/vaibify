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


@pytest.mark.falsification
def testQuarantineDoesNotProveThatTheStartStopped(pageDashboard, serverHub):
    """Kills: claiming the Start stopped solely because it was quarantined."""
    from vaibify.gui import startReservation, startResultStore

    pageDashboard.goto(serverHub.fsBootstrapUrl(), wait_until="load")
    pageDashboard.wait_for_selector(S_TILE, timeout=15000)
    recordResult = startResultStore.StartResultRecord(
        "quarantined-start", S_CONTAINER_NAME, "initiating-tab",
        sState="FAILED", bQuarantined=True,
    )
    sCancel = f"**/api/containers/{S_CONTAINER_NAME}/start/cancel"
    for bSettled in (False, True):
        dictCancel = startReservation._fdictCancelOutcome(
            S_CONTAINER_NAME, recordResult.sReservationId, recordResult, bSettled,
        )
        pageDashboard.route(sCancel, lambda route: route.fulfill(json=dictCancel), times=1)
        pageDashboard.evaluate(
            "sName => VaibifyContainerManager.fnCancelStartContainer(sName)", S_CONTAINER_NAME,
        )
        sWarning = pageDashboard.locator(".toast.warning").last.inner_text()
        assert "was stopped" not in sWarning
        assert "may still be running" in sWarning
        assert ("still terminating" in sWarning) != bSettled
        assert "quarantined" in sWarning
        assert f"vaibify reconcile {S_CONTAINER_NAME}" in sWarning
    sStart = f"**/api/containers/{S_CONTAINER_NAME}/start"
    pageDashboard.route(sStart, lambda route: route.fulfill(status=202, json={}))
    pageDashboard.route(sStart + "-status", lambda route: route.fulfill(json={
        "sState": "FAILED", "sReservationId": "later-start", "sError": "Start refused",
    }))
    with pageDashboard.expect_request(sStart) as requestStart:
        pageDashboard.evaluate(
            "sName => VaibifyContainerManager.fbStartContainer(sName)", S_CONTAINER_NAME,
        )
    assert requestStart.value.post_data_json == {"sAcknowledgeReservationId": "quarantined-start"}
    assert pageDashboard.listPageErrors == []


def _fdictCancelledStart(sReservationId):
    from vaibify.gui import startReservation, startResultStore

    recordResult = startResultStore.StartResultRecord(
        sReservationId, S_CONTAINER_NAME, "initiating-tab", sState="FAILED",
    )
    return startReservation._fdictCancelOutcome(S_CONTAINER_NAME, sReservationId, recordResult, True)


def _ftHoldFirstCancel(pageDashboard, serverHub):
    pageDashboard.goto(serverHub.fsBootstrapUrl(), wait_until="load")
    pageDashboard.wait_for_selector(S_TILE, timeout=15000)
    sStart = f"**/api/containers/{S_CONTAINER_NAME}/start"
    listHeld = []
    pageDashboard.route(sStart + "/cancel", lambda route: listHeld.append(route))
    with pageDashboard.expect_request(sStart + "/cancel"):
        pageDashboard.evaluate(
            "sName => { window.promiseCancel = VaibifyContainerManager.fnCancelStartContainer(sName) }",
            S_CONTAINER_NAME,
        )
    return sStart, listHeld


def _fnRequireReplacementOnRetry(pageDashboard, sStart, listHeld):
    assert len(listHeld) == 1
    listHeld.pop().fulfill(json=_fdictCancelledStart("first-start"))
    pageDashboard.evaluate("() => window.promiseCancel")
    _fnRequireRetryBody(pageDashboard, sStart)


def _fnRequireRetryBody(pageDashboard, sStart):
    pageDashboard.route(sStart, lambda route: route.fulfill(status=202, json={"sReservationId": "third-start"}))
    pageDashboard.route(sStart + "-status", lambda route: route.fulfill(json={
        "sState": "FAILED", "sReservationId": "third-start", "sError": "Third start failed",
    }))
    with pageDashboard.expect_request(sStart) as requestStart:
        pageDashboard.evaluate("sName => VaibifyContainerManager.fbStartContainer(sName)", S_CONTAINER_NAME)
    assert requestStart.value.post_data_json == {"sAcknowledgeReservationId": "replacement"}
    assert pageDashboard.listPageErrors == []


@pytest.mark.falsification
def testLateCancelPreservesTheNewerFailureOnRetry(pageDashboard, serverHub):
    """Kills: overwriting the replacement failure with the earlier Cancel reply."""
    sStart, listHeld = _ftHoldFirstCancel(pageDashboard, serverHub)
    pageDashboard.route(sStart + "-status", lambda route: route.fulfill(json={
        "sState": "FAILED", "sReservationId": "replacement", "sError": "Replacement failed",
    }))
    pageDashboard.evaluate("""sName => {
        sessionStorage.setItem("vaibifyPendingStartName", sName);
        return VaibifyContainerManager.fnResumeInterruptedStart();
    }""", S_CONTAINER_NAME)
    _fnRequireReplacementOnRetry(pageDashboard, sStart, listHeld)


@pytest.mark.falsification
def testLateCancelPreservesANewerCancelBeforeItsPollReturns(pageDashboard, serverHub):
    """Kills: waiting for the poll before distinguishing the replacement Start."""
    sStart, listHeld = _ftHoldFirstCancel(pageDashboard, serverHub)
    sCancel = "sName => VaibifyContainerManager.fnCancelStartContainer(sName)"
    pageDashboard.route(sStart + "/cancel", lambda route: route.fulfill(
        json=_fdictCancelledStart("first-start")), times=1)
    pageDashboard.evaluate(sCancel, S_CONTAINER_NAME)
    listPolls = []
    pageDashboard.route(sStart, lambda route: route.fulfill(status=202, json={"sReservationId": "replacement"}))
    pageDashboard.route(sStart + "-status", lambda route: listPolls.append(route))
    with pageDashboard.expect_request(sStart) as requestStart:
        with pageDashboard.expect_request(sStart + "-status"):
            pageDashboard.evaluate(
                "sName => { window.promiseStart = VaibifyContainerManager.fbStartContainer(sName) }",
                S_CONTAINER_NAME,
            )
    assert requestStart.value.post_data_json == {"sAcknowledgeReservationId": "first-start"}
    pageDashboard.route(sStart + "/cancel", lambda route: route.fulfill(
        json=_fdictCancelledStart("replacement")), times=1)
    pageDashboard.evaluate(sCancel, S_CONTAINER_NAME)
    assert len(listPolls) == 1
    _fnRequireReplacementOnRetry(pageDashboard, sStart, listHeld)
    listPolls.pop().fulfill(json={
        "sState": "FAILED", "sReservationId": "third-start", "sError": "Third start failed",
    })
    pageDashboard.evaluate("() => window.promiseStart")
    assert pageDashboard.listPageErrors == []


@pytest.mark.falsification
def testOldStatusCannotReplaceTheNewerCancelOnRetry(pageDashboard, serverHub):
    """Kills: delivering the earlier status to the replacement's retry record."""
    pageDashboard.goto(serverHub.fsBootstrapUrl(), wait_until="load")
    pageDashboard.wait_for_selector(S_TILE, timeout=15000)
    sStart = f"**/api/containers/{S_CONTAINER_NAME}/start"
    listPolls = []
    listHeld = []
    pageDashboard.route(sStart + "-status", lambda route: listPolls.append(route))
    for sLabel in ("first-start", "replacement"):
        pageDashboard.route(sStart, lambda route: route.fulfill(
            status=202, json={"sReservationId": sLabel}), times=1)
        with pageDashboard.expect_request(sStart + "-status"):
            pageDashboard.evaluate("""([sName, sLabel]) => {
                window[sLabel] = VaibifyContainerManager.fbStartContainer(sName);
            }""", [S_CONTAINER_NAME, sLabel])
        if sLabel == "first-start":
            pageDashboard.route(sStart + "/cancel", lambda route: route.fulfill(
                json=_fdictCancelledStart("first-start")), times=1)
            pageDashboard.evaluate("sName => VaibifyContainerManager.fnCancelStartContainer(sName)", S_CONTAINER_NAME)
    pageDashboard.route(sStart + "/cancel", lambda route: listHeld.append(route))
    with pageDashboard.expect_request(sStart + "/cancel"):
        pageDashboard.evaluate(
            "sName => { window.promiseCancel = VaibifyContainerManager.fnCancelStartContainer(sName) }",
            S_CONTAINER_NAME,
        )
    assert len(listPolls) == 2
    listPolls.pop(0).fulfill(json={
        "sState": "FAILED", "sReservationId": "first-start", "sError": "First start failed",
    })
    pageDashboard.evaluate("() => window['first-start']")
    listHeld.pop().fulfill(json=_fdictCancelledStart("replacement"))
    pageDashboard.evaluate("() => window.promiseCancel")
    _fnRequireRetryBody(pageDashboard, sStart)
    listPolls.pop().fulfill(json={
        "sState": "FAILED", "sReservationId": "replacement", "sError": "Replacement failed",
    })
    pageDashboard.evaluate("() => window.replacement")
    assert pageDashboard.listPageErrors == []


@pytest.mark.falsification
def testDelayedStartAcceptanceKeepsTheFailureAlreadyShown(pageDashboard, serverHub):
    """Kills: replacing the failure learned from Cancel when the 202 arrives."""
    pageDashboard.goto(serverHub.fsBootstrapUrl(), wait_until="load")
    pageDashboard.wait_for_selector(S_TILE, timeout=15000)
    sStart = f"**/api/containers/{S_CONTAINER_NAME}/start"
    listStarts = []
    listPolls = []
    pageDashboard.route(sStart, lambda route: listStarts.append(route))
    pageDashboard.route(sStart + "-status", lambda route: listPolls.append(route))
    with pageDashboard.expect_request(sStart):
        pageDashboard.evaluate(
            "sName => { window.promiseStart = VaibifyContainerManager.fbStartContainer(sName) }",
            S_CONTAINER_NAME,
        )
    pageDashboard.route(sStart + "/cancel", lambda route: route.fulfill(
        json=_fdictCancelledStart("replacement")), times=1)
    pageDashboard.evaluate("sName => VaibifyContainerManager.fnCancelStartContainer(sName)", S_CONTAINER_NAME)
    with pageDashboard.expect_request(sStart + "-status"):
        listStarts.pop().fulfill(status=202, json={"sReservationId": "replacement"})
    _fnRequireRetryBody(pageDashboard, sStart)
    listPolls.pop().fulfill(json={
        "sState": "FAILED", "sReservationId": "replacement", "sError": "Replacement failed",
    })
    pageDashboard.evaluate("() => window.promiseStart")
    assert pageDashboard.listPageErrors == []


@pytest.mark.falsification
def testRefusedStartKeepsTheOutstandingCancelOnRetry(pageDashboard, serverHub):
    """Kills: detaching the outstanding Cancel when a new Start is refused."""
    sStart, listHeld = _ftHoldFirstCancel(pageDashboard, serverHub)
    pageDashboard.route(sStart, lambda route: route.fulfill(status=409, json={
        "detail": {"sMessage": "Read the previous failure first."},
    }), times=1)
    assert not pageDashboard.evaluate("sName => VaibifyContainerManager.fbStartContainer(sName)", S_CONTAINER_NAME)
    listHeld.pop().fulfill(json=_fdictCancelledStart("replacement"))
    pageDashboard.evaluate("() => window.promiseCancel")
    _fnRequireRetryBody(pageDashboard, sStart)
