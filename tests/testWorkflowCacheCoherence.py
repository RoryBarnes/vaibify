"""The hub's cached workflow never loses an edit to the poll's reload.

The hub keeps one parsed copy of the open project's ``project.json``
per container. Routes edit that copy and save it; the dashboard's poll
fingerprints the file in one worker thread and, after an ``await``,
compares the fingerprint with the hub's last save in another. A save
landing between those two hops used to read as an outside edit, so the
poll reloaded the file and REPLACED the cached copy from a worker
thread while a route was editing the old one. The route's save reached
the disk, but the cache no longer held it, and the next save from the
reloaded copy erased it: one lost edit per poll.

Four rules close it, at the one save seam and at the reload's swap:

1. A poll reading that overlaps a hub save is never an outside edit.
2. A reload never replaces the cache if a hub save started after the
   reloaded bytes were read.
3. A save from a copy that is no longer the cached one is refused.
4. A save never overwrites an outside edit the poll has not yet seen.

Every interleaving here is FORCED, never left to timing: the poll or
the request is paused at the exact point under test by a hook the test
controls. A test that relied on a sleep would pass on a fast machine
and prove nothing. Every expected value is the test's own: the paths
it sent, the bytes it wrote as the outside edit.
"""

import ast
import hashlib
import json
import os
import threading
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from vaibify.gui import (
    pipelineServer, routeContext, workflowManager, workflowReloadDetector,
)
from vaibify.gui.routes import pipelineRoutes, testRoutes
from tests.sessionTokenTestHelper import fsBootstrapCredential


_S_CONTAINER_ID = "c0ffee0123456789abcdef"
_S_CONTAINER_NAME = "coherence-environment"
_S_REPO_PATH = "/workspace/project"
_S_WORKFLOW_PATH = "/workspace/project/.vaibify/workflows/demo.json"
_F_PAUSE_TIMEOUT_SECONDS = 30.0
_S_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _fdictWorkflowWithOneStep(sName="demo"):
    return {
        "sWorkflowName": sName,
        "sPlotDirectory": "Plot",
        "sFigureType": "pdf",
        "iNumberOfCores": 1,
        "listSteps": [{
            "sName": "First Step",
            "sDirectory": "firstStep",
            "saDataCommands": [],
            "saDataFiles": [],
            "saPlotCommands": [],
            "saPlotFiles": [],
            "dictTests": {
                "dictIntegrity": {"saCommands": ["pytest -q"]},
            },
        }],
    }


def _fbaSerialize(dictWorkflow):
    return json.dumps(dictWorkflow, indent=2).encode("utf-8")


class _ContainerFilesDouble:
    """A container whose files live in a dict, hashed like sha256sum."""

    def __init__(self):
        self.dictFiles = {
            _S_WORKFLOW_PATH: _fbaSerialize(_fdictWorkflowWithOneStep()),
        }
        self.iWriteCount = 0

    def flistGetRunningContainers(self):
        return [{
            "sContainerId": _S_CONTAINER_ID,
            "sShortId": _S_CONTAINER_ID[:12],
            "sName": _S_CONTAINER_NAME,
            "sImage": "ubuntu:24.04",
        }]

    def fbaFetchFile(self, sContainerId, sPath, sLane=None):
        if sPath in self.dictFiles:
            return self.dictFiles[sPath]
        raise FileNotFoundError(sPath)

    def fdictFetchSmallFiles(self, sContainerId, listPaths, sLane=None):
        return {sPath: self.dictFiles.get(sPath) for sPath in listPaths}

    def fnWriteFile(self, sContainerId, sPath, baContent, **dictKeywords):
        self.dictFiles[sPath] = baContent
        self.iWriteCount += 1

    def fdictStatPathMtimes(self, sContainerId, listPaths):
        return {
            sPath: str(1700000000 + self.iWriteCount)
            for sPath in listPaths if sPath in self.dictFiles
        }

    def fsHashContainerFileSha256(self, sContainerId, sPath):
        baContent = self.dictFiles.get(sPath)
        if baContent is None:
            return ""
        return hashlib.sha256(baContent).hexdigest()

    def ftResultExecuteCommand(self, sContainerId, sCommand, sLane=None):
        if sCommand.startswith("test -e ") and "exists:" in sCommand:
            return (0, "exists:1")
        if "git -C" in sCommand and "rev-parse" in sCommand:
            return (0, _S_REPO_PATH + "\n")
        return (0, "")

    def ftRunInContainerStreamed(
        self, sContainerId, sCommand, sWorkdir=None, sUser=None,
        sLane=None,
    ):
        from types import SimpleNamespace
        iExit, sOutput = self.ftResultExecuteCommand(sContainerId, sCommand)
        return SimpleNamespace(iExitCode=iExit, sStdout=sOutput, sStderr="")

    def fnEditOutsideTheHub(self, sNewName):
        """Write the project file as an editor or git would: new bytes."""
        baEdited = _fbaSerialize(_fdictWorkflowWithOneStep(sName=sNewName))
        self.dictFiles[_S_WORKFLOW_PATH] = baEdited
        return baEdited

    def fdictWorkflowOnDisk(self):
        return json.loads(self.dictFiles[_S_WORKFLOW_PATH])

    def flistDeclaredInputs(self):
        return self.fdictWorkflowOnDisk()["listSteps"][0].get(
            "saInputDataFiles", [])


