"""Tests for workflow-size guardrails on stepRoutes create/insert.

These exercises focus on the 100-step warning flag and the 500-step
hard cap added in WI-5/WI-6. The test client registers only the step
routes with a small in-memory dictCtx so the cases stay independent
of the wider pipelineServer wiring.
"""

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from vaibify.gui.routes import stepRoutes


S_CONTAINER_ID = "container-abc"


def _fdictBuildStep(iIndex):
    """Return a minimal step dict suitable for listSteps."""
    return {
        "sName": f"Step {iIndex}",
        "sDirectory": f"step{iIndex:03d}",
        "bPlotOnly": False,
        "bRunEnabled": True,
        "bInteractive": False,
        "saDataCommands": [],
        "saOutputDataFiles": [],
        "saTestCommands": [],
        "saPlotCommands": [],
        "saPlotFiles": [],
    }


def _fdictBuildWorkflow(iStepCount, bWarned=False):
    """Return a workflow dict with ``iStepCount`` synthetic steps."""
    return {
        "sWorkflowName": "Cap Test",
        "sPlotDirectory": "Plot",
        "sFigureType": "pdf",
        "iNumberOfCores": 1,
        "bWarnedHundredSteps": bWarned,
        "listSteps": [_fdictBuildStep(i) for i in range(iStepCount)],
    }


def _fdictBuildContext(dictWorkflow, listSaves):
    """Return a minimal dictCtx wiring only what stepRoutes consumes."""
    dictWorkflows = {S_CONTAINER_ID: dictWorkflow}

    def fnRequire(*aArgs):
        return None

    def fnSave(sContainerId, dictWorkflowIn):
        listSaves.append(len(dictWorkflowIn["listSteps"]))

    def fnVariables(sContainerId):
        return {}

    return {
        "workflows": dictWorkflows,
        "require": fnRequire,
        "save": fnSave,
        "variables": fnVariables,
    }


@pytest.fixture
def fixtureCarrierStoodDown(monkeypatch):
    """Stand the commit-guard carrier down for this module's bare app.

    Every mutating step route now commits through a carrier — six saves
    through mode (a), and the rename, the directory alignment and the
    step update through mode (b) — each of which binds the request to
    its container's owner record and writes a journal record against
    the hub's application state. A bare ``FastAPI()`` has neither, so
    the lane tuple resolves to a fixed stand-in and each carrier runs
    its effect or worker directly.

    What that costs is stated plainly, because an unexplained
    permissive mock is how this suite acquired about twenty of them.
    These tests prove what the routes DO -- the step cap, the
    hundred-step warning, the input-data alphabet, which bodies are
    refused -- and NOTHING about the admission the save runs under; a
    route whose carrier call was deleted outright would pass every one
    of them. That guarantee is asserted in
    ``tests/testCarrierMigratedRoutes.py``, against a double that calls
    the real gates.

    Requested BY the harness rather than autouse, so a test that builds
    its own client still meets the real refusal.

    It delegates to the SHARED stand-down rather than keeping private
    patches. This module's copy patched only ``routeContext``'s binding
    of the lane-tuple resolver and only the mode-(a) commit, which was
    enough while every migrated step route saved synchronously; the
    moment ``stepRoutes`` imported its own binding and reached mode (b),
    that copy would have stood down neither.
    """
    from tests.carrierStandDown import fnStandCarrierDown

    fnStandCarrierDown(monkeypatch, stepRoutes)


@pytest.fixture
def tClientAndWorkflow(fixtureCarrierStoodDown):
    """Return ``(clientHttp, dictWorkflow, listSaves)`` factory builder.

    The fixture yields a callable so each test can size the workflow
    independently.
    """

    def fbuild(iStepCount, bWarned=False):
        dictWorkflow = _fdictBuildWorkflow(iStepCount, bWarned=bWarned)
        listSaves = []
        dictCtx = _fdictBuildContext(dictWorkflow, listSaves)
        app = FastAPI()
        stepRoutes.fnRegisterAll(app, dictCtx)
        return TestClient(app), dictWorkflow, listSaves

    return fbuild


