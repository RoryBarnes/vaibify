"""The symlink-safe removal of named files from one folder.

A delete named by a path string is two decisions the kernel makes
separately: which directory the path leads to, and which entry in it
goes. Checking the file first only moves the race, and a guard that
asks whether the folder or the file is a symbolic link says nothing of
the folders above them. With the step folder swapped for a link after
the check, ``rm`` deleted a same-named file in whatever folder the link
led to.

This module owns the replacement, the delete-side twin of
:mod:`vaibify.docker.confinedWrite`. A FIXED program reads a request
from its standard input and, for each folder in it:

* opens the root once, then walks every component below it with
  ``O_NOFOLLOW`` and ``O_DIRECTORY`` against the descriptor it already
  holds (the walk the confined writer uses), so a linked component is
  refused rather than followed and a swap after a component was opened
  cannot redirect anything;
* holding the folder's descriptor, looks at each named file without
  following a link, takes a regular file only, re-hashes its bytes
  through that descriptor and compares them with the digest the caller
  recorded;
* never unlinks a file that IS one of the caller's protected names
  (the same device and inode). A name can differ in spelling and be
  the same file -- a case-insensitive file system, a hard link -- and
  only identity can tell;
* unlinks by name against the same descriptor, and only when every
  file of the group passed, so a pair goes whole or not at all.

The check and the delete therefore act on one directory. The program
reports what it did with each file, and nothing about a removal is
assumed by its caller: a file with no report was not removed.

A file may be listed with no digest. It is then confined by the walk
and the file type alone; its bytes are not re-read, because its caller
recorded none to compare.

The request travels as JSON on standard input and the program text is
a module constant, so a path never becomes program or shell syntax.
The program runs through the connection's stdin-fed program primitive,
under the caller's own admission, on whichever leg serves the
resource. A Python without directory-relative access removes nothing
and says so.
"""

import json
import posixpath
import re
import sys

from vaibify.docker.confinedWrite import S_SHARED_PROGRAM_HELPERS
from vaibify.docker.execLane import LIST_HUB_PYTHON_ARGV

__all__ = [
    "S_STATUS_ABSENT",
    "S_STATUS_CHANGED",
    "S_STATUS_FAILED",
    "S_STATUS_KEPT_WITH_ITS_GROUP",
    "S_STATUS_NOT_A_FILE",
    "S_STATUS_NOT_REPORTED",
    "S_STATUS_REFUSED",
    "S_STATUS_REMOVED",
    "S_STATUS_SAME_FILE",
    "S_STATUS_UNREADABLE",
    "S_STATUS_UNSUPPORTED",
    "fbaEncodeRemoveRequest",
    "fdictBuildRemoval",
    "flistParseRemoveReport",
    "flistRemoveProgramArguments",
]

S_STATUS_REMOVED = "removed"
S_STATUS_ABSENT = "absent"
S_STATUS_SAME_FILE = "same-file"
S_STATUS_KEPT_WITH_ITS_GROUP = "kept-with-group"
S_STATUS_CHANGED = "changed"
S_STATUS_NOT_A_FILE = "not-a-file"
S_STATUS_UNREADABLE = "unreadable"
S_STATUS_REFUSED = "refused"
S_STATUS_FAILED = "failed"
S_STATUS_UNSUPPORTED = "unsupported"
# Never written by the program: the caller's word for a file the
# program's answer does not account for.
S_STATUS_NOT_REPORTED = "not-reported"

