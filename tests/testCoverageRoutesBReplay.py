"""Coverage of the Replay-axis refusals and helpers in ``replayRoutes``.

The Replay axis records what governed AI-assisted work, so its
refusals must name their cause without echoing a host path, a capture
that fails after its requester left must be logged rather than lost,
and redaction may omit session-env values only when the file is absent.
Every other private-file read failure must stop capture before landing.
The container file surface is an in-memory double; host files
are real files under ``tmp_path`` with HOME pointed there.
"""

import asyncio
import json
import logging
import os
import posixpath
import stat
from collections import namedtuple

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient

from tests.carrierStandDown import fnStandCarrierDown
from vaibify.config import registryManager
from vaibify.docker.execLane import (
    S_EXEC_LANE_HUB_INTERNAL, S_EXEC_LANE_INTEGRITY_READ,
)
from vaibify.gui.actionCatalog import S_SESSION_ENV_PATH
from vaibify.gui.promptRecordManager import S_PROMPT_RECORD_SESSIONS_DIRECTORY
from vaibify.gui.routes import replayRoutes
from vaibify.host.hostConnection import HostConnection
from vaibify.reproducibility.repoFiles import HostRepoFiles


S_CONTAINER_ID = "d0cker1dreplay"
S_REPO_PATH = "/workspace/repositoryAlpha"
S_HUB_TOKEN = "hubTokenValue"
S_AGENT_TOKEN = "agentTokenValue"

StreamedResult = namedtuple("StreamedResult", ["iExitCode", "sStdout", "sStderr"])


class ContainerFilesDouble:
    """An in-memory container file surface with a scripted exec answer."""

    def __init__(self, tExecAnswer=None):
        self.dictFiles = {}
        self.dictReadErrors = {}
        self.setPrivateToContainerUser = set()
        self.listCommands = []
        self.listFileReads = []
        self.tExecAnswer = tExecAnswer or StreamedResult(0, "", "")

    def fbaFetchFile(self, sContainerId, sFilePath, sLane=None):
        self.listFileReads.append((sContainerId, sFilePath, sLane))
        if sFilePath not in self.dictFiles:
            raise FileNotFoundError(sFilePath)
        if sFilePath in self.dictReadErrors:
            raise self.dictReadErrors[sFilePath]
        if ((sFilePath == S_SESSION_ENV_PATH or sFilePath in self.setPrivateToContainerUser)
                and sLane != S_EXEC_LANE_HUB_INTERNAL):
            raise PermissionError("Private session file requires its owner")
        return self.dictFiles[sFilePath]

    def fnWriteFile(self, sContainerId, sFilePath, baContent):
        self.dictFiles[sFilePath] = baContent

    def ftRunInContainerStreamed(self, sContainerId, sCommand):
        self.listCommands.append(sCommand)
        return self.tExecAnswer


@pytest.fixture(autouse=True)
def fixtureIsolateRegistry(tmp_path, monkeypatch):
    sHome = str(tmp_path / "researcherHome")
    os.makedirs(sHome)
    sRegistryDirectory = os.path.join(sHome, ".vaibify")
    monkeypatch.setenv("HOME", sHome)
    monkeypatch.setattr(
        registryManager, "_S_REGISTRY_DIRECTORY", sRegistryDirectory,
    )
    monkeypatch.setattr(
        registryManager, "_S_REGISTRY_PATH",
        os.path.join(sRegistryDirectory, "registry.json"),
    )
    monkeypatch.setattr(
        registryManager, "_S_LOCK_PATH",
        os.path.join(sRegistryDirectory, "registry.lock"),
    )
    return sHome


@pytest.fixture
def fixtureCarrierStoodDown(monkeypatch):
    fnStandCarrierDown(monkeypatch, replayRoutes)


def ftBuildClient(dictWorkflow, connectionDocker=None):
    """Return ``(client, listSaves)`` over the Replay routes alone."""
    listSaves = []
    dictCtx = {
        "docker": connectionDocker or ContainerFilesDouble(),
        "workflows": {S_CONTAINER_ID: dictWorkflow},
        "require": lambda *aArgs: None,
        "save": lambda sId, dictWf: listSaves.append(sId),
        "sSessionToken": S_HUB_TOKEN,
    }
    app = FastAPI()
    replayRoutes.fnRegisterAll(app, dictCtx)
    return TestClient(app), listSaves