def _dictNewStepPayload(sName="New"):
    """Return a valid create-step payload body.

    Distinct names matter now: the slug contract rejects two steps
    whose names map to the same directory.
    """
    return {
        "sName": sName,
        "sDirectory": "",
        "bPlotOnly": False,
        "saPlotCommands": [],
        "saPlotFiles": [],
    }


def testCreateStepRejectedAt500Cap(tClientAndWorkflow):
    clientHttp, dictWorkflow, _ = tClientAndWorkflow(500)
    responseHttp = clientHttp.post(
        f"/api/steps/{S_CONTAINER_ID}/create",
        json=_dictNewStepPayload(),
    )
    assert responseHttp.status_code == 400
    assert "exceed 500 steps" in responseHttp.json()["detail"]
    assert len(dictWorkflow["listSteps"]) == 500


def testInsertStepRejectedAt500Cap(tClientAndWorkflow):
    clientHttp, dictWorkflow, _ = tClientAndWorkflow(500)
    responseHttp = clientHttp.post(
        f"/api/steps/{S_CONTAINER_ID}/insert/0",
        json=_dictNewStepPayload(),
    )
    assert responseHttp.status_code == 400
    assert "exceed 500 steps" in responseHttp.json()["detail"]
    assert len(dictWorkflow["listSteps"]) == 500


def testWarnHundredFlagPersistsOnCrossing(tClientAndWorkflow):
    clientHttp, dictWorkflow, _ = tClientAndWorkflow(99)
    responseFirst = clientHttp.post(
        f"/api/steps/{S_CONTAINER_ID}/create",
        json=_dictNewStepPayload(),
    )
    assert responseFirst.status_code == 200
    assert responseFirst.json()["bShouldWarnHundredSteps"] is True
    assert dictWorkflow["bWarnedHundredSteps"] is True
    responseSecond = clientHttp.post(
        f"/api/steps/{S_CONTAINER_ID}/create",
        json=_dictNewStepPayload("New Two"),
    )
    assert responseSecond.status_code == 200
    assert responseSecond.json()["bShouldWarnHundredSteps"] is False


def testWarnHundredNotFlippedBelowThreshold(tClientAndWorkflow):
    clientHttp, dictWorkflow, _ = tClientAndWorkflow(50)
    responseHttp = clientHttp.post(
        f"/api/steps/{S_CONTAINER_ID}/create",
        json=_dictNewStepPayload(),
    )
    assert responseHttp.status_code == 200
    assert responseHttp.json()["bShouldWarnHundredSteps"] is False
    assert dictWorkflow["bWarnedHundredSteps"] is False


# -----------------------------------------------------------------------
# A new step runs its data commands unless it asks not to
# -----------------------------------------------------------------------
#
# create-step defaulted bPlotOnly to True and dropped bNoInputData, so
# an agent's new step ran only its plot commands (alpha tester,
# 2026-10-23). Every payload above sends bPlotOnly explicitly, which is
# why none of them saw the default; these omit it.


def _fdictPostNewStep(clientHttp, dictBody, sRoute="create"):
    responseHttp = clientHttp.post(
        f"/api/steps/{S_CONTAINER_ID}/{sRoute}", json=dictBody,
    )
    assert responseHttp.status_code == 200, responseHttp.text
    return responseHttp


@pytest.mark.falsification
@pytest.mark.parametrize("listDataCommands", [[], ["python3 makeData.py"]])
def testAnOmittedPlotOnlyIsFalse(tClientAndWorkflow, listDataCommands):
    """Kills: restoring the True default on the request model.

    With and without data commands: the setting is never derived from
    them, because data commands added later by update-step would then
    be skipped.
    """
    clientHttp, dictWorkflow, _ = tClientAndWorkflow(1)
    _fdictPostNewStep(clientHttp, {
        "sName": "Fresh", "sDirectory": "",
        "saDataCommands": listDataCommands,
    })
    assert dictWorkflow["listSteps"][-1]["bPlotOnly"] is False


