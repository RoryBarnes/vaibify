"""The poll finishes a rename that left a marker's digests behind.

A rename made before the cascade moved digests (or made by hand) left a
marker naming the step's live directory while recording its outputs
under the old one. The poll judged each recorded path missing, called it
drift, and re-flagged the step as modified on every poll; nothing the
researcher could click cleared it (researcher-reported, 2026-12-14).

The end-to-end test drives the REAL poll. The rest pin each condition of
the inference, because a repair that misfires rewrites a committed
verification record: every condition is the evidence that only a rename
produced the marker, and each test proves its condition is load-bearing.
"""

import json

import pytest

from tests.markerPollHarness import (
    MarkerPollProject, S_WORKFLOW_SLUG, fsBaselineDigest,
)
from tests.snapshotProgramHarness import fdictSteadyHashEntry
from vaibify.gui import renameRepair

S_REPO = "/workspace/Project"
S_WORKFLOW_PATH = S_REPO + "/.vaibify/workflows/study.json"
S_MARKER_PATH = ".vaibify/test_markers/study/CSVExport.json"
S_OLD = "CsvExport"
S_NEW = "CSVExport"
S_OLD_OUTPUT = S_OLD + "/records.json"
S_NEW_OUTPUT = S_NEW + "/records.json"
S_BLOB = "9" * 40
DICT_MISSING = {"sSha256": None, "sBlobSha": None, "bMissing": True}


def _fdictStep(sDirectory=S_NEW, **dictOverrides):
    dictStep = {
        "sName": "CSV Export", "sDirectory": sDirectory,
        "saOutputDataFiles": ["records.json"], "saPlotFiles": [],
        "dictVerification": {
            "sUser": "passed", "listModifiedFiles": [S_OLD_OUTPUT]},
    }
    dictStep.update(dictOverrides)
    return dictStep


def _fdictWorkflow(*listSteps):
    return {
        "sProjectRepoPath": S_REPO,
        "listSteps": list(listSteps) or [_fdictStep()],
    }


def _fdictMarker(dictOutputHashes, sDirectory=S_NEW):
    return {
        "sDirectory": sDirectory, "sLabel": "I01", "iExitStatus": 5,
        "fTimestamp": 1.0, "dictOutputHashes": dict(dictOutputHashes),
    }


def _flistInfer(dictWorkflow, dictMarker, dictHashEntries=None):
    return renameRepair.flistInferUnfinishedRenames(
        dictWorkflow, {0: dictMarker},
        {S_OLD_OUTPUT: DICT_MISSING} if dictHashEntries is None
        else dictHashEntries,
    )


class _MarkerFiles:
    """Repo files holding marker text, recording every write."""

    def __init__(self, dictTextByPath):
        self.dictTextByPath = dict(dictTextByPath)
        self.listWrites = []

    def fsReadText(self, sRelPath):
        return self.dictTextByPath[sRelPath]

    def fnWriteTextAtomic(self, sRelPath, sContent):
        self.listWrites.append(sRelPath)
        self.dictTextByPath[sRelPath] = sContent


# --------------------------------------------------------------------------
# The real poll
# --------------------------------------------------------------------------


class _PollMarkerFiles:
    """The poll's repo adapter, over the harness connection's markers."""

    def __init__(self, connection):
        self.connection = connection
        self.listWrites = []

    def fsReadText(self, sRelPath):
        return json.dumps(self.connection.dictMarkersByRelativePath[sRelPath])

    def fnWriteTextAtomic(self, sRelPath, sContent):
        self.listWrites.append(sRelPath)
        self.connection.dictMarkersByRelativePath[sRelPath] = json.loads(
            sContent)


def _fprojectWithStepCRenamed(sParent="", sMarkerName="StepCee.json"):
    """Step C moved StepC -> StepCee; its marker kept the old path."""
    sMarkers = ".vaibify/test_markers/%s/" % S_WORKFLOW_SLUG
    sNew = sMarkers + sMarkerName
    dictMarker = {
        "sLabel": "A03", "sDirectory": sParent + "StepCee", "iExitStatus": 0,
        "dictOutputHashes": {sParent + "StepC/out.dat": fsBaselineDigest("C")},
    }
    project = MarkerPollProject(
        dictHashOverrides={
            sParent + "StepC/out.dat": DICT_MISSING,
            sParent + "StepCee/out.dat": fdictSteadyHashEntry(
                fsBaselineDigest("C")),
        },
        dictMarkerOverrides={sNew: dictMarker},
    )
    del project.connection.dictMarkersByRelativePath[sMarkers + "StepC.json"]
    dictStep = project.dictWorkflow["listSteps"][2]
    dictStep["sDirectory"] = sParent + "StepCee"
    dictStep["dictVerification"]["listModifiedFiles"] = [
        sParent + "StepC/out.dat"]
    filesRepo = _PollMarkerFiles(project.connection)
    project.dictCtx["files"] = lambda sContainerId: filesRepo
    return project, filesRepo, sNew


