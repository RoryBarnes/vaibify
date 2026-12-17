"""Adds made one after another all reach project.json, on a real container.

The reported loss: 24 ``add-input-data-file`` calls on one step, made one
after another, all returned ``bAdded: true``, and the saved file held 19.
The dashboard's poll had reloaded the file between a save and the next
fetch, and the next save erased the edit the reload missed
(``tests/testWorkflowCacheCoherence.py`` forces each interleaving with a
double). Only a real container gives the poll and the saves their real
latencies, so this drives the reported sequence as it happened: an agent
adds files one after another through the real route while a dashboard
polls through the real route, and the file is read back from the
container itself, not from the hub that wrote it.

The container's name, its id and the environment the agent's owner
record names are three different strings, so a route that passed one
where another belongs fails here rather than passing.

The poll is driven as fast as it answers rather than every five seconds,
so the overlap the bug needs happens many times in one run instead of by
chance. Skipped when no daemon answers, unless
``VAIBIFY_REQUIRE_DOCKER_DAEMON`` demands one.
"""

import io
import json
import secrets
import tarfile
import threading

import pytest
from fastapi.testclient import TestClient

from tests.liveContainerLabels import fdictLabels
from tests.testDockerConnectionLive import fnRequireDaemonReachable
from vaibify.gui import (
    actionCatalog, containerOwnership, pipelineServer, workflowManager,
    workflowReloadDetector,
)

pytestmark = pytest.mark.docker_live

S_IMAGE = "python:3.12-slim"
S_USER = "researcher"
S_ENVIRONMENT_NAME = "cache-coherence-environment"
S_AGENT_TOKEN = "cache-coherence-agent-token"
S_PROJECT_DIRECTORY = "/workspace/project"
S_WORKFLOW_PATH = S_PROJECT_DIRECTORY + "/.vaibify/workflows/demo.json"
I_ADD_COUNT = 30
I_MINIMUM_POLLS = 5
F_POLL_JOIN_SECONDS = 120.0


def _fbaWorkflowWithOneStep():
    dictWorkflow = {
        "sWorkflowName": "demo",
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
        }],
    }
    return json.dumps(dictWorkflow, indent=2).encode("utf-8")


def _fnPutFile(container, sPath, baContent):
    bufferTar = io.BytesIO()
    with tarfile.open(fileobj=bufferTar, mode="w") as fileTar:
        infoMember = tarfile.TarInfo(sPath.rsplit("/", 1)[1])
        infoMember.size = len(baContent)
        fileTar.addfile(infoMember, io.BytesIO(baContent))
    bufferTar.seek(0)
    assert container.put_archive(sPath.rsplit("/", 1)[0], bufferTar)


@pytest.fixture
def liveContainer():
    fnRequireDaemonReachable()
    import docker
    from vaibify.docker.dockerConnection import _fnEnsureDockerHost
    _fnEnsureDockerHost()
    clientDocker = docker.from_env()
    try:
        clientDocker.images.get(S_IMAGE)
    except docker.errors.ImageNotFound:
        clientDocker.images.pull(S_IMAGE)
    container = clientDocker.containers.run(
        S_IMAGE, ["sleep", "900"], detach=True,
        name="vaibify-cache-coherence-live-" + secrets.token_hex(6),
        labels=fdictLabels({"vaibify.test": "workflow-cache-live"}),
    )
    try:
        iExit, baOutput = container.exec_run(
            ["sh", "-c",
             f"useradd -m {S_USER} && "
             f"mkdir -p {S_PROJECT_DIRECTORY}/.vaibify/workflows"],
            user="root")
        assert iExit == 0, baOutput
        _fnPutFile(container, S_WORKFLOW_PATH, _fbaWorkflowWithOneStep())
        iExit, baOutput = container.exec_run(
            ["chown", "-R", f"{S_USER}:{S_USER}", "/workspace"], user="root")
        assert iExit == 0, baOutput
        yield container
    finally:
        container.remove(force=True)


def _fappWithTheProjectOpen(container):
    """Return a hub with the project open and the agent's owner record.

    The owner record is keyed by the environment name, the way a claim
    writes it, and names the container by its id; the project is opened
    the way connect opens it: loaded from the container, cached under
    the container id, and the hash of the bytes it read recorded as the
    hub's own.
    """
    app = pipelineServer.fappCreateApplication(
        sWorkspaceRoot="/workspace", sTerminalUserArg="testuser")
    app.state.dictContainerOwners[S_ENVIRONMENT_NAME] = (
        containerOwnership.OwnerRecord(
            sLeaseId="cache-coherence-lease", fileHandleLock=None,
            sAgentToken=S_AGENT_TOKEN, sContainerId=container.id))
    dictCtx = app.state.dictRouteContext
    dictWorkflow = workflowManager.fdictLoadWorkflowFromContainer(
        dictCtx["docker"], container.id, S_WORKFLOW_PATH)
    dictCtx["workflows"][container.id] = dictWorkflow
    dictCtx["paths"][container.id] = S_WORKFLOW_PATH
    workflowReloadDetector.fnRecordSelfWriteFingerprint(
        dictCtx, container.id, dictWorkflow["_sSourceFingerprint"])
    return app


def _fclientAsTheAgent(app):
    return TestClient(app, headers={
        actionCatalog.S_SESSION_HEADER_NAME: S_AGENT_TOKEN,
        "Host": "host.docker.internal:8050",
    })


def _fthreadPollUntilStopped(app, sContainerId, eventStop, listStatuses):
    """Poll file-status as fast as it answers, as a dashboard would."""
    clientPoll = _fclientAsTheAgent(app)
    sUrl = f"/api/pipeline/{sContainerId}/file-status"

    def fnPoll():
        while not eventStop.is_set():
            listStatuses.append(clientPoll.get(sUrl).status_code)

    threadPoll = threading.Thread(target=fnPoll, daemon=True)
    threadPoll.start()
    return threadPoll


def _flistDeclaredInputsInTheContainer(container):
    iExit, baOutput = container.exec_run(["cat", S_WORKFLOW_PATH])
    assert iExit == 0, baOutput
    return json.loads(baOutput)["listSteps"][0].get("saInputDataFiles", [])


def testEveryAddMadeWhileThePollRunsReachesTheFile(liveContainer):
    container = liveContainer
    assert len({container.name, container.id, S_ENVIRONMENT_NAME}) == 3
    app = _fappWithTheProjectOpen(container)
    clientAgent = _fclientAsTheAgent(app)
    listExpected = [f"data/file{iAdd:02d}.csv" for iAdd in range(I_ADD_COUNT)]
    listPollStatuses = []
    eventStop = threading.Event()
    threadPoll = _fthreadPollUntilStopped(
        app, container.id, eventStop, listPollStatuses)
    try:
        for sPath in listExpected:
            responseAdd = clientAgent.post(
                f"/api/steps/{container.id}/0/input-data",
                json={"sPath": sPath})
            assert responseAdd.status_code == 200, responseAdd.text
            assert responseAdd.json()["bAdded"] is True
    finally:
        eventStop.set()
        threadPoll.join(F_POLL_JOIN_SECONDS)
    assert len(listPollStatuses) >= I_MINIMUM_POLLS, (
        "the poll barely ran, so the adds were never exposed to it",
        listPollStatuses)
    assert set(listPollStatuses) == {200}, listPollStatuses
    assert _flistDeclaredInputsInTheContainer(container) == listExpected