def testAnExplicitPlotOnlyPersists(tClientAndWorkflow):
    clientHttp, dictWorkflow, _ = tClientAndWorkflow(1)
    _fdictPostNewStep(clientHttp, {
        "sName": "Figures", "sDirectory": "", "bPlotOnly": True,
    })
    assert dictWorkflow["listSteps"][-1]["bPlotOnly"] is True


@pytest.mark.parametrize("sRoute,iExpectedIndex", [
    ("create", -1), ("insert/0", 0),
])
def testDeclaredNoInputDataPersists(
    tClientAndWorkflow, sRoute, iExpectedIndex,
):
    clientHttp, dictWorkflow, _ = tClientAndWorkflow(1)
    _fdictPostNewStep(clientHttp, {
        "sName": "Synthetic", "sDirectory": "", "bNoInputData": True,
    }, sRoute)
    assert dictWorkflow["listSteps"][iExpectedIndex]["bNoInputData"] is True


def testAnOmittedNoInputDataIsUndeclared(tClientAndWorkflow):
    clientHttp, dictWorkflow, _ = tClientAndWorkflow(1)
    _fdictPostNewStep(clientHttp, {"sName": "Plain", "sDirectory": ""})
    assert dictWorkflow["listSteps"][-1]["bNoInputData"] is False


def testDataCommandsAddedAfterCreationRun(fixtureCarrierStoodDown):
    """create-step with no commands, update-step adds data, a run executes it.

    Through the real routes and the real step runner: the persisted
    step is what the runner receives.
    """
    import asyncio
    from tests.testPipelineRunnerFull import _fMockCallback, _fMockDocker
    from vaibify.gui.pipelineRunner import ftRunStepCommands
    dictWorkflow = _fdictBuildWorkflow(1)
    dictCtx = _fdictBuildContext(dictWorkflow, [])
    dictCtx["docker"] = _fMockDocker(0, "")
    app = FastAPI()
    stepRoutes.fnRegisterAll(app, dictCtx)
    clientHttp = TestClient(app)
    _fdictPostNewStep(clientHttp, {"sName": "Grown", "sDirectory": ""})
    responseUpdate = clientHttp.put(
        f"/api/steps/{S_CONTAINER_ID}/1",
        json={"saDataCommands": ["python3 makeData.py"]},
    )
    assert responseUpdate.status_code == 200, responseUpdate.text
    mockDocker = _fMockDocker(0, "")
    fnCallback, _ = _fMockCallback()
    asyncio.run(ftRunStepCommands(
        mockDocker, "cid", dictWorkflow["listSteps"][1], "/work",
        {"sPlotDirectory": "Plot"}, fnCallback,
    ))
    listCommandsRun = [
        callRecorded.args[1] for callRecorded in
        mockDocker.ftRunInContainerStreamedWithChunks.call_args_list
    ]
    assert any("makeData.py" in sCommand for sCommand in listCommandsRun), (
        listCommandsRun
    )


# -----------------------------------------------------------------------
# Input-data agent lane: add-input-data-file + declare-no-input-data
# -----------------------------------------------------------------------


def testAddInputDataFileAppendsAndSaves(tClientAndWorkflow):
    clientHttp, dictWorkflow, listSaves = tClientAndWorkflow(2)
    responseHttp = clientHttp.post(
        f"/api/steps/{S_CONTAINER_ID}/1/input-data",
        json={"sPath": "data/observations.csv"},
    )
    assert responseHttp.status_code == 200
    assert responseHttp.json()["bAdded"] is True
    assert dictWorkflow["listSteps"][1]["saInputDataFiles"] == [
        "data/observations.csv",
    ]
    assert len(listSaves) == 1


def testAddInputDataFileDeduplicatesWithoutSaving(tClientAndWorkflow):
    clientHttp, dictWorkflow, listSaves = tClientAndWorkflow(1)
    dictWorkflow["listSteps"][0]["saInputDataFiles"] = [
        "data/observations.csv",
    ]
    responseHttp = clientHttp.post(
        f"/api/steps/{S_CONTAINER_ID}/0/input-data",
        json={"sPath": "data/observations.csv"},
    )
    assert responseHttp.status_code == 200
    assert responseHttp.json()["bAdded"] is False
    assert dictWorkflow["listSteps"][0]["saInputDataFiles"] == [
        "data/observations.csv",
    ]
    assert listSaves == []


