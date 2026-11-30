"""A late file listing never replaces the directory the browser now shows.

The oracle is the independently seeded directory and actual upload target.
Responses are fetched from the real hub, held at the browser transport, and
released in the opposite order. No API method returns a canned listing.
"""

import json

import pytest

from tests.browser.fakeDockerAdapter import S_CONTAINER_ID
from tests.browser.filesLane import (
    fixtureDropClaimsBetweenJourneys,  # noqa: F401 (autouse fixture)
    fnAwaitTheSummary,
    fnBrowseTo,
    fnDropFilesOn,
    fnEnterTheContainerFilesPanel,
)


pytestmark = pytest.mark.browser

S_ROOT = "/workspace"
S_DIRECTORY = "/workspace/data"
S_CURRENT_REFUSAL = "This folder is unavailable; select another folder."


@pytest.fixture
def adapter(serverHub):
    adapterDocker = serverHub.adapterDocker
    adapterDocker.fnResetProjectFiles()
    adapterDocker.fnSeedDirectory(S_DIRECTORY + "/sub")
    adapterDocker.fnSeedFile(S_DIRECTORY + "/kept.txt", b"kept")
    yield adapterDocker
    adapterDocker.fnResetProjectFiles()


def _fnOpenFilesWithoutTheTimer(page, serverHub):
    fnEnterTheContainerFilesPanel(page, serverHub)
    page.evaluate("() => VaibifyPolling.fnStopFileTreePolling()")
    fnBrowseTo(page, S_ROOT)


def _fdictHoldNextListing(page, serverHub, sDirectory):
    dictHeld = {"bReleased": False}
    sUrl = serverHub.sBaseUrl + "/api/files/" + S_CONTAINER_ID + sDirectory
    page.evaluate("() => { window.__bListingResponseHeld = false; }")

    def fnHold(routeIntercepted):
        if "route" in dictHeld:
            routeIntercepted.continue_()
            return
        dictHeld["route"] = routeIntercepted
        response = routeIntercepted.fetch()
        assert response.status == 200
        dictHeld["response"] = response
        page.evaluate("() => { window.__bListingResponseHeld = true; }")

    dictHeld["sUrl"] = sUrl
    dictHeld["fnRoute"] = fnHold
    page.route(sUrl, fnHold)
    return dictHeld


def _fnStartHeldListing(page, sOperation, sDirectory):
    page.evaluate(
        """([sOperation, sDirectory]) => {
            window.__promiseHeldListing = sOperation === 'load'
                ? VaibifyFiles.fnLoadDirectory(sDirectory)
                : VaibifyFiles.fnRefreshCurrentDirectory();
        }""",
        [sOperation, sDirectory],
    )
    page.wait_for_function(
        "() => window.__bListingResponseHeld === true", timeout=15000)


def _fnReleaseHeldListing(page, dictHeld, bRefuse=False):
    if not dictHeld["bReleased"] and "response" in dictHeld:
        dictHeld["bReleased"] = True
        if bRefuse:
            dictHeld["route"].fulfill(
                status=503, content_type="application/json",
                body=json.dumps({"detail": S_CURRENT_REFUSAL}))
        else:
            dictHeld["route"].fulfill(response=dictHeld["response"])
        page.evaluate("async () => { await window.__promiseHeldListing; }")
    page.unroute(dictHeld["sUrl"], dictHeld["fnRoute"])


def _flistReadNames(page):
    return sorted(page.locator("#listFiles .file-name").all_text_contents())


def _fnAssertTheDataDirectory(page):
    assert page.evaluate("() => VaibifyFiles.fsCaptureDirectory()") == S_DIRECTORY
    assert page.locator("#fileBreadcrumb .crumb").last.get_attribute(
        "data-path") == S_DIRECTORY
    assert _flistReadNames(page) == ["kept.txt", "sub"]


def _fnAssertAnOldRootReplyIsIgnored(page, serverHub, adapter, sOperation):
    _fnOpenFilesWithoutTheTimer(page, serverHub)
    dictHeld = _fdictHoldNextListing(page, serverHub, S_ROOT)
    try:
        _fnStartHeldListing(page, sOperation, S_ROOT)
        fnBrowseTo(page, S_DIRECTORY)
        _fnAssertTheDataDirectory(page)
        _fnReleaseHeldListing(page, dictHeld)
        _fnAssertTheDataDirectory(page)
        fnDropFilesOn(
            page, '#listFiles .file-item[data-path="/workspace/data/sub"]',
            [("inner.txt", "inner")])
        fnAwaitTheSummary(page)
        assert adapter.dictProjectFiles[S_DIRECTORY + "/sub/inner.txt"] == b"inner"
        assert S_DIRECTORY + "/inner.txt" not in adapter.dictProjectFiles
        assert page.listPageErrors == []
    finally:
        _fnReleaseHeldListing(page, dictHeld)


