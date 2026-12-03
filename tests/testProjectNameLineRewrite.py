"""A rename changes exactly one line of ``vaibify.yml``.

A tracked ``vaibify.yml`` travels between computers through git, so the
rename's rewrite must be a one-line change that merges with whatever
another clone did to the rest of the file. The expected bytes below are
written out by hand, never produced by the function under test.
"""

import os
import subprocess

import pytest
import yaml

from vaibify.config.projectConfig import fbaRenderConfigWithProjectName


S_HAND_WRITTEN = (
    "# Environment recipe; edited by hand.\r\n"
    "projectName: envalpha   # the name this computer knows it by\r\n"
    "pythonVersion: \"3.11\"\r\n"
    "\r\n"
    "repositories:\r\n"
    "  - name: toolkit\r\n"
    "    url: https://example.org/toolkit.git\r\n"
    "    branch: 'main'\r\n"
    "\r\n"
    "networkMode: web\r\n"
)

S_HAND_WRITTEN_RENAMED = (
    "# Environment recipe; edited by hand.\r\n"
    "projectName: envbeta   # the name this computer knows it by\r\n"
    "pythonVersion: \"3.11\"\r\n"
    "\r\n"
    "repositories:\r\n"
    "  - name: toolkit\r\n"
    "    url: https://example.org/toolkit.git\r\n"
    "    branch: 'main'\r\n"
    "\r\n"
    "networkMode: web\r\n"
)


@pytest.mark.falsification
def testARenameChangesOnlyTheProjectNameLine():
    """Kills: restoring the whole-file YAML render of the renamed config.

    Comments, quoting, blank lines and CRLF endings all survive; only
    the name on the one projectName line differs.
    """
    baRenamed = fbaRenderConfigWithProjectName(
        S_HAND_WRITTEN.encode("utf-8"), "envbeta")
    assert baRenamed == S_HAND_WRITTEN_RENAMED.encode("utf-8")


@pytest.mark.parametrize("sName", ["yes", "null", "123", "1.0", "on"])
def testANameYamlWouldMisreadComesBackAsAString(sName):
    baRenamed = fbaRenderConfigWithProjectName(
        b"projectName: envalpha\nnetworkMode: web\n", sName)
    assert yaml.safe_load(baRenamed)["projectName"] == sName


def testANameWithASpaceStaysPlain():
    baRenamed = fbaRenderConfigWithProjectName(
        b"projectName: envalpha\n", "my analysis")
    assert baRenamed == b"projectName: my analysis\n"


def testAFileWithNoFinalNewlineKeepsHavingNone():
    baRenamed = fbaRenderConfigWithProjectName(
        b"networkMode: web\nprojectName: envalpha", "envbeta")
    assert baRenamed == b"networkMode: web\nprojectName: envbeta"


@pytest.mark.parametrize("baConfig", [
    b"networkMode: web\n",
    b"projectName: envalpha\nprojectName: envgamma\n",
    b"{projectName: envalpha, networkMode: web}\n",
    b"settings:\n  projectName: envalpha\n",
])
def testAFileWithoutExactlyOneTopLevelNameLineIsRefused(baConfig):
    with pytest.raises(ValueError, match="exactly one top-level line"):
        fbaRenderConfigWithProjectName(baConfig, "envbeta")


def testANameTheConfigurationRefusesIsRefused():
    with pytest.raises(ValueError, match="invalid under the name"):
        fbaRenderConfigWithProjectName(
            b"projectName: envalpha\n", "../escape")


def testANameLineWhoseRewriteWouldChangeMoreIsRefused():
    """A value continued onto a second line cannot be rewritten in one."""
    with pytest.raises(ValueError, match="change more than the name"):
        fbaRenderConfigWithProjectName(
            b"projectName: envalpha\n  continued\nnetworkMode: web\n",
            "envbeta")


def _fnRunGit(sDirectory, *saArguments):
    dictEnvironment = dict(
        os.environ, GIT_AUTHOR_NAME="Test", GIT_AUTHOR_EMAIL="t@example.org",
        GIT_COMMITTER_NAME="Test", GIT_COMMITTER_EMAIL="t@example.org",
        GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull,
    )
    return subprocess.run(
        ["git", "-C", sDirectory, "-c", "commit.gpgSign=false",
         "-c", "core.hooksPath=" + os.devnull, *saArguments],
        capture_output=True, text=True, env=dictEnvironment, check=False,
    )


def _fsCloneOfAFreshOrigin(pathRoot):
    sOrigin = str(pathRoot / "origin.git")
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", sOrigin],
                   check=True)
    sFirst = str(pathRoot / "first")
    subprocess.run(["git", "clone", "-q", sOrigin, sFirst], check=True,
                   capture_output=True)
    with open(os.path.join(sFirst, "vaibify.yml"), "w",
              encoding="utf-8", newline="") as fileConfig:
        fileConfig.write(S_HAND_WRITTEN)
    _fnRunGit(sFirst, "add", "vaibify.yml")
    _fnRunGit(sFirst, "commit", "-q", "-m", "recipe")
    _fnRunGit(sFirst, "push", "-q", "origin", "HEAD:main")
    sSecond = str(pathRoot / "second")
    subprocess.run(["git", "clone", "-q", "-b", "main", sOrigin, sSecond],
                   check=True, capture_output=True)
    return sFirst, sSecond


@pytest.mark.falsification
def testARenameCommitMergesWithAnEditAnotherCloneMade(tmp_path):
    """Kills: restoring the whole-file YAML render of the renamed config.

    One clone renames and commits; another changes a repository's
    branch and pushes first. The merge must be clean and keep both.
    """
    sRenaming, sEditing = _fsCloneOfAFreshOrigin(tmp_path)
    sPath = os.path.join(sEditing, "vaibify.yml")
    with open(sPath, "r", encoding="utf-8", newline="") as fileConfig:
        sEdited = fileConfig.read().replace(
            "branch: 'main'", "branch: 'develop'")
    with open(sPath, "w", encoding="utf-8", newline="") as fileConfig:
        fileConfig.write(sEdited)
    _fnRunGit(sEditing, "commit", "-q", "-am", "track develop")
    _fnRunGit(sEditing, "push", "-q", "origin", "HEAD:main")
    sPath = os.path.join(sRenaming, "vaibify.yml")
    with open(sPath, "rb") as fileConfig:
        baRenamed = fbaRenderConfigWithProjectName(fileConfig.read(), "envbeta")
    with open(sPath, "wb") as fileConfig:
        fileConfig.write(baRenamed)
    _fnRunGit(sRenaming, "commit", "-q", "-am", "rename")
    processMerge = _fnRunGit(sRenaming, "pull", "-q", "--no-rebase",
                             "origin", "main")
    assert processMerge.returncode == 0, processMerge.stdout + processMerge.stderr
    with open(sPath, "r", encoding="utf-8", newline="") as fileConfig:
        sMerged = fileConfig.read()
    assert "projectName: envbeta   #" in sMerged
    assert "branch: 'develop'" in sMerged
