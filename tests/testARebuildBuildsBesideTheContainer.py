"""A Rebuild builds beside the running container and switches on success.

A Rebuild used to stop and remove the container before it built, so a
failed build left the researcher with no container for as long as it
took to notice (over two hours on 2026-12-09). The build now writes
staged tags (``<name>:next-*``) under its own staging lock, leaving the
live tags, the container and the host's records alone; a separate
switch, refused while a run is live, makes the staged image the live
one. A memory check decides whether the build fits beside the
container or must stop it first.
"""

import json
import os

import pytest
from fastapi import FastAPI
from starlette.testclient import TestClient

from tests.lifecycleLockHolder import (
    fcontextHoldLifecycleLockInAnotherProcess,
)
from vaibify.cli import commandBuild
from vaibify.config import containerLock
from vaibify.docker import imageBuilder


S_NAME = "envalpha"
I_GIB = 2 ** 30


class _FeaturesStub:
    bLatex = False


class _ConfigStub:
    sProjectName = S_NAME
    sBaseImage = "ubuntu:noble"
    sPythonVersion = "3.12"
    sPackageManager = "pip"
    features = _FeaturesStub()


@pytest.fixture
def pathProject(tmp_path, monkeypatch):
    """A project directory, and the build-arg cache redirected beside it."""
    pathDirectory = tmp_path / S_NAME
    pathDirectory.mkdir()
    (pathDirectory / "vaibify.yml").write_text(f"projectName: {S_NAME}\n")
    monkeypatch.setattr(
        commandBuild, "_S_BUILD_HASH_DIRECTORY", str(tmp_path / "cache"))
    return pathDirectory


def _fnStubTheBuild(monkeypatch, fnDuringBuild, listPrefixes):
    """Replace the docker side of a build; ``fnDuringBuild`` runs inside it."""
    def _fnBuildImage(config, sStaged, bNoCache=False, sTagPrefix=""):
        listPrefixes.append(sTagPrefix)
        fnDuringBuild()

    monkeypatch.setattr(
        commandBuild, "_ffnImportBuildOrExit", lambda: _fnBuildImage)
    monkeypatch.setattr(
        commandBuild, "fsStageBuildContext", lambda config, sDir: "/stage")
    for sName in ("fnPrepareBuildContext", "fnDiscardBuildContext",
                  "fnWarnIfBaseImageFloating", "fnPruneOlderBuildContexts"):
        monkeypatch.setattr(commandBuild, sName, lambda *tArgs: None)
    monkeypatch.setattr(
        commandBuild, "_fbResolveNoCache", lambda config, bNoCache: False)
    monkeypatch.setattr(
        commandBuild, "_fsResolveBaseImageDigest",
        lambda config: "ubuntu@sha256:" + "e" * 64)
    monkeypatch.setattr(
        commandBuild, "flistWarnIfRebuildChangedEnvironment",
        lambda config, tPinned, sFinalTag="latest": [])


# ---------------------------------------------------------------------
# Test 9: a staged build leaves the live tags and the name's lock alone.
# ---------------------------------------------------------------------


@pytest.fixture
def clientHub(tmp_path, monkeypatch):
    """A hub serving one registered container project."""
    from vaibify.config import registryManager
    from vaibify.gui.registryRoutes import fnRegisterRegistryRoutes
    sRegistryDirectory = str(tmp_path / "registryHome")
    monkeypatch.setattr(
        registryManager, "_S_REGISTRY_DIRECTORY", sRegistryDirectory)
    monkeypatch.setattr(
        registryManager, "_S_REGISTRY_PATH",
        os.path.join(sRegistryDirectory, "registry.json"))
    monkeypatch.setattr(
        registryManager, "_S_LOCK_PATH",
        os.path.join(sRegistryDirectory, "registry.lock"))
    monkeypatch.setattr(
        "vaibify.gui.registryRoutes._fbDockerContainerExists",
        lambda sName: False)
    pathDirectory = tmp_path / "registered"
    pathDirectory.mkdir()
    (pathDirectory / "vaibify.yml").write_text(f"projectName: {S_NAME}\n")
    registryManager.fnAddProject(str(pathDirectory))
    app = FastAPI()
    app.state.dictContainerOwners = {}
    app.state.iHubPort = 8050
    fnRegisterRegistryRoutes(
        app, {"require": lambda *aArgs: None, "docker": None})
    return TestClient(app)


