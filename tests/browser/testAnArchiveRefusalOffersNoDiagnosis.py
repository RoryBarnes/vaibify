"""A build the archive server refused offers no diagnosis of this host.

The diagnosis runs this computer's checks. When a package archive
answers a build with a 5xx, the fault is on the archive's machine, and
the checks can find nothing: a researcher who clicked through read a
report about their Python and shell while the build log said 503.
The server classifies the failure and says whether a diagnosis is
offered (``bOfferDiagnosis``); the failure window renders that and
decides nothing itself.

Both ways to the failure window are driven: the POST's own answer, and
the progress record a tab re-attaches to when the request dropped.
Neither payload is written by hand. The POST's answer is the server's
real ``_fdictBuildFailureDetail``, and the progress record is the real
record served by the real endpoint of the hub under test, so a key
renamed on either side fails here.
"""

import json

import pytest

from vaibify.gui import buildRoutes

from .fakeDockerAdapter import S_CONTAINER_NAME


pytestmark = pytest.mark.browser


S_ARCHIVE_REFUSAL_TAIL = (
    "#7 419.1 E: Failed to fetch https://archive.example.org/ubuntu/dists/"
    "noble/main/binary-arm64/Packages  503  Service Unavailable "
    "[IP: 192.0.2.10 443]\n"
)
S_UNREACHABLE_ARCHIVE_TAIL = (
    "#7 1.00 E: Failed to fetch http://archive.example.org/ubuntu/dists/"
    "noble/InRelease  Temporary failure resolving 'archive.example.org'\n"
)


class _BuildFailureWithTail(RuntimeError):
    """A build error carrying Docker's output, as imageBuilder raises it."""

    def __init__(self, sStderrTail):
        super().__init__("Docker command failed (exit 1)")
        self.sStderrTail = sStderrTail


def _fnAnswerTheBuildWith(pageDashboard, sStderrTail):
    """Answer the build POST with the server's own failure detail."""
    dictDetail = buildRoutes._fdictBuildFailureDetail(
        _BuildFailureWithTail(sStderrTail), sStderrTail, S_CONTAINER_NAME)
    pageDashboard.route(
        "**/api/containers/*/build",
        lambda route: route.fulfill(
            status=500, content_type="application/json",
            body=json.dumps({"detail": dictDetail}),
        ),
    )


def _fnBuildAndWait(pageDashboard):
    """Run the dashboard's build to its end."""
    pageDashboard.evaluate(
        """(sName) => VaibifyContainerManager.fnBuildContainer(
            sName, false)""",
        S_CONTAINER_NAME,
    )


def _fnOpenTheDashboard(pageDashboard, serverHub):
    pageDashboard.goto(serverHub.fsBootstrapUrl(), wait_until="load")
    pageDashboard.wait_for_selector(".container-tile", timeout=10000)


@pytest.mark.falsification
def test_a_build_the_archive_refused_offers_no_diagnosis(
    pageDashboard, serverHub,
):
    """The window says to rebuild later and hides the diagnosis button.

    The window is reused, so the second half checks that a failure this
    host CAN diagnose offers the button again after one that hid it.

    Kills: In _fnShowBuildFailureModal, leave the diagnosis button
    shown whatever the server's bOfferDiagnosis says.
    """
    _fnOpenTheDashboard(pageDashboard, serverHub)
    _fnAnswerTheBuildWith(pageDashboard, S_ARCHIVE_REFUSAL_TAIL)
    _fnBuildAndWait(pageDashboard)
    assert pageDashboard.is_visible("#modalBuildFailure")
    sMessage = pageDashboard.text_content("#buildFailureMessage")
    assert "archive.example.org" in sMessage
    assert "Rebuild later" in sMessage
    assert not pageDashboard.is_visible("#buttonBuildFailureDiagnose"), (
        "a fault on the archive's machine was offered this host's checks"
    )
    pageDashboard.click("#buttonBuildFailureClose")
    pageDashboard.unroute("**/api/containers/*/build")
    _fnAnswerTheBuildWith(pageDashboard, S_UNREACHABLE_ARCHIVE_TAIL)
    _fnBuildAndWait(pageDashboard)
    assert pageDashboard.is_visible("#buttonBuildFailureDiagnose"), (
        "the button stayed hidden for a failure this host can diagnose"
    )


@pytest.mark.falsification
def test_a_reattached_tab_renders_the_records_verdict(
    pageDashboard, serverHub,
):
    """A dropped request reads the sentence and verdict off the record.

    The record is written by the server's own failure path and served
    by the hub under test, which runs in this process.

    Kills: In _fnWatchRunningBuild, stop passing the record's
    bOfferDiagnosis to the failure window.
    """
    _fnOpenTheDashboard(pageDashboard, serverHub)
    dictProgress = buildRoutes._fdictOpenBuildProgress(S_CONTAINER_NAME)
    try:
        buildRoutes._fnRecordBuildLine(dictProgress, S_ARCHIVE_REFUSAL_TAIL)
        buildRoutes._fnRecordBuildFailureExplanation(
            dictProgress, _BuildFailureWithTail(S_ARCHIVE_REFUSAL_TAIL),
            {"sName": S_CONTAINER_NAME})
        buildRoutes._fnCloseBuildProgress(dictProgress, "failed")
        pageDashboard.route(
            "**/api/containers/*/build", lambda route: route.abort())
        _fnBuildAndWait(pageDashboard)
        sMessage = pageDashboard.text_content("#buildFailureMessage")
        assert "Rebuild later" in sMessage, (
            "the re-attached tab showed a generic sentence: " + sMessage
        )
        assert not pageDashboard.is_visible("#buttonBuildFailureDiagnose")
    finally:
        buildRoutes._DICT_BUILD_PROGRESS.pop(S_CONTAINER_NAME, None)
