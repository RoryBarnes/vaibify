"""Which environment a command acts on comes from the registry, not the file.

A ``vaibify.yml`` that a ``git pull`` brought in may name the
environment differently from how this computer registered it. Commands
that only need to know WHICH environment they act on -- stop, destroy,
and ``vaibify do`` -- must reach the registered one: before this, they
read ``projectName`` from the file and would stop, or destroy the
volume of, whatever name the file carried.

The fixture registers ``envalpha`` and then rewrites its file to name
``envbeta``, so the registered name and the file's name are distinct.
"""

import os

import pytest
from click.testing import CliRunner

from vaibify.cli import actionCommands, commandDestroy, configLoader, main
from vaibify.config import registryManager
from vaibify.docker import containerManager


S_REGISTERED = "envalpha"
S_IN_THE_FILE = "envbeta"


@pytest.fixture
def sProjectDirectory(tmp_path, monkeypatch):
    sHome = str(tmp_path / "home")
    os.makedirs(sHome)
    monkeypatch.setattr(registryManager, "_S_REGISTRY_DIRECTORY", sHome)
    monkeypatch.setattr(registryManager, "_S_REGISTRY_PATH",
                        os.path.join(sHome, "registry.json"))
    monkeypatch.setattr(registryManager, "_S_LOCK_PATH",
                        os.path.join(sHome, "registry.lock"))
    sDirectory = str(tmp_path / "project")
    os.makedirs(sDirectory)
    _fnWriteConfigNaming(sDirectory, S_REGISTERED)
    registryManager.fnAddProject(sDirectory, sMode="container")
    _fnWriteConfigNaming(sDirectory, S_IN_THE_FILE)
    return sDirectory


def _fnWriteConfigNaming(sDirectory, sName):
    with open(os.path.join(sDirectory, "vaibify.yml"), "w",
              encoding="utf-8") as fileConfig:
        fileConfig.write(f"projectName: {sName}\nnetworkMode: web\n")


def testANamedEnvironmentResolvesToItsRegisteredName(sProjectDirectory):
    assert configLoader.fsResolveEnvironmentName(S_REGISTERED) == S_REGISTERED


def testTheCurrentDirectoryResolvesToItsRegisteredName(
    sProjectDirectory, monkeypatch,
):
    monkeypatch.chdir(sProjectDirectory)
    assert configLoader.fsResolveEnvironmentName(None) == S_REGISTERED


def testASymlinkedPathFindsTheSameEntry(sProjectDirectory, tmp_path):
    sLink = str(tmp_path / "linked")
    os.symlink(sProjectDirectory, sLink)
    dictProject = registryManager.fdictFindProjectByConfigPath(
        os.path.join(sLink, "vaibify.yml"))
    assert dictProject["sName"] == S_REGISTERED


def testAnUnregisteredFileIsAskedForItsOwnName(tmp_path, monkeypatch):
    sDirectory = str(tmp_path / "fresh")
    os.makedirs(sDirectory)
    _fnWriteConfigNaming(sDirectory, "envgamma")
    monkeypatch.chdir(sDirectory)
    assert registryManager.fdictFindProjectByConfigPath(
        os.path.join(sDirectory, "vaibify.yml")) is None
    assert configLoader.fsResolveEnvironmentName(None) == "envgamma"


def testStopStopsTheRegisteredContainer(sProjectDirectory, monkeypatch):
    listStopped = []
    monkeypatch.setattr(containerManager, "fnStopContainer",
                        listStopped.append)
    result = CliRunner().invoke(main.fnStopCommand, ["-p", S_REGISTERED])
    assert result.exit_code == 0, result.output
    assert listStopped == [S_REGISTERED]


def testDestroyRemovesOnlyTheRegisteredVolume(sProjectDirectory, monkeypatch):
    listRemoved = []
    monkeypatch.setattr(commandDestroy, "fnRequireDocker", lambda: None)
    monkeypatch.setattr(commandDestroy, "fnRemoveVolume", listRemoved.append)
    result = CliRunner().invoke(
        commandDestroy.fnDestroyCommand, ["-p", S_REGISTERED],
        input="y\nn\n")
    assert result.exit_code == 0, result.output
    assert listRemoved == [S_REGISTERED + "-workspace"]


@pytest.mark.falsification
def testVaibifyDoReachesTheRegisteredEnvironment(sProjectDirectory):
    """Kills: ``vaibify do`` taking the environment's name from the file.

    The repairs for a disagreeing file are dispatched through this
    resolution, so it must answer the registered name while the file
    names another.
    """
    assert actionCommands._fsResolveContainerName(S_REGISTERED) == S_REGISTERED
