"""A vaibify.yml whose projectName disagrees with the registry creates nothing.

Docker's names for an environment -- container, volumes, image tag --
are taken from the file's ``projectName`` when the environment is
started or built. A file that a ``git pull`` changed would therefore
start the environment on another name's resources (new, empty volumes;
or another registered environment's). The registry is the authority on
the name, so the loader refuses such a file with one sentence naming
both remedies, every creating entry point inherits the refusal, and the
environments listing shows the disagreement on the tile.

Fixture: ``envalpha`` is registered; its file is then rewritten to name
``envbeta``. The two names are distinct throughout, so a check that
read the wrong one cannot pass by coincidence.
"""

import os

import pytest
from click.testing import CliRunner
from fastapi import FastAPI
from starlette.testclient import TestClient

from vaibify.config import (
    containerLock, operationJournal, pendingRenames, projectConfig,
    registryManager,
)
from vaibify.gui import environmentNameAgreement


S_REGISTERED = "envalpha"
S_IN_THE_FILE = "envbeta"
S_EXPECTED_SENTENCE = (
    "This vaibify.yml names the environment 'envbeta', but this computer "
    "has it registered as 'envalpha'. If it was renamed on another "
    "computer, rename it here to match: vaibify do rename-environment -p "
    "envalpha sNewName=envbeta bDryRun=false. Otherwise put 'envalpha' "
    "back in the file: vaibify do restore-environment-name -p envalpha."
)


@pytest.fixture(autouse=True)
def fixtureIsolateHostState(tmp_path, monkeypatch):
    """Redirect the registry, the lock directories, journals and renames."""
    sHome = str(tmp_path / ".vaibify")
    for objModule, sAttribute, sPath in (
        (registryManager, "_S_REGISTRY_DIRECTORY", sHome),
        (registryManager, "_S_REGISTRY_PATH",
         os.path.join(sHome, "registry.json")),
        (registryManager, "_S_LOCK_PATH", os.path.join(sHome, "registry.lock")),
        (containerLock, "_S_LOCK_DIRECTORY", str(tmp_path / "locks")),
        (containerLock, "_S_LIFECYCLE_LOCK_DIRECTORY",
         str(tmp_path / "lifecycleLocks")),
        (operationJournal, "_S_JOURNAL_DIRECTORY", str(tmp_path / "journal")),
        (pendingRenames, "_S_PENDING_RENAMES_DIRECTORY",
         str(tmp_path / "pendingRenames")),
    ):
        monkeypatch.setattr(objModule, sAttribute, sPath)


def _fsWriteConfigNaming(sDirectory, sName):
    sPath = os.path.join(sDirectory, "vaibify.yml")
    with open(sPath, "w", encoding="utf-8") as fileConfig:
        fileConfig.write(f"projectName: {sName}\nnetworkMode: web\n")
    return sPath


@pytest.fixture
def sConfigPath(tmp_path):
    """``envalpha`` registered, its file since changed to name ``envbeta``."""
    sDirectory = str(tmp_path / "project")
    os.makedirs(sDirectory)
    _fsWriteConfigNaming(sDirectory, S_REGISTERED)
    registryManager.fnAddProject(sDirectory, sMode="container")
    return _fsWriteConfigNaming(sDirectory, S_IN_THE_FILE)


@pytest.mark.falsification
def testARegisteredFileNamingAnotherEnvironmentIsRefused(sConfigPath):
    """Kills: removing the registry agreement check from the loader."""
    with pytest.raises(projectConfig.EnvironmentNameDisagreementError) as info:
        projectConfig.fconfigLoadFromFile(sConfigPath)
    assert str(info.value) == S_EXPECTED_SENTENCE
    assert info.value.sEnvironmentName == S_REGISTERED
    assert info.value.sFileName == S_IN_THE_FILE


def testTheRefusalIsAValueErrorSoEveryLoaderHandlerCatchesIt(sConfigPath):
    with pytest.raises(ValueError):
        projectConfig.fconfigLoadFromFile(sConfigPath)


def testAnAgreeingFileLoads(sConfigPath):
    _fsWriteConfigNaming(os.path.dirname(sConfigPath), S_REGISTERED)
    assert projectConfig.fconfigLoadFromFile(sConfigPath).sProjectName == (
        S_REGISTERED)


def testAnUnregisteredFileLoadsUnderItsOwnName(tmp_path):
    sDirectory = str(tmp_path / "fresh")
    os.makedirs(sDirectory)
    sPath = _fsWriteConfigNaming(sDirectory, "envgamma")
    assert projectConfig.fconfigLoadFromFile(sPath).sProjectName == "envgamma"


def testASymlinkedPathToARegisteredFileIsStillRefused(sConfigPath, tmp_path):
    sLink = str(tmp_path / "linked")
    os.symlink(os.path.dirname(sConfigPath), sLink)
    with pytest.raises(projectConfig.EnvironmentNameDisagreementError):
        projectConfig.fconfigLoadFromFile(os.path.join(sLink, "vaibify.yml"))


