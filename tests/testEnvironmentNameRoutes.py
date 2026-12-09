"""Putting an environment's registered name back into its vaibify.yml.

The second remedy for a file that names its environment differently
from the registry. It rewrites one line of the researcher's own file,
so it is researcher-only, names no path, and never commits.

Fixture: ``envalpha`` is registered; its file then names ``envbeta``.
"""

import os

import pytest
from fastapi import FastAPI
from starlette.testclient import TestClient

from vaibify.config import (
    containerLock, operationJournal, pendingRenames, projectConfig,
    registryManager,
)
from vaibify.gui.routes import environmentNameRoutes


S_REGISTERED = "envalpha"
S_URL = f"/api/registry/{S_REGISTERED}/restore-environment-name"
S_DISAGREEING = (
    "# recipe\nprojectName: envbeta  # renamed elsewhere?\n"
    "networkMode: web\n")
S_RESTORED = (
    "# recipe\nprojectName: envalpha  # renamed elsewhere?\n"
    "networkMode: web\n")


@pytest.fixture(autouse=True)
def fixtureIsolateHostState(tmp_path, monkeypatch):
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


@pytest.fixture
def sConfigPath(tmp_path):
    sDirectory = str(tmp_path / "project")
    os.makedirs(sDirectory)
    sPath = os.path.join(sDirectory, "vaibify.yml")
    with open(sPath, "w", encoding="utf-8") as fileConfig:
        fileConfig.write(f"projectName: {S_REGISTERED}\nnetworkMode: web\n")
    registryManager.fnAddProject(sDirectory, sMode="container")
    with open(sPath, "w", encoding="utf-8") as fileConfig:
        fileConfig.write(S_DISAGREEING)
    return sPath


@pytest.fixture
def clientHub():
    app = FastAPI()
    environmentNameRoutes.fnRegisterAll(app, {})
    return TestClient(app)


def _fsRead(sPath):
    with open(sPath, encoding="utf-8") as fileConfig:
        return fileConfig.read()


def testTheRestoreWritesTheRegisteredNameOnItsOneLine(sConfigPath, clientHub):
    response = clientHub.post(S_URL)
    assert response.status_code == 200, response.text
    assert response.json() == {
        "bSuccess": True, "sName": S_REGISTERED, "bChanged": True}
    assert _fsRead(sConfigPath) == S_RESTORED
    assert projectConfig.fconfigLoadFromFile(sConfigPath).sProjectName == (
        S_REGISTERED)


def testAnAgreeingFileIsLeftByteForByte(sConfigPath, clientHub):
    with open(sConfigPath, "w", encoding="utf-8") as fileConfig:
        fileConfig.write(S_RESTORED)
    response = clientHub.post(S_URL)
    assert response.json()["bChanged"] is False
    assert _fsRead(sConfigPath) == S_RESTORED


@pytest.mark.falsification
def testTheInContainerAgentCannotRestoreTheName(sConfigPath, clientHub):
    """Kills: the restore route accepting the in-container agent's lane."""
    response = clientHub.post(
        S_URL, headers={"X-Vaibify-Session": "an-agent-token"})
    assert response.status_code == 403
    assert _fsRead(sConfigPath) == S_DISAGREEING


def testAnUnregisteredEnvironmentIsNotFound(sConfigPath, clientHub):
    response = clientHub.post("/api/registry/envgamma/restore-environment-name")
    assert response.status_code == 404


def testTheRestoreWaitsForNoOtherOperationOnTheName(sConfigPath, clientHub):
    with containerLock.fcontextHoldLifecycleLock(S_REGISTERED, "renamed"):
        response = clientHub.post(S_URL)
    assert response.status_code == 409
    assert "renamed" in response.json()["detail"]["sMessage"]
    assert _fsRead(sConfigPath) == S_DISAGREEING


def testTheRestoreIsAResearcherActionAndNoAgentAction():
    from vaibify.gui.actionCatalog import (
        LIST_AGENT_ACTIONS, SET_INTENTIONALLY_EXCLUDED_PATHS,
    )
    from vaibify.gui.researcherActions import LIST_RESEARCHER_ACTIONS
    sPath = "/api/registry/{sName}/restore-environment-name"
    assert ("POST", sPath) in SET_INTENTIONALLY_EXCLUDED_PATHS
    assert not [d for d in LIST_AGENT_ACTIONS if d["sPath"] == sPath]
    assert [d["sName"] for d in LIST_RESEARCHER_ACTIONS
            if d["sPath"] == sPath] == ["restore-environment-name"]