@pytest.mark.falsification
def testAnOlderNavigationCannotReplaceTheCurrentDirectory(
    pageDashboard, serverHub, adapter,
):
    """Kills: accepting every listing after the selected directory changed."""
    _fnAssertAnOldRootReplyIsIgnored(pageDashboard, serverHub, adapter, "load")


@pytest.mark.falsification
def testAnOlderRefreshCannotReplaceTheCurrentDirectory(
    pageDashboard, serverHub, adapter,
):
    """Kills: accepting a refresh for the directory the researcher left."""
    _fnAssertAnOldRootReplyIsIgnored(pageDashboard, serverHub, adapter, "refresh")


def _fnAssertANewerRefreshWins(page, serverHub, adapter, bSameFingerprint):
    _fnOpenFilesWithoutTheTimer(page, serverHub)
    fnBrowseTo(page, S_DIRECTORY)
    adapter.fnSeedFile(S_DIRECTORY + "/stale.txt", b"stale")
    dictHeld = _fdictHoldNextListing(page, serverHub, S_DIRECTORY)
    try:
        _fnStartHeldListing(page, "load", S_DIRECTORY)
        del adapter.dictProjectFiles[S_DIRECTORY + "/stale.txt"]
        listExpected = ["kept.txt", "sub"]
        if not bSameFingerprint:
            adapter.fnSeedFile(S_DIRECTORY + "/fresh.txt", b"fresh")
            listExpected = ["fresh.txt", "kept.txt", "sub"]
        page.evaluate("async () => { await VaibifyFiles.fnRefreshCurrentDirectory(); }")
        assert _flistReadNames(page) == listExpected
        _fnReleaseHeldListing(page, dictHeld)
        assert _flistReadNames(page) == listExpected
        assert page.listPageErrors == []
    finally:
        _fnReleaseHeldListing(page, dictHeld)


@pytest.mark.falsification
def testAnOlderReadCannotUndoANewerRefresh(pageDashboard, serverHub, adapter):
    """Kills: applying an older read within the same navigation generation."""
    _fnAssertANewerRefreshWins(pageDashboard, serverHub, adapter, False)


@pytest.mark.falsification
def testAnUnchangedRefreshStillRetiresAnOlderReply(pageDashboard, serverHub, adapter):
    """Kills: retiring older reads only when the newer names changed."""
    _fnAssertANewerRefreshWins(pageDashboard, serverHub, adapter, True)


@pytest.mark.falsification
def testAnOldDirectoryErrorCannotClearTheNewDirectory(
    pageDashboard, serverHub, adapter,
):
    """Kills: allowing an obsolete request's error to clear the current list."""
    _fnOpenFilesWithoutTheTimer(pageDashboard, serverHub)
    dictHeld = _fdictHoldNextListing(pageDashboard, serverHub, S_ROOT)
    try:
        _fnStartHeldListing(pageDashboard, "load", S_ROOT)
        fnBrowseTo(pageDashboard, S_DIRECTORY)
        _fnReleaseHeldListing(pageDashboard, dictHeld, bRefuse=True)
        _fnAssertTheDataDirectory(pageDashboard)
        assert pageDashboard.locator("#listFiles .files-panel-failure").count() == 0
        assert pageDashboard.listPageErrors == []
    finally:
        _fnReleaseHeldListing(pageDashboard, dictHeld)


def testTheCurrentDirectoryErrorIsStillShown(pageDashboard, serverHub, adapter):
    """A genuine current failure remains visible with its actionable reason."""
    _fnOpenFilesWithoutTheTimer(pageDashboard, serverHub)
    dictHeld = _fdictHoldNextListing(pageDashboard, serverHub, S_DIRECTORY)
    try:
        _fnStartHeldListing(pageDashboard, "load", S_DIRECTORY)
        _fnReleaseHeldListing(pageDashboard, dictHeld, bRefuse=True)
        assert S_CURRENT_REFUSAL in pageDashboard.locator(
            "#listFiles .files-panel-failure").inner_text()
        assert pageDashboard.listPageErrors == []
    finally:
        _fnReleaseHeldListing(pageDashboard, dictHeld)


@pytest.mark.falsification
def testAReplyFromThePreviousViewCannotReplaceTheList(
    pageDashboard, serverHub, adapter,
):
    """Kills: admitting a reply from a view the researcher already left."""
    _fnOpenFilesWithoutTheTimer(pageDashboard, serverHub)
    listBefore = _flistReadNames(pageDashboard)
    adapter.fnSeedFile(S_ROOT + "/old-view.txt", b"old view")
    dictHeld = _fdictHoldNextListing(pageDashboard, serverHub, S_ROOT)
    try:
        _fnStartHeldListing(pageDashboard, "load", S_ROOT)
        pageDashboard.evaluate("() => VaibifyApp.fnAdvanceViewGeneration()")
        _fnReleaseHeldListing(pageDashboard, dictHeld)
        assert _flistReadNames(pageDashboard) == listBefore
        assert "old-view.txt" not in _flistReadNames(pageDashboard)
        assert pageDashboard.listPageErrors == []
    finally:
        _fnReleaseHeldListing(pageDashboard, dictHeld)