@pytest.mark.falsification
def testThePollFinishesAnUnfinishedRenameOnceAndStopsReflagging():
    """Kills: a poll that never finishes the rename.

    The oracle is the file's bytes: the container hashes the output at
    its new path to the digest the test run recorded. A step whose
    output did not change keeps its passing tests, and the marker on
    disk names the file where it is.
    """
    project, filesRepo, sNewMarker = _fprojectWithStepCRenamed()
    project.fdictRunPoll()
    dictVerification = project.fdictVerificationOf("C")
    assert dictVerification["sUnitTest"] == "passed"
    assert "StepC/out.dat" not in dictVerification.get("listModifiedFiles", [])
    assert project.connection.dictMarkersByRelativePath[sNewMarker][
        "dictOutputHashes"] == {"StepCee/out.dat": fsBaselineDigest("C")}
    project.fdictRunPoll()
    assert filesRepo.listWrites == [sNewMarker]


@pytest.mark.falsification
def testARenameIsFinishedInAMarkerThatStillHasItsFormerFilename():
    """Kills: looking for the marker only under the current filename.

    Older versions wrote a slash as ``_``. The markers that need this
    repair are old ones, so for a nested step this is the usual case.
    """
    project, filesRepo, sMarker = _fprojectWithStepCRenamed(
        "group/", "group_StepCee.json")
    project.fdictRunPoll()
    assert project.fdictVerificationOf("C")["sUnitTest"] == "passed"
    assert project.connection.dictMarkersByRelativePath[sMarker][
        "dictOutputHashes"] == {"group/StepCee/out.dat": fsBaselineDigest("C")}
    project.fdictRunPoll()
    assert filesRepo.listWrites == [sMarker]


# --------------------------------------------------------------------------
# The inference
# --------------------------------------------------------------------------


def testACaseOnlyRenameIsInferred():
    dictWorkflow = _fdictWorkflow()
    assert _flistInfer(dictWorkflow, _fdictMarker({S_OLD_OUTPUT: S_BLOB})) == [
        (0, S_OLD, S_NEW)]


def testARenameToAnotherNameUnderAParentIsInferred():
    dictStep = _fdictStep(sDirectory="analysis/RecordSearch")
    dictMarker = _fdictMarker(
        {"analysis/OldSearch/records.json": S_BLOB},
        sDirectory="analysis/RecordSearch")
    assert _flistInfer(_fdictWorkflow(dictStep), dictMarker, {
        "analysis/OldSearch/records.json": DICT_MISSING,
    }) == [(0, "analysis/OldSearch", "analysis/RecordSearch")]


@pytest.mark.falsification
def testAPlotDirectoryDigestIsNotTakenForTheStepsOwn():
    """Kills: inferring a rename from the workflow's shared plot directory.

    A step that once declared its output in the plot directory and now
    declares it in its own leaves exactly this marker; no rename made it.
    """
    dictMarker = _fdictMarker({"Plot/records.json": S_BLOB})
    assert _flistInfer(_fdictWorkflow(), dictMarker, {
        "Plot/records.json": DICT_MISSING}) == []


@pytest.mark.falsification
def testARecordedPathStillOnDiskIsNotARename():
    """Kills: inferring a rename without the container's word the path is gone.

    A second, unrelated recorded path HAS vanished, so the cheap
    pre-filter lets the marker through and only the per-path guard is
    left to refuse the one that is still on disk.
    """
    dictMarker = _fdictMarker({
        S_OLD_OUTPUT: S_BLOB, "Plot/retired.pdf": "5" * 40})
    assert _flistInfer(_fdictWorkflow(), dictMarker, {
        S_OLD_OUTPUT: fdictSteadyHashEntry(S_BLOB),
        "Plot/retired.pdf": DICT_MISSING,
    }) == []


@pytest.mark.falsification
def testADirectoryAnotherStepOwnsIsNotARename():
    """Kills: moving digests that belong to a live sibling step."""
    dictWorkflow = _fdictWorkflow(_fdictStep(), _fdictStep(
        sDirectory=S_OLD, saOutputDataFiles=[], dictVerification={}))
    assert _flistInfer(dictWorkflow, _fdictMarker({S_OLD_OUTPUT: S_BLOB})) == []


@pytest.mark.falsification
def testAnOutputTheMarkerAlreadyRecordsIsNotARename():
    """Kills: overwriting a digest the marker recorded at the live path."""
    dictMarker = _fdictMarker({S_OLD_OUTPUT: S_BLOB, S_NEW_OUTPUT: "8" * 40})
    assert _flistInfer(_fdictWorkflow(), dictMarker) == []


@pytest.mark.falsification
def testADirectoryAnotherStepsOutputLivesInIsNotARename():
    """Kills: claiming a directory a live step still declares outputs in."""
    dictOther = _fdictStep(
        sName="Shared", sDirectory="Shared",
        saOutputDataFiles=["../CsvExport/summary.csv"],
        dictVerification={})
    dictWorkflow = _fdictWorkflow(_fdictStep(), dictOther)
    assert _flistInfer(dictWorkflow, _fdictMarker({S_OLD_OUTPUT: S_BLOB})) == []


