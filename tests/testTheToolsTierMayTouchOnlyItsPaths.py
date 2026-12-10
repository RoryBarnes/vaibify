"""The tools tier may overwrite vaibify's own files, and nothing else may.

vaibify's own files moved out of the pinned environment into a tools
stage directly above it (2026-12-09), so updating vaibify never moves
the environment a Level 3 envelope pins. An environment built before
the move holds old copies of every tool, and a newer one holds a stub
startup script, so the layer-separation rules -- which refuse any
layer above the environment that overwrites one of its files -- grant
the tools stage one closed exception: exactly the paths in
``T_VAIBIFY_TOOL_PATHS``. These tests hold that exception closed: any
other path the tools stage touches, and any tool path an agent stage
touches, is still a violation.

The layers are synthetic, built the way ``fdictReadLayerEntries``
describes a real layer, so each rule is driven without a daemon.
"""

import json
import os
import re
import stat
import subprocess
import uuid

import pytest

from vaibify.cli import commandBuild
from vaibify.docker import imageBuilder, vaibifyToolsTier
from vaibify.reproducibility import agentLayerSeparation
from vaibify.resources import fpathContainerImageRoot


def _fdictFile(iUid=0):
    return {"sKind": "file", "iMode": 0o755, "iUid": iUid, "iGid": iUid}


def _fdictDirectory():
    return {"sKind": "directory", "iMode": 0o755, "iUid": 0, "iGid": 0}


# An environment built before the tools tier: old copies of the tools.
DICT_OLD_ENVIRONMENT = {
    "/usr": _fdictDirectory(), "/usr/bin": _fdictDirectory(),
    "/usr/bin/python3": _fdictFile(),
    "/usr/local/bin": _fdictDirectory(),
    "/usr/local/bin/entrypoint.sh": _fdictFile(),
    "/usr/local/bin/vaibify-do": _fdictFile(),
    "/usr/share/vaibify": _fdictDirectory(),
    "/usr/share/vaibify/skills": _fdictDirectory(),
    "/usr/share/vaibify/skills/vaibify-do/SKILL.md": _fdictFile(),
    "/usr/share/vaibify/zenodoClient.py": _fdictFile(),
    "/home/researcher/checkIsolation.sh": _fdictFile(1000),
}
DICT_CONFIG = {"Env": ["PATH=/usr/local/bin:/usr/bin"],
               "Entrypoint": ["/usr/local/bin/entrypoint.sh"],
               "Cmd": ["/bin/bash"], "User": "researcher",
               "WorkingDir": "/workspace"}
DICT_TOOLS_LAYER = {
    "/usr/local/bin": _fdictDirectory(),
    "/usr/local/bin/entrypoint.sh": _fdictFile(),
    "/usr/local/bin/vaibify-do": _fdictFile(),
    "/usr/share/vaibify/skills/vaibify-do/SKILL.md": _fdictFile(),
    "/usr/share/vaibify/skills/newSkill/SKILL.md": _fdictFile(),
    "/usr/share/vaibify/docs/proofLadder.md": _fdictFile(),
    "/usr/share/vaibify/zenodoClient.py": _fdictFile(),
    "/home/researcher/checkIsolation.sh": _fdictFile(1000),
}


def _flistViolations(listAgentLayers, iToolsLayers):
    return agentLayerSeparation.flistFindSeparationViolations(
        [DICT_OLD_ENVIRONMENT], listAgentLayers, DICT_CONFIG, DICT_CONFIG,
        iToolsLayers)


def testTheToolsStageMayReplaceOldToolCopies():
    assert _flistViolations([DICT_TOOLS_LAYER], 1) == []


def testTheToolsStageMayNotTouchAnythingElse():
    dictLayer = dict(DICT_TOOLS_LAYER, **{"/usr/bin/python3": _fdictFile()})
    assert [(d["sRule"], d["sPath"]) for d in _flistViolations(
        [dictLayer], 1)] == [("overwrites", "/usr/bin/python3")]


@pytest.mark.falsification
def testAnAgentStageMayNotOverwriteAToolPath():
    """The exception is the tools stage's alone.

    Kills: widening the tools exception to every stage above the
    environment.
    """
    dictAgent = {"/usr/local/bin/vaibify-do": _fdictFile()}
    assert [(d["sRule"], d["sPath"]) for d in _flistViolations(
        [DICT_TOOLS_LAYER, dictAgent], 1)] == [
        ("overwrites", "/usr/local/bin/vaibify-do")]


def testWithoutATierEveryToolOverwriteIsAViolation():
    """An image with no tools stage keeps the five rules unchanged."""
    listViolations = _flistViolations([DICT_TOOLS_LAYER], 0)
    assert {d["sPath"] for d in listViolations} >= {
        "/usr/local/bin/entrypoint.sh", "/usr/local/bin/vaibify-do"}