def fsUrl(sSuffix):
    return f"/api/workflow/{S_CONTAINER_ID}{sSuffix}"


def testANonObjectModelDeclarationIsRefused():
    with pytest.raises(HTTPException) as excInfo:
        replayRoutes._fdictValidateModelBody(["modelAlpha"])
    assert excInfo.value.status_code == 400
    assert excInfo.value.detail == "Model declaration must be an object."


def testANonObjectPersonalLayerDeclarationIsRefused():
    with pytest.raises(HTTPException) as excInfo:
        replayRoutes._fsValidatePersonalLayerStatus("declared-private")
    assert excInfo.value.status_code == 400
    assert "must be an object" in excInfo.value.detail


def testReadingTheContextOfAWorkflowWithoutARepoIsRefused():
    clientHttp, _ = ftBuildClient({"listSteps": []})
    responseHttp = clientHttp.get(fsUrl("/project-context"))
    assert responseHttp.status_code == 400
    assert responseHttp.json()["detail"] == (
        "This workflow has no project repository."
    )


def testAdoptingARootFileOtherThanTheTwoNamesIsRefused(
    fixtureCarrierStoodDown,
):
    connectionDocker = ContainerFilesDouble()
    connectionDocker.dictFiles[S_REPO_PATH + "/README.md"] = b"# readme\n"
    clientHttp, _ = ftBuildClient(
        {"sProjectRepoPath": S_REPO_PATH, "listSteps": []}, connectionDocker,
    )
    responseHttp = clientHttp.post(
        fsUrl("/project-context/import"),
        json={"bAdoptRepoRoot": True, "sRootBasename": "README.md"},
    )
    assert responseHttp.status_code == 400
    assert responseHttp.json()["detail"] == (
        "sRootBasename must be CLAUDE.md or AGENTS.md."
    )
    assert S_REPO_PATH + "/.vaibify/AGENTS.md" not in connectionDocker.dictFiles
    assert connectionDocker.listCommands == []


def testAFailedSymlinkReplacementIsSurfacedNotIgnored(
    fixtureCarrierStoodDown,
):
    connectionDocker = ContainerFilesDouble(
        StreamedResult(1, "", "ln: permission denied"),
    )
    connectionDocker.dictFiles[S_REPO_PATH + "/CLAUDE.md"] = b"# rules\n"
    clientHttp, _ = ftBuildClient(
        {"sProjectRepoPath": S_REPO_PATH, "listSteps": []}, connectionDocker,
    )
    responseHttp = clientHttp.post(
        fsUrl("/project-context/import"),
        json={"bAdoptRepoRoot": True, "sRootBasename": "CLAUDE.md"},
    )
    assert responseHttp.status_code == 500
    assert "symlink failed: ln: permission denied" in (
        responseHttp.json()["detail"]
    )
    assert connectionDocker.dictFiles[
        S_REPO_PATH + "/.vaibify/AGENTS.md"
    ] == b"# rules\n"
    assert len(connectionDocker.listCommands) == 1
    assert "ln -s" in connectionDocker.listCommands[0]


def testRedactionKeepsTheHubTokenWhenTheSessionEnvIsAbsent():
    connectionDocker = ContainerFilesDouble()
    listSecrets = replayRoutes._flistGatherSessionSecrets(
        {"sSessionToken": S_HUB_TOKEN, "docker": connectionDocker},
        S_CONTAINER_ID,
    )
    assert listSecrets == [S_HUB_TOKEN]
    assert connectionDocker.listFileReads == [
        (S_CONTAINER_ID, S_SESSION_ENV_PATH, S_EXEC_LANE_HUB_INTERNAL),
    ]


