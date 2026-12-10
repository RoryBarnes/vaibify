"""Update vaibify tools refreshes vaibify's files and keeps the environment.

vaibify's own files sit in a tools tier above the environment a Level 3
envelope pins. Update vaibify tools restacks that tier, and the agents
the image already holds, on the environment the project runs -- never
rebuilding it -- so the pin keeps describing the environment and Level
3 stands. This file covers the restack's plan, the switch that follows
it (which must not write an environment build's host records), the CLI
verb and the dashboard route, the stale-tools notice that offers it,
and (``docker_live``) a real restack on a tiny environment.
"""

import json
import subprocess
import uuid

import pytest
from click.testing import CliRunner

from vaibify.cli import commandBuild, commandUpdateTools
from vaibify.docker import imageBuilder, vaibifyToolsTier
from vaibify.gui import agentClientFreshness
from vaibify.reproducibility import environmentSnapshot


S_NAME = "envalpha"
S_ENVIRONMENT = "sha256:" + "e" * 64
S_RUNNING = "sha256:" + "r" * 64


# ---------------------------------------------------------------------
# The restack's plan: tools plus the agents the image holds.
# ---------------------------------------------------------------------


def _fnLabelImages(monkeypatch, dictLabels):
    monkeypatch.setattr(
        environmentSnapshot, "_flistReadOverlaysLabel",
        lambda sImage: list(dictLabels.get(sImage, [])))


@pytest.mark.parametrize("listRunning, listChain", [
    (["jupyter", "claude"], ["tools", "claude"]),
    (["jupyter", "tools", "node", "gemini"], ["tools", "node", "gemini"]),
    (["jupyter"], ["tools"]),
])
def testTheChainIsToolsPlusTheAgentsTheImageHolds(
    monkeypatch, listRunning, listChain,
):
    _fnLabelImages(monkeypatch, {S_RUNNING: listRunning,
                                 S_ENVIRONMENT: ["jupyter"]})
    assert commandBuild.ftToolsUpdateChain(S_RUNNING, S_ENVIRONMENT) == (
        listChain, ["jupyter"])


def testAnImageThatCannotSayWhatItHoldsIsNotRestacked(monkeypatch):
    _fnLabelImages(monkeypatch, {})
    with pytest.raises(RuntimeError, match="no overlays label"):
        commandBuild.ftToolsUpdateChain(S_RUNNING, S_ENVIRONMENT)


def testAnAgentFreeImageIsItsOwnEnvironment(monkeypatch):
    _fnLabelImages(monkeypatch, {})
    assert commandBuild.ftToolsUpdateChain(S_ENVIRONMENT, S_ENVIRONMENT) == (
        ["tools"], [])


class _ConfigStub:
    sProjectName = S_NAME
    sBaseImage = "ubuntu:noble"
    sPythonVersion = "3.12"
    sPackageManager = "pip"

    class features:
        bLatex = False


def _flistStubTheSwitch(monkeypatch, bKeepsEnvironment):
    listCalls = []
    monkeypatch.setattr(commandBuild, "fbStagedImageKeepsTheEnvironment",
                        lambda sName: bKeepsEnvironment)
    monkeypatch.setattr(commandBuild, "_fnPromoteStagedTags",
                        lambda sName: listCalls.append("promote"))
    monkeypatch.setattr(commandBuild, "fnRecordBuildOnHost",
                        lambda config, sRepo: listCalls.append("records"))
    monkeypatch.setattr(commandBuild, "fnPruneDanglingImages",
                        lambda: listCalls.append("prune"))
    return listCalls


@pytest.mark.parametrize("bKeepsEnvironment, listExpected", [
    (True, ["promote", "prune"]),
    (False, ["promote", "records", "prune"]),
])
def testASwitchThatKeepsTheEnvironmentWritesNoBuildRecords(
    monkeypatch, tmp_path, bKeepsEnvironment, listExpected,
):
    """A tools update built no environment, so it has no build to record."""
    listCalls = _flistStubTheSwitch(monkeypatch, bKeepsEnvironment)
    commandBuild.fnSwitchToStagedImage(_ConfigStub(), str(tmp_path))
    assert listCalls == listExpected