_S_CONFINED_REMOVE_PROGRAM = '''import errno, hashlib, json, os, stat, sys
I_CHUNK_BYTES = 1048576
T_SETTLED = ("ready", "absent", "same-file")
class RefusedError(Exception):
    pass
def fnRefuse(sReason):
    raise RefusedError(sReason)
''' + S_SHARED_PROGRAM_HELPERS + '''def fbDirectoryRelativeAccess():
    return (all(fnCall in os.supports_dir_fd
                for fnCall in (os.open, os.stat, os.unlink))
            and os.stat in os.supports_follow_symlinks)
def fiOpenDirectoryBelowRoot(sRoot, sDirectory):
    listRoot = flistSplit(sRoot)
    listParts = flistSplit(sDirectory)
    if (not sRoot.startswith("/") or listParts[:len(listRoot)] != listRoot
            or len(listParts) <= len(listRoot)
            or any(sName in (".", "..") for sName in listParts)):
        fnRefuse("refused: the folder is not below its root")
    iDirectory = os.open(sRoot, os.O_RDONLY | os.O_DIRECTORY)
    for sName in listParts[len(listRoot):]:
        try:
            iNext = fiOpenDirectoryWithoutFollowing(iDirectory, sName)
        finally:
            os.close(iDirectory)
        iDirectory = iNext
    return iDirectory
def ftIdentityOf(iDirectory, sName):
    try:
        statFound = os.stat(sName, dir_fd=iDirectory, follow_symlinks=False)
    except FileNotFoundError:
        return None
    return (statFound.st_dev, statFound.st_ino, statFound.st_mode)
def fsDigestOf(iDirectory, sName, tIdentity):
    iFlags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    iFile = os.open(sName, iFlags, dir_fd=iDirectory)
    try:
        statOpened = os.fstat(iFile)
        if (statOpened.st_dev, statOpened.st_ino) != tIdentity[:2]:
            return ""
        hashContent = hashlib.sha256()
        for baChunk in iter(lambda: os.read(iFile, I_CHUNK_BYTES), b""):
            hashContent.update(baChunk)
        return hashContent.hexdigest()
    finally:
        os.close(iFile)
def ftJudgeFile(iDirectory, dictFile, setProtected):
    sName = dictFile["sName"]
    if "/" in sName or sName in ("", ".", ".."):
        return ("refused", None)
    try:
        tIdentity = ftIdentityOf(iDirectory, sName)
        if tIdentity is None:
            return ("absent", None)
        if tIdentity[:2] in setProtected:
            return ("same-file", tIdentity)
        if not stat.S_ISREG(tIdentity[2]):
            return ("not-a-file", tIdentity)
        if dictFile["sSha256"] is None:
            return ("ready", tIdentity)
        sDigest = fsDigestOf(iDirectory, sName, tIdentity)
    except OSError:
        return ("unreadable", None)
    return ("ready" if sDigest == dictFile["sSha256"] else "changed", tIdentity)
def fsRemoveJudged(iDirectory, sName, sStatus, tIdentity, bGroupReady):
    if sStatus != "ready":
        return sStatus
    if not bGroupReady:
        return "kept-with-group"
    try:
        tNow = ftIdentityOf(iDirectory, sName)
        if tNow is None:
            return "absent"
        if tNow != tIdentity:
            return "changed"
        os.unlink(sName, dir_fd=iDirectory)
    except FileNotFoundError:
        return "absent"
    except OSError:
        return "failed"
    return "removed"
def flistSettleInDirectory(iDirectory, dictRemoval):
    setProtected = set()
    for sName in dictRemoval["listProtectedNames"]:
        tIdentity = ftIdentityOf(iDirectory, sName)
        if tIdentity is not None:
            setProtected.add(tIdentity[:2])
    listJudged = [ftJudgeFile(iDirectory, dictFile, setProtected)
                  for dictFile in dictRemoval["listFiles"]]
    listStatuses = [sStatus for sStatus, _ in listJudged]
    bGroupReady = ("same-file" not in listStatuses
                   and all(sStatus in T_SETTLED for sStatus in listStatuses))
    return [fsRemoveJudged(iDirectory, dictFile["sName"], sStatus, tIdentity,
                           bGroupReady)
            for dictFile, (sStatus, tIdentity)
            in zip(dictRemoval["listFiles"], listJudged)]
def flistSettleRemoval(dictRemoval):
    iCount = len(dictRemoval["listFiles"])
    if not fbDirectoryRelativeAccess():
        return ["unsupported"] * iCount
    try:
        iDirectory = fiOpenDirectoryBelowRoot(
            dictRemoval["sRoot"], dictRemoval["sDirectory"])
    except RefusedError:
        return ["refused"] * iCount
    except OSError:
        return ["failed"] * iCount
    try:
        return flistSettleInDirectory(iDirectory, dictRemoval)
    except OSError:
        return ["failed"] * iCount
    finally:
        os.close(iDirectory)
dictRequest = json.loads(sys.stdin.buffer.read().decode("utf-8"))
sys.stdout.write(json.dumps({"listOutcomes": [
    flistSettleRemoval(dictRemoval)
    for dictRemoval in dictRequest["listRemovals"]]}))
'''


