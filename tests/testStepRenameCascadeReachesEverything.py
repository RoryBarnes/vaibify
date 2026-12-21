"""A step rename reaches every record that names the old directory.

Things the cascade missed, each leaving a record that points at a
directory that no longer exists or a verification marker under the wrong
name: test declaration paths, per-file sync records, a marker left under
the new name when a later stage failed and the move was undone, and the
records KEYED by path -- the marker's digests and every step's
verification maps. A digest left on the old path is judged missing by
the poll, which re-flagged the step as modified on every poll
(researcher-reported, 2026-12-14).
"""

import json

import pytest

from vaibify.gui import fileStatusManager, stepRename
from vaibify.reproducibility.repoFiles import SnapshotRepoFiles
from tests.testStepRename import (
    S_WORKFLOW_PATH, _FakeDocker, _FakeRepoFiles, _fdictWorkflow,
)

S_MARKER_OLD = ".vaibify/test_markers/study/OldStep.json"
S_MARKER_NEW = ".vaibify/test_markers/study/NewStep.json"
DICT_MOVE_WORKS = {
    "test -e": (1, ""), "test -d": (0, ""), "git mv": (0, ""),
}


def _fdictRename(dictWorkflow, filesRepo=None):
    dictPlan = stepRename.fdictPlanStepRename(dictWorkflow, 0, "NewStep")
    return stepRename.fdictApplyStepRename(
        _FakeDocker(DICT_MOVE_WORKS), "cid", filesRepo or _FakeRepoFiles(),
        dictWorkflow, 0, dictPlan, S_WORKFLOW_PATH,
    )


@pytest.mark.falsification
def testTestDeclarationPathsFollowTheRenamedDirectory():
    """Kills: leaving dictTests paths naming the old directory."""
    dictWorkflow = _fdictWorkflow({"dictTests": {
        "dictQualitative": {
            "sFilePath": "OldStep/tests/testQualitative.py",
            "sStandardsPath": "OldStep/tests/standards.json",
        },
        "dictQuantitative": {"sFilePath": "tests/testQuantitative.py"},
        "dictIntegrity": "not a mapping",
    }})
    _fdictRename(dictWorkflow)
    dictTests = dictWorkflow["listSteps"][0]["dictTests"]
    assert dictTests["dictQualitative"]["sFilePath"] == (
        "NewStep/tests/testQualitative.py")
    assert dictTests["dictQualitative"]["sStandardsPath"] == (
        "NewStep/tests/standards.json")
    assert dictTests["dictQuantitative"]["sFilePath"] == (
        "tests/testQuantitative.py")


@pytest.mark.falsification
def testSyncRecordsFollowTheRenamedDirectory():
    """Kills: leaving per-file sync records keyed by the old path."""
    dictWorkflow = _fdictWorkflow(dictSyncStatus={
        "OldStep/figure.pdf": {"bOverleaf": True},
        "OldStepper/other.pdf": {"bZenodo": True},
        "local.csv": {"bGithub": True},
    })
    _fdictRename(dictWorkflow)
    assert dictWorkflow["dictSyncStatus"] == {
        "NewStep/figure.pdf": {"bOverleaf": True},
        "OldStepper/other.pdf": {"bZenodo": True},
        "local.csv": {"bGithub": True},
    }


@pytest.mark.falsification
def testAFailedLaterStageRestoresTheMarkerUnderTheOldName(monkeypatch):
    """Kills: undoing the directory move but leaving the marker renamed."""
    def fnFailManifest(filesRepo, dictPlan):
        raise OSError("manifest write failed")

    monkeypatch.setattr(stepRename, "_fbRewriteManifestPaths", fnFailManifest)
    sMarker = json.dumps({"sLabel": "A01", "sDirectory": "OldStep"})
    filesRepo = _FakeRepoFiles({S_MARKER_OLD: sMarker})
    dictWorkflow = _fdictWorkflow()
    with pytest.raises(OSError):
        _fdictRename(dictWorkflow, filesRepo)
    assert S_MARKER_NEW not in filesRepo.dictFiles
    assert json.loads(filesRepo.dictFiles[S_MARKER_OLD]) == {
        "sLabel": "A01", "sDirectory": "OldStep"}
    assert dictWorkflow["listSteps"][0]["sName"] == "OldStep"


S_REPO = "/workspace/projectRepo"
S_OLD_OUTPUT = "OldStep/output.csv"
S_NEW_OUTPUT = "NewStep/output.csv"
S_OUTPUT_BLOB = "1" * 40


def _fdictRenamedMarker(dictMarker):
    """Rename the step with ``dictMarker`` on disk; return (workflow, marker)."""
    filesRepo = _FakeRepoFiles({S_MARKER_OLD: json.dumps(dictMarker)})
    dictWorkflow = _fdictWorkflow()
    _fdictRename(dictWorkflow, filesRepo)
    return dictWorkflow, json.loads(filesRepo.dictFiles[S_MARKER_NEW])


@pytest.mark.falsification
def testARenamedStepsUnchangedOutputIsNotJudgedModified():
    """Kills: moving the marker without moving the digests it recorded.

    The oracle is the file's bytes, which a rename does not change: the
    container hashes the output at its new path to the digest the test
    run recorded, and finds nothing at the old one. A marker still keyed
    by the old path is judged drifted and re-flags the step every poll.
    """
    dictMarker = {
        "sDirectory": "OldStep", "sLabel": "A01", "iExitStatus": 5,
        "fTimestamp": 1.0, "dictOutputHashes": {S_OLD_OUTPUT: S_OUTPUT_BLOB},
    }
    dictWorkflow, dictMoved = _fdictRenamedMarker(dictMarker)
    filesPoll = SnapshotRepoFiles(S_REPO, {}, {
        S_OLD_OUTPUT: {"bMissing": True},
        S_NEW_OUTPUT: {"sBlobSha": S_OUTPUT_BLOB, "sSha256": "2" * 64},
    })
    assert fileStatusManager.fdictMarkerVerdictsByStep(
        dictWorkflow, {0: dictMoved}, filesPoll) == {}
    assert fileStatusManager.fdictMatchedPathsByStep(
        dictWorkflow, {0: dictMoved}, filesPoll,
    ) == {0: {"legacy": [S_NEW_OUTPUT]}}


