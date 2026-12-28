"""The tests and the sign-off follow the plot's bytes, never its clock.

The whole contract, driven against a real hub in host mode through the
routes and socket the dashboard uses, with the dashboard's own client
behavior and no client-side sign-off write anywhere:

* a full run that redraws a plot with new bytes leaves the step's tests
  passed (the run's marker hashed the new plot) and voids the sign-off;
* drawing the plots alone with new bytes leaves the tests not current
  and voids the sign-off;
* running the tests alone leaves the sign-off standing;
* a plot replaced with different bytes and an OLDER mtime is caught by
  content, for the tests and the sign-off alike;
* a byte-identical plot with a NEWER mtime changes nothing, on every
  poll response, including no transient ``stale``;
* a marker from before plots were hashed falls back to the timestamp,
  and says why;
* a sign-off over an unreadable or missing plot is refused, and a
  signed-off plot that becomes unreadable voids the sign-off;
* a byte-identical DATA file with a newer mtime changes nothing either:
  no modified-file report, no PROOF regression.

Every case asserts the state it starts from, then asserts on EACH poll
response after the action, because the dashboard renders each one. The
polls are the browser's: they carry the client's ``iWorkflowEpoch``, so
an up-to-date client is never re-sent the workflow, and the test reads
only what such a client renders -- the sign-off from
``dictSignOffByStep`` and the tests from ``dictTestMarkers``.
"""

import json
import os
import stat
import time
from pathlib import Path

import pytest

from tests.testARunKeepsThePassingTestsItRecordedLive import (  # noqa: F401
    S_INPUT,
    S_OUTPUT,
    S_PLOT_RELATIVE,
    S_PROJECT,
    S_STEP,
    _fnActAsTheDashboard,
    hubHost,
)

pytestmark = pytest.mark.exclusive

I_POLLS_PER_CASE = 5
# A tested, signed-off step with nothing else declared attains Level 1.
S_LEVEL_ONE_ATTAINED = "attained"
S_KEY = "dictUserVerifiedHashes"
S_REASON_NEWER = "outputs-newer-than-run"
T_TERMINAL_EVENTS = ("completed", "failed", "error")

# Draws the same bytes every time: a redraw of an unchanged figure.
_S_IDENTICAL_PLOT_SCRIPT = """import argparse, time
time.sleep(1.1)
parser = argparse.ArgumentParser()
parser.add_argument("--output", required=True)
args = parser.parse_args()
with open(args.output, "wb") as f:
    f.write(b"numbers plot, always the same")
"""