@pytest.mark.falsification
def testAStagedBuildLeavesTheLiveTagsAndTheClaimAlone(
    clientHub, pathProject, monkeypatch,
):
    """While it builds, the build writes only next-* and a claim is granted.

    Kills: taking the lifecycle lock for the staged build. The claim
    then answers 409, naming a build in progress.
    """
    dictDuring = {}
    listPrefixes = []

    def _fnClaimMidBuild():
        dictDuring["responseClaim"] = clientHub.post(
            f"/api/registry/{S_NAME}/claim")

    _fnStubTheBuild(monkeypatch, _fnClaimMidBuild, listPrefixes)
    commandBuild.flistBuildStagedFromConfig(
        _ConfigStub(), "/docker", False, str(pathProject))
    assert listPrefixes == [imageBuilder.S_STAGED_TAG_PREFIX]
    assert imageBuilder.fsFinalTag(listPrefixes[0]) == "next"
    assert dictDuring["responseClaim"].status_code == 200, (
        dictDuring["responseClaim"].text)


# ---------------------------------------------------------------------
# Test 10: a failed (or unswitched) staged build changes nothing.
# ---------------------------------------------------------------------


def _ftSnapshotHostRecords(pathProject):
    """Return the bytes of every host file a build may write."""
    sHash = commandBuild.fsBuildArgHashPathFor(S_NAME)
    sEnvelope = os.path.join(str(pathProject), ".vaibify", "environment.json")
    return tuple(
        open(sPath, "rb").read() if os.path.exists(sPath) else None
        for sPath in (sHash, sEnvelope))


@pytest.mark.falsification
@pytest.mark.parametrize("bBuildFails", [True, False])
def testAStagedBuildWritesNothingOnTheHostUntilTheSwitch(
    pathProject, monkeypatch, bBuildFails,
):
    """The build-arg hash and the base digest wait for the switch.

    Kills: writing the build-arg hash before the switch.
    """
    listTouched = []
    for sName in ("fnStopContainer", "fnRemoveStopped"):
        monkeypatch.setattr(
            "vaibify.docker.containerManager." + sName,
            lambda *tArgs: listTouched.append(sName))

    def _fnMaybeFail():
        if bBuildFails:
            raise RuntimeError("Docker command failed (exit 1)")

    _fnStubTheBuild(monkeypatch, _fnMaybeFail, [])
    tBefore = _ftSnapshotHostRecords(pathProject)
    try:
        commandBuild.flistBuildStagedFromConfig(
            _ConfigStub(), "/docker", False, str(pathProject))
    except RuntimeError:
        assert bBuildFails
    assert _ftSnapshotHostRecords(pathProject) == tBefore
    assert listTouched == []


