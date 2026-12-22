"""Against a real daemon: a foreign exec is caught, and Vaibify's own never is.

Source: ``vaibify/gui/execEventWatcher.py`` and
``vaibify/docker/execRegistry.py``. Each test runs its own labelled
throwaway container whose environment name, container name and
container id all differ, behind a registry redirected into the test's
temporary directory, so the watcher can attribute nothing on the
researcher's machine to these tests and nothing here to the researcher.
"""

import datetime
import json
import os
import pathlib
import subprocess
import sys
import textwrap
import time
import uuid

import pytest

from tests.liveContainerLabels import fdictLabels
from tests.testDockerConnectionLive import fnRequireDaemonReachable
from vaibify.docker import execRegistry
from vaibify.gui import execEventWatcher

pytestmark = [pytest.mark.docker_live, pytest.mark.exclusive]

PATH_REPOSITORY = pathlib.Path(__file__).resolve().parent.parent
S_IMAGE = "alpine:3.20"
F_EVENT_WAIT_SECONDS = 20.0


def _fdockerCreateClient():
    from vaibify.docker.dockerConnection import _fmoduleGetDocker, _fnEnsureDockerHost
    _fnEnsureDockerHost()
    return _fmoduleGetDocker().from_env()


def _fnRedirectRegistry(monkeypatch, sDirectory, dictProject):
    from vaibify.config import registryManager
    os.makedirs(sDirectory, exist_ok=True)
    sRegistryPath = os.path.join(sDirectory, "registry.json")
    monkeypatch.setattr(registryManager, "_S_REGISTRY_DIRECTORY", sDirectory)
    monkeypatch.setattr(registryManager, "_S_REGISTRY_PATH", sRegistryPath)
    monkeypatch.setattr(registryManager, "_S_LOCK_PATH",
                        os.path.join(sDirectory, "registry.lock"))
    with open(sRegistryPath, "w", encoding="utf-8") as fileHandle:
        json.dump({"listProjects": [dictProject]}, fileHandle)


def _fnWaitFor(fbCondition, sWhat):
    fDeadline = time.monotonic() + F_EVENT_WAIT_SECONDS
    while not fbCondition():
        assert time.monotonic() < fDeadline, f"never saw {sWhat}"
        time.sleep(0.05)


@pytest.fixture
def dictWatched(tmp_path, monkeypatch):
    """One running container of one registered environment, watched by this hub."""
    fnRequireDaemonReachable()
    dockerClient = _fdockerCreateClient()
    sSuffix = uuid.uuid4().hex[:10]
    dictProject = {"sName": f"execWatchEnvironment{sSuffix}",
                   "sContainerName": f"vaibifyExecWatchBox{sSuffix}",
                   "sMode": "container"}
    _fnRedirectRegistry(monkeypatch, str(tmp_path / "registry"), dictProject)
    container = dockerClient.containers.run(
        S_IMAGE, ["sleep", "600"], name=dictProject["sContainerName"],
        labels=fdictLabels(), detach=True)
    dictWatch = execEventWatcher.fdictCreateExecWatchState()
    try:
        assert len({dictProject["sName"], container.name, container.id}) == 3
        execEventWatcher.fnStartWatching(dictWatch)
        _fnWaitFor(lambda: dictWatch["dictStatus"]["sStatus"] == "watching",
                   "the subscription")
        yield {"dockerClient": dockerClient, "container": container,
               "sEnvironmentName": dictProject["sName"], "dictWatch": dictWatch}
    finally:
        execEventWatcher.fnStopWatching(dictWatch)
        container.remove(force=True)
        dockerClient.close()


def _fdictClaim(dictWatched):
    return execEventWatcher.fdictBuildExecWatchClaim(
        dictWatched["sEnvironmentName"], dictWatched["container"].name,
        dictWatched["dictWatch"])


def _fsStartUnregisteredExec(dockerClient, sContainerId, sScript):
    """What any other client of the daemon does: create and start, no registration."""
    sExecId = dockerClient.api.exec_create(sContainerId, ["sh", "-c", sScript])["Id"]
    dockerClient.api.exec_start(sExecId)
    return sExecId


