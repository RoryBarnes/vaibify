"""Tests for the workflow / state-file split and marker-based bootstrap."""

import json
from unittest.mock import MagicMock

from vaibify.gui import workflowManager
from vaibify.gui import stateManager


def _fbIsWriterUniqueTempOf(sPath, sStatePath):
    """Return True for a per-writer temp sibling of ``sStatePath``.

    These assertions named ``state.json.tmp`` exactly until the fixed
    name was found to be the defect: two concurrent savers shared it,
    and the one that renamed second failed against a file the first had
    already consumed. So the contract they pin now is the one that
    matters — a sibling, still recognisable as a temp, and NOT the old
    shared spelling.
    """
    return (
        sPath.startswith(sStatePath + ".")
        and sPath.endswith(".tmp")
        and sPath != sStatePath + ".tmp"
    )


# ----------------------------------------------------------------------
# Path helpers
# ----------------------------------------------------------------------


def test_fsStatePathFromRepo_returns_canonical_path():
    sPath = stateManager.fsStatePathFromRepo("/workspace/Project")
    assert sPath == "/workspace/Project/.vaibify/state.json"


def test_fsStatePathFromRepo_returns_empty_for_empty_repo():
    assert stateManager.fsStatePathFromRepo("") == ""


def test_fsGitignorePathFromRepo_returns_canonical_path():
    sPath = stateManager.fsGitignorePathFromRepo("/workspace/Project")
    assert sPath == "/workspace/Project/.vaibify/.gitignore"


# ----------------------------------------------------------------------
# Split / merge round-trip
# ----------------------------------------------------------------------


def _fdictBuildMergedWorkflow():
    """Workflow shaped like what fdictLoadWorkflowFromContainer returns."""
    return {
        "sPlotDirectory": "Plot",
        "iWorkflowSchemaVersion": 3,
        "bArchiveTrackingMigrated": True,
        "sProjectRepoPath": "/workspace/Project",
        "listSteps": [
            {
                "sName": "First", "sDirectory": "First",
                "saPlotCommands": ["python plot.py"],
                "saPlotFiles": ["fig.pdf"],
                "sLabel": "A01",
                "dictVerification": {
                    "sUnitTest": "passed", "sUser": "passed",
                },
                "dictRunStats": {"fLastRunSeconds": 12.5},
            },
            {
                "sName": "Second", "sDirectory": "Second",
                "saPlotCommands": ["python plot.py"],
                "saPlotFiles": ["fig2.pdf"],
                "sLabel": "A02",
            },
        ],
    }


def test_ftSplitMergedDict_extracts_step_state_keyed_by_sDirectory():
    dictMerged = _fdictBuildMergedWorkflow()
    _, dictState = stateManager.ftSplitMergedDict(dictMerged)
    assert "First" in dictState["dictStepState"]
    assert (
        dictState["dictStepState"]["First"]["dictVerification"]
        ["sUnitTest"] == "passed"
    )
    assert (
        dictState["dictStepState"]["First"]["dictRunStats"]
        ["fLastRunSeconds"] == 12.5
    )


def test_ftSplitMergedDict_omits_step_with_no_state():
    dictMerged = _fdictBuildMergedWorkflow()
    _, dictState = stateManager.ftSplitMergedDict(dictMerged)
    assert "Second" not in dictState["dictStepState"]


def test_ftSplitMergedDict_strips_state_from_declarative_steps():
    dictMerged = _fdictBuildMergedWorkflow()
    dictDeclarative, _ = stateManager.ftSplitMergedDict(dictMerged)
    for dictStep in dictDeclarative["listSteps"]:
        assert "dictVerification" not in dictStep
        assert "dictRunStats" not in dictStep
        assert "sLabel" not in dictStep


def test_ftSplitMergedDict_moves_top_level_state_flag():
    dictMerged = _fdictBuildMergedWorkflow()
    dictDeclarative, dictState = stateManager.ftSplitMergedDict(
        dictMerged,
    )
    assert "bArchiveTrackingMigrated" not in dictDeclarative
    assert dictState["bArchiveTrackingMigrated"] is True


def test_ftSplitMergedDict_drops_transient_sProjectRepoPath():
    dictMerged = _fdictBuildMergedWorkflow()
    dictDeclarative, _ = stateManager.ftSplitMergedDict(dictMerged)
    assert "sProjectRepoPath" not in dictDeclarative


