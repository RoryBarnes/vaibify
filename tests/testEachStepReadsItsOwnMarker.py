"""Two steps never share one test marker.

Marker files used to be named by turning every slash of the step
directory into an underscore, so ``x/y`` and ``x_y`` wrote and read one
file and each step showed the other's test results. Names are now
different for every directory, and a marker under its former name counts
only for the step whose directory it records.
"""

import json
import types

import pytest

from vaibify.gui import conftestManager, fileStatusManager, stateManager
from vaibify.gui import stepRename, testMarkerContract
from vaibify.gui.routes import pipelineRoutes

pytestmark = pytest.mark.falsification

S_MARKERS = "/r/.vaibify/test_markers/study/"
S_WORKFLOW_PATH = "/r/.vaibify/projects/study.json"
LIST_STEPS = [{"sDirectory": "x/y"}, {"sDirectory": "x_y"}]


class _ConnectionHoldingFiles:
    """Answer the batched small-file read from a dict of path to value."""

    def __init__(self, dictFiles):
        self.dictFiles = dictFiles

    def fdictFetchSmallFiles(self, sContainerId, listPaths):
        return {
            sPath: json.dumps(self.dictFiles[sPath]).encode("utf-8")
            if sPath in self.dictFiles else None for sPath in listPaths
        }


class _RepoFiles:
    """The repo-file calls the rename cascade makes, over a dict."""

    def __init__(self, dictFiles):
        self.dictFiles = {
            sPath: json.dumps(dictMarker)
            for sPath, dictMarker in dictFiles.items()
        }

    def fbIsFile(self, sPath):
        return sPath in self.dictFiles

    def fsReadText(self, sPath):
        return self.dictFiles[sPath]

    def fnWriteTextAtomic(self, sPath, sContent):
        self.dictFiles[sPath] = sContent

    def fbRemoveFile(self, sPath):
        del self.dictFiles[sPath]


def _flistMarkersRead(dictFiles):
    """Return each step's marker, without the path the reader adds."""
    listMarkers = stateManager._flistFetchMarkers(
        _ConnectionHoldingFiles(dictFiles), "cid", "/r", "study", LIST_STEPS)
    return [dictMarker and {
        sKey: dictMarker[sKey] for sKey in dictMarker if sKey != "sMarkerPath"}
        for _, dictMarker in listMarkers]


def test_every_directory_has_its_own_marker_name():
    """Directories that used to collide, or could collide with the escapes.

    Kills: writing a tilde unescaped, so ``a~1b`` and ``a/b`` share a name
    """
    listDirectories = ["a/b", "a_b", "a~1b", "a~b", "a~01b", "a-b"]
    setNames = {
        testMarkerContract.fsMarkerNameFromStepDirectory(sDirectory)
        for sDirectory in listDirectories
    }
    assert len(setNames) == len(listDirectories)
    assert not any("/" in sName for sName in setNames)


def test_a_marker_naming_another_directory_is_ignored():
    """One shared file from an older version belongs to the step it names.

    Kills: returning the first marker found, whichever step it names
    """
    dictNested = {"sDirectory": "x/y", "iExitStatus": 0}
    assert _flistMarkersRead({S_MARKERS + "x_y.json": dictNested}) == [
        dictNested, None]
    dictFlat = {"sDirectory": "x_y", "iExitStatus": 0}
    assert _flistMarkersRead({S_MARKERS + "x_y.json": dictFlat}) == [
        None, dictFlat]


def test_a_former_name_that_names_no_directory_counts_for_neither():
    """The file could be either step's, so neither can claim it.

    A name that no other directory ever produced has only one owner.

    Kills: accepting a marker with no recorded directory under a name
    that two directories could have written
    """
    dictUnnamed = {"iExitStatus": 0}
    assert _flistMarkersRead({S_MARKERS + "x_y.json": dictUnnamed}) == [
        None, None]
    for sName, sDirectory in (("a~1b.json", "a/b"), ("a~0b.json", "a~b")):
        assert testMarkerContract.fdictSelectMarkerOfStep(
            {sName: dictUnnamed}, sDirectory) is None
    assert testMarkerContract.fdictSelectMarkerOfStep(
        {"stepA.json": dictUnnamed}, "stepA") == dictUnnamed