@pytest.mark.parametrize("sPath, bTool", [
    ("/usr/local/bin/vaibify-do", True),
    ("/home/someone/checkIsolation.sh", True),
    ("/home/a/b/checkIsolation.sh", False),
    ("/usr/share/vaibify/docs", True),
    ("/usr/share/vaibify/docs/forAgents.md", True),
    ("/usr/share/vaibify/docsOther/x", False),
    ("/usr/share/vaibify/container.conf", False),
    ("/etc/vaibify/container.conf", False),
    ("/usr/local/bin/python3", False),
])
def testTheToolPathsAreExactlyTheList(sPath, bTool):
    assert agentLayerSeparation.fbIsVaibifyToolPath(sPath) is bTool


# ---------------------------------------------------------------------
# The Dockerfiles agree with the list, and the environment keeps its
# settings and a stub.
# ---------------------------------------------------------------------


def _fsReadImageFile(sName):
    return (fpathContainerImageRoot() / sName).read_text(encoding="utf-8")


def testEveryPathTheToolsStageCopiesIsOnTheList():
    sTools = _fsReadImageFile("Dockerfile.tools")
    listDestinations = [
        matchCopy.group(1).replace("${CONTAINER_USER}", "researcher")
        for matchCopy in re.finditer(r"^COPY \S+ (\S+)$", sTools, re.M)]
    assert len(listDestinations) == 9
    assert all(agentLayerSeparation.fbIsVaibifyToolPath(s)
               for s in listDestinations), listDestinations


def testTheToolsStageIsCopyAndNothingElse():
    """Rule 5 by construction: no image setting, no user, no shell, no RUN.

    An author's pinned image need not name its user in CONTAINER_USER;
    a stage that switched to root and back by that variable changed the
    image's user (met in CI on 2026-12-10), and a RUN needs a shell an
    obtained image may not have.
    """
    sTools = _fsReadImageFile("Dockerfile.tools")
    listInstructions = re.findall(r"^([A-Z]+)\b", sTools, re.M)
    assert set(listInstructions) == {"ARG", "FROM", "COPY"}, listInstructions


def testTheStagedContextMarksTheToolsExecutable(monkeypatch, tmp_path):
    """COPY keeps a file's mode, and the package ships these without +x."""
    monkeypatch.setattr(commandBuild, "_S_BUILD_STAGING_DIRECTORY",
                        str(tmp_path / "build"))

    class _Config:
        sProjectName = "envtools"

    sStaged = commandBuild.fsStageBuildContext(
        _Config(), str(fpathContainerImageRoot()))
    for sName in vaibifyToolsTier.T_EXECUTABLE_TOOL_FILES:
        iMode = stat.S_IMODE(os.stat(os.path.join(sStaged, sName)).st_mode)
        assert iMode == 0o755, (sName, oct(iMode))


def testTheEnvironmentKeepsItsEntrypointWithAStub():
    sBase = _fsReadImageFile("Dockerfile")
    assert 'ENTRYPOINT ["/usr/local/bin/entrypoint.sh"]' in sBase
    assert "printf '#!/bin/sh\\nexec \"$@\"\\n' > /usr/local/bin/entrypoint.sh" in (
        sBase)
    assert "COPY entrypoint.sh" not in sBase
    assert "COPY vaibifyDo.py" not in sBase
    assert "COPY container.conf /etc/vaibify/container.conf" in sBase


# ---------------------------------------------------------------------
# The chain, its labels, and how many layers are the tools stage's.
# ---------------------------------------------------------------------


def testToolsIsNoPartOfTheEnvironmentAndIsAlwaysBuilt():
    class _Features:
        pass

    class _Config:
        features = _Features()

    assert not imageBuilder.fbOverlayBelongsToEnvironment("tools")
    assert imageBuilder.flistBuildChainOverlays(_Config()) == ["tools"]
    assert imageBuilder.flistDetermineOverlays(_Config()) == []


def testTheToolsStageCarriesItsFingerprintAndAnEmptyToolsId(monkeypatch):
    monkeypatch.setattr(
        vaibifyToolsTier, "fsComputeVaibifyToolsFingerprint", lambda: "f" * 64)
    assert imageBuilder.flistToolsLabelArguments("tools", "") == [
        "--label", "vaibify-tools-sha256=" + "f" * 64,
        "--label", "vaibify-tools-image-id="]
    assert imageBuilder.flistToolsLabelArguments("claude", "sha256:t") == [
        "--label", "vaibify-tools-image-id=sha256:t"]
    assert imageBuilder.flistToolsLabelArguments("jupyter", "") == []


def testAToolEditChangesTheFingerprint(monkeypatch, tmp_path):
    pathTool = tmp_path / "vaibifyDo.py"
    pathTool.write_text("print('one')\n")
    monkeypatch.setattr(vaibifyToolsTier, "flistToolsSourceFiles",
                        lambda: [("vaibifyDo.py", pathTool)])
    sBefore = vaibifyToolsTier.fsComputeVaibifyToolsFingerprint()
    pathTool.write_text("print('two')\n")
    assert vaibifyToolsTier.fsComputeVaibifyToolsFingerprint() != sBefore


