"""The one commit a rename makes: the new name in the vaibify.yml vaibify reads.

``vaibify.yml`` is often tracked by git, and the same repository is often
cloned twice -- on the host, where vaibify reads the file, and inside
the container, where the build cloned it. A rename that left its
one-line change uncommitted blocked every later pull that touched the
file (git refuses even when the incoming change is identical), and a
rename committed separately in each clone left the clones on diverged
branches, which the dashboard's fast-forward Pull refuses. So the rename
commits ONCE, in the copy the registry names, and every other copy
receives it through the remote like any other commit.

The commit is made only when it can carry nothing but the rename:
the file was tracked and clean before the rename wrote it (recorded in
the journal at step 1, because after the rewrite it is dirty by
construction), and its bytes are still exactly the rewrite the journal
recorded. It runs with hooks, fsmonitor and signing turned off, because
a tool's commit must neither run a hook nor wait on a passphrase prompt,
and it NEVER raises: the rename is already committed in the registry,
and a commit that could not be made is reported with the command to
make it by hand.
"""

__all__ = [
    "S_NOT_IN_A_REPOSITORY",
    "S_NOT_TRACKED",
    "fsCommitRenamedConfig",
    "fsDescribeWhyNotCommittable",
]

import hashlib
import os
import shlex

import yaml

from vaibify.reproducibility.gitHardening import LIST_GIT_HARDENING_CONFIG
from vaibify.reproducibility.repoFiles import HostRepoFiles


_S_CONFIG_FILE_NAME = "vaibify.yml"
_F_GIT_TIMEOUT_SECONDS = 30.0
# Reasons no command can fix: there is nothing for git to commit.
S_NOT_IN_A_REPOSITORY = "it is not in a git repository"
S_NOT_TRACKED = "git does not track it"
# Beyond the hardening every vaibify git call carries: a tool's commit
# runs no hook, consults no filesystem monitor, and never waits on a
# signing passphrase.
_LIST_COMMIT_HARDENING = [
    "-c", "core.hooksPath=" + os.devnull,
    "-c", "core.fsmonitor=false",
    "-c", "commit.gpgSign=false",
]


def _ftRunGit(sConfigPath, listArguments):
    """Run one hardened git command beside the config.

    Returns ``(iExitCode, sStdout, sStderr)``, through the host
    repo-files adapter every host-side git question already uses.
    """
    sDirectory = os.path.dirname(sConfigPath)
    return HostRepoFiles(sDirectory).ftRunCommand(
        ["git", "-C", sDirectory, *LIST_GIT_HARDENING_CONFIG,
         *_LIST_COMMIT_HARDENING, *listArguments],
        _F_GIT_TIMEOUT_SECONDS,
    )


def fsDescribeWhyNotCommittable(sConfigPath):
    """Return "" when the rename may commit vaibify.yml, else the reason.

    Asked before the rename writes the file: tracked by git, and no
    uncommitted change of its own, so a commit of the rewrite carries
    the rename and nothing the researcher wrote.
    """
    iExit, _sOut, _sErr = _ftRunGit(sConfigPath, ["rev-parse", "--git-dir"])
    if iExit != 0:
        return S_NOT_IN_A_REPOSITORY
    iExit, _sOut, _sErr = _ftRunGit(
        sConfigPath, ["ls-files", "--error-unmatch", "--", _S_CONFIG_FILE_NAME])
    if iExit != 0:
        return S_NOT_TRACKED
    iExit, sOut, _sErr = _ftRunGit(
        sConfigPath, ["status", "--porcelain", "--", _S_CONFIG_FILE_NAME])
    if iExit != 0:
        return "git could not report its status"
    if sOut.strip():
        return "it already had uncommitted changes"
    return ""


def fsCommitRenamedConfig(dictJournal):
    """Commit the rename's one-line change, or say why not; never raises.

    Safe to repeat (a roll-forward runs it again): a HEAD that already
    names the new name was committed by an earlier attempt.
    """
    try:
        return _fsCommitOrExplain(dictJournal)
    except Exception as error:  # noqa: BLE001 -- the rename has committed
        return _fsNotCommitted(dictJournal, f"committing failed ({error})")