@pytest.fixture
def containerDouble():
    return _ContainerFilesDouble()


@pytest.fixture
def clientHttp(containerDouble):
    with patch.object(
        pipelineServer, "_fconnectionCreateDocker",
        lambda: containerDouble,
    ):
        app = pipelineServer.fappCreateApplication(
            sWorkspaceRoot="/workspace", sTerminalUserArg="testuser",
        )
    clientHttp = TestClient(
        app, headers={"X-Session-Token": fsBootstrapCredential(app)},
    )
    responseConnect = clientHttp.post(
        f"/api/connect/{_S_CONTAINER_ID}",
        params={"sWorkflowPath": _S_WORKFLOW_PATH},
    )
    assert responseConnect.status_code == 200, responseConnect.text
    sLease = responseConnect.json().get("sLeaseId")
    if sLease:
        clientHttp.headers["X-Vaibify-Lease"] = sLease
    return clientHttp


def _fdictRouteContext(clientHttp):
    return clientHttp.app.state.dictRouteContext


def _fresponseAddInput(clientHttp, sPath):
    return clientHttp.post(
        f"/api/steps/{_S_CONTAINER_ID}/0/input-data",
        json={"sPath": sPath},
    )


def _fiCurrentEpoch(clientHttp):
    return workflowReloadDetector.fiGetWorkflowEpoch(
        _fdictRouteContext(clientHttp), _S_CONTAINER_ID)


def _fsPollUrl(iWorkflowEpoch):
    """The dashboard's poll, reporting the epoch it last applied."""
    return (
        f"/api/pipeline/{_S_CONTAINER_ID}/file-status"
        f"?iWorkflowEpoch={iWorkflowEpoch}"
    )


def _fdictPollOnce(clientHttp):
    responsePoll = clientHttp.get(_fsPollUrl(_fiCurrentEpoch(clientHttp)))
    assert responsePoll.status_code == 200, responsePoll.text
    return responsePoll.json()


def _fnReloadAsAnotherPollWould(dictCtx, containerDouble):
    """Run the real reload on the file as it now is (a genuine edit)."""
    sFingerprint = containerDouble.fsHashContainerFileSha256(
        _S_CONTAINER_ID, _S_WORKFLOW_PATH,
    )
    dictReload = workflowReloadDetector.fdictMaybeReloadWorkflow(
        dictCtx, _S_CONTAINER_ID, _S_WORKFLOW_PATH,
        {_S_WORKFLOW_PATH: "1700000000"}, sPolledFingerprint=sFingerprint,
    )
    assert dictReload["bReplaced"] is True


def _fsRefusalOf(responseHttp):
    return (responseHttp.json().get("detail") or {}).get("sRefusal", "")


class _PollPausedAfterFingerprint:
    """Hold the poll between its fingerprint read and its comparison."""

    def __init__(self):
        self.eventReached = threading.Event()
        self.eventRelease = threading.Event()
        self._fnOriginal = pipelineRoutes.ftGetModTimesAndFingerprint

    def ftReadThenPause(self, *tArguments, **dictKeywords):
        tResult = self._fnOriginal(*tArguments, **dictKeywords)
        self.eventReached.set()
        assert self.eventRelease.wait(_F_PAUSE_TIMEOUT_SECONDS)
        return tResult


class _ReloadPausedAfterRead:
    """Hold a reload after it read the file and before it swaps the cache."""

    def __init__(self):
        self.eventReached = threading.Event()
        self.eventRelease = threading.Event()
        self._fnOriginal = workflowManager.fdictLoadWorkflowFromContainer

    def fdictLoadThenPause(self, *tArguments, **dictKeywords):
        dictLoaded = self._fnOriginal(*tArguments, **dictKeywords)
        self.eventReached.set()
        assert self.eventRelease.wait(_F_PAUSE_TIMEOUT_SECONDS)
        return dictLoaded