@pytest.mark.falsification
def testRedactionReadsEveryValueInTheSessionEnv():
    """Model an owner-only file independently of the secret gatherer.

    Kills: removing the private session-env read's explicit hub lane.
    This models the permission boundary; live Docker DAC is separate.
    """
    connectionDocker = ContainerFilesDouble()
    connectionDocker.dictFiles[S_SESSION_ENV_PATH] = (
        f"VAIBIFY_AGENT_TOKEN={S_AGENT_TOKEN}\nnot a pair\n".encode()
    )
    assert replayRoutes._flistGatherSessionSecrets(
        {"sSessionToken": "", "docker": connectionDocker}, S_CONTAINER_ID,
    ) == [S_AGENT_TOKEN]
    assert connectionDocker.listFileReads == [
        (S_CONTAINER_ID, S_SESSION_ENV_PATH, S_EXEC_LANE_HUB_INTERNAL),
    ]


@pytest.mark.parametrize("sLane", [None, S_EXEC_LANE_INTEGRITY_READ])
def testOrdinaryPrivateSessionFileReadRemainsRefused(sLane):
    connectionDocker = ContainerFilesDouble()
    connectionDocker.dictFiles[S_SESSION_ENV_PATH] = b"PUBLIC_VALUE=value\n"
    with pytest.raises(PermissionError, match="requires its owner"):
        connectionDocker.fbaFetchFile(
            S_CONTAINER_ID, S_SESSION_ENV_PATH, sLane=sLane,
        )


@pytest.mark.parametrize("errorRead", [
    PermissionError("session env unreadable"),
    OSError("session env read failed"),
    TypeError("session env reader contract failed"),
])
def testSessionEnvReadFailureRefusesSecretCollection(errorRead):
    connectionDocker = ContainerFilesDouble()
    connectionDocker.dictFiles[S_SESSION_ENV_PATH] = b"PUBLIC_VALUE=value\n"
    connectionDocker.dictReadErrors[S_SESSION_ENV_PATH] = errorRead
    with pytest.raises(type(errorRead), match=str(errorRead)):
        replayRoutes._flistGatherSessionSecrets(
            {"sSessionToken": S_HUB_TOKEN, "docker": connectionDocker},
            S_CONTAINER_ID,
        )


def testUnreadableSessionEnvStopsCaptureBeforeLanding(tmp_path, monkeypatch):
    from vaibify.gui import promptRecordManager, routeContext

    connectionDocker = ContainerFilesDouble()
    connectionDocker.dictFiles[S_SESSION_ENV_PATH] = b"PUBLIC_VALUE=value\n"
    connectionDocker.dictReadErrors[S_SESSION_ENV_PATH] = PermissionError(
        "session env unreadable",
    )
    listPhases = []
    pathUnexpectedRecord = tmp_path / "unexpectedCapture.json"

    async def fgenericRunPhase(sContainerId, requestHttp, sTarget, fnWorker):
        listPhases.append(sTarget)
        return fnWorker()

    def fdictLandUnexpectedRecord(*args):
        pathUnexpectedRecord.write_text("unexpected capture")
        return {}

    monkeypatch.setattr(
        routeContext, "ffilesForWorkflow",
        lambda *args: HostRepoFiles(str(tmp_path)),
    )
    monkeypatch.setattr(
        replayRoutes, "_fgenericRunCapturePhaseUnderTheDrain", fgenericRunPhase,
    )
    monkeypatch.setattr(
        promptRecordManager, "fdictListContainerTranscripts", lambda *args: {},
    )
    monkeypatch.setattr(
        promptRecordManager, "fdictSanitizeNewTranscriptLines", lambda *args: {},
    )
    monkeypatch.setattr(
        promptRecordManager, "fdictLandSanitizedSessions",
        fdictLandUnexpectedRecord,
    )
    with pytest.raises(PermissionError, match="session env unreadable"):
        asyncio.run(replayRoutes._fdictRunTheCapturePhases(
            {"sSessionToken": S_HUB_TOKEN, "docker": connectionDocker},
            S_CONTAINER_ID, {"sProjectRepoPath": str(tmp_path)}, None,
        ))
    assert listPhases == ["prompt-record-list"]
    assert not pathUnexpectedRecord.exists()


