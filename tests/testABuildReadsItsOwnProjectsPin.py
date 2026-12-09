"""A hub build reads and writes the pin of the project it builds.

The hub serves every project from its own launch directory. The build
used to find "the project" through the configuration loader, which
answers the working directory, so a hub build read the drift warning's
pin from wherever the hub was started and wrote a floating base image's
resolved digest into THAT directory's ``environment.json``. The fixture
makes the two directories distinct and puts the hub's working directory
in the wrong one, so a build that consults the working directory reads
nothing from the right one.
"""

import json
import os

import pytest

from vaibify.cli import commandBuild
from vaibify.docker import imageBuilder
from vaibify.gui import buildRoutes
from vaibify.reproducibility import environmentSnapshot


S_PINNED_ALPHA = "sha256:" + "a" * 64
S_RESOLVED_BASE = "ubuntu@sha256:" + "d" * 64


class _FeaturesStub:
    bLatex = False


class _ConfigStub:
    sProjectName = "envalpha"
    sBaseImage = "ubuntu:noble"
    sPythonVersion = "3.12"
    sPackageManager = "pip"
    features = _FeaturesStub()


def _fnWriteProject(pathDirectory, sPinned=""):
    """Create a project directory with a vaibify.yml and, optionally, a pin."""
    pathDirectory.mkdir()
    (pathDirectory / "vaibify.yml").write_text("projectName: x\n")
    if not sPinned:
        return
    (pathDirectory / ".vaibify").mkdir()
    (pathDirectory / ".vaibify" / "environment.json").write_text(json.dumps(
        {"dictContainer": {"sImageDigest": sPinned}},
    ))


def _fnStubTheBuildAround(monkeypatch, dictSeen):
    """Replace every side effect of a build except the pin reads and writes."""
    monkeypatch.setattr(
        "vaibify.cli.configLoader.fconfigLoadFromPath",
        lambda sPath: _ConfigStub())
    monkeypatch.setattr(
        "vaibify.cli.configLoader.fsDockerDir", lambda: "/docker")
    monkeypatch.setattr(
        commandBuild, "_ffnImportBuildOrExit",
        lambda: (lambda config, sStaged, bNoCache=False, sTagPrefix="": None))
    monkeypatch.setattr(
        commandBuild, "fsStageBuildContext", lambda config, sDir: "/stage")
    for sName in ("fnPrepareBuildContext", "fnDiscardBuildContext",
                  "fnRecordBuildArgHash", "fnPruneDanglingImages",
                  "fnWarnIfBaseImageFloating"):
        monkeypatch.setattr(commandBuild, sName, lambda *tArgs: None)
    monkeypatch.setattr(
        commandBuild, "_fbResolveNoCache", lambda config, bNoCache: False)
    monkeypatch.setattr(
        commandBuild, "_fsResolveBaseImageDigest",
        lambda config: S_RESOLVED_BASE)
    monkeypatch.setattr(
        environmentSnapshot, "fsReadImageRecipeLabel",
        lambda sReference: "recipe-of-" + sReference)
    monkeypatch.setattr(
        commandBuild, "flistWarnIfRebuildChangedEnvironment",
        lambda config, tPinned, sFinalTag="latest": dictSeen.setdefault(
            "tPinned", tPinned))
    monkeypatch.setattr(
        imageBuilder, "fbTagPinnedEnvironment",
        lambda sName, sPinned: dictSeen.setdefault("tTagged", (sName, sPinned)))


@pytest.mark.falsification
def testAHubBuildReadsAndWritesItsOwnProjectsPin(tmp_path, monkeypatch):
    """The pin read, the tag and the base-digest write all name project A.

    Kills: resolving the build's project directory from the working
    directory again (``return _fsProjectDirectory()``).
    """
    pathAlpha = tmp_path / "envalpha"
    pathBeta = tmp_path / "envbeta"
    _fnWriteProject(pathAlpha, S_PINNED_ALPHA)
    _fnWriteProject(pathBeta)
    monkeypatch.chdir(pathBeta)
    dictSeen = {}
    _fnStubTheBuildAround(monkeypatch, dictSeen)
    buildRoutes._fnExecuteBuild({
        "sName": "envalpha",
        "sConfigPath": str(pathAlpha / "vaibify.yml"),
    })
    assert dictSeen["tPinned"] == (
        S_PINNED_ALPHA, "recipe-of-" + S_PINNED_ALPHA)
    assert dictSeen["tTagged"] == ("envalpha", S_PINNED_ALPHA)
    dictAlpha = json.loads(
        (pathAlpha / ".vaibify" / "environment.json").read_text())
    assert dictAlpha["sBaseImageDigest"] == S_RESOLVED_BASE
    assert dictAlpha["dictContainer"]["sImageDigest"] == S_PINNED_ALPHA
    assert not os.path.exists(pathBeta / ".vaibify")


def testTheCliFallsBackToTheWorkingDirectoryOnlyWhenNoDirectoryIsGiven(
    tmp_path, monkeypatch,
):
    """With no directory named, the working directory is the project."""
    _fnWriteProject(tmp_path / "envbeta")
    monkeypatch.chdir(tmp_path / "envbeta")
    assert commandBuild.fsResolveBuildProjectDirectory(None) == str(
        tmp_path / "envbeta")
    assert commandBuild.fsResolveBuildProjectDirectory(
        str(tmp_path / "envalpha")) == str(tmp_path / "envalpha")