def test_the_test_panel_shows_each_step_its_own_marker():
    """The panel's lane picks markers by the same rule as the poll.

    Kills: looking the marker up by file name alone in the panel's lane
    """
    dictOther = {
        "sDirectory": "x/y", "fTimestamp": 5.0, "iExitStatus": 0,
        "dictCategories": {"integrity": {"iPassed": 1, "iFailed": 0}},
    }
    dictStatus = pipelineRoutes._fdictBuildTestMarkerStatus(
        {"listSteps": LIST_STEPS},
        {"markers": {"x_y.json": dictOther}, "testFiles": {}})
    assert set(dictStatus) == {"0"}


def test_a_marker_time_comes_from_the_file_the_marker_was_read_from():
    """A step takes its own file's time, and never another step's.

    ``a~1b.json`` is the name ``a/b`` has now and the one ``a~1b`` had
    before, so the file being there does not make it ``a/b``'s.

    Kills: taking the time of the file under the current name because
    it exists
    """
    dictWorkflow = {"listSteps": [{"sDirectory": "a/b"}]}
    dictPaths = fileStatusManager.fdictHandleCollectMarkerPathsByStep(
        dictWorkflow, "/r", S_WORKFLOW_PATH)
    listMarkers = stateManager._flistFetchMarkers(
        _ConnectionHoldingFiles({
            S_MARKERS + "a~1b.json": {"sDirectory": "a~1b"},
            S_MARKERS + "a_b.json": {"sDirectory": "a/b"}}),
        "cid", "/r", "study", dictWorkflow["listSteps"])
    assert fileStatusManager.fdictMarkerPathsInUse(
        dictWorkflow, dictPaths, {0: listMarkers[0][1]},
    ) == {0: S_MARKERS + "a_b.json"}
    assert fileStatusManager.fdictMarkerPathsInUse(
        dictWorkflow, dictPaths, {0: None}) == {}


def test_the_poll_measures_both_names():
    """A time that was never asked for reads as no stale test.

    Kills: leaving the former names out of the poll's time request
    """
    listPaths = pipelineRoutes._flistCollectPollPaths(
        {"listSteps": LIST_STEPS, "sProjectRepoPath": "/r"}, {},
        S_WORKFLOW_PATH)
    assert {S_MARKERS + "x_y.json", S_MARKERS + "x~1y.json"} <= set(listPaths)


class _ConnectionAnswering:
    """Answer each batched read with a function of the paths it asks for."""

    def __init__(self, fdictAnswer):
        self.fdictAnswer = fdictAnswer

    def fdictFetchSmallFiles(self, sContainerId, listPaths):
        return self.fdictAnswer(listPaths)


def _fsStatusOfAnEditedStep(fdictAnswer, sMarkerName="x~1y.json"):
    """Return the poll's status for a script edited after its tests ran.

    The sign-off is newer than the edit, so only the marker's time can
    show that the script changed.
    """
    dictWorkflow = {
        "sProjectRepoPath": "/r",
        "listSteps": [{
            "sDirectory": "x/y", "saDataCommands": ["python run.py"],
            "dictVerification": {
                "sUser": "passed",
                "sLastUserUpdate": "1970-01-01 00:33:20 UTC"}}],
    }
    listMarkers = stateManager._flistFetchMarkers(
        _ConnectionAnswering(fdictAnswer), "cid", "/r", "study",
        dictWorkflow["listSteps"])
    dictStatus = pipelineRoutes._ftComputePollScriptContext(
        dictWorkflow,
        {S_MARKERS + sMarkerName: "1000", "/r/x/y/run.py": "1050"},
        {"sRepoRoot": "/r"}, S_WORKFLOW_PATH, "/r", None,
        pipelineRoutes._fdictMarkersByStepIndex(
            listMarkers, dictWorkflow["listSteps"]))[1]
    return dictStatus[0]["sStatus"]


@pytest.mark.parametrize("baContent", [b"<<<<<<< ours\n{}", b"[]", b"\xff"])
def test_a_marker_with_broken_content_still_shows_the_edit(baContent):
    """A merge conflict in the marker is not a step that was never tested.

    Kills: treating a marker that does not parse as absent
    """
    assert _fsStatusOfAnEditedStep(
        lambda listPaths: dict.fromkeys(listPaths, baContent)) == "modified"