def testHostCaptureUsesOnlyHubTokenWithoutContainerEnvRead(tmp_path, monkeypatch):
    from vaibify.gui import promptRecordManager, routeContext

    sHostId = "hostReplayAlpha"
    registryManager.fnSaveRegistry({"listProjects": [{
        "sName": sHostId, "sDirectory": str(tmp_path),
        "sConfigPath": "", "sContainerName": "", "sMode": "host",
    }]})
    connectionHost = HostConnection(lambda sResourceId: str(tmp_path))
    listHostReads = []
    listPhases = []
    listSanitizerSecrets = []

    def fbaObserveHostRead(sContainerId, sFilePath, sLane=None):
        listHostReads.append((sContainerId, sFilePath, sLane))
        pytest.fail("Host capture attempted a container session-env read")

    async def fgenericRunPhase(sContainerId, requestHttp, sTarget, fnWorker):
        listPhases.append(sTarget)
        return fnWorker()

    def fdictObserveSanitization(
        connectionDocker, sContainerId, filesRepo, dictListing,
        sProjectRepoPath, listExactSecrets,
    ):
        listSanitizerSecrets.append(listExactSecrets)
        return {}

    monkeypatch.setattr(connectionHost, "fbaFetchFile", fbaObserveHostRead)
    monkeypatch.setattr(
        routeContext, "ffilesForWorkflow",
        lambda *args: HostRepoFiles(str(tmp_path)),
    )
    monkeypatch.setattr(
        replayRoutes, "_fgenericRunCapturePhaseUnderTheDrain", fgenericRunPhase,
    )
    monkeypatch.setattr(
        promptRecordManager, "fdictListContainerTranscripts", lambda *args: {},
    )
    monkeypatch.setattr(
        promptRecordManager, "fdictSanitizeNewTranscriptLines",
        fdictObserveSanitization,
    )
    monkeypatch.setattr(
        promptRecordManager, "fdictLandSanitizedSessions",
        lambda *args: {"iSessionCount": 0},
    )
    dictSummary = asyncio.run(replayRoutes._fdictRunTheCapturePhases(
        {"sSessionToken": S_HUB_TOKEN, "docker": connectionHost},
        sHostId, {"sProjectRepoPath": str(tmp_path)}, None,
    ))
    assert listHostReads == []
    assert listSanitizerSecrets == [[S_HUB_TOKEN]]
    assert listPhases == ["prompt-record-list", "prompt-record-capture"]
    assert dictSummary == {"iSessionCount": 0, "bPaused": False}


def testACaptureThatFailsAfterItsRequesterLeftIsLogged(caplog):
    dictRegistry = {}

    async def fnFailingCapture():
        raise RuntimeError("transcript listing failed")

    async def fnDriveTheCapture():
        taskCapture = asyncio.get_running_loop().create_task(
            fnFailingCapture(),
        )
        replayRoutes._fdictStartCapture(
            dictRegistry, "containerAlpha", taskCapture,
        )
        assert "containerAlpha" in dictRegistry
        await asyncio.wait({taskCapture})
        await asyncio.sleep(0)

    with caplog.at_level(logging.WARNING):
        asyncio.run(fnDriveTheCapture())
    assert dictRegistry == {}
    assert any(
        "Prompt Record capture for containerAlpha failed: "
        "transcript listing failed" in recordLog.getMessage()
        for recordLog in caplog.records
    )


def testApprovingAFirstCaptureRequiresTheRecordToBeOn(
    fixtureCarrierStoodDown,
):
    dictWorkflow = {"sProjectRepoPath": S_REPO_PATH, "listSteps": []}
    clientHttp, listSaves = ftBuildClient(dictWorkflow)
    responseHttp = clientHttp.post(
        fsUrl("/prompt-record/approve-first-capture"),
    )
    assert responseHttp.status_code == 409
    assert responseHttp.json()["detail"] == (
        "The Prompt Record is not enabled."
    )
    assert listSaves == []