def testTheSwitchWritesTheHostRecordsAndMovesLatestLast(
    pathProject, monkeypatch,
):
    listCalls = []
    monkeypatch.setattr(
        imageBuilder, "flistProjectImageReferences",
        lambda sName: [f"{sName}:latest", f"{sName}:next-base",
                       f"{sName}:next-claude", f"{sName}:next"])
    monkeypatch.setattr(
        "vaibify.docker.disposableContainer.fdockerCreateDisposableClient",
        lambda: object())
    monkeypatch.setattr(
        "vaibify.docker.disposableContainer.fdictInspectImage",
        lambda client, sReference: {"sId": "sha256:" + sReference[-4:]})
    monkeypatch.setattr(
        "vaibify.docker.disposableContainer.fnTagImage",
        lambda client, sId, sRepository, sTag: listCalls.append(("tag", sTag)))
    monkeypatch.setattr(
        "vaibify.docker.disposableContainer.fnRemoveImageTag",
        lambda client, sRepository, sTag: listCalls.append(("untag", sTag)))
    monkeypatch.setattr(
        commandBuild, "_fsResolveBaseImageDigest",
        lambda config: "ubuntu@sha256:" + "e" * 64)
    monkeypatch.setattr(commandBuild, "fnPruneDanglingImages", lambda: None)
    monkeypatch.setattr(commandBuild, "fbStagedImageKeepsTheEnvironment",
                        lambda sName: False)
    commandBuild.fnSwitchToStagedImage(_ConfigStub(), str(pathProject))
    assert listCalls == [
        ("tag", "base"), ("untag", "next-base"),
        ("tag", "claude"), ("untag", "next-claude"),
        ("tag", "latest"), ("untag", "next"),
    ]
    sHash, sEnvelope = _ftSnapshotHostRecords(pathProject)
    assert sHash.strip() == commandBuild.fsBuildArgHash(_ConfigStub()).encode()
    assert json.loads(sEnvelope)["sBaseImageDigest"] == (
        "ubuntu@sha256:" + "e" * 64)


# ---------------------------------------------------------------------
# The staging lock refuses what rewrites the name, and only that.
# ---------------------------------------------------------------------


@pytest.mark.parametrize("sOperation", ["renamed", "deleted", "switched"])
def testANameRewritingOperationIsRefusedDuringAStagedBuild(sOperation):
    with containerLock.fcontextHoldStagingLock(S_NAME):
        with pytest.raises(containerLock.StagedBuildInProgressError) as error:
            containerLock.ffileTakeLifecycleLock(S_NAME, sOperation)
    assert str(error.value) == f"A rebuild of '{S_NAME}' is in progress."


@pytest.mark.parametrize("sOperation", ["started", "stopped", "checked"])
def testStartStopAndClaimRunBesideAStagedBuild(sOperation):
    with containerLock.fcontextHoldStagingLock(S_NAME):
        containerLock.fnReleaseLifecycleLock(
            containerLock.ffileTakeLifecycleLock(S_NAME, sOperation))


def testAStagedBuildIsRefusedWhileAnOperationHoldsTheName():
    with fcontextHoldLifecycleLockInAnotherProcess(S_NAME, "renamed"):
        with pytest.raises(containerLock.LifecycleLockedError):
            containerLock.ffileTakeStagingLock(S_NAME)
    assert not containerLock.fbStagingLockHeld(S_NAME)


# ---------------------------------------------------------------------
# Test 11: the switch waits for a live run, and names it.
# ---------------------------------------------------------------------


class _LiveRun:
    sWorkflowName = "Primary analysis"

    def done(self):
        return False


class _DockerStub:
    def flistGetRunningContainers(self):
        return [{"sName": S_NAME, "sContainerId": "c0ffee" * 10}]


@pytest.fixture
def dictSwitchHub(monkeypatch, tmp_path):
    """A hub with the rebuild routes; the switch itself is recorded."""
    from vaibify.gui import buildRoutes
    from vaibify.gui.routes import rebuildRoutes
    (tmp_path / "vaibify.yml").write_text(f"projectName: {S_NAME}\n")
    dictProject = {"sName": S_NAME, "sContainerName": S_NAME,
                   "sConfigPath": str(tmp_path / "vaibify.yml")}
    monkeypatch.setattr(
        "vaibify.gui.registryRoutes._fdictRequireProject",
        lambda sName: dictProject)
    monkeypatch.setattr(
        imageBuilder, "fsReadStagedImageCreatedIso",
        lambda sName: "2026-12-09T18:00:00Z")
    listSwitched = []
    monkeypatch.setattr(rebuildRoutes, "_fnSwitch", listSwitched.append)
    dictCtx = {"require": lambda *tArgs: None, "docker": _DockerStub(),
               "pipelineTasks": {}}
    app = FastAPI()
    buildRoutes.fnRegisterAll(app, dictCtx)
    buildRoutes._DICT_BUILD_PROGRESS.clear()
    return {"client": TestClient(app), "dictCtx": dictCtx,
            "listSwitched": listSwitched}