@pytest.mark.falsification
def testARestackThatReachesTheEnvironmentIsUntaggedAndRefused(monkeypatch):
    """The staged image is untagged and nothing switches.

    Kills: accepting a restack whose layers overwrite the environment.
    """
    from vaibify.docker import disposableContainer
    from vaibify.reproducibility import agentLayerSeparation
    listRemoved = []
    monkeypatch.setattr(
        agentLayerSeparation, "fdictCheckAgentLayerSeparation",
        lambda sEnvironment, sAgents: {"listViolations": [
            {"sRule": "overwrites", "sPath": "/usr/bin/python3",
             "sDetail": "overwrites a file of the environment"}]})
    monkeypatch.setattr(disposableContainer, "fdockerCreateDisposableClient",
                        lambda: "client")
    monkeypatch.setattr(
        disposableContainer, "fnRemoveImageTag",
        lambda client, sName, sTag: listRemoved.append((sName, sTag)))
    with pytest.raises(RuntimeError, match="would change the environment"):
        commandBuild._fnRefuseARestackThatReachesTheEnvironment(
            S_NAME, S_ENVIRONMENT)
    assert listRemoved == [(S_NAME, imageBuilder.S_STAGED_FINAL_TAG)]


def testAnUndeterminedEnvironmentReadsAsANewOne(monkeypatch):
    def _fsUnreadable(sReference):
        raise RuntimeError("no such image")

    monkeypatch.setattr(imageBuilder, "fsReadImageId", _fsUnreadable)
    assert commandBuild.fbStagedImageKeepsTheEnvironment(S_NAME) is False


# ---------------------------------------------------------------------
# The CLI verb and the dashboard route.
# ---------------------------------------------------------------------


def _fnStubTheCli(monkeypatch, fnUpdate):
    monkeypatch.setattr(commandUpdateTools, "fconfigResolveProject",
                        lambda sName: _ConfigStub())
    monkeypatch.setattr(commandUpdateTools, "fsDockerDir", lambda: "/docker")
    monkeypatch.setattr(commandUpdateTools, "fsResolveProjectConfigPath",
                        lambda sName=None: "/projects/envalpha/vaibify.yml")
    monkeypatch.setattr(commandUpdateTools, "flistUpdateToolsStaged", fnUpdate)
    monkeypatch.setattr(commandUpdateTools, "fnSwitchToStagedImage",
                        lambda config, sDirectory: None)


def testTheCliUpdatesAndSaysTheEnvironmentIsKept(monkeypatch):
    listUpdated = []
    _fnStubTheCli(monkeypatch, lambda config, sDocker, sDirectory:
                  listUpdated.append(sDirectory))
    resultInvoke = CliRunner().invoke(
        commandUpdateTools.fnUpdateToolsCommand, [])
    assert resultInvoke.exit_code == 0, resultInvoke.output
    assert listUpdated == ["/projects/envalpha"]
    assert "the environment and its Level 3 pin are unchanged" in (
        resultInvoke.output)


def testTheCliExplainsAnEnvironmentItCannotVouchFor(monkeypatch):
    def _fnUnresolved(config, sDocker, sDirectory):
        raise environmentSnapshot.EnvironmentImageUnresolvedError(
            "the environment image is gone")

    _fnStubTheCli(monkeypatch, _fnUnresolved)
    resultInvoke = CliRunner().invoke(
        commandUpdateTools.fnUpdateToolsCommand, [])
    assert resultInvoke.exit_code == 1
    assert "Error: the environment image is gone" in resultInvoke.output
    assert "Traceback" not in resultInvoke.output


