"""The root the server sent is the root the panels actually request.

Storing the answer is not the same as using it. The failure this
catches is the ordinary one for a value threaded through a dashboard:
the handshake carries it, a getter returns it, and the panel that
needed it goes on writing the constant — green everywhere, and the
host researcher's file browser still opens a directory that exists on
nobody's machine.

So the assertion is on the REQUEST. The root is applied through the
real applier, the real file panel is asked to load its default
directory, and the URL it produces is read off the wire.
"""

import json
from urllib.parse import unquote, urlsplit

import pytest

from tests.browser.filesLane import (
    fixtureDropClaimsBetweenJourneys,  # noqa: F401  (autouse fixture)
    fnEnterTheContainerFilesPanel,
    fnEnterTheHostFilesPanel,
    fsHostProjectDirectory,
)
from tests.browser.fakeDockerAdapter import S_WORKSPACE_ROOT


pytestmark = pytest.mark.browser

S_FILES_ROUTE_PREFIX = "/api/files/"
S_CONNECT_ROUTE_GLOB = "**/api/connect/*"


def _flistCaptureFilesRequestPaths(page, serverHub, bHostProject):
    """Observe real file requests from a genuinely claimed project.

    Only the older-server case changes a reply: its real connect
    response loses the root field, retaining the resource and lease.
    """
    listRequested = []
    page.on("request", lambda request: (
        listRequested.append(request.url)
        if urlsplit(request.url).path.startswith(S_FILES_ROUTE_PREFIX)
        else None
    ))
    if bHostProject:
        fnEnterTheHostFilesPanel(page, serverHub)
    else:
        def fnOmitWorkspaceRoot(routeConnect):
            responseConnect = routeConnect.fetch()
            dictConnect = responseConnect.json()
            dictConnect.pop("sWorkspaceRoot")
            routeConnect.fulfill(
                response=responseConnect, body=json.dumps(dictConnect))

        page.route(S_CONNECT_ROUTE_GLOB, fnOmitWorkspaceRoot)
        fnEnterTheContainerFilesPanel(page, serverHub)
    page.evaluate(
        "async () => { await VaibifyFiles.fnLoadDirectory(); }",
    )
    return listRequested


def testTheFilePanelBrowsesTheRootTheServerSent(pageDashboard, serverHub):
    """A host project's file panel opens its own directory.

    Kills: keeping the ``/workspace`` constant in the file panel's
    default, which browses a path a host machine does not have and
    reports the project empty.
    """
    sHostRoot = fsHostProjectDirectory(serverHub)
    listRequested = _flistCaptureFilesRequestPaths(
        pageDashboard, serverHub, bHostProject=True,
    )
    assert listRequested, "the file panel issued no request at all"
    assert unquote(urlsplit(listRequested[-1]).path).endswith(sHostRoot), (
        f"the file panel ignored the root the server sent: {listRequested}"
    )
    assert pageDashboard.listPageErrors == []


def testTheContainerRootStillReachesThePanel(pageDashboard, serverHub):
    """The other direction: a container project browses /workspace.

    Kills: hard-coding a host-shaped root, or dropping the fallback
    that keeps an older server — one that sends no root at all —
    behaving exactly as it did.
    """
    listRequested = _flistCaptureFilesRequestPaths(
        pageDashboard, serverHub, bHostProject=False,
    )
    assert listRequested, "the file panel issued no request at all"
    assert unquote(urlsplit(listRequested[-1]).path).endswith(
        S_WORKSPACE_ROOT
    ), f"a container project stopped browsing /workspace: {listRequested}"
    assert pageDashboard.listPageErrors == []