def test_a_failed_marker_read_still_shows_the_edit():
    """One failed poll must not clear every step's stale mark.

    Kills: treating every marker as absent when the read fails
    """
    def fdictFail(listPaths):
        raise OSError("connection lost")
    assert _fsStatusOfAnEditedStep(fdictFail) == "modified"


def _fdictFailEveryRead(listPaths):
    raise OSError("connection lost")


@pytest.mark.parametrize("fdictAnswer, dictExpected", [
    (_fdictFailEveryRead, {0: S_MARKERS + "x~1y.json"}),
    (lambda listPaths: {
        sPath: b"[]" if sPath.endswith("x_y.json") else None
        for sPath in listPaths}, {}),
])
def test_a_shared_name_that_cannot_be_read_gives_no_step_its_time(
    fdictAnswer, dictExpected,
):
    """``x_y.json`` may hold either step's results, so its time is nobody's.

    Both steps still read as unknown.

    Kills: giving a step the time of a file another step may have written
    """
    dictWorkflow = {"listSteps": LIST_STEPS}
    dictMarkers = pipelineRoutes._fdictMarkersByStepIndex(
        stateManager._flistFetchMarkers(
            _ConnectionAnswering(fdictAnswer), "cid", "/r", "study",
            LIST_STEPS), LIST_STEPS)
    dictPaths = fileStatusManager.fdictHandleCollectMarkerPathsByStep(
        dictWorkflow, "/r", S_WORKFLOW_PATH)
    assert fileStatusManager.fdictMarkerPathsInUse(
        dictWorkflow, dictPaths, dictMarkers) == dictExpected
    dictVerdicts = fileStatusManager.fdictMarkerVerdictsByStep(
        dictWorkflow, dictMarkers, None)
    assert all(dictVerdicts[iStep]["listUnknown"] for iStep in (0, 1))


def test_a_failed_single_marker_read_still_shows_the_edit():
    """The slower read, used when one marker is too large, fails alike.

    Kills: treating a marker as absent when its own read fails
    """
    def fdictFail(listPaths):
        if len(listPaths) > 1:
            raise ValueError("a file is over the limit")
        raise OSError("connection lost")
    assert _fsStatusOfAnEditedStep(fdictFail) == "modified"


def _fnRunSession(tmp_path, sStepDirectory, sTestName):
    """Drive the generated conftest's session hook for one passing test."""
    pathTests = tmp_path / sStepDirectory / "tests"
    pathTests.mkdir(parents=True, exist_ok=True)
    sTestFile = "test_integrity_" + sTestName + ".py"
    (pathTests / sTestFile).write_text("")
    moduleConftest = types.ModuleType("vaibify_own_marker_conftest")
    exec(compile(
        conftestManager.fsBuildConftestSource(str(tmp_path)),
        "<conftest>", "exec"), moduleConftest.__dict__)
    moduleConftest.__dict__["__file__"] = str(pathTests / "conftest.py")
    itemTest = types.SimpleNamespace(
        nodeid="tests/" + sTestFile + "::" + sTestName,
        path=pathTests / sTestFile,
        rep_call=types.SimpleNamespace(passed=True, failed=False),
    )
    moduleConftest.pytest_sessionfinish(
        types.SimpleNamespace(items=[itemTest], testscollected=1), 0)


def _flistRecordedTests(pathMarker):
    dictMarker = json.loads(pathMarker.read_text())
    return sorted(
        sNodeId.split("::")[-1]
        for dictFile in dictMarker["dictTestFiles"].values()
        for sNodeId in dictFile["dictOutcomes"])


def test_a_session_never_merges_into_another_steps_marker(
    tmp_path, monkeypatch,
):
    """A step keeps only its own results when both have a file of one name.

    The flat step has the nested step's test file too, but does not run it,
    so a merged marker would keep the nested step's outcome for it.

    Kills: merging the session into whatever file holds the step's name
    """
    monkeypatch.setenv("VAIBIFY_ACTIVE_WORKFLOW_SLUG", "study")
    pathMarkers = tmp_path / ".vaibify" / "test_markers" / "study"
    pathMarkers.mkdir(parents=True)
    _fnRunSession(tmp_path, "x/y", "test_nested")
    (pathMarkers / "x~1y.json").rename(pathMarkers / "x_y.json")
    pathOther = tmp_path / "x_y" / "tests" / "test_integrity_test_nested.py"
    pathOther.parent.mkdir(parents=True)
    pathOther.write_text("")
    _fnRunSession(tmp_path, "x_y", "test_flat")
    assert _flistRecordedTests(pathMarkers / "x_y.json") == ["test_flat"]