def testTheShippedToolsAllExist():
    listMissing = [sContext for sContext, pathSource
                   in vaibifyToolsTier.flistToolsSourceFiles()
                   if not pathSource.is_file()]
    assert listMissing == []


def _fdictImage(listLayers, dictLabels):
    return {"RootFS": {"Layers": listLayers},
            "Config": {"Labels": dictLabels}}


@pytest.mark.parametrize("dictLabels, dictKnown, iExpected", [
    ({"vaibify-overlays": "jupyter,tools"}, {}, 2),
    ({"vaibify-overlays": "jupyter,tools,claude"}, {}, 0),
    ({"vaibify-overlays": "jupyter"}, {}, 0),
    ({"vaibify-tools-image-id": "sha256:tools"},
     {"sha256:tools": ["e1", "t1"]}, 1),
    ({"vaibify-tools-image-id": "sha256:elsewhere"},
     {"sha256:elsewhere": ["x1", "t1"]}, 0),
])
def testTheToolsLayersAreCountedFromTheBuildsLabels(
    monkeypatch, dictLabels, dictKnown, iExpected,
):
    def _fdictInspect(sReference):
        if sReference not in dictKnown:
            raise agentLayerSeparation.AgentLayerSeparationError("absent")
        return _fdictImage(dictKnown[sReference], {})

    monkeypatch.setattr(agentLayerSeparation, "_fdictInspectImage", _fdictInspect)
    dictAgents = _fdictImage(["e1", "t1", "a1"], dictLabels)
    iCount = agentLayerSeparation.fiCountToolsLayers(dictAgents, ["e1"])
    assert iCount == iExpected


# ---------------------------------------------------------------------
# Live: the real tools stage on an author's image it did not build.
# ---------------------------------------------------------------------


S_FOREIGN_AUTHOR_IMAGE = (
    "FROM alpine:3.20\n"
    "RUN adduser -D -u 1000 researcher\n"
    "USER researcher\n"
    "WORKDIR /home/researcher\n"
)


def _fdictConfigOf(sReference):
    return json.loads(subprocess.run(
        ["docker", "image", "inspect", "--format", "{{json .Config}}",
         sReference], capture_output=True, text=True, check=True).stdout)


def _fsStageTheRealToolsContext(monkeypatch, tmp_path, sProject):
    """A real staged context: the shipped tree, the helpers, the docs."""
    monkeypatch.setattr(commandBuild, "_S_BUILD_STAGING_DIRECTORY",
                        str(tmp_path / "build"))

    class _Config:
        sProjectName = sProject

    sStaged = commandBuild.fsStageBuildContext(
        _Config(), str(fpathContainerImageRoot()))
    commandBuild.fnCopyContainerScripts(sStaged)
    commandBuild.fnStageCuratedDocs(sStaged)
    return sStaged


@pytest.mark.docker_live
@pytest.mark.falsification
def testTheToolsStageKeepsAForeignImagesUserLive(monkeypatch, tmp_path):
    """The real Dockerfile.tools on an image with no shell beyond sh and
    no CONTAINER_USER: the user, entrypoint and command stay the
    author's, the layer check passes, and the tools are executable.

    Kills: the tools stage switching to root and back by CONTAINER_USER.
    """
    from tests.liveContainerLabels import flistLabelArguments
    from tests.testDockerConnectionLive import fnRequireDaemonReachable
    from vaibify.reproducibility.agentLayerSeparation import (
        fdictCheckAgentLayerSeparation,
    )
    fnRequireDaemonReachable()
    sProject = "envforeign" + uuid.uuid4().hex[:10]
    try:
        subprocess.run(["docker", "build", "-q", "-t", f"{sProject}:author",
                        "-"], input=S_FOREIGN_AUTHOR_IMAGE, text=True,
                       check=True, capture_output=True, timeout=600)
        sAuthorId = imageBuilder.fsReadImageId(f"{sProject}:author")
        sStaged = _fsStageTheRealToolsContext(monkeypatch, tmp_path, sProject)
        sStacked = imageBuilder.fsStackOverlaysOnObtainedBase(
            sProject, sAuthorId, ["tools"], sStaged, "", [])
        dictAuthor, dictStacked = (_fdictConfigOf(sAuthorId),
                                   _fdictConfigOf(sStacked))
        for sKey in ("User", "Entrypoint", "Cmd", "WorkingDir", "Env"):
            assert dictStacked.get(sKey) == dictAuthor.get(sKey), sKey
        assert fdictCheckAgentLayerSeparation(
            sAuthorId, imageBuilder.fsReadImageId(sStacked),
        )["listViolations"] == []
        processRun = subprocess.run(
            ["docker", "run", "--rm", *flistLabelArguments(), sStacked,
             "test", "-x", "/usr/local/bin/vaibify-do", "-a", "-x",
             "/usr/local/bin/entrypoint.sh"],
            capture_output=True, text=True, timeout=120)
        assert processRun.returncode == 0, processRun.stderr
    finally:
        for sTag in ("author", "pinned-base", "tools"):
            subprocess.run(["docker", "rmi", "-f", f"{sProject}:{sTag}"],
                           capture_output=True)