def test_ftSplitMergedDict_does_not_mutate_input():
    dictMerged = _fdictBuildMergedWorkflow()
    sBefore = json.dumps(dictMerged, sort_keys=True)
    stateManager.ftSplitMergedDict(dictMerged)
    assert json.dumps(dictMerged, sort_keys=True) == sBefore


def test_split_then_merge_round_trip_preserves_per_step_state():
    dictMerged = _fdictBuildMergedWorkflow()
    dictDeclarative, dictState = stateManager.ftSplitMergedDict(
        dictMerged,
    )
    stateManager.fnMergeStateIntoWorkflow(dictDeclarative, dictState)
    assert (
        dictDeclarative["listSteps"][0]["dictVerification"]["sUnitTest"]
        == "passed"
    )
    assert (
        dictDeclarative["bArchiveTrackingMigrated"] is True
    )


def test_fnMergeStateIntoWorkflow_no_op_on_none():
    dictWorkflow = {"listSteps": [{"sDirectory": "A"}]}
    stateManager.fnMergeStateIntoWorkflow(dictWorkflow, None)
    assert dictWorkflow == {"listSteps": [{"sDirectory": "A"}]}


# ----------------------------------------------------------------------
# State-file load / save / gitignore
# ----------------------------------------------------------------------


def test_fdictLoadStateFromContainer_returns_none_when_missing():
    mockDocker = MagicMock()
    mockDocker.fbaFetchFile.side_effect = FileNotFoundError("nope")
    dictResult = stateManager.fdictLoadStateFromContainer(
        mockDocker, "cid", "/some/state.json",
    )
    assert dictResult is None


def test_fdictLoadStateFromContainer_returns_none_on_corrupt_json():
    mockDocker = MagicMock()
    mockDocker.fbaFetchFile.return_value = b"{not json"
    dictResult = stateManager.fdictLoadStateFromContainer(
        mockDocker, "cid", "/some/state.json",
    )
    assert dictResult is None


def test_fdictLoadStateFromContainer_parses_valid_state():
    dictPersisted = {
        "iStateSchemaVersion": 1,
        "dictStepState": {"X": {"dictVerification": {"sUser": "passed"}}},
    }
    mockDocker = MagicMock()
    mockDocker.fbaFetchFile.return_value = json.dumps(
        dictPersisted,
    ).encode("utf-8")
    dictResult = stateManager.fdictLoadStateFromContainer(
        mockDocker, "cid", "/state.json",
    )
    assert dictResult["dictStepState"]["X"]["dictVerification"]["sUser"] == "passed"


def test_fnSaveStateToContainer_stamps_sLastUpdated_and_writes():
    """Save writes content to .tmp and atomically renames it into place."""
    mockDocker = MagicMock()
    mockDocker.ftResultExecuteCommand.return_value = (0, "")
    dictState = stateManager.fdictBuildEmptyState()
    stateManager.fnSaveStateToContainer(
        mockDocker, "cid", "/state.json", dictState,
    )
    sContainerId, sPath, baPayload = mockDocker.fnWriteFile.call_args[0]
    assert sContainerId == "cid"
    assert _fbIsWriterUniqueTempOf(sPath, "/state.json"), sPath
    dictPersisted = json.loads(baPayload.decode("utf-8"))
    assert dictPersisted["iStateSchemaVersion"] == (
        stateManager.I_CURRENT_STATE_SCHEMA_VERSION
    )
    assert dictPersisted["sLastUpdated"]
    listCommands = [
        call.args[1]
        for call in mockDocker.ftResultExecuteCommand.call_args_list
    ]
    assert any(
        "mv -f" in sCmd and sPath in sCmd and "/state.json'" in sCmd
        for sCmd in listCommands
    ), f"Expected atomic rename of {sPath} in {listCommands}"


def test_fnSaveStateToContainer_creates_bak_checkpoint():
    """A successful save copies the prior state.json to .bak first."""
    mockDocker = MagicMock()
    mockDocker.ftResultExecuteCommand.return_value = (0, "")
    dictState = stateManager.fdictBuildEmptyState()
    stateManager.fnSaveStateToContainer(
        mockDocker, "cid", "/state.json", dictState,
    )
    listCommands = [
        call.args[1]
        for call in mockDocker.ftResultExecuteCommand.call_args_list
    ]
    assert any(
        "cp -f" in sCmd and "/state.json'" in sCmd
        and "/state.json.bak" in sCmd
        for sCmd in listCommands
    ), f"Expected checkpoint copy in {listCommands}"