def test_a_session_carries_its_own_results_from_the_former_name(
    tmp_path, monkeypatch,
):
    """The first run after an upgrade does not lose the earlier outcomes.

    Kills: starting from an empty marker when only the former name exists
    """
    monkeypatch.setenv("VAIBIFY_ACTIVE_WORKFLOW_SLUG", "study")
    pathMarkers = tmp_path / ".vaibify" / "test_markers" / "study"
    pathMarkers.mkdir(parents=True)
    dictEarlier = {"sDirectory": "x/y", "dictUnattributedFailure": None,
                   "dictRuns": {"r1": {"fTimestamp": 1.0}},
                   "dictTestFiles": {},
                   "dictLegacyCategories": {"quantitative": {
                       "iPassed": 2, "iFailed": 0, "sRunId": "r1"}}}
    (pathMarkers / "x_y.json").write_text(json.dumps(dictEarlier))
    _fnRunSession(tmp_path, "x/y", "test_nested")
    dictMarker = json.loads((pathMarkers / "x~1y.json").read_text())
    assert "quantitative" in dictMarker["dictLegacyCategories"]
    assert _flistRecordedTests(pathMarkers / "x~1y.json") == ["test_nested"]


def test_a_rename_leaves_another_steps_marker_alone():
    """Renaming ``x_y`` must not carry off the marker ``x/y`` left there.

    Kills: moving whatever file holds the step's name
    """
    sShared = ".vaibify/test_markers/study/x_y.json"
    filesRepo = _RepoFiles({sShared: {"sDirectory": "x/y"}})
    dictBefore = dict(filesRepo.dictFiles)
    assert stepRename._fbMoveMarkerFile(
        filesRepo, {"sOldDirectory": "x_y", "sNewDirectory": "z"},
        S_WORKFLOW_PATH) is False
    assert filesRepo.dictFiles == dictBefore


def test_a_rename_moves_a_marker_from_its_former_name():
    """Both of the step's own files go; the newer-named one is kept.

    Kills: leaving the former file behind for a later step to claim
    """
    sFolder = ".vaibify/test_markers/study/"
    filesRepo = _RepoFiles({
        sFolder + "x~1y.json": {"sDirectory": "x/y", "sLabel": "new"},
        sFolder + "x_y.json": {"sDirectory": "x/y", "sLabel": "old"}})
    assert stepRename._fbMoveMarkerFile(
        filesRepo, {"sOldDirectory": "x/y", "sNewDirectory": "x/z"},
        S_WORKFLOW_PATH) is True
    assert {
        sPath: json.loads(sText)
        for sPath, sText in filesRepo.dictFiles.items()
    } == {sFolder + "x~1z.json": {"sDirectory": "x/z", "sLabel": "new"}}


@pytest.mark.falsification
def test_an_unreadable_old_file_never_lends_a_step_a_neighbors_time():
    """The file under the step's own name was read, and is another step's.

    Kills: naming the current file for a step whose old file is unreadable
    """
    listSteps = [{"sDirectory": "x/y"}]
    dictFiles = {
        "x~1y.json": b'{"sDirectory": "x~1y"}', "x_y.json": b"[]"}
    dictMarkers = pipelineRoutes._fdictMarkersByStepIndex(
        stateManager._flistFetchMarkers(
            _ConnectionAnswering(lambda listPaths: {
                sPath: dictFiles[sPath.rsplit("/", 1)[-1]]
                for sPath in listPaths}),
            "cid", "/r", "study", listSteps), listSteps)
    assert dictMarkers[0]["bMarkerUnreadable"] is True
    dictWorkflow = {"listSteps": listSteps}
    assert fileStatusManager.fdictMarkerPathsInUse(
        dictWorkflow, fileStatusManager.fdictHandleCollectMarkerPathsByStep(
            dictWorkflow, "/r", S_WORKFLOW_PATH), dictMarkers) == {}