def flistRemoveProgramArguments(bHostProject=False):
    """Return the argument vector that runs the confined removal.

    A container runs the hub's isolated ``python3``. A host project
    runs this process's own interpreter: it is the one whose
    directory-relative access the host's confined reads and writes
    already depend on, where a ``python3`` found on the search path
    may be a build without it.
    """
    listInterpreter = (
        [sys.executable, "-I"] if bHostProject else list(LIST_HUB_PYTHON_ARGV))
    return listInterpreter + ["-c", _S_CONFINED_REMOVE_PROGRAM]


def _fbIsPlainName(sName):
    """True for one path component that names an entry of a folder."""
    return (isinstance(sName, str) and sName not in ("", ".", "..")
            and "/" not in sName and "\x00" not in sName)


def _fbIsNormalAbsolutePath(sPath):
    """True for an absolute path already in its normal form."""
    return (isinstance(sPath, str) and posixpath.isabs(sPath)
            and "\x00" not in sPath and posixpath.normpath(sPath) == sPath)


def _fbIsRecordedDigest(sSha256):
    """True for a SHA-256 hex digest, or None for a file recorded without one."""
    return sSha256 is None or (
        isinstance(sSha256, str)
        and re.fullmatch(r"[0-9a-f]{64}", sSha256) is not None)


def fdictBuildRemoval(sRoot, sDirectory, listFiles, listProtectedNames=()):
    """Return one folder's removal, or {} when it cannot be stated safely.

    ``listFiles`` is ``[(sName, sSha256)]``, a digest of None meaning
    the caller recorded none. Every value is checked here as well as by
    the program: a name must be one path component, both paths normal
    and absolute, a digest 64 hex digits. The folder's place below the
    root is the program's to decide, against the directory it opens.
    """
    listChecked = [
        {"sName": sName, "sSha256": sSha256} for sName, sSha256 in listFiles
        if _fbIsPlainName(sName) and _fbIsRecordedDigest(sSha256)]
    if (not listChecked or len(listChecked) != len(listFiles)
            or not _fbIsNormalAbsolutePath(sRoot)
            or not _fbIsNormalAbsolutePath(sDirectory)
            or not all(_fbIsPlainName(sName) for sName in listProtectedNames)):
        return {}
    return {
        "sRoot": sRoot, "sDirectory": sDirectory,
        "listProtectedNames": list(listProtectedNames),
        "listFiles": listChecked,
    }


def fbaEncodeRemoveRequest(listRemovals):
    """Return the request bytes the program reads from standard input."""
    return json.dumps({"listRemovals": listRemovals}).encode("utf-8")


def _flistOutcomesOfAnswer(tExecResult):
    """Return the program's ``listOutcomes``, or [] when it gave none."""
    if tExecResult is None or tExecResult.iExitCode != 0:
        return []
    listLines = (tExecResult.sStdout or "").strip().splitlines()
    try:
        jsonAnswer = json.loads(listLines[-1]) if listLines else {}
    except ValueError:
        return []
    listOutcomes = (
        jsonAnswer.get("listOutcomes") if isinstance(jsonAnswer, dict) else None)
    return listOutcomes if isinstance(listOutcomes, list) else []


def flistParseRemoveReport(tExecResult, listRemovals):
    """Return each removal's statuses, one per file, in the request's order.

    A removal the answer does not account for exactly -- a program that
    failed, printed nothing, or answered with another shape -- reads
    ``S_STATUS_NOT_REPORTED`` for every one of its files. Nothing is
    ever assumed removed.
    """
    listOutcomes = _flistOutcomesOfAnswer(tExecResult)
    listReport = []
    for iRemoval, dictRemoval in enumerate(listRemovals):
        listStatuses = (
            listOutcomes[iRemoval] if iRemoval < len(listOutcomes) else None)
        iFiles = len(dictRemoval["listFiles"])
        if (not isinstance(listStatuses, list) or len(listStatuses) != iFiles
                or not all(isinstance(sStatus, str)
                           for sStatus in listStatuses)):
            listStatuses = [S_STATUS_NOT_REPORTED] * iFiles
        listReport.append(listStatuses)
    return listReport