def _fresponseSwitch(dictSwitchHub):
    return dictSwitchHub["client"].post(
        f"/api/containers/{S_NAME}/switch-to-rebuilt-image")


@pytest.mark.falsification
def testTheSwitchRefusesWhileARunIsLiveAndNamesIt(dictSwitchHub):
    """Kills: removing the live-run check from the switch route."""
    dictSwitchHub["dictCtx"]["pipelineTasks"] = {
        "c0ffee" * 10: {"/workspace/envalpha": _LiveRun()}}
    response = _fresponseSwitch(dictSwitchHub)
    assert response.status_code == 409
    assert response.json()["detail"]["sRefusal"] == "run-in-progress"
    assert "Primary analysis" in response.json()["detail"]["sMessage"]
    assert dictSwitchHub["listSwitched"] == []


@pytest.mark.falsification
def testTheSwitchRefusesWhileAnotherOperationHoldsTheName(
    dictSwitchHub, monkeypatch,
):
    """A rename holding the name is a refusal the page can say, not a crash.

    Kills: the switch letting a held lifecycle lock escape as an error.
    """
    from vaibify.config.containerLock import LifecycleLockedError
    from vaibify.gui.routes import rebuildRoutes

    def _fnHeld(dictProject):
        raise LifecycleLockedError(S_NAME, "renamed", 4242)

    monkeypatch.setattr(rebuildRoutes, "_fnSwitch", _fnHeld)
    response = _fresponseSwitch(dictSwitchHub)
    assert response.status_code == 409, response.text
    assert response.json()["detail"]["sRefusal"] == "lifecycle-locked"


def testTheSwitchAsksForAStopWhileTheContainerExists(
    dictSwitchHub, monkeypatch,
):
    monkeypatch.setattr(
        "vaibify.docker.containerManager.fdictGetContainerStatus",
        lambda sName: {"bExists": True, "bRunning": True,
                       "sStatus": "running"})
    response = _fresponseSwitch(dictSwitchHub)
    assert response.status_code == 409
    assert response.json()["detail"]["sAction"] == "stop-first"
    assert dictSwitchHub["listSwitched"] == []


def testTheSwitchNeedsARebuiltImage(dictSwitchHub, monkeypatch):
    monkeypatch.setattr(
        imageBuilder, "fsReadStagedImageCreatedIso", lambda sName: "")
    response = _fresponseSwitch(dictSwitchHub)
    assert response.status_code == 409
    assert response.json()["detail"]["sRefusal"] == "no-rebuilt-image"


def testTheSwitchRunsOnceTheContainerIsGone(dictSwitchHub):
    response = _fresponseSwitch(dictSwitchHub)
    assert response.status_code == 200, response.text
    assert response.json() == {"bSwitched": True}
    assert [dictProject["sName"] for dictProject in
            dictSwitchHub["listSwitched"]] == [S_NAME]


# ---------------------------------------------------------------------
# Test 12: the memory check chooses the order.
# ---------------------------------------------------------------------


@pytest.mark.falsification
def testTheMemoryCheckChoosesTheOrder():
    """8 GiB with a 6 GiB cap stops first; 16 GiB builds beside.

    Kills: comparing the daemon's total alone.
    """
    dictSmall = commandBuild.fdictDecideBuildBeside(
        8 * I_GIB, 6 * I_GIB, commandBuild.S_RESERVE_CAP)
    dictLarge = commandBuild.fdictDecideBuildBeside(
        16 * I_GIB, 6 * I_GIB, commandBuild.S_RESERVE_CAP)
    assert (dictSmall["bBeside"], dictLarge["bBeside"]) == (False, True)


def testAnUnmeasuredFigureDecidesNothing():
    assert commandBuild.fdictDecideBuildBeside(
        -1, 6 * I_GIB, commandBuild.S_RESERVE_CAP)["bBeside"] is None
    assert commandBuild.fdictDecideBuildBeside(
        16 * I_GIB, None, commandBuild.S_RESERVE_UNKNOWN)["bBeside"] is None


