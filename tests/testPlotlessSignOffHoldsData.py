"""A step with no plots signs off its data files, and is held to them.

A sign-off holds the bytes of what the researcher reviewed. Before
2026-12-14 that meant plots only, so a plot-less step's sign-off
recorded ``{}`` and no change to its outputs could ever make it stale:
a step could read "Modified" beside a passing sign-off forever. Now a
step that declares no plots signs off its declared data outputs (the
ruling's three parts, each pinned here):

* the data bytes are recorded and judged like plot bytes, in both
  directions;
* a sign-off made before the ruling holds no data, so it goes stale and
  stays stale until the researcher signs off again -- the strict rule;
  nothing is trusted on first use;
* only evidence of change voids a sign-off: different bytes, a file the
  container reports deleted, or a change in which files are covered. A
  file vaibify could not hash proves nothing and leaves it as it was.

The oracle is the bytes against the baseline the sign-off recorded.
"""

import pytest

from tests.markerPollHarness import MarkerPollProject
from vaibify.gui.fileStatusManager import (
    fbReconcileUserVerificationByContentHash,
)
from vaibify.reproducibility.levelGates import (
    S_SIGN_OFF_PREDATES_DATA_HINT,
    flistLevel1Blockers,
)

from tests.stepTestFixtures import fnStateReasonInEveryCategory

S_REPO_ROOT = "/workspace/Project"
S_KEY = "dictUserVerifiedHashes"
S_DATA = "Step/records.json"
S_SECOND = "Step/summary.csv"
S_SIGNED = "1" * 64


class _StubRepoFiles:
    """Answer each path with the hash given; ``setDeleted`` reads deleted."""

    def __init__(self, dictHashes, setDeleted=frozenset()):
        self._dictHashes = dictHashes
        self._setDeleted = set(setDeleted)

    def fdictHashFiles(self, listRelPaths):
        return {
            sPath: dict(
                {"sSha256": self._dictHashes.get(sPath)},
                **({"bMissing": True} if sPath in self._setDeleted else {}))
            for sPath in listRelPaths
        }


def _fdictWorkflow(sUser, dictRecorded=None, listData=("records.json",)):
    dictVerification = {
        "sUser": sUser, "sLastUserUpdate": "2026-04-16 21:27:19 UTC"}
    if dictRecorded is not None:
        dictVerification[S_KEY] = dict(dictRecorded)
    dictStep = {
        "sName": "Step", "sDirectory": "Step",
        "saOutputDataFiles": list(listData), "saPlotFiles": [],
        "dictVerification": dictVerification,
    }
    fnStateReasonInEveryCategory(dictStep)
    return {"sProjectRepoPath": S_REPO_ROOT, "listSteps": [dictStep]}


def _ftReconcile(dictWorkflow, dictOnDisk, setDeleted=frozenset()):
    bChanged = fbReconcileUserVerificationByContentHash(
        dictWorkflow, _StubRepoFiles(dictOnDisk, setDeleted), S_REPO_ROOT)
    return bChanged, dictWorkflow["listSteps"][0]["dictVerification"]


@pytest.mark.falsification
def testAPlotlessSignOffWhoseDataStillMatchStaysPassed():
    """Kills: judging a plot-less step's sign-off against its (absent) plots."""
    bChanged, dictVerification = _ftReconcile(
        _fdictWorkflow("passed", {S_DATA: S_SIGNED}), {S_DATA: S_SIGNED})
    assert bChanged is False
    assert dictVerification["sUser"] == "passed"


@pytest.mark.falsification
def testChangedDataVoidsAPlotlessSignOffAndKeepsTheBaseline():
    """Kills: a sign-off surviving data bytes that differ from its baseline."""
    bChanged, dictVerification = _ftReconcile(
        _fdictWorkflow("passed", {S_DATA: S_SIGNED}), {S_DATA: "2" * 64})
    assert bChanged is True
    assert dictVerification["sUser"] == "stale"
    assert dictVerification[S_KEY] == {S_DATA: S_SIGNED}


