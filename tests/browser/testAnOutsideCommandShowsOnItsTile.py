"""A command Vaibify did not start shows on its environment's tile.

The hub's registry listing carries each environment's exec-watch claim.
When a command Vaibify did not start has run in a container, the tile
shows an "outside command" chip whose window names what ran, when
watching began and what clears it. The command was reported from inside
the container, so the page must show it as text, never as markup.
"""

import re

import pytest

from tests.browser.fakeDockerAdapter import S_CONTAINER_NAME

pytestmark = pytest.mark.browser

S_HOSTILE_COMMAND = '<img src=x onerror="window.bOutsideCommandRan=true">'
S_WATCHING_SINCE = "2026-12-17T21:00:00+00:00"
PATTERN_REGISTRY_LISTING = re.compile(r".*/api/registry(\?.*)?$")


def _fdictUnprovenClaim():
    return {
        "sState": "unproven", "sWatchStatus": "watching",
        "sWatchingSinceIso": S_WATCHING_SINCE,
        "listForeignExecs": [{
            "sExecId": "a" * 64, "sStartedIso": "2026-12-17T21:05:00+00:00",
            "sCommand": S_HOSTILE_COMMAND,
        }],
        "iForeignExecCount": 1, "sLastStopIso": "",
        "sReason": "1 exec(s) not started by Vaibify ran in this container.",
        "sRemedy": f"vaibify reconcile {S_CONTAINER_NAME}",
    }


def _fnAddTheClaimToTheListing(pageDashboard, dictClaim):
    """Answer the real listing with the claim added to the container."""

    def fnAnswer(route):
        if route.request.method != "GET":
            route.continue_()
            return
        response = route.fetch()
        dictListing = response.json()
        for dictContainer in dictListing.get("listContainers", []):
            if dictContainer.get("sContainerName") == S_CONTAINER_NAME:
                dictContainer["dictExecWatch"] = dictClaim
        route.fulfill(response=response, json=dictListing)

    pageDashboard.route(PATTERN_REGISTRY_LISTING, fnAnswer)


@pytest.mark.falsification
def testTheChipShowsWhatRanAsTextAndWhatClearsIt(pageDashboard, serverHub):
    """Kills: putting a reported command into the window as markup."""
    _fnAddTheClaimToTheListing(pageDashboard, _fdictUnprovenClaim())
    pageDashboard.goto(serverHub.fsBootstrapUrl(), wait_until="load")
    pageDashboard.wait_for_selector(
        ".containment-chip--unproven", timeout=15000)
    pageDashboard.click(".containment-chip--unproven")
    pageDashboard.wait_for_selector("#modalInfo .modal-info-body li")
    sWindow = pageDashboard.locator("#modalInfo").inner_text()
    assert S_HOSTILE_COMMAND in sWindow
    assert pageDashboard.evaluate("() => window.bOutsideCommandRan") is None
    assert S_WATCHING_SINCE in sWindow
    assert pageDashboard.locator("#modalInfo pre").inner_text() == (
        f"vaibify reconcile {S_CONTAINER_NAME}")
    assert pageDashboard.locator("#workflowPicker").is_hidden(), (
        "the chip opened its window without also opening the environment")
    assert pageDashboard.listPageErrors == []


def testNoChipWhenNothingFromOutsideWasSeen(pageDashboard, serverHub):
    dictClaim = dict(_fdictUnprovenClaim(), sState="no-foreign-exec-seen",
                     listForeignExecs=[], iForeignExecCount=0, sRemedy="")
    _fnAddTheClaimToTheListing(pageDashboard, dictClaim)
    pageDashboard.goto(serverHub.fsBootstrapUrl(), wait_until="load")
    pageDashboard.wait_for_selector(".container-tile", timeout=15000)
    assert pageDashboard.locator(".containment-chip--unproven").count() == 0