def testTheRouteRestacksThroughTheBuildWorker(monkeypatch, tmp_path):
    from fastapi import FastAPI
    from starlette.testclient import TestClient
    from vaibify.gui import buildRoutes
    from vaibify.gui.routes import rebuildRoutes
    (tmp_path / "vaibify.yml").write_text(f"projectName: {S_NAME}\n")
    monkeypatch.setattr(
        "vaibify.gui.registryRoutes._fdictRequireProject",
        lambda sName: {"sName": sName, "sContainerName": sName,
                       "sConfigPath": str(tmp_path / "vaibify.yml")})
    listUpdated = []
    monkeypatch.setattr(
        commandBuild, "flistUpdateToolsStaged",
        lambda config, sDocker, sDirectory: listUpdated.append(sDirectory)
        or [])
    buildRoutes._DICT_BUILD_PROGRESS.clear()
    app = FastAPI()
    rebuildRoutes.fnRegisterAll(app, {"require": lambda *t: None,
                                      "docker": None})
    response = TestClient(app).post(f"/api/containers/{S_NAME}/update-tools")
    assert response.status_code == 200, response.text
    assert listUpdated == [str(tmp_path)]
    assert buildRoutes._DICT_BUILD_PROGRESS[S_NAME]["sOutcome"] == "succeeded"
    buildRoutes._DICT_BUILD_PROGRESS.clear()


# ---------------------------------------------------------------------
# Test 20: the stale notice offers Update vaibify tools.
# ---------------------------------------------------------------------


class _ContainerStub:
    def __init__(self, dictLabels):
        self.attrs = {"Config": {"Labels": dictLabels}}


class _DockerStub:
    def __init__(self, dictLabels):
        self.dictLabels = dictLabels

    def fcontainerGetById(self, sContainerId):
        return _ContainerStub(self.dictLabels)


@pytest.fixture
def fnContextFor(monkeypatch):
    monkeypatch.setattr(agentClientFreshness, "_DICT_TOOLS_LABEL_BY_CONTAINER", {})
    monkeypatch.setattr(agentClientFreshness, "fsInstalledToolsFingerprint",
                        lambda: "1" * 64)
    monkeypatch.setattr(agentClientFreshness, "fsShippedClientDigest",
                        lambda: "d" * 64)
    return lambda dictLabels: {"docker": _DockerStub(dictLabels)}


def testAMismatchedToolsLabelProducesTheNewNotice(fnContextFor):
    dictCtx = fnContextFor({"vaibify-tools-sha256": "2" * 64})
    assert agentClientFreshness.fsStaleClientWarning(
        "d" * 64, dictCtx, "c1") == agentClientFreshness.S_STALE_CLIENT_WARNING
    assert "Update vaibify tools" in agentClientFreshness.S_STALE_CLIENT_WARNING
    assert agentClientFreshness.S_STALE_CLIENT_NOTICE == (
        "This container's vaibify tools are older than the installed "
        "vaibify. Update vaibify tools (Rebuild menu) to refresh them; your "
        "environment and Level 3 are kept.")


def testAMatchingToolsLabelIsCurrentWhateverTheClientSays(fnContextFor):
    dictCtx = fnContextFor({"vaibify-tools-sha256": "1" * 64})
    assert agentClientFreshness.fsStaleClientWarning(
        "", dictCtx, "c1") == ""


@pytest.mark.parametrize("sPresented, bStale", [("d" * 64, False), ("", True)])
def testAnImageWithNoLabelFallsBackToTheClientDigest(
    fnContextFor, sPresented, bStale,
):
    dictCtx = fnContextFor({})
    assert agentClientFreshness.fbContainerToolsAreStale(
        dictCtx, "c1", sPresented) is bStale


# ---------------------------------------------------------------------
# Test 19 (docker_live): a real restack on a tiny environment.
# ---------------------------------------------------------------------