def _fthreadStartPoll(clientHttp, dictPollResult):
    sPollUrl = _fsPollUrl(_fiCurrentEpoch(clientHttp))

    def fnPoll():
        dictPollResult["response"] = clientHttp.get(sPollUrl)
    threadPoll = threading.Thread(target=fnPoll, daemon=True)
    threadPoll.start()
    return threadPoll


# ---------------------------------------------------------------------------
# The reported loss, end to end
# ---------------------------------------------------------------------------


def test_an_add_made_while_the_poll_reloads_is_never_lost(
    clientHttp, containerDouble,
):
    """The reported loss: three adds in a row, one poll between them.

    Add 1 lands between the poll's fingerprint read and its comparison,
    so the poll would read the hub's own save as an outside edit. Add 2
    runs while that reload has read the file and not yet swapped the
    cache, if the poll reloads at all. Add 3 runs after. Every add
    answered ``bAdded: true``, so the file must hold all three.
    """
    listSentPaths = ["data/first.csv", "data/second.csv", "data/third.csv"]
    pausePoll = _PollPausedAfterFingerprint()
    pauseReload = _ReloadPausedAfterRead()
    dictPollResult = {}
    with patch.object(
        pipelineRoutes, "ftGetModTimesAndFingerprint",
        pausePoll.ftReadThenPause,
    ), patch.object(
        workflowManager, "fdictLoadWorkflowFromContainer",
        pauseReload.fdictLoadThenPause,
    ):
        threadPoll = _fthreadStartPoll(clientHttp, dictPollResult)
        assert pausePoll.eventReached.wait(_F_PAUSE_TIMEOUT_SECONDS)
        assert _fresponseAddInput(
            clientHttp, listSentPaths[0]).json()["bAdded"] is True
        pausePoll.eventRelease.set()
        if pauseReload.eventReached.wait(5.0):
            assert _fresponseAddInput(
                clientHttp, listSentPaths[1]).json()["bAdded"] is True
            pauseReload.eventRelease.set()
            threadPoll.join(_F_PAUSE_TIMEOUT_SECONDS)
        else:
            threadPoll.join(_F_PAUSE_TIMEOUT_SECONDS)
            assert _fresponseAddInput(
                clientHttp, listSentPaths[1]).json()["bAdded"] is True
    assert dictPollResult["response"].status_code == 200
    assert _fresponseAddInput(
        clientHttp, listSentPaths[2]).json()["bAdded"] is True
    assert containerDouble.flistDeclaredInputs() == listSentPaths


# ---------------------------------------------------------------------------
# Rule 1: a poll reading that overlaps a hub save is not an outside edit
# ---------------------------------------------------------------------------


@pytest.mark.falsification
def test_a_save_inside_the_polls_window_causes_no_reload(
    clientHttp, containerDouble,
):
    """The poll reads the file, a hub save lands, the poll compares.

    The file now differs from what the poll read only because the hub
    wrote it, so the poll must report no change: no reload, no epoch
    bump, and the cache still the copy the add saved.

    Kills: dropping the save-counter check before the reload in
    ``workflowReloadDetector.fdictMaybeReloadWorkflow``.
    """
    dictCtx = _fdictRouteContext(clientHttp)
    iEpochBefore = workflowReloadDetector.fiGetWorkflowEpoch(
        dictCtx, _S_CONTAINER_ID)
    dictCachedBefore = dictCtx["workflows"][_S_CONTAINER_ID]
    pausePoll = _PollPausedAfterFingerprint()
    dictPollResult = {}
    with patch.object(
        pipelineRoutes, "ftGetModTimesAndFingerprint",
        pausePoll.ftReadThenPause,
    ):
        threadPoll = _fthreadStartPoll(clientHttp, dictPollResult)
        assert pausePoll.eventReached.wait(_F_PAUSE_TIMEOUT_SECONDS)
        assert _fresponseAddInput(
            clientHttp, "data/overlap.csv").status_code == 200
        pausePoll.eventRelease.set()
        threadPoll.join(_F_PAUSE_TIMEOUT_SECONDS)
    dictBody = dictPollResult["response"].json()
    assert dictBody["bWorkflowReloaded"] is False
    assert workflowReloadDetector.fiGetWorkflowEpoch(
        dictCtx, _S_CONTAINER_ID) == iEpochBefore
    assert dictCtx["workflows"][_S_CONTAINER_ID] is dictCachedBefore
    assert containerDouble.flistDeclaredInputs() == ["data/overlap.csv"]