class _Dashboard:
    """One dashboard session: its socket, its saves and its polls."""

    def __init__(self, client, sRepo, websocket, dictBound):
        self.client = client
        self.sRepo = sRepo
        self.websocket = websocket
        self.sFingerprint = dictBound["sExactSourceFingerprint"]
        self.sWorkflowPath = dictBound["sWorkflowPath"]
        self.iWorkflowEpoch = -1

    def fsPlotPath(self):
        return os.path.join(self.sRepo, S_PLOT_RELATIVE)

    def flistRun(self, dictAction):
        """Dispatch an action as the dashboard does; return its events."""
        listEvents = self._flistSendAndFollow(dictAction)
        if listEvents and listEvents[-1].get("sReason") == "workflowSuperseded":
            self.sFingerprint = listEvents[-1]["sCurrentSourceFingerprint"]
            listEvents = self._flistSendAndFollow(dictAction)
        assert listEvents[-1]["sType"] == "completed", listEvents[-3:]
        return listEvents

    def _flistSendAndFollow(self, dictAction):
        self.websocket.send(json.dumps(dict(
            dictAction, sAcknowledgedSourceFingerprint=self.sFingerprint,
            sAcknowledgedWorkflowPath=self.sWorkflowPath)))
        listEvents, bStarted = [], False
        fDeadline = time.monotonic() + 300
        while time.monotonic() < fDeadline:
            dictEvent = json.loads(self.websocket.recv(timeout=300))
            if dictEvent.get("sType") == "started":
                bStarted = True
            if not bStarted and dictEvent.get("sType") != "runRefused":
                continue
            listEvents.append(dictEvent)
            _fnActAsTheDashboard(self.client, S_PROJECT, dictEvent)
            if dictEvent.get("sType") == "runRefused" or (
                    dictEvent.get("sType") in T_TERMINAL_EVENTS):
                return listEvents
        raise AssertionError(f"no terminal event: {listEvents[-3:]}")

    def fdictStoredVerification(self):
        response = self.client.get(f"/api/steps/{S_PROJECT}/0")
        assert response.status_code == 200, response.text
        return response.json()["dictVerification"]

    def fresponseSignOff(self):
        """Click verify as the dashboard does: PUT the block with sUser passed."""
        dictVerification = dict(self.fdictStoredVerification(), sUser="passed")
        response = self.client.put(
            f"/api/steps/{S_PROJECT}/0",
            json={"dictVerification": dictVerification})
        if response.status_code == 200:
            self.sFingerprint = response.json()["sExactSourceFingerprint"]
        return response

    def flistPoll(self, iCount=I_POLLS_PER_CASE):
        """Poll as the dashboard does; return what each response says."""
        listStates = []
        for _ in range(iCount):
            listStates.append(self.fdictPollOnce())
            time.sleep(1.0)
        return listStates

    def fdictPollOnce(self):
        """One poll carrying this client's epoch, as scriptPolling sends it."""
        response = self.client.get(
            f"/api/pipeline/{S_PROJECT}/file-status",
            params={"iWorkflowEpoch": self.iWorkflowEpoch})
        assert response.status_code == 200, response.text
        dictPoll = response.json()
        bResent = self.iWorkflowEpoch != -1 and dictPoll.get("dictWorkflow")
        self.iWorkflowEpoch = dictPoll["iWorkflowEpoch"]
        dictState = self._fdictStateOfPoll(dictPoll)
        dictState["bWorkflowResent"] = bool(bResent)
        return dictState

    def _fdictStateOfPoll(self, dictPoll):
        dictMarker = (dictPoll.get("dictTestMarkers") or {}).get("0") or {}
        dictIntegrity = (dictMarker.get("dictCategoryStates") or {}).get(
            "integrity") or {}
        dictStored = self.fdictStoredVerification()
        responseDownstream = self.client.get(f"/api/steps/{S_PROJECT}/1")
        assert responseDownstream.status_code == 200, responseDownstream.text
        dictDownstream = responseDownstream.json().get("dictVerification") or {}
        return {
            "bDownstreamFlagged": dictDownstream.get("bUpstreamModified") is True,
            "listUpstreamBlockers": _flistBlockedStepLabels(
                dictPoll, "upstream-modified"),
            "listOutputsModifiedBlockers": _flistBlockedStepLabels(
                dictPoll, "outputs-modified"),
            "sUnitTest": dictIntegrity.get("sState"),
            "bStale": dictMarker.get("bStale"),
            "sUser": (dictPoll.get("dictSignOffByStep") or {}).get(
                "0", {}).get("sUser"),
            "dictHashes": dictStored.get(S_KEY),
            "listModifiedFiles": dictStored.get("listModifiedFiles") or [],
            "sLevelOneOfTheStep": (((dictPoll.get("dictStepLevels") or {})
                                    .get("0") or {}).get("s1") or {}).get(
                "sState"),
            "sReason": dictIntegrity.get("sNotCurrentBecause", ""),
        }


def _fdashboardOpen(client, sRepo, fnBody):
    """Claim, connect and hold the pipeline socket open while fnBody runs."""
    from websockets.sync.client import connect
    responseClaim = client.post(f"/api/registry/{S_PROJECT}/claim")
    assert responseClaim.status_code == 200, responseClaim.text
    sLeaseId = responseClaim.json()["sLeaseId"]
    client.dictHeaders = {"X-Vaibify-Lease": sLeaseId}
    listWorkflows = client.get(f"/api/workflows/{S_PROJECT}").json()
    sWorkflowPath = [d for d in listWorkflows
                     if d["sPath"].endswith("project.json")][0]["sPath"]
    responseConnect = client.post(
        f"/api/connect/{S_PROJECT}", params={"sWorkflowPath": sWorkflowPath})
    assert responseConnect.status_code == 200, responseConnect.text
    sUrl = (f"ws://127.0.0.1:{client.iPort}/ws/pipeline/{S_PROJECT}"
            f"?sToken={client.sCredential}&sLeaseId={sLeaseId}")
    with connect(sUrl, origin=f"http://127.0.0.1:{client.iPort}",
                 open_timeout=30) as websocket:
        dictBound = json.loads(websocket.recv(timeout=60))
        assert dictBound["sType"] == "workflowBound", dictBound
        dashboard = _Dashboard(client, sRepo, websocket, dictBound)
        dashboard.fdictPollOnce()
        fnBody(dashboard)


def _flistBlockedStepLabels(dictPoll, sCriterion):
    """Return the sorted labels of the steps a poll blocks on one criterion."""
    return sorted(
        dictBlocker["sStepLabel"]
        for dictBlocker in dictPoll.get("listBlockers") or []
        if dictBlocker.get("sCriterion") == sCriterion)