def testAStalePlotlessSignOffWhoseDataMatchAgainIsRestored():
    bChanged, dictVerification = _ftReconcile(
        _fdictWorkflow("stale", {S_DATA: S_SIGNED}), {S_DATA: S_SIGNED})
    assert bChanged is True
    assert dictVerification["sUser"] == "passed"


@pytest.mark.falsification
def testASignOffFromBeforeDataBaselinesGoesStaleForGood():
    """Kills: reading an empty baseline as matching whatever is on disk.

    It recorded no data, so it attests none; the strict rule says the
    researcher signs off again, and no later poll may restore it.
    """
    dictWorkflow = _fdictWorkflow("passed", {})
    bChanged, dictVerification = _ftReconcile(dictWorkflow, {S_DATA: S_SIGNED})
    assert bChanged is True
    assert dictVerification["sUser"] == "stale"
    bChanged, dictVerification = _ftReconcile(dictWorkflow, {S_DATA: S_SIGNED})
    assert bChanged is False
    assert dictVerification["sUser"] == "stale"
    assert dictVerification[S_KEY] == {}


@pytest.mark.falsification
def testALegacyPlotlessSignOffIsNeverTrustedOnFirstUse():
    """Kills: recording today's data bytes as the ones once signed off."""
    bChanged, dictVerification = _ftReconcile(
        _fdictWorkflow("passed"), {S_DATA: S_SIGNED})
    assert bChanged is True
    assert dictVerification["sUser"] == "stale"
    assert S_KEY not in dictVerification


@pytest.mark.falsification
def testAnUnansweredFileLeavesASignOffAsItWas():
    """Kills: counting a file vaibify could not hash as a change."""
    dictWorkflow = _fdictWorkflow(
        "passed", {S_DATA: S_SIGNED, S_SECOND: "3" * 64},
        listData=("records.json", "summary.csv"))
    bChanged, dictVerification = _ftReconcile(dictWorkflow, {S_DATA: S_SIGNED})
    assert bChanged is False
    assert dictVerification["sUser"] == "passed"


@pytest.mark.falsification
def testADeletedFileVoidsTheSignOff():
    """Kills: ignoring the container's report that a signed-off file is gone."""
    dictWorkflow = _fdictWorkflow(
        "passed", {S_DATA: S_SIGNED, S_SECOND: "3" * 64},
        listData=("records.json", "summary.csv"))
    bChanged, dictVerification = _ftReconcile(
        dictWorkflow, {S_DATA: S_SIGNED}, {S_SECOND})
    assert bChanged is True
    assert dictVerification["sUser"] == "stale"


@pytest.mark.falsification
def testAFailedSnapshotPassesNoVerdictOnASignOff():
    """Kills: a degraded poll tick voiding every sign-off it could not check.

    The snapshot exec fails, so this tick hashed nothing; the real poll
    reads it as one conservative tick, and the sign-off stands.
    """
    project = MarkerPollProject(iSnapshotExitCode=1)
    project.fdictRunPoll()
    assert project.fdictVerificationOf("A")["sUser"] == "passed"


@pytest.mark.falsification
def testASignOffFromBeforeDataBaselinesSaysWhyItIsStale():
    """Kills: telling the researcher outputs changed when none did."""
    dictWorkflow = _fdictWorkflow("stale", {})
    dictStep = dictWorkflow["listSteps"][0]
    dictStep["bNoInputData"] = True
    dictStep["dictVerification"].update({
        "sUnitTest": "passed", "sIntegrity": "passed",
        "sQualitative": "passed", "sQuantitative": "passed"})
    listBlockers = flistLevel1Blockers(dictWorkflow, {}, "/repo")
    assert [dictBlocker["sCriterion"] for dictBlocker in listBlockers] == [
        "attestation-stale"]
    assert listBlockers[0]["sRemediationHint"] == S_SIGN_OFF_PREDATES_DATA_HINT
    assert "changed" not in listBlockers[0]["sRemediationHint"]