# ---------------------------------------------------------------------------
# Rule 2: a reload never swaps in bytes read before a save started
# ---------------------------------------------------------------------------


def _fdictOpenProjectContext(containerDouble):
    """Open the project the way connect does: cache, path, baseline."""
    dictCtx = pipelineServer.fdictBuildContext(containerDouble)
    dictWorkflow = workflowManager.fdictLoadWorkflowFromContainer(
        containerDouble, _S_CONTAINER_ID, _S_WORKFLOW_PATH,
    )
    dictCtx["workflows"][_S_CONTAINER_ID] = dictWorkflow
    dictCtx["paths"][_S_CONTAINER_ID] = _S_WORKFLOW_PATH
    workflowReloadDetector.fnRecordSelfWriteFingerprint(
        dictCtx, _S_CONTAINER_ID, dictWorkflow["_sSourceFingerprint"],
    )
    return dictCtx


@pytest.mark.falsification
def test_a_reload_whose_bytes_predate_a_save_is_abandoned(containerDouble):
    """The reload reads the file, then a hub save lands, then it swaps.

    The bytes it holds predate the save, so swapping them in would
    leave the cache without the saved edit while the file holds it.
    The reload must be abandoned: the cache stays the saved copy and
    the file keeps the save.

    Kills: replacing the cache unconditionally in
    ``workflowReloadDetector._fdictPerformReload``.
    """
    dictCtx = _fdictOpenProjectContext(containerDouble)
    dictCached = dictCtx["workflows"][_S_CONTAINER_ID]
    fnLoadOriginal = workflowManager.fdictLoadWorkflowFromContainer

    def fdictLoadThenLetAHubSaveLand(*tArguments, **dictKeywords):
        dictLoaded = fnLoadOriginal(*tArguments, **dictKeywords)
        dictCached["listSteps"][0]["saInputDataFiles"] = ["data/kept.csv"]
        dictCtx["save"](_S_CONTAINER_ID, dictCached)
        return dictLoaded

    with patch.object(
        workflowManager, "fdictLoadWorkflowFromContainer",
        fdictLoadThenLetAHubSaveLand,
    ):
        dictReload = workflowReloadDetector.fdictMaybeReloadWorkflow(
            dictCtx, _S_CONTAINER_ID, _S_WORKFLOW_PATH,
            {_S_WORKFLOW_PATH: "1700000000"},
            sPolledFingerprint="0" * 64,
        )
    assert dictReload["bReplaced"] is False
    assert dictCtx["workflows"][_S_CONTAINER_ID] is dictCached
    assert containerDouble.flistDeclaredInputs() == ["data/kept.csv"]


# ---------------------------------------------------------------------------
# Rule 3: a save from a copy that is no longer the cached one is refused
# ---------------------------------------------------------------------------


@pytest.mark.falsification
def test_an_add_whose_copy_was_replaced_mid_request_saves_nothing(
    clientHttp, containerDouble,
):
    """An outside edit is reloaded while the add holds the old copy.

    Saving that copy would erase the reloaded edit, so the add is
    refused with the typed 409, nothing is written, and no success is
    reported.

    Kills: removing the identity check at the save seam
    (``routeContext.fnRefuseSaveThatWouldLoseAnEdit``).
    """
    dictCtx = _fdictRouteContext(clientHttp)
    fnLaneTupleOriginal = routeContext.fdictRequireLaneTupleForCommit
    dictEdit = {}

    def fdictReloadAnEditThenCommit(*tArguments, **dictKeywords):
        dictEdit["ba"] = containerDouble.fnEditOutsideTheHub("edited")
        _fnReloadAsAnotherPollWould(dictCtx, containerDouble)
        return fnLaneTupleOriginal(*tArguments, **dictKeywords)

    with patch.object(
        routeContext, "fdictRequireLaneTupleForCommit",
        fdictReloadAnEditThenCommit,
    ):
        responseAdd = _fresponseAddInput(clientHttp, "data/late.csv")
    assert responseAdd.status_code == 409, responseAdd.text
    assert _fsRefusalOf(responseAdd) == (
        routeContext.S_REFUSAL_WORKFLOW_COPY_REPLACED)
    assert "bAdded" not in responseAdd.json()
    assert containerDouble.dictFiles[_S_WORKFLOW_PATH] == dictEdit["ba"]