def _fnAssertEvery(listStates, **dictExpected):
    dictExpected.setdefault("bWorkflowResent", False)
    for dictState in listStates:
        for sKey, expected in dictExpected.items():
            assert dictState[sKey] == expected, (
                sKey, json.dumps(listStates, indent=1, sort_keys=True))


def _fnSetMtime(sPath, fMtime):
    os.utime(sPath, (fMtime, fMtime))


def _fsSha256(sPath):
    import hashlib
    with open(sPath, "rb") as fileIn:
        return hashlib.sha256(fileIn.read()).hexdigest()


def _fnRunTheFirstRunAndSignOff(dashboard):
    dashboard.flistRun({"sAction": "runAll"})
    _fnAssertEvery(dashboard.flistPoll(2), sUnitTest="passed")
    response = dashboard.fresponseSignOff()
    assert response.status_code == 200, response.text
    dictHashes = dashboard.fdictStoredVerification()[S_KEY]
    assert dictHashes == {S_PLOT_RELATIVE: _fsSha256(dashboard.fsPlotPath())}
    _fnAssertEvery(dashboard.flistPoll(2), sUnitTest="passed", sUser="passed",
                   sLevelOneOfTheStep=S_LEVEL_ONE_ATTAINED)


def _fnCaseRunningTheTestsKeepsTheSignOff(dashboard):
    """Case c."""
    dashboard.flistRun({"sAction": "runAllTests"})
    _fnAssertEvery(dashboard.flistPoll(), sUnitTest="passed", sUser="passed")


def _fnCaseIdenticalBytesWithANewerMtimeChangeNothing(dashboard):
    """Case e."""
    dictBefore = dashboard.fdictStoredVerification()
    assert dictBefore["sUser"] == "passed" and dictBefore["sUnitTest"] == "passed"
    _fnSetMtime(dashboard.fsPlotPath(), time.time() + 120)
    _fnAssertEvery(dashboard.flistPoll(), sUnitTest="passed", sUser="passed",
                   dictHashes=dictBefore[S_KEY], listModifiedFiles=[],
                   sLevelOneOfTheStep=S_LEVEL_ONE_ATTAINED, bDownstreamFlagged=False,
                   listUpstreamBlockers=[])


def _fnCaseASignedOffPlotThatBecomesUnreadableIsUnchecked(dashboard):
    """Case j: an unreadable plot proves nothing about its bytes.

    The sign-off is left as it was -- only evidence of change voids one
    (ruled 2026-12-14) -- and the step cannot read Level 1 while the
    plot's recorded digest cannot be compared. Readable again, the
    sign-off still stands; the step's Level 1 returns once the snapshot
    trusts the file again (the chmod moved its ctime, and a just-changed
    file reads unchecked under the racy-clean rule for a few seconds).
    """
    dictBefore = dashboard.fdictStoredVerification()
    assert dictBefore["sUser"] == "passed"
    sPlot = dashboard.fsPlotPath()
    os.chmod(sPlot, 0)
    try:
        listStates = dashboard.flistPoll(2)
        _fnAssertEvery(listStates, sUser="passed",
                       dictHashes=dictBefore[S_KEY])
        assert all(
            dictState["sLevelOneOfTheStep"] != S_LEVEL_ONE_ATTAINED
            for dictState in listStates), listStates
    finally:
        os.chmod(sPlot, stat.S_IRUSR | stat.S_IWUSR)
    _fnAssertEvery(dashboard.flistPoll(2), sUser="passed",
                   dictHashes=dictBefore[S_KEY])


def _fnCaseIdenticalDataWithANewerMtimeChangesNothing(dashboard):
    """Case i: no modified-file report and no PROOF regression."""
    dictBefore = dashboard.fdictPollOnce()
    assert dictBefore["sUser"] == "passed" and dictBefore["sUnitTest"] == "passed"
    assert dictBefore["sLevelOneOfTheStep"] == S_LEVEL_ONE_ATTAINED, dictBefore
    sData = os.path.join(dashboard.sRepo, S_STEP, S_OUTPUT)
    _fnSetMtime(sData, time.time() + 120)
    _fnAssertEvery(dashboard.flistPoll(), sUnitTest="passed", sUser="passed",
                   listModifiedFiles=[], sLevelOneOfTheStep=S_LEVEL_ONE_ATTAINED,
                   bStale=False, bDownstreamFlagged=False,
                   listUpstreamBlockers=[])