@pytest.mark.falsification
def testTwoCandidateDirectoriesInferNothing():
    """Kills: picking one of two directories a marker could have come from."""
    dictStep = _fdictStep(saOutputDataFiles=["records.json", "b.csv"])
    dictMarker = _fdictMarker({
        S_OLD_OUTPUT: S_BLOB, "CsvExports/b.csv": "7" * 40})
    assert _flistInfer(_fdictWorkflow(dictStep), dictMarker, {
        S_OLD_OUTPUT: DICT_MISSING, "CsvExports/b.csv": DICT_MISSING,
    }) == []


@pytest.mark.falsification
def testADirectoryUnderAnotherParentIsNotARename():
    """Kills: treating any directory of the same depth as the old one."""
    dictStep = _fdictStep(sDirectory="analysis/RecordSearch")
    dictMarker = _fdictMarker(
        {"archive/RecordSearch/records.json": S_BLOB},
        sDirectory="analysis/RecordSearch")
    assert _flistInfer(_fdictWorkflow(dictStep), dictMarker, {
        "archive/RecordSearch/records.json": DICT_MISSING,
    }) == []


@pytest.mark.falsification
def testAMarkerNamingAnotherDirectoryIsLeftAlone():
    """Kills: repairing a marker the poll does not attribute to this step."""
    dictMarker = _fdictMarker({S_OLD_OUTPUT: S_BLOB}, sDirectory=S_OLD)
    assert _flistInfer(_fdictWorkflow(), dictMarker) == []


# --------------------------------------------------------------------------
# The apply
# --------------------------------------------------------------------------


def _ftApply(dictOnDisk, dictInPoll=None):
    dictWorkflow = _fdictWorkflow()
    dictMarkersByStep = {0: dictInPoll or _fdictMarker({S_OLD_OUTPUT: S_BLOB})}
    dictHashEntries = {S_OLD_OUTPUT: DICT_MISSING}
    filesRepo = _MarkerFiles({S_MARKER_PATH: json.dumps(dictOnDisk)})
    bChanged = renameRepair.fbApplyUnfinishedRenames(
        filesRepo, dictWorkflow, dictMarkersByStep, dictHashEntries,
        S_WORKFLOW_PATH, renameRepair.flistInferUnfinishedRenames(
            dictWorkflow, dictMarkersByStep, dictHashEntries),
    )
    return bChanged, dictWorkflow, dictMarkersByStep, filesRepo


def testTheApplyMovesTheMarkerThePollsCopyAndTheStepsRecords():
    bChanged, dictWorkflow, dictMarkersByStep, filesRepo = _ftApply(
        _fdictMarker({S_OLD_OUTPUT: S_BLOB}))
    assert bChanged is True
    assert json.loads(filesRepo.dictTextByPath[S_MARKER_PATH])[
        "dictOutputHashes"] == {S_NEW_OUTPUT: S_BLOB}
    assert filesRepo.dictTextByPath[S_MARKER_PATH].endswith("}\n")
    assert dictMarkersByStep[0]["dictOutputHashes"] == {S_NEW_OUTPUT: S_BLOB}
    assert dictWorkflow["listSteps"][0]["dictVerification"][
        "listModifiedFiles"] == [S_NEW_OUTPUT]


@pytest.mark.falsification
def testTheRepairedCopyStillNamesTheFileItWasReadFrom():
    """Kills: dropping the marker's own path from the poll's copy.

    The poll takes the time of the last test run from that file, so a
    copy without it would read the time of a file that may not exist.
    The path belongs to the poll and is never written into the marker.
    """
    sReadPath = S_REPO + "/" + S_MARKER_PATH
    dictOnDisk = _fdictMarker({S_OLD_OUTPUT: S_BLOB})
    bChanged, _dictWorkflow, dictMarkersByStep, filesRepo = _ftApply(
        dictOnDisk, dict(dictOnDisk, sMarkerPath=sReadPath))
    assert bChanged is True
    assert dictMarkersByStep[0]["sMarkerPath"] == sReadPath
    assert "sMarkerPath" not in json.loads(
        filesRepo.dictTextByPath[S_MARKER_PATH])


@pytest.mark.falsification
def testAMarkerRewrittenSinceThePollReadItIsNotWritten():
    """Kills: writing back a repair judged on a copy a test run replaced."""
    dictRerun = _fdictMarker({S_NEW_OUTPUT: "6" * 40})
    bChanged, dictWorkflow, _dictMarkers, filesRepo = _ftApply(dictRerun)
    assert bChanged is False
    assert filesRepo.listWrites == []
    assert dictWorkflow["listSteps"][0]["dictVerification"][
        "listModifiedFiles"] == [S_OLD_OUTPUT]