@pytest.mark.falsification
def test_a_test_run_whose_copy_was_replaced_records_nothing(
    clientHttp, containerDouble,
):
    """``run-tests`` holds its copy for the whole run; an edit lands.

    The run's results were written into the old copy; saving it would
    erase the reloaded edit and leave the cache disagreeing with the
    file, the reported "tests passed but readiness still says failed".
    The run is refused with the typed 409 and nothing is written.

    Kills: removing the identity check at the save seam
    (``routeContext.fnRefuseSaveThatWouldLoseAnEdit``).
    """
    dictCtx = _fdictRouteContext(clientHttp)
    dictEdit = {}

    async def ftRunWhileAnEditIsReloaded(*tArguments, **dictKeywords):
        dictEdit["ba"] = containerDouble.fnEditOutsideTheHub("edited")
        _fnReloadAsAnotherPollWould(dictCtx, containerDouble)
        return 0, {"dictIntegrity": {
            "bPassed": True, "sOutput": "ok", "sStdout": "ok",
            "sStderr": "", "iExitCode": 0,
        }}

    with patch.object(
        testRoutes, "_ftProbeLevelThenRunUnderTheDrain",
        ftRunWhileAnEditIsReloaded,
    ):
        responseRun = clientHttp.post(
            f"/api/steps/{_S_CONTAINER_ID}/0/run-tests",
        )
    assert responseRun.status_code == 409, responseRun.text
    assert _fsRefusalOf(responseRun) == (
        routeContext.S_REFUSAL_WORKFLOW_COPY_REPLACED)
    assert containerDouble.dictFiles[_S_WORKFLOW_PATH] == dictEdit["ba"]


@pytest.mark.falsification
def test_the_poll_skips_saving_a_copy_that_was_replaced(
    clientHttp, containerDouble,
):
    """The poll holds its copy across awaits; an edit is reloaded.

    The poll's own save from the old copy would erase the edit. It must
    skip that write instead (the next poll redoes the work) and still
    answer the dashboard.

    Kills: removing the identity check at the save seam
    (``routeContext.fnRefuseSaveThatWouldLoseAnEdit``).
    """
    dictCtx = _fdictRouteContext(clientHttp)
    dictEdit = {}

    async def fbReloadAnEditThenAskForASave(dictCtxArgument, sId, dictHeld):
        dictEdit["ba"] = containerDouble.fnEditOutsideTheHub("edited")
        _fnReloadAsAnotherPollWould(dictCtx, containerDouble)
        dictHeld["listSteps"][0]["bUnseededRandomness"] = True
        return True

    with patch.object(
        pipelineRoutes, "_fbApplyRandomnessLintAsync",
        fbReloadAnEditThenAskForASave,
    ):
        _fdictPollOnce(clientHttp)
    assert containerDouble.dictFiles[_S_WORKFLOW_PATH] == dictEdit["ba"]
    assert dictCtx["workflows"][_S_CONTAINER_ID]["sWorkflowName"] == (
        "edited")


@pytest.mark.falsification
def test_a_save_refusal_carries_its_code_for_the_agent():
    """Every save refusal is the typed 409 and names which rule refused.

    The poll skips its own refused save by the exception's type, and an
    in-container agent reads ``sRefusal`` through ``vaibify-do`` to know
    whether to re-issue or wait for the reload.

    Kills: a refusal that drops its code.
    """
    sMessage = "Not saved: nothing was written."
    with pytest.raises(routeContext.WorkflowSaveRefusedError) as infoError:
        routeContext._fnRaiseSaveRefused(
            "containerUnderTest",
            routeContext.S_REFUSAL_WORKFLOW_EDITED_OUTSIDE, sMessage,
        )
    assert infoError.value.status_code == 409
    assert infoError.value.detail == {
        "sMessage": sMessage,
        "sRefusal": routeContext.S_REFUSAL_WORKFLOW_EDITED_OUTSIDE,
    }


# ---------------------------------------------------------------------------
# Rule 4: a save never overwrites an outside edit the poll has not seen
# ---------------------------------------------------------------------------