def _fdatetimeOf(sIso):
    return datetime.datetime.fromisoformat(sIso)


@pytest.mark.falsification
def testAForeignExecMakesTheClaimUnprovenUntilTheContainerStops(dictWatched):
    """An unregistered exec is foreign; its exit does not clear it, a stop does.

    Kills: reading every exec as registered at exec_start.
    """
    dockerClient, container = dictWatched["dockerClient"], dictWatched["container"]
    sOwnExecId = execRegistry.fdictCreateRegisteredExec(
        dockerClient, container.id, ["sh", "-c", "echo vaibifys-own"])["Id"]
    dockerClient.api.exec_start(sOwnExecId)
    sForeignExecId = _fsStartUnregisteredExec(
        dockerClient, container.id, "echo foreign-exec-marker")
    _fnWaitFor(lambda: _fdictClaim(dictWatched)["sState"] == "unproven",
               "the foreign exec")
    dictClaim = _fdictClaim(dictWatched)
    assert [dictExec["sExecId"] for dictExec in dictClaim["listForeignExecs"]] == [
        sForeignExecId], "Vaibify's own registered exec was read as foreign"
    dictForeign = dictClaim["listForeignExecs"][0]
    assert "foreign-exec-marker" in dictForeign["sCommand"]
    assert _fdatetimeOf(dictClaim["sWatchingSinceIso"]) <= _fdatetimeOf(
        dictForeign["sStartedIso"])
    assert dictClaim["sRemedy"] == (
        f"vaibify reconcile {dictWatched['sEnvironmentName']}")
    _fnWaitFor(lambda: not dockerClient.api.exec_inspect(sForeignExecId)["Running"],
               "the foreign exec's exit")
    time.sleep(1.0)
    assert _fdictClaim(dictWatched)["sState"] == "unproven", (
        "the exec's exit cleared it; what it started may still run")
    container.stop(timeout=1)
    _fnWaitFor(lambda: _fdictClaim(dictWatched)["sState"] == "no-foreign-exec-seen",
               "the stop clear the foreign exec")


S_SECOND_PROCESS_PROGRAM = textwrap.dedent("""
    import sys
    from vaibify.docker import execRegistry
    from vaibify.docker.dockerConnection import _fmoduleGetDocker
    dockerClient = _fmoduleGetDocker().from_env()
    sExecId = execRegistry.fdictCreateRegisteredExec(
        dockerClient, sys.argv[1], ["sh", "-c", "echo second-process"])["Id"]
    dockerClient.api.exec_start(sExecId)
    print(sExecId)
""")


@pytest.mark.falsification
def testAnExecAnotherVaibifyProcessRegisteredIsNotForeign(
    dictWatched, tmp_path, monkeypatch,
):
    """A second process, resolving its own home, registers where this hub looks.

    Kills: a registration that only the registering process can find.
    """
    dockerClient, container = dictWatched["dockerClient"], dictWatched["container"]
    sChildHome = str(tmp_path / "childHome")
    monkeypatch.setattr(execRegistry, "fsRegistryDirectory", lambda: os.path.join(
        sChildHome, ".vaibify", "execRegistry"))
    dictEnvironment = dict(os.environ, HOME=sChildHome,
                           PYTHONPATH=str(PATH_REPOSITORY))
    processChild = subprocess.run(
        [sys.executable, "-c", S_SECOND_PROCESS_PROGRAM, container.id],
        env=dictEnvironment, cwd=str(tmp_path), capture_output=True, text=True,
        timeout=120)
    assert processChild.returncode == 0, processChild.stderr
    sChildExecId = processChild.stdout.strip().splitlines()[-1]
    sSentinelExecId = _fsStartUnregisteredExec(
        dockerClient, container.id, "echo sentinel-after-the-child")
    _fnWaitFor(lambda: _fdictClaim(dictWatched)["iForeignExecCount"] >= 1,
               "the sentinel exec that follows the child's")
    listRecorded = [dictExec["sExecId"]
                    for dictExec in _fdictClaim(dictWatched)["listForeignExecs"]]
    assert listRecorded == [sSentinelExecId], (
        f"the second process's registered exec {sChildExecId[:12]} was read as "
        f"foreign: {listRecorded}")