def test_fnSaveStateToContainer_raises_when_atomic_rename_fails():
    """A failing rename surfaces as OSError so the caller can retry."""
    mockDocker = MagicMock()

    def _ftupleExec(_sContainerId, sCommand):
        if sCommand.startswith("mv -f"):
            return (1, "mv: cannot rename")
        return (0, "")

    mockDocker.ftResultExecuteCommand.side_effect = _ftupleExec
    dictState = stateManager.fdictBuildEmptyState()
    try:
        stateManager.fnSaveStateToContainer(
            mockDocker, "cid", "/state.json", dictState,
        )
    except OSError as error:
        assert "Atomic rename" in str(error)
        return
    raise AssertionError("Expected OSError on rename failure")


def test_fnEnsureVaibifyGitignore_writes_when_missing():
    mockDocker = MagicMock()
    mockDocker.fbaFetchFile.side_effect = FileNotFoundError("nope")
    stateManager.fnEnsureVaibifyGitignore(
        mockDocker, "cid", "/workspace/Project",
    )
    sContainerId, sPath, baPayload = mockDocker.fnWriteFile.call_args[0]
    assert sPath == "/workspace/Project/.vaibify/.gitignore"
    assert b"state.json" in baPayload


def test_fnEnsureVaibifyGitignore_skips_when_present():
    mockDocker = MagicMock()
    mockDocker.fbaFetchFile.return_value = b"existing content\n"
    stateManager.fnEnsureVaibifyGitignore(
        mockDocker, "cid", "/workspace/Project",
    )
    mockDocker.fnWriteFile.assert_not_called()


# ----------------------------------------------------------------------
# Marker-based bootstrap
# ----------------------------------------------------------------------


def _ffnBatchedFetchFrom(fnFetchOneFile):
    """Return a fake ``fdictFetchSmallFiles`` built on a one-file fetch.

    A file the one-file fetch reports missing answers ``None``, the
    batched read's contract for "could not be opened".
    """
    def fdictFetchSmallFiles(sContainerId, listPaths):
        dictFiles = {}
        for sPath in listPaths:
            try:
                dictFiles[sPath] = fnFetchOneFile(sContainerId, sPath)
            except FileNotFoundError:
                dictFiles[sPath] = None
        return dictFiles
    return fdictFetchSmallFiles


def _fnBuildBootstrapMock(
    dictMarkers, dictDiskHashes,
):
    """Build a MagicMock for the bootstrap test surface.

    ``dictMarkers`` maps repo-relative step name to marker dict (or
    None to simulate a missing marker). ``dictDiskHashes`` maps
    repo-relative output path to the on-disk SHA returned by the
    container-side hashing helper.
    """
    mockDocker = MagicMock()

    def _fFetchFile(sContainerId, sPath):
        for sName, dictMarker in dictMarkers.items():
            sExpected = (
                "/workspace/Project/.vaibify/test_markers/"
                "demo/" + sName + ".json"
            )
            if sPath == sExpected:
                if dictMarker is None:
                    raise FileNotFoundError(sPath)
                return json.dumps(dictMarker).encode("utf-8")
        raise FileNotFoundError(sPath)

    mockDocker.fbaFetchFile.side_effect = _fFetchFile
    mockDocker.fdictFetchSmallFiles.side_effect = (
        _ffnBatchedFetchFrom(_fFetchFile)
    )

    def _fExecuteCommand(sContainerId, sCommand, **_kwargs):
        if "git hash-object" in sCommand or "python3" in sCommand:
            return (0, json.dumps(dictDiskHashes) + "\n")
        return (0, "")

    mockDocker.ftResultExecuteCommand.side_effect = _fExecuteCommand
    return mockDocker


def _fdictBuildWorkflowWith(listSteps):
    return {
        "sPlotDirectory": "Plot",
        workflowManager.S_LOADED_FROM_KEY: (
            "/workspace/Project/.vaibify/workflows/demo.json"
        ),
        "listSteps": [
            {
                "sName": s, "sDirectory": s,
                "saPlotCommands": [], "saPlotFiles": [],
            }
            for s in listSteps
        ],
    }