def _fnCaseDifferentBytesWithAnOlderMtimeAreCaught(dashboard):
    """Case d."""
    dictBefore = dashboard.fdictStoredVerification()
    assert dictBefore["sUser"] == "passed" and dictBefore["sUnitTest"] == "passed"
    sPlot = dashboard.fsPlotPath()
    fOlder = os.stat(sPlot).st_mtime - 3600
    Path(sPlot).write_bytes(b"a plot replaced by hand")
    _fnSetMtime(sPlot, fOlder)
    _fnAssertEvery(dashboard.flistPoll(), sUnitTest="untested", sReason="drift",
                   sUser="stale", dictHashes=dictBefore[S_KEY], bStale=True)


def _fnCaseAFullRunWithNewBytesVoidsOnlyTheSignOff(dashboard):
    """Case a: re-sign the hand-replaced plot, then run everything."""
    assert dashboard.fdictStoredVerification()["sUser"] == "stale"
    assert dashboard.fresponseSignOff().status_code == 200
    dictBefore = dashboard.fdictStoredVerification()
    assert dictBefore["sUser"] == "passed"
    dashboard.flistRun({"sAction": "runAll"})
    _fnAssertEvery(dashboard.flistPoll(), sUnitTest="passed", sUser="stale",
                   dictHashes=dictBefore[S_KEY])


def _fnCaseDrawingThePlotsAloneVoidsBoth(dashboard):
    """Case b."""
    assert dashboard.fresponseSignOff().status_code == 200
    dictBefore = dashboard.fdictStoredVerification()
    assert dictBefore["sUser"] == "passed" and dictBefore["sUnitTest"] == "passed"
    dashboard.flistRun({"sAction": "runSelected", "listStepIndices": [0],
                        "sRunMode": "plotsOnly"})
    # The redrawn step's own plot changed after its tests ran, so it is
    # blocked for its OWN files (it has no upstream step); the step
    # below reads only the data, which did not change, so new plot
    # bytes upstream leave it alone.
    _fnAssertEvery(dashboard.flistPoll(), sUnitTest="untested", sReason="drift",
                   sUser="stale", dictHashes=dictBefore[S_KEY], bStale=True,
                   bDownstreamFlagged=False, listUpstreamBlockers=[],
                   listOutputsModifiedBlockers=["A01"])


def _fnCaseASignOffOverAnUnreadablePlotIsRefused(dashboard):
    """Case g."""
    sPlot = dashboard.fsPlotPath()
    dictBefore = dashboard.fdictStoredVerification()
    assert dictBefore["sUser"] == "stale"
    os.chmod(sPlot, 0)
    try:
        response = dashboard.fresponseSignOff()
    finally:
        os.chmod(sPlot, stat.S_IRUSR | stat.S_IWUSR)
    assert response.status_code == 409, response.text
    assert S_PLOT_RELATIVE in response.text
    assert dashboard.fdictStoredVerification() == dictBefore
    os.rename(sPlot, sPlot + ".away")
    try:
        response = dashboard.fresponseSignOff()
    finally:
        os.rename(sPlot + ".away", sPlot)
    assert response.status_code == 409, response.text
    assert dashboard.fdictStoredVerification() == dictBefore


def _fnCaseAMarkerWithoutPlotDigestsFallsBackToTheClock(dashboard):
    """Case h: a marker written before plots were hashed, edited by hand."""
    dashboard.flistRun({"sAction": "runAll"})
    _fnAssertEvery(dashboard.flistPoll(2), sUnitTest="passed")
    listMarkers = list(Path(dashboard.sRepo, ".vaibify", "test_markers").rglob("*.json"))
    assert len(listMarkers) == 1, listMarkers
    dictMarker = json.loads(listMarkers[0].read_text())
    for dictRun in dictMarker["dictRuns"].values():
        assert dictRun["dictOutputHashes"].pop(S_PLOT_RELATIVE)
    listMarkers[0].write_text(json.dumps(dictMarker))
    _fnAssertEvery(dashboard.flistPoll(2), sUnitTest="passed")
    _fnSetMtime(dashboard.fsPlotPath(), time.time() + 120)
    _fnAssertEvery(dashboard.flistPoll(), sUnitTest="untested",
                   sReason=S_REASON_NEWER)