def testAddInputDataFileRejectsTraversalAndTokens(tClientAndWorkflow):
    clientHttp, dictWorkflow, _ = tClientAndWorkflow(1)
    for sBadPath in ("../escape.csv", "/etc/passwd", "{Step01.out}"):
        responseHttp = clientHttp.post(
            f"/api/steps/{S_CONTAINER_ID}/0/input-data",
            json={"sPath": sBadPath},
        )
        assert responseHttp.status_code == 400, sBadPath
    assert "saInputDataFiles" not in dictWorkflow["listSteps"][0] or \
        dictWorkflow["listSteps"][0]["saInputDataFiles"] == []


def testAddInputDataFileOutOfRangeIs404(tClientAndWorkflow):
    clientHttp, _, _ = tClientAndWorkflow(1)
    responseHttp = clientHttp.post(
        f"/api/steps/{S_CONTAINER_ID}/7/input-data",
        json={"sPath": "data/raw.csv"},
    )
    assert responseHttp.status_code == 404


def testDeclareNoInputDataOnlyTouchesUndeclaredSteps(tClientAndWorkflow):
    clientHttp, dictWorkflow, listSaves = tClientAndWorkflow(3)
    dictWorkflow["listSteps"][0]["saInputDataFiles"] = ["data/a.csv"]
    dictWorkflow["listSteps"][1]["bNoInputData"] = True
    responseHttp = clientHttp.post(
        f"/api/steps/{S_CONTAINER_ID}/declare-no-input-data",
    )
    assert responseHttp.status_code == 200
    assert responseHttp.json()["listDeclaredStepIndices"] == [2]
    assert dictWorkflow["listSteps"][2]["bNoInputData"] is True
    assert "bNoInputData" not in dictWorkflow["listSteps"][0]
    assert len(listSaves) == 1


def testDeclareNoInputDataNoOpWhenAllDeclared(tClientAndWorkflow):
    clientHttp, dictWorkflow, listSaves = tClientAndWorkflow(1)
    dictWorkflow["listSteps"][0]["bNoInputData"] = True
    responseHttp = clientHttp.post(
        f"/api/steps/{S_CONTAINER_ID}/declare-no-input-data",
    )
    assert responseHttp.status_code == 200
    assert responseHttp.json()["listDeclaredStepIndices"] == []
    assert listSaves == []


def testFingerprintMismatchConflictsRegardlessOfSortOrder():
    """The compare-and-swap check is equality, not ordering.

    A stale base fingerprint must 409 whether it sorts above or below
    the current fingerprint — an ordering comparison would wave
    through every stale writer whose fingerprint happens to sort on
    the accepted side, silently clobbering the concurrent edit. A
    matching fingerprint and the ``None`` opt-out must both pass.
    """
    from fastapi import HTTPException
    from vaibify.gui import workflowManager
    dictWorkflow = _fdictBuildWorkflow(1)
    sCurrent = workflowManager.fsComputeWorkflowFingerprint(dictWorkflow)
    stepRoutes._fnRequireFingerprintMatch(dictWorkflow, sCurrent)
    stepRoutes._fnRequireFingerprintMatch(dictWorkflow, None)
    for sStale in (sCurrent + "0", sCurrent[:-1]):
        with pytest.raises(HTTPException) as excInfo:
            stepRoutes._fnRequireFingerprintMatch(dictWorkflow, sStale)
        assert excInfo.value.status_code == 409


# ---------------------------------------------------------------------------
# Marker-follows-directory through the REAL route wiring (2026-07-18).
# The shipped bug: the align/rename routes passed
# dictWorkflow.get("sPath") — a key the workflow dict never carries —
# so the marker namespace slug was empty and every marker move
# silently no-op'd, orphaning verification records. The unit fixtures
# had encoded the same wrong key (green-stub trap); this test drives
# the actual route with the path where it really lives
# (dictCtx["paths"]) and a REAL marker file on disk.
# ---------------------------------------------------------------------------