def _fdictBuildMarker(dictHashes, dictCategories=None):
    return {
        "iExitStatus": 0,
        "sRunAtUtc": "2026-04-29T22:00:04Z",
        "dictCategories": dictCategories or {
            "quantitative": {"iPassed": 5, "iFailed": 0},
        },
        "dictOutputHashes": dictHashes,
    }


def test_bootstrap_passed_from_marker_when_hashes_match():
    dictHashes = {"A/out.npz": "a" * 40}
    mockDocker = _fnBuildBootstrapMock(
        {"A": _fdictBuildMarker(dictHashes)}, dictHashes,
    )
    dictWorkflow = _fdictBuildWorkflowWith(["A"])
    dictState = stateManager.fdictBootstrapStateFromMarkers(
        mockDocker, "cid", dictWorkflow, "/workspace/Project",
    )
    dictVerify = dictState["dictStepState"]["A"]["dictVerification"]
    assert dictVerify["sQuantitative"] == "passed-from-marker"
    assert dictVerify["sUser"] == ""
    assert dictVerify["listModifiedFiles"] == []


def test_bootstrap_outputs_changed_when_hash_differs():
    dictMarkerHashes = {"A/out.npz": "a" * 40}
    dictDiskHashes = {"A/out.npz": "b" * 40}
    mockDocker = _fnBuildBootstrapMock(
        {"A": _fdictBuildMarker(dictMarkerHashes)}, dictDiskHashes,
    )
    dictWorkflow = _fdictBuildWorkflowWith(["A"])
    dictState = stateManager.fdictBootstrapStateFromMarkers(
        mockDocker, "cid", dictWorkflow, "/workspace/Project",
    )
    dictVerify = dictState["dictStepState"]["A"]["dictVerification"]
    assert dictVerify["sQuantitative"] == "outputs-changed"
    assert dictVerify["listModifiedFiles"] == ["A/out.npz"]


def test_bootstrap_outputs_missing_when_files_absent():
    dictMarkerHashes = {"A/out.npz": "a" * 40, "A/extra.npz": "b" * 40}
    mockDocker = _fnBuildBootstrapMock(
        {"A": _fdictBuildMarker(dictMarkerHashes)},
        {},  # nothing on disk
    )
    dictWorkflow = _fdictBuildWorkflowWith(["A"])
    dictState = stateManager.fdictBootstrapStateFromMarkers(
        mockDocker, "cid", dictWorkflow, "/workspace/Project",
    )
    dictVerify = dictState["dictStepState"]["A"]["dictVerification"]
    assert dictVerify["sQuantitative"] == "outputs-missing"


def test_bootstrap_skips_steps_without_markers():
    mockDocker = _fnBuildBootstrapMock({"A": None}, {})
    dictWorkflow = _fdictBuildWorkflowWith(["A"])
    dictState = stateManager.fdictBootstrapStateFromMarkers(
        mockDocker, "cid", dictWorkflow, "/workspace/Project",
    )
    assert "A" not in dictState["dictStepState"]


def test_bootstrap_user_attestation_resets_per_machine():
    """Even when a marker reports passing, sUser must start empty."""
    dictHashes = {"A/out.npz": "a" * 40}
    mockDocker = _fnBuildBootstrapMock(
        {"A": _fdictBuildMarker(dictHashes)}, dictHashes,
    )
    dictWorkflow = _fdictBuildWorkflowWith(["A"])
    dictState = stateManager.fdictBootstrapStateFromMarkers(
        mockDocker, "cid", dictWorkflow, "/workspace/Project",
    )
    dictVerify = dictState["dictStepState"]["A"]["dictVerification"]
    assert dictVerify["sUser"] == ""


def test_bootstrap_returns_empty_state_for_empty_repo_path():
    mockDocker = MagicMock()
    dictWorkflow = _fdictBuildWorkflowWith(["A"])
    dictState = stateManager.fdictBootstrapStateFromMarkers(
        mockDocker, "cid", dictWorkflow, "",
    )
    assert dictState["dictStepState"] == {}
    mockDocker.fdictFetchSmallFiles.assert_not_called()