def testANameWithASpaceIsQuotedInTheCommands():
    sSentence = projectConfig.fsDescribeNameDisagreement(
        "my analysis", "new analysis")
    assert "-p 'my analysis'" in sSentence
    assert "'sNewName=new analysis'" in sSentence


def testCliStartRefusesAndLaunchesNothing(sConfigPath, monkeypatch):
    from vaibify.cli.commandStart import fnStartCommand
    from vaibify.docker import containerManager
    listLaunched = []
    monkeypatch.setattr(containerManager, "fsStartContainerDetached",
                        lambda *aArgs: listLaunched.append(aArgs))
    result = CliRunner().invoke(
        fnStartCommand, ["-p", S_REGISTERED, "--detach"])
    assert result.exit_code == 1, result.output
    assert S_EXPECTED_SENTENCE in " ".join(result.output.split())
    assert listLaunched == []


def testCliBuildRefusesAndBuildsNothing(sConfigPath, monkeypatch):
    from vaibify.cli import commandBuild
    listPrepared = []
    monkeypatch.setattr(commandBuild, "fnPrepareBuildContext",
                        lambda *aArgs, **dictKw: listPrepared.append(aArgs))
    result = CliRunner().invoke(commandBuild.fnBuildCommand,
                                ["-p", S_REGISTERED])
    assert result.exit_code == 1, result.output
    assert S_EXPECTED_SENTENCE in " ".join(result.output.split())
    assert listPrepared == []


@pytest.fixture
def clientHub(sConfigPath, monkeypatch):
    """A hub app serving the disagreeing environment."""
    from vaibify.gui.registryRoutes import fnRegisterRegistryRoutes
    monkeypatch.setattr(
        "vaibify.gui.registryRoutes._fbDockerContainerExists",
        lambda sName: False)
    app = FastAPI()
    app.state.dictContainerOwners = {}
    app.state.iHubPort = 8050
    fnRegisterRegistryRoutes(app, {"require": lambda *a: None, "docker": None})
    return TestClient(app)


def testTheHubStartAnswersTheSentenceAndBeginsNothing(clientHub, monkeypatch):
    from vaibify.gui import startReservation
    listBegun = []

    async def ftRecordBegin(*aArgs, **dictKwargs):
        listBegun.append(aArgs)
        return 202, {}
    monkeypatch.setattr(startReservation, "ftBeginStart", ftRecordBegin)
    response = clientHub.post(f"/api/containers/{S_REGISTERED}/start")
    assert response.status_code == 409
    assert response.json()["detail"]["sMessage"] == S_EXPECTED_SENTENCE
    assert listBegun == []


def _fdictTile(sConfigPath, **dictExtra):
    return dict({"sName": S_REGISTERED, "sConfigPath": sConfigPath},
                **dictExtra)


def testTheListingShowsTheDisagreementOnTheTile(sConfigPath):
    listContainers = [_fdictTile(sConfigPath)]
    environmentNameAgreement.fnAnnotateListingWithNameDisagreements(
        listContainers)
    dictDisagreement = listContainers[0]["dictNameDisagreement"]
    assert dictDisagreement["sEnvironmentName"] == S_REGISTERED
    assert dictDisagreement["sFileName"] == S_IN_THE_FILE
    assert "registered as 'envalpha'" in dictDisagreement["sMessage"]


@pytest.mark.parametrize("sPendingKey", [
    "dictPendingRename", "dictPendingConversion"])
def testATileMidOperationShowsNoDisagreement(sConfigPath, sPendingKey):
    listContainers = [_fdictTile(sConfigPath, **{sPendingKey: {"bLive": True}})]
    environmentNameAgreement.fnAnnotateListingWithNameDisagreements(
        listContainers)
    assert "dictNameDisagreement" not in listContainers[0]


def testAnAgreeingOrUnreadableFileShowsNoDisagreement(sConfigPath, tmp_path):
    _fsWriteConfigNaming(os.path.dirname(sConfigPath), S_REGISTERED)
    listContainers = [
        _fdictTile(sConfigPath),
        _fdictTile(str(tmp_path / "missing" / "vaibify.yml")),
        {"sName": "discovered-only"},
    ]
    environmentNameAgreement.fnAnnotateListingWithNameDisagreements(
        listContainers)
    assert all("dictNameDisagreement" not in d for d in listContainers)


def testATransactionThatRewroteTheNameStatesItAndIsHeldToIt(sConfigPath):
    """A containerization reads its rewrite before the registry switches.

    It names the name it wrote, which the file must then declare,
    whatever the registry still says; any other name is refused.
    """
    assert projectConfig.fconfigLoadFromFile(
        sConfigPath, sExpectedName=S_IN_THE_FILE).sProjectName == S_IN_THE_FILE
    with pytest.raises(projectConfig.EnvironmentNameDisagreementError):
        projectConfig.fconfigLoadFromFile(sConfigPath, sExpectedName="envgamma")


def testRegisteringTheSameDirectoryAgainIsRefusedAsADuplicate(sConfigPath):
    """Registration answers its own refusal, not the name disagreement."""
    with pytest.raises(ValueError, match="already registered"):
        registryManager.fnAddProject(
            os.path.dirname(sConfigPath), sMode="container")