def testTheReviewSampleIsTheHeadOfTheNewestSession(tmp_path):
    sRepo = str(tmp_path / "repositoryHost")
    sSessionDirectory = os.path.join(sRepo, S_PROMPT_RECORD_SESSIONS_DIRECTORY)
    os.makedirs(sSessionDirectory)
    with open(os.path.join(sSessionDirectory, "sessionNewest.jsonl"), "w") as fileHandle:
        fileHandle.write("\n".join(f"line {i}" for i in range(60)))
    filesRepo = HostRepoFiles(sRepo)
    assert replayRoutes._fsReviewSample(filesRepo, {}) == ""
    sSample = replayRoutes._fsReviewSample(filesRepo, {"listCaptures": [
        {"sSessionFileName": "sessionOlder.jsonl"},
        {"sSessionFileName": "sessionNewest.jsonl"},
    ]})
    assert sSample.split("\n") == [f"line {i}" for i in range(40)]
    assert replayRoutes._fsReviewSample(filesRepo, {"listCaptures": [
        {"sSessionFileName": "sessionMissing.jsonl"},
    ]}) == ""


def testEndingSupervisionOnHostRefusesAContainerProject(
    fixtureCarrierStoodDown,
):
    dictWorkflow = {"sProjectRepoPath": S_REPO_PATH, "listSteps": []}
    clientHttp, listSaves = ftBuildClient(dictWorkflow)
    responseHttp = clientHttp.post(fsUrl("/supervision/end-on-host"))
    assert responseHttp.status_code == 409
    assert "runs in a container" in responseHttp.json()["detail"]
    assert listSaves == []


def testEndingSupervisionOnHostRefusesWhenItIsNotOn(
    tmp_path, fixtureCarrierStoodDown,
):
    import json
    os.makedirs(registryManager._S_REGISTRY_DIRECTORY, exist_ok=True)
    with open(registryManager._S_REGISTRY_PATH, "w") as fileHandle:
        json.dump({"listProjects": [{
            "sName": S_CONTAINER_ID, "sDirectory": str(tmp_path),
            "sConfigPath": "", "sContainerName": "", "sMode": "host",
        }]}, fileHandle)
    dictWorkflow = {"sProjectRepoPath": str(tmp_path), "listSteps": []}
    clientHttp, listSaves = ftBuildClient(dictWorkflow)
    responseHttp = clientHttp.post(fsUrl("/supervision/end-on-host"))
    assert responseHttp.status_code == 409
    assert responseHttp.json()["detail"] == (
        "Supervised mode is not on for this workflow."
    )
    assert listSaves == []


def testHashingAPersonalLayerFileNeedsALabel(fixtureIsolateRegistry):
    sHostPath = os.path.join(fixtureIsolateRegistry, "personalNotes.md")
    with open(sHostPath, "w") as fileHandle:
        fileHandle.write("private instructions\n")
    clientHttp, _ = ftBuildClient({"sProjectRepoPath": S_REPO_PATH})
    responseHttp = clientHttp.post(
        fsUrl("/personal-layer/hash"),
        json={"sHostPath": sHostPath, "sLabel": "   "},
    )
    assert responseHttp.status_code == 400
    assert "non-empty sLabel" in responseHttp.json()["detail"]
    assert sHostPath not in responseHttp.text


def testHashingAPersonalLayerFileReturnsOnlyTheCommitment(
    fixtureIsolateRegistry,
):
    import hashlib
    sHostPath = os.path.join(fixtureIsolateRegistry, "personalNotes.md")
    baContent = b"private instructions\n"
    with open(sHostPath, "wb") as fileHandle:
        fileHandle.write(baContent)
    clientHttp, _ = ftBuildClient({"sProjectRepoPath": S_REPO_PATH})
    responseHttp = clientHttp.post(
        fsUrl("/personal-layer/hash"),
        json={"sHostPath": sHostPath, "sLabel": "globalRules"},
    )
    assert responseHttp.status_code == 200, responseHttp.text
    dictCommitment = responseHttp.json()["dictHashCommitment"]
    assert dictCommitment["sSha256"] == hashlib.sha256(baContent).hexdigest()
    assert dictCommitment["iByteCount"] == len(baContent)
    assert sHostPath not in responseHttp.text