def _fsCommitOrExplain(dictJournal):
    """Decide from durable facts alone, then commit at most once."""
    sConfigPath = dictJournal["sConfigPath"]
    if _fsNameAtHead(sConfigPath) == dictJournal["sNewName"]:
        return _fsDescribeHeadAlreadyRenamed(dictJournal)
    sReason = dictJournal.get("sConfigUncommittableReason")
    if sReason is None:
        return ""
    if sReason:
        return _fsNotCommitted(dictJournal, sReason)
    if not _fbConfigHoldsTheRewrite(dictJournal):
        return _fsNotCommitted(
            dictJournal, "it was edited after the rename wrote it")
    iExit, sOut, sErr = _ftRunGit(sConfigPath, [
        "commit", "--only", "--no-verify", "--no-gpg-sign",
        "-m", _fsCommitMessage(dictJournal), "--", _S_CONFIG_FILE_NAME])
    if iExit != 0:
        return _fsNotCommitted(dictJournal, "git refused the commit: "
                               + _fsFirstLine(sErr or sOut))
    return _fsCommitted(dictJournal, _ftLastConfigCommit(sConfigPath)[0])


def _fsDescribeHeadAlreadyRenamed(dictJournal):
    """HEAD names the new name: this rename's commit, or one pulled in."""
    sShortSha, sSubject = _ftLastConfigCommit(dictJournal["sConfigPath"])
    if sSubject == _fsCommitMessage(dictJournal):
        return _fsCommitted(dictJournal, sShortSha)
    return (f"vaibify.yml in {os.path.dirname(dictJournal['sConfigPath'])} "
            f"already names it '{dictJournal['sNewName']}' at HEAD, so there "
            "was nothing to commit.")


def _fsNameAtHead(sConfigPath):
    """Return the projectName vaibify.yml has at HEAD, or "" when unknown."""
    iExit, sOut, _sErr = _ftRunGit(
        sConfigPath, ["show", "HEAD:./" + _S_CONFIG_FILE_NAME])
    if iExit != 0:
        return ""
    try:
        dictConfig = yaml.safe_load(sOut)
    except yaml.YAMLError:
        return ""
    if not isinstance(dictConfig, dict):
        return ""
    return str(dictConfig.get("projectName", ""))


def _fbConfigHoldsTheRewrite(dictJournal):
    """True when the file is byte-for-byte the rewrite the journal recorded."""
    try:
        with open(dictJournal["sConfigPath"], "rb") as fileConfig:
            baCurrent = fileConfig.read()
    except OSError:
        return False
    return hashlib.sha256(baCurrent).hexdigest() == (
        dictJournal["sRewrittenConfigSha256"])


def _ftLastConfigCommit(sConfigPath):
    """Return ``(sShortSha, sSubject)`` of the last commit touching the file."""
    iExit, sOut, _sErr = _ftRunGit(sConfigPath, [
        "log", "-1", "--format=%h%x00%s", "--", _S_CONFIG_FILE_NAME])
    if iExit != 0 or "\x00" not in sOut:
        return ("", "")
    sShortSha, sSubject = sOut.strip().split("\x00", 1)
    return (sShortSha, sSubject)


def _fsCommitMessage(dictJournal):
    return (f"[vaibify] Rename environment {dictJournal['sOldName']} "
            f"to {dictJournal['sNewName']}")


def _fsFirstLine(sOutput):
    listLines = [s.strip() for s in (sOutput or "").splitlines() if s.strip()]
    return listLines[0] if listLines else "no reason given"


def _fsCommitted(dictJournal, sShortSha):
    """The sentence for a committed rename, naming where to push it."""
    sDirectory = os.path.dirname(dictJournal["sConfigPath"])
    sWhere = f" as {sShortSha}" if sShortSha else ""
    sSentence = (f"Committed the new name{sWhere} in {sDirectory}. Push that "
                 "repository to share the rename")
    if dictJournal["dictRegistryEntry"].get("sMode") == "host":
        return sSentence + "."
    return sSentence + "; the container's clone takes it with Pull."


def _fsNotCommitted(dictJournal, sReason):
    """The sentence for a rename left uncommitted, with the command.

    A file git does not hold has nothing to share and nothing to say:
    the rename is complete as it stands, so there is no sentence.
    """
    if sReason in (S_NOT_IN_A_REPOSITORY, S_NOT_TRACKED):
        return ""
    sConfigPath = dictJournal["sConfigPath"]
    sSentence = (f"Wrote the new name into {sConfigPath} but did not commit "
                 f"it, because {sReason}.")
    return sSentence + " Commit it with: git -C " + shlex.quote(
        os.path.dirname(sConfigPath)) + " commit -m " + shlex.quote(
        _fsCommitMessage(dictJournal)) + " -- " + _S_CONFIG_FILE_NAME