def test_fetch_markers_encodes_nested_step_directory():
    """Nested ``Step01/sub`` reads ``Step01~1sub.json``, the name the
    conftest writes, and ``Step01_sub.json``, the name older versions
    wrote -- never a literal ``Step01/sub.json``.
    """
    mockDocker = MagicMock()
    listProbed = []

    def _fFetch(_sContainerId, sPath):
        listProbed.append(sPath)
        raise FileNotFoundError(sPath)

    mockDocker.fdictFetchSmallFiles.side_effect = (
        _ffnBatchedFetchFrom(_fFetch)
    )
    listSteps = [{"sDirectory": "Step01/sub"}]
    stateManager._flistFetchMarkers(
        mockDocker, "cid", "/workspace/Project",
        "demo", listSteps,
    )
    assert listProbed == [
        "/workspace/Project/.vaibify/test_markers/"
        "demo/Step01~1sub.json",
        "/workspace/Project/.vaibify/test_markers/"
        "demo/Step01_sub.json",
    ]


def test_bootstrap_records_marker_run_timestamp():
    dictHashes = {"A/out.npz": "a" * 40}
    mockDocker = _fnBuildBootstrapMock(
        {"A": _fdictBuildMarker(dictHashes)}, dictHashes,
    )
    dictWorkflow = _fdictBuildWorkflowWith(["A"])
    dictState = stateManager.fdictBootstrapStateFromMarkers(
        mockDocker, "cid", dictWorkflow, "/workspace/Project",
    )
    dictVerify = dictState["dictStepState"]["A"]["dictVerification"]
    assert dictVerify["sLastTestRun"] == "2026-04-29T22:00:04Z"


def test_bootstrap_failed_marker_does_not_pass_from_marker():
    """A non-zero iExitStatus must not produce passed-from-marker."""
    dictHashes = {"A/out.npz": "a" * 40}
    dictMarker = _fdictBuildMarker(dictHashes)
    dictMarker["iExitStatus"] = 1
    mockDocker = _fnBuildBootstrapMock({"A": dictMarker}, dictHashes)
    dictWorkflow = _fdictBuildWorkflowWith(["A"])
    dictState = stateManager.fdictBootstrapStateFromMarkers(
        mockDocker, "cid", dictWorkflow, "/workspace/Project",
    )
    dictVerify = dictState["dictStepState"]["A"]["dictVerification"]
    assert dictVerify["sQuantitative"] == "failed"
    assert dictVerify["sUnitTest"] == "failed"


def test_bootstrap_category_with_failures_marked_failed():
    """A category with iFailed > 0 is failed even when hashes match."""
    dictHashes = {"A/out.npz": "a" * 40}
    dictMarker = _fdictBuildMarker(
        dictHashes,
        dictCategories={
            "quantitative": {"iPassed": 3, "iFailed": 2},
        },
    )
    mockDocker = _fnBuildBootstrapMock({"A": dictMarker}, dictHashes)
    dictWorkflow = _fdictBuildWorkflowWith(["A"])
    dictState = stateManager.fdictBootstrapStateFromMarkers(
        mockDocker, "cid", dictWorkflow, "/workspace/Project",
    )
    dictVerify = dictState["dictStepState"]["A"]["dictVerification"]
    assert dictVerify["sQuantitative"] == "failed"


# ----------------------------------------------------------------------
# End-to-end load / save round-trip via workflowManager
# ----------------------------------------------------------------------


def _fnBuildLoadSaveMock(dictWorkflowOnDisk, dictStateOnDisk=None):
    """Build a docker mock backing a workflow.json + state.json pair.

    ``dictStateOnDisk=None`` simulates a fresh checkout (state.json
    absent). Tracks every fnWriteFile call so tests can inspect what
    landed at each path.
    """
    mockDocker = MagicMock()
    listWrites = []

    def _fFetch(sContainerId, sPath):
        if sPath.endswith(".vaibify/workflows/w.json"):
            return json.dumps(dictWorkflowOnDisk).encode("utf-8")
        if sPath.endswith(".vaibify/state.json"):
            if dictStateOnDisk is None:
                raise FileNotFoundError(sPath)
            return json.dumps(dictStateOnDisk).encode("utf-8")
        if sPath.endswith(".vaibify/.gitignore"):
            return b"state.json\n"
        if sPath.endswith(".json"):
            raise FileNotFoundError(sPath)
        raise FileNotFoundError(sPath)

    mockDocker.fbaFetchFile.side_effect = _fFetch

    def _fWrite(sContainerId, sPath, baPayload):
        listWrites.append((sPath, baPayload))

    mockDocker.fnWriteFile.side_effect = _fWrite

    def _fExec(_sContainerId, sCommand):
        # Legacy state carries no owner, so the migration asks how many
        # projects share the repo and attributes only to a sole
        # occupant. This fixture is a one-project repo; a double that
        # answered "none" would quarantine, which is correct for an
        # unknown repo and wrong here.
        if sCommand.startswith("find "):
            return (0, "/workspace/Project/.vaibify/workflows/w.json")
        return (0, "")

    mockDocker.ftResultExecuteCommand.side_effect = _fExec
    return mockDocker, listWrites