@pytest.mark.skipif(
    hasattr(os, "geteuid") and os.geteuid() == 0,
    reason="root reads a mode-000 file, so the refusal cannot be provoked",
)
def testAnUnreadablePersonalLayerFileNeverEchoesItsPath(
    fixtureIsolateRegistry,
):
    sHostPath = os.path.join(fixtureIsolateRegistry, "lockedNotes.md")
    with open(sHostPath, "w") as fileHandle:
        fileHandle.write("private instructions\n")
    os.chmod(sHostPath, 0)
    try:
        clientHttp, _ = ftBuildClient({"sProjectRepoPath": S_REPO_PATH})
        responseHttp = clientHttp.post(
            fsUrl("/personal-layer/hash"),
            json={"sHostPath": sHostPath, "sLabel": "globalRules"},
        )
    finally:
        os.chmod(sHostPath, stat.S_IRUSR | stat.S_IWUSR)
    assert responseHttp.status_code == 400
    assert responseHttp.json()["detail"] == "Could not read the file."
    assert fixtureIsolateRegistry not in responseHttp.text


def testTheContextPathIsJoinedUnderTheRepository():
    assert replayRoutes._fsContextAbsolutePath(
        {"sProjectRepoPath": S_REPO_PATH},
    ) == posixpath.join(S_REPO_PATH, ".vaibify", "AGENTS.md")


def _fconnectionWithPrivateSessionEnv():
    """Return a container whose session env is the container user's, mode 600."""
    connectionDocker = ContainerFilesDouble()
    connectionDocker.dictFiles[S_SESSION_ENV_PATH] = (
        f"VAIBIFY_AGENT_TOKEN={S_AGENT_TOKEN}\nnot a pair\n".encode()
    )
    connectionDocker.setPrivateToContainerUser.add(S_SESSION_ENV_PATH)
    return connectionDocker


@pytest.mark.falsification
def testAnUnreadableSessionEnvEndsTheCaptureInsteadOfSkippingRedaction():
    """A session env that exists but cannot be read stops the capture.

    Kills: catching every failure, which let a capture go on redacting
    the hub token alone.
    """
    connectionDocker = _fconnectionWithPrivateSessionEnv()

    def fbaRefuseEveryRead(sContainerId, sFilePath, sLane=None):
        raise OSError(f"typed read timed out on {sFilePath}")

    connectionDocker.fbaFetchFile = fbaRefuseEveryRead
    with pytest.raises(OSError):
        replayRoutes._flistGatherSessionSecrets(
            {"sSessionToken": S_HUB_TOKEN, "docker": connectionDocker},
            S_CONTAINER_ID,
        )


@pytest.mark.falsification
def testAHostProjectRedactsTheHubTokenWithoutAContainerRead(
    fixtureIsolateRegistry,
):
    """A host project has no session env to read, so none is asked for.

    Kills: dropping the host branch, which sent the container path to
    the host leg, whose refusal now ends the capture.
    """
    sHostName = "hostRedactionProject"
    sRegistryDirectory = os.path.join(fixtureIsolateRegistry, ".vaibify")
    os.makedirs(sRegistryDirectory, exist_ok=True)
    with open(os.path.join(sRegistryDirectory, "registry.json"), "w") as fileOut:
        fileOut.write(json.dumps({"listProjects": [{
            "sName": sHostName, "sMode": "host",
            "sDirectory": os.path.join(fixtureIsolateRegistry, "hostProject"),
        }]}))
    connectionHost = ContainerFilesDouble()

    def fbaRefuseTheContainerPath(sContainerId, sFilePath, sLane=None):
        raise RuntimeError(f"{sFilePath} is outside the host project")

    connectionHost.fbaFetchFile = fbaRefuseTheContainerPath
    assert replayRoutes._flistGatherSessionSecrets(
        {"sSessionToken": S_HUB_TOKEN, "docker": connectionHost}, sHostName,
    ) == [S_HUB_TOKEN]