@pytest.mark.falsification
def testEveryRunsDigestsFollowTheRenamedDirectory():
    """Kills: moving the legacy top-level digests but not each run's."""
    dictMarker = {"sDirectory": "OldStep", "sLabel": "A01", "dictRuns": {
        "run-a": {"fTimestamp": 1.0, "dictOutputHashes": {
            S_OLD_OUTPUT: "a" * 40, "Plot/figure.pdf": "b" * 40},
            "dictInputHashes": {"OldStep/raw.dat": "c" * 40}},
        "run-b": {"fTimestamp": 2.0, "dictOutputHashes": {
            S_OLD_OUTPUT: "d" * 40, "OldStepper/other.csv": "e" * 40}},
    }}
    _dictWorkflow, dictMoved = _fdictRenamedMarker(dictMarker)
    assert dictMoved["dictRuns"]["run-a"]["dictOutputHashes"] == {
        S_NEW_OUTPUT: "a" * 40, "Plot/figure.pdf": "b" * 40}
    assert dictMoved["dictRuns"]["run-a"]["dictInputHashes"] == {
        "NewStep/raw.dat": "c" * 40}
    assert dictMoved["dictRuns"]["run-b"]["dictOutputHashes"] == {
        S_NEW_OUTPUT: "d" * 40, "OldStepper/other.csv": "e" * 40}


@pytest.mark.falsification
def testVerificationRecordsKeyedByPathFollowTheRenamedDirectory():
    """Kills: leaving every step's path-keyed verification records behind."""
    dictWorkflow = _fdictWorkflow({"dictVerification": {
        "sUser": "passed",
        "listModifiedFiles": [S_OLD_OUTPUT, "local.csv"],
        "dictUserVerifiedHashes": {"OldStep/figure.pdf": "f" * 64},
    }})
    dictWorkflow["listSteps"].append({
        "sName": "Downstream", "sDirectory": "Downstream",
        "dictVerification": {"dictConsumedUpstreamDigests": {
            S_OLD_OUTPUT: "9" * 64}},
    })
    _fdictRename(dictWorkflow)
    dictRenamed = dictWorkflow["listSteps"][0]["dictVerification"]
    assert dictRenamed["listModifiedFiles"] == [S_NEW_OUTPUT, "local.csv"]
    assert dictRenamed["dictUserVerifiedHashes"] == {
        "NewStep/figure.pdf": "f" * 64}
    assert dictWorkflow["listSteps"][1]["dictVerification"][
        "dictConsumedUpstreamDigests"] == {S_NEW_OUTPUT: "9" * 64}


@pytest.mark.falsification
def testTheSignOffsScriptRecordFollowsTheRenamedDirectory():
    """Kills: leaving the sign-off's script record under the old directory.

    Left behind, the record names a script that is gone, and the renamed
    script reads as one the sign-off never covered.
    """
    dictWorkflow = _fdictWorkflow({"dictVerification": {
        "sUser": "passed",
        "dictUserVerifiedScriptHashes": {
            "OldStep/makeFigure.py": "5" * 64, "Shared/helper.py": "6" * 64},
    }})
    _fdictRename(dictWorkflow)
    assert dictWorkflow["listSteps"][0]["dictVerification"][
        "dictUserVerifiedScriptHashes"] == {
            "NewStep/makeFigure.py": "5" * 64, "Shared/helper.py": "6" * 64}


@pytest.mark.falsification
def testTheRunsScriptRecordFollowsTheRenamedDirectory():
    """Kills: leaving the bytes a run recorded under the old directory.

    A step with no verification block at all still carries its run's
    record, so the move cannot hang off the verification rewrite.
    """
    dictWorkflow = _fdictWorkflow({"dictRunStats": {
        "iExitCode": 0,
        "dictScriptHashes": {"OldStep/makeFigure.py": "5" * 64},
        "listScriptsChangedDuringRun": ["OldStep/makeFigure.py"],
    }})
    dictWorkflow["listSteps"][0].pop("dictVerification", None)
    _fdictRename(dictWorkflow)
    dictRunStats = dictWorkflow["listSteps"][0]["dictRunStats"]
    assert dictRunStats["dictScriptHashes"] == {
        "NewStep/makeFigure.py": "5" * 64}
    assert dictRunStats["listScriptsChangedDuringRun"] == [
        "NewStep/makeFigure.py"]


@pytest.mark.falsification
def testAnEntryAlreadyAtTheNewPathWinsOverOneMovedOntoIt():
    """Kills: letting the stale old-path entry overwrite the current one.

    A downstream step that recorded the upstream bytes again after the
    directory moved holds both keys; the new-path digest was measured
    against the file where it now is, so it is the one kept.
    """
    dictWorkflow = _fdictWorkflow()
    dictWorkflow["listSteps"].append({
        "sName": "Downstream", "sDirectory": "Downstream",
        "dictVerification": {"dictConsumedUpstreamDigests": {
            S_OLD_OUTPUT: "0" * 64, S_NEW_OUTPUT: "7" * 64}},
    })
    _fdictRename(dictWorkflow)
    assert dictWorkflow["listSteps"][1]["dictVerification"][
        "dictConsumedUpstreamDigests"] == {S_NEW_OUTPUT: "7" * 64}