def testAStoppedContainerNeedsNothingStopped():
    assert commandBuild.fdictDecideBuildBeside(
        2 * I_GIB, 0, commandBuild.S_RESERVE_NOT_RUNNING)["bBeside"] is True


@pytest.mark.falsification
@pytest.mark.parametrize("sLiveId, bExpected", [
    ("a" * 64, True), ("b" * 64, None), ("", None),
])
def testOnlyThisContainersOwnReadingDecidesTheRebuild(
    monkeypatch, sLiveId, bExpected,
):
    """Kills: using the last reading taken under the container's name."""
    from datetime import datetime, timezone
    from types import SimpleNamespace
    from vaibify.docker import containerManager
    from vaibify.gui import containerMemoryWatch
    from vaibify.gui.routes import rebuildRoutes
    monkeypatch.setattr(
        containerManager, "fdictGetContainerStatus",
        lambda sName: {"bExists": True, "bRunning": True})
    monkeypatch.setattr(
        containerManager, "fjsonInspectContainer",
        lambda sName: {"Id": sLiveId, "HostConfig": {"Memory": 0}})
    monkeypatch.setattr(
        commandBuild, "_fiDockerVmMemoryBytes", lambda: 16 * I_GIB)
    monkeypatch.setattr(
        "vaibify.docker.dockerContext.fdictClassifyDockerRuntime",
        lambda: {"sRuntime": "docker-desktop"})
    appState = SimpleNamespace(dictContainerMemory={S_NAME: {"dictCurrent": {
        "sState": containerMemoryWatch.S_STATE_MEASURED,
        "sSampledIso": datetime.now(timezone.utc).isoformat(),
        "sContainerId": "a" * 64, "iWorkingSetBytes": 2 * I_GIB}}})
    dictDecision = rebuildRoutes.fdictAssessBuildBesideForHub(
        appState, {"sContainerName": S_NAME})
    assert dictDecision["bBeside"] is bExpected
    if bExpected is None:
        assert "could not tell how much memory" in dictDecision["sMessage"]


def testTheStopFirstMessageNamesTheFiguresAndTheColimaRemedy(monkeypatch):
    dictRuntime = {"sRuntime": "colima", "sColimaProfile": "default"}
    monkeypatch.setattr(
        "vaibify.docker.dockerContext.fdictClassifyDockerRuntime",
        lambda: dictRuntime)
    monkeypatch.setattr(commandBuild, "_fiDockerVmMemoryBytes", lambda: 8 * I_GIB)
    monkeypatch.setattr(
        commandBuild, "_ftReadContainerMemoryReserve",
        lambda sName, iSampled: (6 * I_GIB, commandBuild.S_RESERVE_CAP))
    dictDecision = commandBuild.fdictAssessBuildBesideContainer(S_NAME)
    assert dictDecision["bBeside"] is False
    assert dictDecision["sMessage"] == (
        "Colima has 8.0 GB. Your running container may use up to 6.0 GB, and "
        "a build needs about 4.0 GB. vaibify will stop the container before "
        "building. If the build fails, you'll need to start the container "
        "again.")
    assert dictDecision["sCommand"] == (
        "colima stop && colima start --memory 11")


# ---------------------------------------------------------------------
# The second confirmation's content: Level 1 and the pin, nothing more.
# ---------------------------------------------------------------------