class _FakeAlignDocker:
    """Exec results for the align cascade's directory move."""

    def ftResultExecuteCommand(self, sContainerId, sCommand, sLane=None):
        if "test -e" in sCommand:
            return (1, "")   # destination absent
        if "test -d" in sCommand:
            return (0, "")   # source present
        return (0, "")       # git mv succeeds


def testAlignRouteMovesTheMarkerThroughRealWiring(
    tmp_path, fixtureCarrierStoodDown,
):
    import json as moduleJson

    sMarkerDir = tmp_path / ".vaibify" / "test_markers" / "study"
    sMarkerDir.mkdir(parents=True)
    (sMarkerDir / "legacyDir.json").write_text(moduleJson.dumps(
        {"sLabel": "A01", "sDirectory": "legacyDir",
         "dictOutputHashes": {"legacyDir/out.csv": "abc"}},
    ))
    dictWorkflow = {
        "sWorkflowName": "Wiring Test",
        "sProjectRepoPath": str(tmp_path),
        "listSteps": [{
            "sName": "Old Step", "sDirectory": "legacyDir",
            "sLabel": "A01",
            "saOutputDataFiles": ["legacyDir/out.csv"],
            "saPlotCommands": [], "saPlotFiles": [],
        }],
    }
    listSaves = []
    dictCtx = _fdictBuildContext(dictWorkflow, listSaves)
    dictCtx["docker"] = _FakeAlignDocker()
    dictCtx["pipelineTasks"] = {}
    # The workflow file path lives HERE — never on the workflow dict.
    dictCtx["paths"] = {
        S_CONTAINER_ID: "/workspace/repo/.vaibify/workflows/study.json",
    }
    app = FastAPI()
    stepRoutes.fnRegisterAll(app, dictCtx)
    clientHttp = TestClient(app)

    responseHttp = clientHttp.post(
        f"/api/steps/{S_CONTAINER_ID}/align-directories",
    )
    assert responseHttp.status_code == 200
    dictResult = responseHttp.json()
    assert dictResult["listSkipped"] == []
    assert len(dictResult["listAligned"]) == 1

    # The marker followed the directory: new name, rewritten record,
    # and its digests moved with the files they describe -- a digest
    # left on the old path is judged missing by every poll.
    assert not (sMarkerDir / "legacyDir.json").exists(), (
        "the old marker must not be left behind"
    )
    sNewMarker = sMarkerDir / "OldStep.json"
    assert sNewMarker.exists(), (
        "the verification marker must follow the directory rename"
    )
    dictMarker = moduleJson.loads(sNewMarker.read_text())
    assert dictMarker["sDirectory"] == "OldStep"
    assert dictMarker["dictOutputHashes"] == {
        "OldStep/out.csv": "abc",
    }


# ---------------------------------------------------------------------------
# An unrecoverable rename cascade must be PERSISTED, not just reported.
# The cascade rewrites the step to point at the directory that really
# holds its files; a route that raises without saving throws that
# warning away and the next load shows a step that looks healthy.
# ---------------------------------------------------------------------------