def test_load_merges_state_file_into_workflow_dict():
    """When both files exist, the loaded dict carries stateful fields."""
    from vaibify.gui.workflowManager import (
        fdictLoadWorkflowFromContainer,
    )
    dictDeclarative = {
        "iWorkflowSchemaVersion": 3,
        "sPlotDirectory": "Plot",
        "listSteps": [{
            "sName": "A", "sDirectory": "A",
            "saPlotCommands": [], "saPlotFiles": [],
        }],
    }
    dictPersistedState = {
        "iStateSchemaVersion": 1,
        "bArchiveTrackingMigrated": True,
        "dictStepState": {
            "A": {
                "dictVerification": {"sUser": "passed"},
                "dictRunStats": {"fLastRunSeconds": 7.5},
            },
        },
    }
    mockDocker, _ = _fnBuildLoadSaveMock(
        dictDeclarative, dictPersistedState,
    )
    dictResult = fdictLoadWorkflowFromContainer(
        mockDocker, "cid",
        sWorkflowPath="/workspace/Project/.vaibify/workflows/w.json",
    )
    assert dictResult["bArchiveTrackingMigrated"] is True
    assert (
        dictResult["listSteps"][0]["dictVerification"]["sUser"]
        == "passed"
    )
    assert (
        dictResult["listSteps"][0]["dictRunStats"]["fLastRunSeconds"]
        == 7.5
    )


def test_load_persists_bootstrap_when_state_file_absent():
    """Bootstrap result is written so subsequent loads skip the work."""
    from vaibify.gui.workflowManager import (
        fdictLoadWorkflowFromContainer,
    )
    dictDeclarative = {
        "iWorkflowSchemaVersion": 3,
        "sPlotDirectory": "Plot",
        "listSteps": [{
            "sName": "A", "sDirectory": "A",
            "saPlotCommands": [], "saPlotFiles": [],
        }],
    }
    mockDocker, listWrites = _fnBuildLoadSaveMock(dictDeclarative)
    fdictLoadWorkflowFromContainer(
        mockDocker, "cid",
        sWorkflowPath="/workspace/Project/.vaibify/workflows/w.json",
    )
    listStateWrites = [
        (sPath, baPayload) for sPath, baPayload in listWrites
        if _fbIsWriterUniqueTempOf(
            sPath, "/workspace/Project/.vaibify/state.json",
        )
    ]
    assert listStateWrites, (
        "Bootstrap must persist state.json (via atomic .tmp+rename) "
        "so the next load is cheap"
    )


def test_save_split_workflow_json_carries_no_stateful_fields():
    """Round-trip the merged dict; persisted workflow.json is declarative."""
    from vaibify.gui.workflowManager import fnSaveWorkflowToContainer
    mockDocker, listWrites = _fnBuildLoadSaveMock(
        {"sPlotDirectory": "Plot", "listSteps": []},
    )
    dictMerged = {
        "iWorkflowSchemaVersion": 3,
        "sPlotDirectory": "Plot",
        "bArchiveTrackingMigrated": True,
        "sProjectRepoPath": "/workspace/Project",
        "listSteps": [{
            "sName": "A", "sDirectory": "A",
            "saPlotCommands": [], "saPlotFiles": [],
            "dictVerification": {"sUser": "passed"},
            "dictRunStats": {"fLastRunSeconds": 1.0},
        }],
    }
    fnSaveWorkflowToContainer(
        mockDocker, "cid", dictMerged,
        sWorkflowPath="/workspace/Project/.vaibify/workflows/w.json",
    )
    dictWorkflowWritten = None
    dictStateWritten = None
    for sPath, baPayload in listWrites:
        if sPath.endswith("/workflows/w.json"):
            dictWorkflowWritten = json.loads(baPayload.decode("utf-8"))
        elif _fbIsWriterUniqueTempOf(
            sPath, "/workspace/Project/.vaibify/state.json",
        ):
            dictStateWritten = json.loads(baPayload.decode("utf-8"))
    assert dictWorkflowWritten is not None
    assert dictStateWritten is not None
    assert "bArchiveTrackingMigrated" not in dictWorkflowWritten
    assert "sProjectRepoPath" not in dictWorkflowWritten
    for dictStep in dictWorkflowWritten["listSteps"]:
        assert "dictVerification" not in dictStep
        assert "dictRunStats" not in dictStep
        assert "sLabel" not in dictStep
    # Schema v3: state lands under this project's namespace, keyed by
    # the project file's repo-relative path, so a sibling project's
    # section in the same repo-scoped document is untouched.
    dictSection = dictStateWritten["dictWorkflowState"][
        ".vaibify/workflows/w.json"
    ]
    assert dictSection["bArchiveTrackingMigrated"] is True
    # Step entries are keyed by the stable sStepId (assigned on this
    # save by fnEnsureStepIds — the slug of the name "A"), never the
    # directory: a rename must not fork the entry.
    assert (
        dictSection["dictStepState"]["a"]
        ["dictVerification"]["sUser"] == "passed"
    )
    assert "dictStepState" not in dictStateWritten, (
        "a root-level dictStepState is the pre-namespace shape that "
        "erased sibling projects"
    )