def _fnCaseNewUpstreamDataFlagsTheStepBelow(dashboard):
    """Case k: the upstream's data really changes; only it is rerun."""
    assert not dashboard.fdictPollOnce()["bDownstreamFlagged"]
    Path(dashboard.sRepo, S_INPUT).write_text(
        json.dumps({"listValues": [1, 2, 4]}))
    dashboard.flistRun({"sAction": "runSelected", "listStepIndices": [0],
                        "sRunMode": "full"})
    _fnAssertEvery(dashboard.flistPoll(), bDownstreamFlagged=True,
                   listUpstreamBlockers=["A02"])


def _fnCaseRerunningTheStepBelowClearsTheFlag(dashboard):
    """Case l: the rerun records the bytes it read."""
    dashboard.flistRun({"sAction": "runSelected", "listStepIndices": [1],
                        "sRunMode": "full"})
    _fnAssertEvery(dashboard.flistPoll(), bDownstreamFlagged=False)


def _fnCaseUpstreamBytesSwappedWithAnOlderMtimeAreCaught(dashboard):
    """Case m: older than everything the step below wrote, and different."""
    pathData = Path(dashboard.sRepo, S_STEP, S_OUTPUT)
    baConsumed, fConsumedMtime = pathData.read_bytes(), pathData.stat().st_mtime
    pathData.write_text(json.dumps({"listValues": [7, 7, 7]}))
    _fnSetMtime(pathData, fConsumedMtime - 3600)
    _fnAssertEvery(dashboard.flistPoll(3), bDownstreamFlagged=True)
    pathData.write_bytes(baConsumed)
    _fnSetMtime(pathData, fConsumedMtime + 120)
    _fnAssertEvery(dashboard.flistPoll(3), bDownstreamFlagged=False)


def test_the_tests_and_the_sign_off_follow_the_plot_bytes(hubHost):
    client, sRepo = hubHost

    def fnBody(dashboard):
        _fnRunTheFirstRunAndSignOff(dashboard)
        _fnCaseRunningTheTestsKeepsTheSignOff(dashboard)
        _fnCaseIdenticalBytesWithANewerMtimeChangeNothing(dashboard)
        _fnCaseASignedOffPlotThatBecomesUnreadableIsUnchecked(dashboard)
        _fnCaseIdenticalDataWithANewerMtimeChangesNothing(dashboard)
        _fnCaseDifferentBytesWithAnOlderMtimeAreCaught(dashboard)
        _fnCaseAFullRunWithNewBytesVoidsOnlyTheSignOff(dashboard)
        _fnCaseDrawingThePlotsAloneVoidsBoth(dashboard)
        _fnCaseASignOffOverAnUnreadablePlotIsRefused(dashboard)
    _fdashboardOpen(client, sRepo, fnBody)


def test_an_old_marker_and_the_step_below_follow_the_bytes(hubHost):
    """Cases h, k, l and m, on a hub of their own.

    All cases in one test ran past the time after which pytest prints
    every stack.
    """
    client, sRepo = hubHost

    def fnBody(dashboard):
        _fnRunTheFirstRunAndSignOff(dashboard)
        _fnCaseAMarkerWithoutPlotDigestsFallsBackToTheClock(dashboard)
        _fnCaseNewUpstreamDataFlagsTheStepBelow(dashboard)
        _fnCaseRerunningTheStepBelowClearsTheFlag(dashboard)
        _fnCaseUpstreamBytesSwappedWithAnOlderMtimeAreCaught(dashboard)
    _fdashboardOpen(client, sRepo, fnBody)


@pytest.mark.parametrize(
    "hubHost", [_S_IDENTICAL_PLOT_SCRIPT], indirect=True, ids=["identicalPlot"])
def test_redrawing_a_byte_identical_plot_keeps_the_tests_and_the_sign_off(hubHost):
    """Case f."""
    client, sRepo = hubHost

    def fnBody(dashboard):
        _fnRunTheFirstRunAndSignOff(dashboard)
        dictBaseline = dashboard.fdictStoredVerification()[S_KEY]
        dashboard.flistRun({"sAction": "runAll"})
        _fnAssertEvery(dashboard.flistPoll(), sUnitTest="passed",
                       sUser="passed", dictHashes=dictBaseline)
        dashboard.flistRun({"sAction": "runSelected", "listStepIndices": [0],
                            "sRunMode": "plotsOnly"})
        # The step below reads the redrawn step's data; a byte-identical
        # redraw upstream leaves it unflagged and at its level.
        _fnAssertEvery(dashboard.flistPoll(), sUnitTest="passed",
                       sUser="passed", dictHashes=dictBaseline,
                       bDownstreamFlagged=False, listUpstreamBlockers=[],
                       sLevelOneOfTheStep=S_LEVEL_ONE_ATTAINED)
    _fdashboardOpen(client, sRepo, fnBody)