@pytest.mark.falsification
def testRenameRoutePersistsAnUnrecoverableSplit(
    monkeypatch, fixtureCarrierStoodDown,
):
    """The route saves the workflow before surfacing a split cascade.

    Kills: mapping StepRenameSplitError onto the generic RuntimeError
    branch, which raises 500 without saving. The nonconforming
    sDirectory the cascade wrote lives only in memory and is lost on
    the next load, leaving the dashboard reporting a healthy step.
    """
    from vaibify.gui import stepRename

    dictWorkflow = {
        "sWorkflowName": "Split Test",
        "sProjectRepoPath": "/workspace/repo",
        "listSteps": [{
            "sName": "Old Step", "sDirectory": "OldStep",
            "sLabel": "A01", "saPlotCommands": [], "saPlotFiles": [],
        }],
    }
    listSaves = []
    dictCtx = _fdictBuildContext(dictWorkflow, listSaves)
    dictCtx["docker"] = _FakeAlignDocker()
    dictCtx["pipelineTasks"] = {}
    dictCtx["paths"] = {
        S_CONTAINER_ID: "/workspace/repo/.vaibify/workflows/study.json",
    }

    def fdictRaiseSplit(*tArgs, **dictKwargs):
        dictWorkflow["listSteps"][0]["sDirectory"] = "NewStep"
        raise stepRename.StepRenameSplitError("directory moved, undo failed")

    monkeypatch.setattr(
        stepRename, "fdictApplyStepRename", fdictRaiseSplit)
    app = FastAPI()
    stepRoutes.fnRegisterAll(app, dictCtx)
    clientHttp = TestClient(app, raise_server_exceptions=False)

    responseHttp = clientHttp.post(
        f"/api/steps/{S_CONTAINER_ID}/0/rename",
        json={"sNewName": "New Step", "bDryRun": False},
    )
    assert responseHttp.status_code == 500
    assert listSaves, (
        "the split state must be persisted before the error surfaces"
    )
    assert dictWorkflow["listSteps"][0]["sDirectory"] == "NewStep"


# ---------------------------------------------------------------------------
# Rename / align refuse while a pipeline action is live; rename dry-run.
# ---------------------------------------------------------------------------


class _LiveTask:
    """A pipeline task that reports itself still running."""

    def done(self):
        return False


def _tupleRenameClient(dictWorkflow, dictPipelineTasks):
    """Build a client whose ctx carries docker + pipelineTasks + paths."""
    listSaves = []
    dictCtx = _fdictBuildContext(dictWorkflow, listSaves)
    dictCtx["docker"] = _FakeAlignDocker()
    dictCtx["pipelineTasks"] = dictPipelineTasks
    dictCtx["paths"] = {
        S_CONTAINER_ID: "/workspace/repo/.vaibify/workflows/study.json",
    }
    app = FastAPI()
    stepRoutes.fnRegisterAll(app, dictCtx)
    return TestClient(app)


def _dictRenameWorkflow():
    return {
        "sWorkflowName": "W",
        "sProjectRepoPath": "/workspace/repo",
        "listSteps": [{
            "sName": "Old Step", "sDirectory": "OldStep", "sLabel": "A01",
            "saOutputDataFiles": [], "saPlotCommands": [], "saPlotFiles": [],
        }],
    }


def test_rename_refused_while_pipeline_task_live(
    fixtureCarrierStoodDown,
):
    client = _tupleRenameClient(
        _dictRenameWorkflow(), {S_CONTAINER_ID: {"/workspace/repo": _LiveTask()}})
    response = client.post(
        f"/api/steps/{S_CONTAINER_ID}/0/rename",
        json={"sNewName": "New Step", "bDryRun": True})
    assert response.status_code == 409
    assert "pipeline action is running" in response.json()["detail"]


def test_align_refused_while_pipeline_task_live(
    fixtureCarrierStoodDown,
):
    client = _tupleRenameClient(
        _dictRenameWorkflow(), {S_CONTAINER_ID: {"/workspace/repo": _LiveTask()}})
    response = client.post(
        f"/api/steps/{S_CONTAINER_ID}/align-directories")
    assert response.status_code == 409
    assert "pipeline action is running" in response.json()["detail"]


def test_rename_dry_run_returns_a_plan_without_applying(
    fixtureCarrierStoodDown,
):
    client = _tupleRenameClient(_dictRenameWorkflow(), {})
    response = client.post(
        f"/api/steps/{S_CONTAINER_ID}/0/rename",
        json={"sNewName": "New Step", "bDryRun": True})
    assert response.status_code == 200, response.text
    dictPlan = response.json()
    assert "listScriptWarnings" in dictPlan


def test_rename_bad_index_is_404(fixtureCarrierStoodDown):
    client = _tupleRenameClient(_dictRenameWorkflow(), {})
    response = client.post(
        f"/api/steps/{S_CONTAINER_ID}/99/rename",
        json={"sNewName": "New Step", "bDryRun": True})
    assert response.status_code == 404
