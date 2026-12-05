"""A rename reaches the container's clone through the dashboard's own Pull.

The rename commits once, in the vaibify.yml the registry names (the
host clone), and leaves every other copy alone; the container's clone
of the same repository takes the rename with the dashboard's Pull, like
any other commit. This drives exactly that, with real git on both
sides: a bare origin, a registered host clone renamed by the real
transaction (Docker faked, as in ``testEnvironmentRename``), and a
second clone standing in for the container's, pulled by the real Pull
worker through a connection that runs its commands locally.

Measured before this design (scratch repositories, git 2.50.1): an
uncommitted identical change blocks a pull, and two independent rename
commits leave the clones diverged, which this Pull refuses. So the
container's clone must be untouched by the rename for the Pull to
fast-forward, and it is asserted to be.
"""

import os
import socket
import subprocess
import threading

import pytest

from tests.testEnvironmentRename import (
    I_PORT, S_NEW, S_OLD, World, _fnIsolateGitIdentity, _fprocessGit,
)
from vaibify.gui import environmentRename
from vaibify.gui.routes import gitRoutes


S_RENAME_SUBJECT = f"[vaibify] Rename environment {S_OLD} to {S_NEW}"


class _LocalShellConnection:
    """Runs the container-git commands the Pull issues, on this machine."""

    def ftResultExecuteCommand(self, sContainerId, sCommand):
        del sContainerId
        processResult = subprocess.run(
            ["bash", "-c", sCommand], capture_output=True, text=True,
            check=False)
        return (processResult.returncode,
                processResult.stdout + processResult.stderr)


def _fiFreeLocalPort():
    with socket.socket() as socketProbe:
        socketProbe.bind(("127.0.0.1", 0))
        return socketProbe.getsockname()[1]


@pytest.fixture
def sOriginUrl(tmp_path):
    """A bare origin served read-only over git:// on this machine.

    Not a file path: vaibify's container git refuses the file transport
    (``protocol.file.allow=never``), and the real container pulls over
    the network, so the Pull must be driven through a transport it
    allows.
    """
    sDaemon = os.path.join(subprocess.run(
        ["git", "--exec-path"], capture_output=True, text=True,
        check=True).stdout.strip(), "git-daemon")
    if not os.path.exists(sDaemon):
        pytest.fail(f"this test needs git's daemon, not found at {sDaemon}")
    sOrigin = str(tmp_path / "origin.git")
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", sOrigin],
                   check=True)
    iPort = _fiFreeLocalPort()
    processDaemon = subprocess.Popen(
        ["git", "daemon", "--reuseaddr", "--export-all",
         "--listen=127.0.0.1", f"--port={iPort}",
         f"--base-path={tmp_path}", str(tmp_path)],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    _fnWaitForThePort(iPort)
    yield f"git://127.0.0.1:{iPort}/origin.git"
    processDaemon.terminate()
    processDaemon.wait(timeout=10)


def _fnWaitForThePort(iPort):
    for _ in range(100):
        try:
            socket.create_connection(("127.0.0.1", iPort), timeout=0.1).close()
            return
        except OSError:
            threading.Event().wait(0.05)
    pytest.fail(f"git daemon did not listen on port {iPort}")


def _fsMakeOriginAndClones(world, tmp_path, sOriginUrl):
    """Put the world's host directory under git, behind the origin."""
    sOrigin = str(tmp_path / "origin.git")
    _fprocessGit(world.sDirectory, "init", "-q", "-b", "main")
    _fprocessGit(world.sDirectory, "add", "vaibify.yml")
    _fprocessGit(world.sDirectory, "commit", "-q", "-m", "recipe")
    _fprocessGit(world.sDirectory, "remote", "add", "origin", sOrigin)
    _fprocessGit(world.sDirectory, "push", "-q", "-u", "origin", "main")
    sContainerClone = str(tmp_path / "containerClone")
    subprocess.run(["git", "clone", "-q", sOriginUrl, sContainerClone],
                   check=True, capture_output=True)
    return sContainerClone


@pytest.fixture
def tWorldAndClone(tmp_path, monkeypatch, sOriginUrl):
    world = World(str(tmp_path / "world"), monkeypatch)
    _fnIsolateGitIdentity(monkeypatch)
    monkeypatch.setattr(environmentRename, "_DICT_LAST_OUTCOME", {})
    monkeypatch.setattr(gitRoutes, "_fnRecordFetchTime",
                        lambda sId, sRepo: None)
    monkeypatch.setattr(gitRoutes, "fnBumpSyncEpoch", lambda c, s: None)
    return world, _fsMakeOriginAndClones(world, tmp_path, sOriginUrl)


def _fdictPull(sContainerClone):
    return gitRoutes._fdictCheckCleanThenFastForward(
        {"docker": _LocalShellConnection()}, "container", sContainerClone)


def _fsHeadSubject(sDirectory):
    return _fprocessGit(sDirectory, "log", "-1", "--format=%s").stdout.strip()


@pytest.mark.falsification
def testTheContainerClonePullsTheRenameAsAFastForward(tWorldAndClone):
    """Kills: the rename leaving its vaibify.yml change uncommitted.

    Uncommitted, the host has nothing to push, the Pull brings nothing,
    and the container's clone keeps the old name.
    """
    world, sContainerClone = tWorldAndClone
    environmentRename.fnRunRenameTransaction(S_OLD, S_NEW, I_PORT)
    assert _fprocessGit(sContainerClone, "status", "--porcelain").stdout == ""
    assert _fsHeadSubject(sContainerClone) == "recipe"
    _fprocessGit(world.sDirectory, "push", "-q", "origin", "main")
    dictResult = _fdictPull(sContainerClone)
    assert dictResult.get("bSuccess") is True, dictResult
    assert _fsHeadSubject(sContainerClone) == S_RENAME_SUBJECT
    with open(f"{sContainerClone}/vaibify.yml", encoding="utf-8") as fileConfig:
        assert f"projectName: {S_NEW}" in fileConfig.read()
    assert _fprocessGit(sContainerClone, "status", "--porcelain").stdout == ""


def testAContainerCloneWithItsOwnWorkIsOfferedACleanMerge(tWorldAndClone):
    """Unpushed work in the clone is ordinary divergence, never a conflict."""
    world, sContainerClone = tWorldAndClone
    with open(f"{sContainerClone}/results.txt", "w",
              encoding="utf-8") as fileResults:
        fileResults.write("work done in the container\n")
    _fprocessGit(sContainerClone, "add", "results.txt")
    _fprocessGit(sContainerClone, "commit", "-q", "-m", "container work")
    environmentRename.fnRunRenameTransaction(S_OLD, S_NEW, I_PORT)
    _fprocessGit(world.sDirectory, "push", "-q", "origin", "main")
    _fprocessGit(sContainerClone, "fetch", "-q", "origin")
    dictResult = _fdictPull(sContainerClone)
    assert dictResult["sRefusal"] == "diverged-branches"
    assert dictResult["dictMergePreview"]["sState"] == "clean"