def test_save_is_idempotent_for_workflow_json_payload():
    """Two saves in a row produce the same workflow.json bytes."""
    from vaibify.gui.workflowManager import fnSaveWorkflowToContainer
    mockDocker, listWrites = _fnBuildLoadSaveMock(
        {"sPlotDirectory": "Plot", "listSteps": []},
    )
    dictMerged = {
        "sPlotDirectory": "Plot",
        "listSteps": [{
            "sName": "A", "sDirectory": "A",
            "saPlotCommands": [], "saPlotFiles": [],
            "dictVerification": {"sUser": "passed"},
        }],
    }
    fnSaveWorkflowToContainer(
        mockDocker, "cid", dictMerged,
        sWorkflowPath="/workspace/Project/.vaibify/workflows/w.json",
    )
    fnSaveWorkflowToContainer(
        mockDocker, "cid", dictMerged,
        sWorkflowPath="/workspace/Project/.vaibify/workflows/w.json",
    )
    listWorkflowWrites = [
        baPayload for sPath, baPayload in listWrites
        if sPath.endswith("/workflows/w.json")
    ]
    assert len(listWorkflowWrites) == 2
    assert listWorkflowWrites[0] == listWorkflowWrites[1]


def test_bootstrap_then_derive_marks_no_test_steps_unnecessary():
    """Bootstrap-from-markers + derivation flips no-test steps to unnecessary.

    Simulates the fresh-checkout path: state.json is absent, so
    fdictBootstrapStateFromMarkers builds an empty per-step state.
    After merge, the verification dict for a plot-only step is
    effectively empty/untested. fbDeriveUnnecessaryVerification must
    then turn its empty-commands categories into "unnecessary".
    """
    from vaibify.gui import stateManager
    from vaibify.gui.workflowManager import (
        fbDeriveUnnecessaryVerification,
    )
    dictWorkflow = {
        "sPlotDirectory": "Plot",
        "listSteps": [{
            "sName": "PlotOnly",
            "sDirectory": "plotOnly",
            "saPlotCommands": ["python plot.py"],
            "saPlotFiles": ["fig.pdf"],
            "dictTests": {
                "dictIntegrity": {"saCommands": [], "sFilePath": ""},
                "dictQualitative": {
                    "saCommands": [], "sFilePath": "",
                },
                "dictQuantitative": {
                    "saCommands": [], "sFilePath": "",
                    "sStandardsPath": "",
                },
            },
            "dictVerification": {
                "sUnitTest": "untested",
                "sIntegrity": "untested",
                "sQualitative": "untested",
                "sQuantitative": "untested",
            },
        }],
    }
    dictState = stateManager.fdictBuildEmptyState()
    stateManager.fnMergeStateIntoWorkflow(dictWorkflow, dictState)
    fbDeriveUnnecessaryVerification(dictWorkflow)
    dictV = dictWorkflow["listSteps"][0]["dictVerification"]
    assert dictV["sIntegrity"] == "unnecessary"
    assert dictV["sUnitTest"] == "unnecessary"