S_LIVE_BASE = (
    "FROM alpine:3.20\n"
    "RUN adduser -D -u 1000 researcher && printf '#!/bin/sh\\nexec \"$@\"\\n'"
    " > /usr/local/bin/entrypoint.sh && chmod 0755 /usr/local/bin/entrypoint.sh\n"
    "ENV CONTAINER_USER=researcher\n"
    "USER researcher\n"
    'ENTRYPOINT ["/usr/local/bin/entrypoint.sh"]\n'
)
S_LIVE_TOOLS = (
    "ARG BASE_IMAGE\nFROM ${BASE_IMAGE}\nUSER root\n"
    "COPY vaibifyDo.py /usr/local/bin/vaibify-do\n"
    "USER ${CONTAINER_USER}\n"
)
DICT_LIVE_RESTACK = {"sBaseTag": "environment", "sTagPrefix": "",
                     "bStampPinnedBase": False, "bStampRecipe": True}


def _fdictLabelsOf(sReference):
    return json.loads(subprocess.run(
        ["docker", "image", "inspect", "--format", "{{json .Config.Labels}}",
         sReference], capture_output=True, text=True, check=True).stdout)


def _flistLayersOf(sReference):
    return json.loads(subprocess.run(
        ["docker", "image", "inspect", "--format", "{{json .RootFS.Layers}}",
         sReference], capture_output=True, text=True, check=True).stdout)


@pytest.mark.docker_live
def testUpdatingToolsKeepsTheEnvironmentLive(monkeypatch, tmp_path):
    from tests.testDockerConnectionLive import fnRequireDaemonReachable
    from vaibify.reproducibility.agentLayerSeparation import (
        fdictCheckAgentLayerSeparation,
    )
    fnRequireDaemonReachable()
    sProject = "envtools" + uuid.uuid4().hex[:10]
    (tmp_path / "Dockerfile").write_text(S_LIVE_BASE)
    (tmp_path / "Dockerfile.tools").write_text(S_LIVE_TOOLS)
    pathTool = tmp_path / "vaibifyDo.py"
    monkeypatch.setattr(vaibifyToolsTier, "flistToolsSourceFiles",
                        lambda: [("vaibifyDo.py", pathTool)])
    try:
        subprocess.run(["docker", "build", "-q", "-t", f"{sProject}:base",
                        str(tmp_path)], check=True, capture_output=True,
                       timeout=600)
        sEnvironmentId = imageBuilder.fsReadImageId(f"{sProject}:base")
        pathTool.write_text("print('first')\n")
        sFirst = imageBuilder.fsStackOverlaysOnObtainedBase(
            sProject, sEnvironmentId, ["tools"], str(tmp_path), "", [],
            dictRestack=DICT_LIVE_RESTACK)
        sFirstTools = _fdictLabelsOf(sFirst)["vaibify-tools-sha256"]
        pathTool.write_text("print('second')\n")
        sNext = imageBuilder.fsStackOverlaysOnObtainedBase(
            sProject, sEnvironmentId, ["tools"], str(tmp_path), "", [],
            dictRestack=dict(DICT_LIVE_RESTACK, sTagPrefix="next-"))
        dictLabels = _fdictLabelsOf(sNext)
        assert dictLabels["vaibify-tools-sha256"] != sFirstTools
        assert dictLabels["vaibify-environment-image-id"] == sEnvironmentId
        listEnvironmentLayers = _flistLayersOf(sEnvironmentId)
        assert _flistLayersOf(sNext)[:len(listEnvironmentLayers)] == (
            listEnvironmentLayers)
        sNextId = imageBuilder.fsReadImageId(sNext)
        assert environmentSnapshot.fsResolveEnvironmentImageId(sNextId) == (
            sEnvironmentId)
        assert fdictCheckAgentLayerSeparation(
            sEnvironmentId, sNextId)["listViolations"] == []
    finally:
        for sTag in ("base", "environment", "tools", "next-tools"):
            subprocess.run(["docker", "rmi", "-f", f"{sProject}:{sTag}"],
                           capture_output=True)