@pytest.mark.falsification
def test_an_outside_edit_the_poll_has_not_seen_survives_a_save(
    clientHttp, containerDouble,
):
    """The file is edited in the container; before any poll, an add.

    The add's copy is still the cached one, so only the file's hash
    can tell that saving it would erase the edit. The add is refused
    and the edit survives; after the next poll picks the edit up, the
    re-issued add lands beside it.

    Kills: dropping the hash comparison at the save seam
    (``routeContext.fnRefuseSaveThatWouldLoseAnEdit``).
    """
    baEdited = containerDouble.fnEditOutsideTheHub("edited")
    responseRefused = _fresponseAddInput(clientHttp, "data/after.csv")
    assert responseRefused.status_code == 409, responseRefused.text
    assert _fsRefusalOf(responseRefused) == (
        routeContext.S_REFUSAL_WORKFLOW_EDITED_OUTSIDE)
    assert containerDouble.dictFiles[_S_WORKFLOW_PATH] == baEdited
    assert _fdictPollOnce(clientHttp)["bWorkflowReloaded"] is True
    assert _fresponseAddInput(
        clientHttp, "data/after.csv").json()["bAdded"] is True
    dictOnDisk = containerDouble.fdictWorkflowOnDisk()
    assert dictOnDisk["sWorkflowName"] == "edited"
    assert containerDouble.flistDeclaredInputs() == ["data/after.csv"]


# ---------------------------------------------------------------------------
# No writer of the open project's file bypasses the seam
# ---------------------------------------------------------------------------


# Every function that calls ``workflowManager.fnSaveWorkflowToContainer``,
# and why it may. A new caller fails until it is reviewed here: either it
# writes through the seam, or it is shown to write a file other than the
# open project's.
_DICT_ALLOWED_SAVE_CALLERS = {
    "vaibify/gui/pipelineServer.py::_ftBuildHelpers.fnSave": (
        "the seam itself: dictCtx['save']"),
    "vaibify/gui/provenanceCommitter.py::"
    "_ffnBuildClosedProjectSave.fnSaveClosedProject": (
        "a run whose project the dashboard switched away from; the open "
        "project's provenance saves through dictCtx['save']"),
    "vaibify/gui/projectRename.py::fdictRenameProject": (
        "a listed project that is not the open one; renaming the open "
        "project returns earlier, through dictCtx['save']"),
}


def _flistCallersOfTheSave(sRelativePath):
    with open(os.path.join(_S_REPO_ROOT, sRelativePath)) as fileSource:
        nodeModule = ast.parse(fileSource.read())
    listCallers = []

    def fnVisit(node, listScope):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            listScope = listScope + [node.name]
        if isinstance(node, ast.Call):
            nodeTarget = node.func
            sName = getattr(nodeTarget, "attr", None) or getattr(
                nodeTarget, "id", None)
            if sName == "fnSaveWorkflowToContainer":
                listCallers.append(
                    sRelativePath + "::" + ".".join(listScope))
        for nodeChild in ast.iter_child_nodes(node):
            fnVisit(nodeChild, listScope)

    fnVisit(nodeModule, [])
    return listCallers


def test_every_caller_of_the_project_file_save_is_reviewed():
    """The only writers of a project file are the seam and closed saves."""
    setCallers = set()
    for sDirectory, _listDirs, listFiles in os.walk(
        os.path.join(_S_REPO_ROOT, "vaibify"),
    ):
        for sFile in listFiles:
            if not sFile.endswith(".py"):
                continue
            sRelative = os.path.relpath(
                os.path.join(sDirectory, sFile), _S_REPO_ROOT,
            ).replace(os.sep, "/")
            setCallers.update(_flistCallersOfTheSave(sRelative))
    setCallers.discard(
        "vaibify/gui/workflowManager.py::fnSaveWorkflowToContainer")
    assert setCallers == set(_DICT_ALLOWED_SAVE_CALLERS)


def test_renaming_the_open_project_goes_through_the_seam(
    clientHttp, containerDouble,
):
    """An unseen outside edit refuses the rename of the OPEN project.

    Only the seam compares the file with what the hub last read, so a
    rename that wrote the open project's file directly would erase the
    edit and leave the cache without it.
    """
    from vaibify.gui import projectRename
    dictCtx = _fdictRouteContext(clientHttp)
    baEdited = containerDouble.fnEditOutsideTheHub("edited")
    dictProject = {
        "sPath": _S_WORKFLOW_PATH, "sName": "demo",
        "sProjectRepoPath": _S_REPO_PATH,
    }
    with pytest.raises(routeContext.WorkflowSaveRefusedError):
        projectRename.fdictRenameProject(
            dictCtx, _S_CONTAINER_ID, dictProject, "renamed",
        )
    assert containerDouble.dictFiles[_S_WORKFLOW_PATH] == baEdited