def _fnStubTheProjectsInTheContainer(monkeypatch, listProjects):
    """Discovery finds ``listProjects``: (name, reached L1, pinned) each."""
    from vaibify.gui.routes import rebuildRoutes
    dictByPath = {f"/workspace/{sName}/.vaibify/projects/p.json": (
        sName, bLevel, bPinned) for sName, bLevel, bPinned in listProjects}
    monkeypatch.setattr(
        rebuildRoutes, "_flistWorkflowsInContainer",
        lambda dictCtx, sId: [
            {"sPath": sPath, "sName": tFacts[0],
             "sProjectRepoPath": f"/workspace/{tFacts[0]}"}
            for sPath, tFacts in dictByPath.items()])
    monkeypatch.setattr(
        "vaibify.gui.workflowManager.fdictLoadWorkflowFromContainer",
        lambda connection, sId, sPath: {"sPath": sPath})
    monkeypatch.setattr(
        "vaibify.reproducibility.levelGates.fiComputeProofLevelUpToOne",
        lambda dictWorkflow, filesRepo: int(dictByPath[dictWorkflow["sPath"]][1]))
    monkeypatch.setattr(
        "vaibify.gui.agentClientFreshness.fbContainerToolsAreStale",
        lambda dictCtx, sId, sDigest: False)
    monkeypatch.setattr(
        "vaibify.reproducibility.environmentSnapshot.fbEnvironmentDigestPinned",
        lambda filesRepo: next(
            tFacts[2] for tFacts in dictByPath.values()
            if filesRepo.sRootPath.endswith(tFacts[0])))


def testTheConsequencesNameEachProjectsLevelOneAndPin(monkeypatch):
    from vaibify.gui.routes import rebuildRoutes
    _fnStubTheProjectsInTheContainer(monkeypatch, [
        ("Primary analysis", True, True), ("Side study", False, False)])
    dictAnswer = rebuildRoutes.fdictDescribeRebuildConsequences(
        {"docker": _DockerStub()}, {"sName": S_NAME, "sContainerName": S_NAME})
    assert dictAnswer["bProjectsListed"] is True
    assert dictAnswer["listSentences"] == [
        "Primary analysis has reached Level 1. "
        + rebuildRoutes.S_PIN_CONSEQUENCE,
        "Side study has not reached Level 1.",
    ]


def testNothingAtLevelOneSaysNothingVerifiedDependsOnIt(monkeypatch):
    from vaibify.gui.routes import rebuildRoutes
    _fnStubTheProjectsInTheContainer(monkeypatch, [("Side study", False, False)])
    dictAnswer = rebuildRoutes.fdictDescribeRebuildConsequences(
        {"docker": _DockerStub()}, {"sName": S_NAME, "sContainerName": S_NAME})
    assert dictAnswer["listSentences"][-1] == rebuildRoutes.S_NOTHING_VERIFIED


def testAStoppedContainerSaysItsProjectsCannotBeListed(monkeypatch, tmp_path):
    from vaibify.gui.routes import rebuildRoutes
    (tmp_path / ".vaibify").mkdir()
    (tmp_path / ".vaibify" / "environment.json").write_text(json.dumps(
        {"dictContainer": {"sImageDigest": "sha256:" + "a" * 64}}))
    dictAnswer = rebuildRoutes.fdictDescribeRebuildConsequences(
        {"docker": None},
        {"sName": S_NAME, "sContainerName": S_NAME,
         "sDirectory": str(tmp_path)})
    assert dictAnswer["bProjectsListed"] is False
    assert "cannot be listed" in dictAnswer["listSentences"][0]
    assert dictAnswer["listSentences"][1] == (
        f"{S_NAME}: " + rebuildRoutes.S_PIN_CONSEQUENCE)
    assert all("Level 1" not in sSentence
               for sSentence in dictAnswer["listSentences"])


def testStaleToolsOfferUpdateVaibifyToolsInstead(monkeypatch):
    from vaibify.gui.routes import rebuildRoutes
    _fnStubTheProjectsInTheContainer(monkeypatch, [("Side study", True, True)])
    monkeypatch.setattr(
        "vaibify.gui.agentClientFreshness.fbContainerToolsAreStale",
        lambda dictCtx, sId, sDigest: True)
    dictAnswer = rebuildRoutes.fdictDescribeRebuildConsequences(
        {"docker": _DockerStub()}, {"sName": S_NAME, "sContainerName": S_NAME})
    assert dictAnswer["listSentences"][-1] == (
        "If you only need vaibify's updated tools, Update vaibify tools "
        "keeps your environment and Level 3.")
