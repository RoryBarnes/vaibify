"""Filesystem adapter seam for the reproducibility envelope.

Every reproducibility module performs its file IO through one of the
adapters defined here so the same gate/verifier code is honest on a
host clone (``HostRepoFiles``), inside a running container
(``ContainerRepoFiles``), or against a single-poll snapshot
(``SnapshotRepoFiles``). All paths in the adapter API are
repo-relative POSIX strings; the adapter owns the root.

``ContainerRepoFiles`` takes a duck-typed docker connection (the same
contract as ``reproduceScriptGenerator.fsGenerateReproduceScript``) so
this module never imports ``vaibify.docker``. Symlink-component and
realpath-escape enforcement live in the adapter: the container
implementation runs them *inside* the container, where the truth
about container-side symlinks actually lives.
"""

import base64
import fcntl
import hashlib
import json
import os
import posixpath
import subprocess
import threading

from vaibify.docker.execLane import (
    S_EXEC_LANE_HUB_INTERNAL, S_HUB_PYTHON_COMMAND,
)
import time

__all__ = [
    "HostRepoFiles",
    "ContainerRepoFiles",
    "SnapshotRepoFiles",
    "ffilesEnsureRepoFiles",
    "fnInjectManifestTextIntoSnapshot",
    "fsRepoRootOf",
    "fnRequirePathBesideRepository",
    "fsShellQuotePosix",
    "TUPLE_SNAPSHOT_CONTENT_PATHS",
    "TUPLE_SNAPSHOT_SKIP_TEXT_PATHS",
]


_I_STAT_BATCH_SIZE = 200
_I_LOCK_RETRY_MAX = 30
_F_LOCK_RETRY_SLEEP = 0.05
_I_HASH_BLOCK_SIZE = 65536


def ffilesEnsureRepoFiles(filesOrPath):
    """Return filesOrPath unchanged if it is an adapter; wrap str in HostRepoFiles.

    ``None`` maps to a ``HostRepoFiles("")`` whose probes all return
    False, so legacy callers that pass a missing project-repo path keep
    their conservative behavior.
    """
    if isinstance(filesOrPath, (str, type(None))):
        return HostRepoFiles(filesOrPath or "")
    return filesOrPath


def fsRepoRootOf(filesOrPath):
    """Return the repo-root path string for a str or adapter argument."""
    if isinstance(filesOrPath, str):
        return filesOrPath
    if filesOrPath is None:
        return ""
    return getattr(filesOrPath, "sRootPath", "") or ""


def fsShellQuotePosix(sValue):
    """Return sValue as a POSIX single-quoted shell argument."""
    return "'" + sValue.replace("'", "'\\''") + "'"


def _fbRelativePathSane(sRelPath):
    """Return True iff sRelPath is relative and free of ``..`` segments."""
    if not sRelPath or os.path.isabs(sRelPath):
        return False
    listSegments = [s for s in sRelPath.split("/") if s]
    return ".." not in listSegments


def _fnRequireWritableRelativePath(sRootPath, sRelPath):
    """Raise ValueError when a write target could leave the repo root.

    Every adapter write lands at ``<root>/<sRelPath>``; an empty root
    would silently write relative to the process working directory and
    an absolute or ``..``-bearing relative path would escape the
    repository, so both are refused before any IO happens.
    """
    if not sRootPath:
        raise ValueError(
            f"refusing to write without a repository root: '{sRelPath}'"
        )
    if not _fbRelativePathSane(sRelPath):
        raise ValueError(
            f"refusing to write outside the repository root: '{sRelPath}'"
        )


S_BESIDE_REPOSITORY_PREFIX = "vaibifyRerun"


def fnRequirePathBesideRepository(sRootPath, sTargetPath):
    """Raise ValueError unless a target is a file in a vaibify run directory.

    The only writes an adapter makes OUTSIDE its repository are the
    attestation rerun's own: a file directly inside a directory named
    ``vaibifyRerun...`` that sits beside the repository root. Anything
    else -- inside the repository, deeper, or anywhere further away -- is
    refused before any IO happens.
    """
    sRoot = posixpath.normpath(sRootPath or "")
    sTarget = posixpath.normpath(sTargetPath or "")
    sDirectory = posixpath.dirname(sTarget)
    if (not sRootPath or not posixpath.isabs(sTarget)
            or posixpath.dirname(sDirectory) != posixpath.dirname(sRoot)
            or sDirectory == sRoot
            or not posixpath.basename(sDirectory).startswith(
                S_BESIDE_REPOSITORY_PREFIX)
            or posixpath.basename(sTarget) in ("", ".", "..")):
        raise ValueError(
            f"refusing to write {sTargetPath!r}: it is not a file in a "
            f"vaibify run directory beside {sRootPath!r}")


class _RepoLockHolder:
    """Context manager wrapping an open flock file descriptor."""

    def __init__(self, iFileDescriptor):
        self.iFileDescriptor = iFileDescriptor

    def __enter__(self):
        return self

    def __exit__(self, classExc, valueExc, traceback):
        try:
            fcntl.flock(self.iFileDescriptor, fcntl.LOCK_UN)
        finally:
            os.close(self.iFileDescriptor)


class HostRepoFiles:
    """Repo-file adapter backed by the host filesystem.

    A thin wrapper over the pathlib/os/fcntl idioms the reproducibility
    modules used before the adapter seam existed, so host-side callers
    (the reproduce CLI, unit tests) keep bit-identical semantics.
    """

    def __init__(self, sRootPath):
        self.sRootPath = sRootPath or ""

    def fsLocalRootOrNone(self):
        """Return the host root path, or None when unset."""
        return self.sRootPath or None

    def _fsAbsolute(self, sRelPath):
        """Return the host-absolute path for a repo-relative path."""
        return os.path.join(self.sRootPath, *sRelPath.split("/"))

    def fbIsFile(self, sRelPath):
        """Return True iff the repo-relative path is an existing file."""
        if self._fbEscapesRoot(sRelPath):
            return False
        return os.path.isfile(self._fsAbsolute(sRelPath))

    def fbIsDir(self, sRelPath):
        """Return True iff the repo-relative path is an existing directory."""
        if self._fbEscapesRoot(sRelPath):
            return False
        return os.path.isdir(self._fsAbsolute(sRelPath))

    def _fsRequireInsideRoot(self, sRelPath):
        """Return the path to open; refuse one that leaves the project.

        Links are followed first, so a link pointing out is refused too.
        """
        if self._fbEscapesRoot(sRelPath):
            raise PermissionError(
                f"refusing to read outside the project: {sRelPath!r}")
        return self._fsAbsolute(sRelPath)

    def fsReadText(self, sRelPath):
        """Return the file's text; OSError if unreadable or outside."""
        sPath = self._fsRequireInsideRoot(sRelPath)
        with open(sPath, "r", encoding="utf-8") as f:
            return f.read()

    def fbaReadBytes(self, sRelPath):
        """Return the file's bytes; OSError if unreadable or outside."""
        with open(self._fsRequireInsideRoot(sRelPath), "rb") as fileHandle:
            return fileHandle.read()

    def fnWriteTextAtomic(self, sRelPath, sContent):
        """Write text atomically via a sibling temp file + os.replace."""
        _fnRequireWritableRelativePath(self.sRootPath, sRelPath)
        sAbsolute = self._fsAbsolute(sRelPath)
        os.makedirs(os.path.dirname(sAbsolute) or ".", exist_ok=True)
        sTempPath = sAbsolute + ".tmp"
        try:
            with open(sTempPath, "w", encoding="utf-8", newline="\n") as f:
                f.write(sContent)
            os.replace(sTempPath, sAbsolute)
        except OSError:
            _fnRemoveQuietly(sTempPath)
            raise

    def fnWriteJsonAtomic(self, sRelPath, dictPayload):
        """Write a JSON payload atomically (indent=2, sorted keys)."""
        self.fnWriteTextAtomic(
            sRelPath,
            json.dumps(dictPayload, indent=2, sort_keys=True),
        )

    def fnWriteBesideRepository(self, sAbsolutePath, sContent):
        """Create one file in a vaibify run directory beside the repository.

        Exclusive: an existing file is refused, because every such file
        belongs to one run. See :func:`fnRequirePathBesideRepository`.
        """
        fnRequirePathBesideRepository(self.sRootPath, sAbsolutePath)
        with open(sAbsolutePath, "x", encoding="utf-8", newline="\n") as f:
            f.write(sContent)

    def fbRemoveFile(self, sRelPath):
        """Remove the file; return True iff a file was actually removed."""
        if not self.sRootPath or not _fbRelativePathSane(sRelPath):
            return False
        sAbsolute = self._fsAbsolute(sRelPath)
        if not os.path.isfile(sAbsolute):
            return False
        try:
            os.remove(sAbsolute)
        except OSError:
            return False
        return True

    def flistListJsonFilenames(self, sRelDir):
        """Return ``*.json`` filenames in the directory, sorted descending."""
        if not self.fbIsDir(sRelDir):
            return []
        sAbsolute = self._fsAbsolute(sRelDir)
        return sorted(
            (sName for sName in os.listdir(sAbsolute)
             if sName.endswith(".json")),
            reverse=True,
        )

    def fdictReadDirJsonContents(self, sRelDir):
        """Return ``{sFilename: sContents}`` for every readable ``*.json``."""
        dictContents = {}
        for sName in self.flistListJsonFilenames(sRelDir):
            try:
                dictContents[sName] = self.fsReadText(
                    posixpath.join(sRelDir, sName),
                )
            except OSError:
                continue
        return dictContents

    def fdictStatMtimes(self, listRelPaths):
        """Return ``{sRelPath: iMtime}``; missing or outside is omitted."""
        dictResult = {}
        for sRelPath in listRelPaths:
            try:
                dictResult[sRelPath] = int(
                    os.stat(self._fsRequireInsideRoot(sRelPath)).st_mtime,
                )
            except OSError:
                continue
        return dictResult

    def fdictHashFiles(self, listRelPaths):
        """Hash repo-relative files with symlink + escape enforcement.

        Returns ``{sRelPath: {"sSha256": str|None,
        "sSymlinkSegment": str|None, "bEscapesRoot": bool}}``. A
        missing or unreadable file yields ``sSha256 = None``, and a
        missing one also carries ``bMissing: True`` -- decided only by
        ``FileNotFoundError``, on every leg, so "deleted" and "could not
        read" stay distinct; the
        enforcement fields let callers (``manifestWriter``) raise the
        same errors they historically raised.
        """
        dictResult = {}
        for sRelPath in listRelPaths:
            dictResult[sRelPath] = self._fdictHashOneFile(sRelPath)
        return dictResult

    def _fdictHashOneFile(self, sRelPath):
        """Return the hash-entry dict for one repo-relative path.

        A symlink component is reported in ``sSymlinkSegment`` but is
        only fatal when its resolved target escapes the repo root
        (``bEscapesRoot``). An in-root symlink hashes its resolved
        target so the manifest can pin the content under the declared
        path; an out-of-root target is never opened or hashed.
        """
        dictEntry = {
            "sSha256": None, "sSymlinkSegment": None, "bEscapesRoot": False,
        }
        if os.path.isabs(sRelPath) or not self.sRootPath:
            dictEntry["bEscapesRoot"] = True
            return dictEntry
        dictEntry["sSymlinkSegment"] = self._fsFirstSymlinkSegment(sRelPath)
        if self._fbEscapesRoot(sRelPath):
            dictEntry["bEscapesRoot"] = True
            return dictEntry
        sRealPath = os.path.realpath(self._fsAbsolute(sRelPath))
        dictEntry["sSha256"] = _fsHashHostFileOrNone(sRealPath)
        if dictEntry["sSha256"] is None and _fbPathReportsMissing(sRealPath):
            dictEntry["bMissing"] = True
        return dictEntry

    def _fsFirstSymlinkSegment(self, sRelPath):
        """Return the first symlinked segment along the path, or None."""
        sCurrent = self.sRootPath
        for sSegment in (s for s in sRelPath.split("/") if s):
            sCurrent = os.path.join(sCurrent, sSegment)
            if os.path.islink(sCurrent):
                return sSegment
        return None

    def _fbEscapesRoot(self, sRelPath):
        """Return True iff the path's realpath leaves the repo root.

        An absolute path is not in the repo by name, and with no root set
        there is no inside: the empty path would mean the current folder.
        """
        if os.path.isabs(sRelPath) or not self.sRootPath:
            return True
        sRepoReal = os.path.realpath(self.sRootPath)
        sCandidateReal = os.path.realpath(self._fsAbsolute(sRelPath))
        return sCandidateReal != sRepoReal and not sCandidateReal.startswith(
            sRepoReal + os.sep,
        )

    def fdictHashAbsolutePaths(self, listAbsPaths):
        """Return ``{sAbsPath: sSha256|None}`` for host-absolute paths."""
        dictResult = {}
        for sAbsPath in listAbsPaths:
            if not sAbsPath or not os.path.isfile(sAbsPath):
                dictResult[sAbsPath] = None
                continue
            dictResult[sAbsPath] = _fsHashHostFileOrNone(sAbsPath)
        return dictResult

    def ftRunCommand(
        self, saCommand, fTimeoutSeconds, sLane=S_EXEC_LANE_HUB_INTERNAL,
    ):
        """Run a host command; return ``(iExitCode, sStdout, sStderr)``.

        Failure to launch (missing binary, timeout) maps to exit code
        127 with empty output so callers can treat all failures
        uniformly. ``sLane`` has no meaning on a local tree and is
        accepted for the duck type the container adapter defines.
        """
        del sLane
        try:
            processResult = subprocess.run(
                saCommand, capture_output=True, text=True,
                timeout=fTimeoutSeconds, encoding="utf-8",
            )
        except (OSError, subprocess.SubprocessError):
            return (127, "", "")
        return (
            processResult.returncode,
            processResult.stdout or "",
            processResult.stderr or "",
        )

    def flockAcquireForFile(self, sRelPath):
        """Return a context manager holding an exclusive flock.

        Locks a sibling ``<file>.lock`` with the bounded non-blocking
        retry loop the syncStatus writer historically used; raises
        ``RuntimeError`` on retry exhaustion so a stale holder is
        surfaced, never silently overwritten.
        """
        _fnRequireWritableRelativePath(self.sRootPath, sRelPath)
        sAbsolute = self._fsAbsolute(sRelPath)
        os.makedirs(os.path.dirname(sAbsolute) or ".", exist_ok=True)
        return _flockAcquireHost(sAbsolute + ".lock")


def _flockAcquireHost(sLockPath):
    """Acquire an exclusive flock on sLockPath with bounded retries."""
    iFileDescriptor = os.open(sLockPath, os.O_WRONLY | os.O_CREAT, 0o600)
    for _iAttempt in range(_I_LOCK_RETRY_MAX):
        try:
            fcntl.flock(iFileDescriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return _RepoLockHolder(iFileDescriptor)
        except BlockingIOError:
            time.sleep(_F_LOCK_RETRY_SLEEP)
    os.close(iFileDescriptor)
    raise RuntimeError(
        f"could not acquire lock at '{sLockPath}' "
        f"after {_I_LOCK_RETRY_MAX} attempts"
    )


def _fbPathReportsMissing(sAbsPath):
    """Return True iff the path raises FileNotFoundError, the rule the
    container programs apply: any other failure proves nothing."""
    try:
        os.lstat(sAbsPath)
    except FileNotFoundError:
        return True
    except OSError:
        return False
    return False


def _fsHashHostFileOrNone(sAbsPath):
    """Return the SHA-256 of a host file, refusing symlinks; None on error."""
    iFlags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        iFileDescriptor = os.open(sAbsPath, iFlags)
    except OSError:
        return None
    hasher = hashlib.sha256()
    with os.fdopen(iFileDescriptor, "rb", closefd=True) as fileHandle:
        while True:
            baBlock = fileHandle.read(_I_HASH_BLOCK_SIZE)
            if not baBlock:
                break
            hasher.update(baBlock)
    return hasher.hexdigest()


def _fnRemoveQuietly(sPath):
    """Remove a path, swallowing OSError (temp-file cleanup)."""
    try:
        os.remove(sPath)
    except OSError:
        pass


# ------------------------------------------------------------------
# Container adapter
# ------------------------------------------------------------------


# Executed inside the container via ``python3 -c "exec(base64...)"``.
# Receives a base64-JSON payload {sRoot, listRelPaths} and prints one
# JSON blob mapping each path to its hash entry, enforcing symlink-
# component rejection and realpath containment inside the container.
_S_HASH_SCRIPT = '''
import base64, hashlib, json, os, sys
dictArgs = json.loads(base64.b64decode(%(payload)s).decode())
sRoot = dictArgs["sRoot"]
dictOut = {}
def _fsHash(sAbs):
    iFlags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        iFd = os.open(sAbs, iFlags)
    except FileNotFoundError:
        return False
    except OSError:
        return None
    h = hashlib.sha256()
    with os.fdopen(iFd, "rb") as f:
        for ba in iter(lambda: f.read(65536), b""):
            h.update(ba)
    return h.hexdigest()
def _fdictEntry(sRel):
    d = {"sSha256": None, "sSymlinkSegment": None, "bEscapesRoot": False}
    if os.path.isabs(sRel):
        d["bEscapesRoot"] = True
        return d
    sCur = sRoot
    for sSeg in [s for s in sRel.split("/") if s]:
        sCur = os.path.join(sCur, sSeg)
        if os.path.islink(sCur):
            d["sSymlinkSegment"] = sSeg
            break
    sRootReal = os.path.realpath(sRoot)
    sReal = os.path.realpath(os.path.join(sRootReal, sRel))
    if sReal != sRootReal and not sReal.startswith(sRootReal + os.sep):
        d["bEscapesRoot"] = True
        return d
    sHash = _fsHash(sReal)
    if sHash is False:
        d["bMissing"] = True
    else:
        d["sSha256"] = sHash
    return d
for sRel in dictArgs["listRelPaths"]:
    dictOut[sRel] = _fdictEntry(sRel)
sys.stdout.write(json.dumps(dictOut))
'''


# Hashes absolute container paths (declared binaries); no containment
# checks because binaries legitimately live outside the project repo.
_S_HASH_ABSOLUTE_SCRIPT = '''
import base64, hashlib, json, sys
listPaths = json.loads(base64.b64decode(%(payload)s).decode())
dictOut = {}
for sPath in listPaths:
    try:
        h = hashlib.sha256()
        with open(sPath, "rb") as f:
            for ba in iter(lambda: f.read(65536), b""):
                h.update(ba)
        dictOut[sPath] = h.hexdigest()
    except (OSError, TypeError):
        dictOut[sPath] = None
sys.stdout.write(json.dumps(dictOut))
'''


# Reads every *.json file in a directory; prints {filename: contents}.
_S_READ_DIR_JSON_SCRIPT = '''
import base64, json, os, sys
sDir = json.loads(base64.b64decode(%(payload)s).decode())
dictOut = {}
if os.path.isdir(sDir):
    for sName in sorted(os.listdir(sDir), reverse=True):
        if not sName.endswith(".json"):
            continue
        try:
            with open(os.path.join(sDir, sName), "r") as f:
                dictOut[sName] = f.read()
        except OSError:
            continue
sys.stdout.write(json.dumps(dictOut))
'''


def _fsBuildEmbeddedScriptCommand(sScriptTemplate, jsonPayload):
    """Return a python3 command running the base64-embedded script.

    The payload travels as base64-JSON inside a ``repr()`` literal so
    no shell or Python quoting ever depends on user-controlled path
    contents (same defense as ``syncDispatcher``'s archive script).
    """
    sPayloadB64 = base64.b64encode(
        json.dumps(jsonPayload).encode("utf-8"),
    ).decode("ascii")
    sScript = sScriptTemplate % {"payload": repr(sPayloadB64)}
    sScriptB64 = base64.b64encode(sScript.encode("utf-8")).decode("ascii")
    return (
        S_HUB_PYTHON_COMMAND + " -c \"import base64; "
        f"exec(base64.b64decode('{sScriptB64}').decode())\""
    )


def _fdictParseEmbeddedScriptOutput(sStdout):
    """Parse the JSON blob an embedded script printed; {} on garbage."""
    try:
        dictParsed = json.loads(sStdout or "{}")
    except ValueError:
        return {}
    return dictParsed if isinstance(dictParsed, dict) else {}


# Process-local write locks for container-side read-modify-write
# files, keyed by (sContainerId, sRelPath). Honest because every
# container-path writer (verify route, scheduled loop, UI button)
# lives in the single FastAPI process.
_DICT_CONTAINER_LOCKS = {}
_LOCK_REGISTRY = threading.Lock()


class ContainerRepoFiles:
    """Repo-file adapter that routes every operation through docker exec.

    ``connectionDocker`` is duck-typed: it must provide
    ``ftRunInContainerStreamed``, ``fbaFetchFile``, ``fnWriteFile``,
    ``fbContainerPathIsFile`` and ``fbContainerPathIsDirectory`` (the
    ``DockerConnection`` contract). All repo paths are container-side
    POSIX paths rooted at ``sRootPath``.

    The last two are typed reads and must answer a BOOLEAN. A double
    that leaves them as a bare ``MagicMock`` answers truthy for every
    path, which is the opposite of what the old ``test -f`` returned
    against the same double, and the gates above will then try to parse
    files that do not exist.
    """

    def __init__(self, connectionDocker, sContainerId, sRootPath):
        self.connectionDocker = connectionDocker
        self.sContainerId = sContainerId
        self.sRootPath = sRootPath or ""

    def fsLocalRootOrNone(self):
        """Return None: the root is a container path, not a host path."""
        return None

    def _fsAbsolute(self, sRelPath):
        """Return the container-absolute path for a repo-relative path."""
        return posixpath.join(self.sRootPath, sRelPath)

    def _ftExec(self, sCommand):
        """Run one container command; return ``(iExitCode, sStdout)``."""
        tExecResult = self.connectionDocker.ftRunInContainerStreamed(
            self.sContainerId, sCommand,
        )
        return (tExecResult.iExitCode, tExecResult.sStdout)

    def fbIsFile(self, sRelPath):
        """Return True iff the repo-relative path is a container file.

        A TYPED READ, not an exec. It used to assemble ``test -f
        <quoted path>`` and run it through the general exec primitive,
        which the mutation gate must treat as mutating because command
        text cannot be told apart from a delete -- so under an enforced
        lane every existence check was refused, and the level gates
        above, catching ``OSError``, reported the workflow as
        unverified instead of raising.
        """
        if not self.sRootPath:
            return False
        return self.connectionDocker.fbContainerPathIsFile(
            self.sContainerId, self._fsAbsolute(sRelPath),
        )

    def fbIsDir(self, sRelPath):
        """Return True iff the repo-relative path is a container directory.

        The ``test -d`` half of :meth:`fbIsFile`, and a typed read for
        the same reason.
        """
        if not self.sRootPath:
            return False
        return self.connectionDocker.fbContainerPathIsDirectory(
            self.sContainerId, self._fsAbsolute(sRelPath),
        )

    def fsReadText(self, sRelPath):
        """Return the container file's text; raises FileNotFoundError."""
        return self.fbaReadBytes(sRelPath).decode("utf-8")

    def fbaReadBytes(self, sRelPath):
        """Return the container file's bytes via exec+base64 fetch."""
        return self.connectionDocker.fbaFetchFile(
            self.sContainerId, self._fsAbsolute(sRelPath),
        )

    def fnWriteTextAtomic(self, sRelPath, sContent):
        """Write text into the container atomically (tmp + mv -f)."""
        _fnRequireWritableRelativePath(self.sRootPath, sRelPath)
        sAbsolute = self._fsAbsolute(sRelPath)
        sTempPath = sAbsolute + ".tmp"
        self._ftExec(
            "mkdir -p " + fsShellQuotePosix(posixpath.dirname(sAbsolute)),
        )
        self._fnWriteThroughConnection(sTempPath, sContent)
        iExitCode, sStdout = self._ftExec(
            "mv -f " + fsShellQuotePosix(sTempPath)
            + " " + fsShellQuotePosix(sAbsolute),
        )
        if iExitCode != 0:
            raise OSError(
                f"container atomic write failed for '{sAbsolute}': {sStdout}"
            )

    def fnWriteJsonAtomic(self, sRelPath, dictPayload):
        """Write a JSON payload atomically (indent=2, sorted keys)."""
        self.fnWriteTextAtomic(
            sRelPath,
            json.dumps(dictPayload, indent=2, sort_keys=True),
        )

    def _fnWriteThroughConnection(self, sAbsolutePath, sContent):
        """Make the adapter's one write: the connection's confined write,
        as the container user."""
        self.connectionDocker.fnWriteFile(
            self.sContainerId, sAbsolutePath, sContent.encode("utf-8"),
        )

    def fnWriteBesideRepository(self, sAbsolutePath, sContent):
        """Write one file in a vaibify run directory beside the repository.

        The attestation rerun's rendered assessor and invocation ledger,
        and nothing else: :func:`fnRequirePathBesideRepository` refuses
        every other target before any IO happens.
        """
        fnRequirePathBesideRepository(self.sRootPath, sAbsolutePath)
        self._fnWriteThroughConnection(sAbsolutePath, sContent)

    def fbRemoveFile(self, sRelPath):
        """Remove the container file; True iff a file was removed."""
        if not self.sRootPath or not _fbRelativePathSane(sRelPath):
            return False
        sQuoted = fsShellQuotePosix(self._fsAbsolute(sRelPath))
        iExitCode, _s = self._ftExec(
            f"test -f {sQuoted} && rm -f {sQuoted}",
        )
        return iExitCode == 0

    def flistListJsonFilenames(self, sRelDir):
        """Return ``*.json`` filenames in the directory, sorted descending.

        Names only, through the DECLARED directory read -- it used to
        ride ``fdictReadDirJsonContents``, fetching every file's BODY
        through the general exec primitive to answer a question about
        names. In an enforced lane outside a carrier the gate refused
        that exec, which is how Make Permanent on the Zenodo archive
        500d out of its own candidate collection (live, 2026-09-16).
        An absent directory is an empty listing, as on the host.
        """
        try:
            listEntries = self.connectionDocker.flistDirectoryEntries(
                self.sContainerId, self._fsAbsolute(sRelDir),
            )
        except FileNotFoundError:
            return []
        return sorted(
            (sName for sName in listEntries
             if sName.endswith(".json")),
            reverse=True,
        )

    def fdictReadDirJsonContents(self, sRelDir):
        """Return ``{sFilename: sContents}`` in one container exec."""
        sCommand = _fsBuildEmbeddedScriptCommand(
            _S_READ_DIR_JSON_SCRIPT, self._fsAbsolute(sRelDir),
        )
        _iExitCode, sStdout = self._ftExec(sCommand)
        return _fdictParseEmbeddedScriptOutput(sStdout)

    def fdictStatMtimes(self, listRelPaths):
        """Return ``{sRelPath: iMtime}`` via batched ``stat`` execs."""
        dictResult = {}
        for iStart in range(0, len(listRelPaths), _I_STAT_BATCH_SIZE):
            dictResult.update(self._fdictStatBatch(
                listRelPaths[iStart:iStart + _I_STAT_BATCH_SIZE],
            ))
        return dictResult

    def _fdictStatBatch(self, listRelPaths):
        """Stat one batch of paths; parse ``name mtime`` lines."""
        if not listRelPaths:
            return {}
        dictRelByAbsolute = {
            self._fsAbsolute(sRel): sRel for sRel in listRelPaths
        }
        sPathArgs = " ".join(
            fsShellQuotePosix(s) for s in dictRelByAbsolute
        )
        _iExitCode, sStdout = self._ftExec(
            f"stat -c '%n %Y' {sPathArgs} 2>/dev/null || true",
        )
        return self._fdictParseStatLines(sStdout, dictRelByAbsolute)

    @staticmethod
    def _fdictParseStatLines(sStdout, dictRelByAbsolute):
        """Map ``name mtime`` stat lines back to repo-relative keys."""
        dictResult = {}
        for sLine in (sStdout or "").strip().split("\n"):
            listParts = sLine.strip().rsplit(" ", 1)
            if len(listParts) != 2:
                continue
            sRel = dictRelByAbsolute.get(listParts[0])
            if sRel is None:
                continue
            try:
                dictResult[sRel] = int(listParts[1])
            except ValueError:
                continue
        return dictResult

    def fdictHashFiles(self, listRelPaths):
        """Hash repo-relative container files as a typed READ.

        Same result shape as ``HostRepoFiles.fdictHashFiles``; the
        symlink-component and realpath-containment enforcement run
        inside the container, where container-side symlinks are
        actually visible.

        Routed through the connection's declared read operation
        (``fdictHashContainerRepoPaths``), never an assembled command:
        the embedded-script shape travelled through the GENERAL exec
        primitive, which the mutation gate must treat as mutating, so
        every remote verify running in an enforced lane had its
        comparison refused wholesale — both Published-envelope rows
        answered "could not check" with the raw admission error
        (researcher-reported, 2026-09-02; the same class as the
        ``fbIsFile`` migration above). The legacy script remains ONLY
        for connection doubles that predate the operation; the real
        connection and the router both declare it.
        """
        if not listRelPaths:
            return {}
        fnTypedHash = getattr(
            self.connectionDocker, "fdictHashContainerRepoPaths", None,
        )
        if fnTypedHash is not None:
            return fnTypedHash(
                self.sContainerId, self.sRootPath, list(listRelPaths),
            )
        sCommand = _fsBuildEmbeddedScriptCommand(
            _S_HASH_SCRIPT,
            {"sRoot": self.sRootPath, "listRelPaths": list(listRelPaths)},
        )
        _iExitCode, sStdout = self._ftExec(sCommand)
        return _fdictParseEmbeddedScriptOutput(sStdout)

    def fdictHashAbsolutePaths(self, listAbsPaths):
        """Return ``{sAbsPath: sSha256|None}`` hashed inside the container."""
        if not listAbsPaths:
            return {}
        sCommand = _fsBuildEmbeddedScriptCommand(
            _S_HASH_ABSOLUTE_SCRIPT, list(listAbsPaths),
        )
        _iExitCode, sStdout = self._ftExec(sCommand)
        return _fdictParseEmbeddedScriptOutput(sStdout)

    def ftRunCommand(
        self, saCommand, fTimeoutSeconds, sLane=S_EXEC_LANE_HUB_INTERNAL,
    ):
        """Run a command where the project lives, with a timeout guard.

        Returns ``(iExitCode, sStdout, sStderr)``. The bound stops a
        stdin-waiting binary from hanging the exec forever. Inside a
        container the GNU ``timeout`` utility applies it. A host project
        is served by the host leg, which applies the bound itself (exit
        124, process group ended): macOS ships no ``timeout``, and the
        prefix there made every command exit 127, so every git question
        a host project asked answered "could not say". ``sLane`` is the
        exec lane (:mod:`vaibify.docker.execLane`): hub-internal unless
        the command must see the researcher's own environment.
        """
        from vaibify.config.registryManager import fbIsHostProject
        sJoined = " ".join(fsShellQuotePosix(s) for s in saCommand)
        iTimeoutSeconds = int(max(fTimeoutSeconds, 1))
        if fbIsHostProject(self.sContainerId):
            sCommand = sJoined
            dictBound = {"fTimeoutSeconds": iTimeoutSeconds}
        else:
            sCommand = f"timeout {iTimeoutSeconds} {sJoined}"
            dictBound = {}
        tExecResult = self.connectionDocker.ftRunInContainerStreamed(
            self.sContainerId, sCommand, sLane=sLane, **dictBound,
        )
        return (
            tExecResult.iExitCode, tExecResult.sStdout, tExecResult.sStderr,
        )

    def flockAcquireForFile(self, sRelPath):
        """Return a process-local lock for a container-side file.

        A ``threading.Lock`` keyed by ``(sContainerId, sRelPath)`` is
        honest here because every writer of container-side vaibify
        state files (verify route, scheduled re-verify loop, UI
        buttons) runs inside the single FastAPI process.
        """
        tKey = (self.sContainerId, sRelPath)
        with _LOCK_REGISTRY:
            lockFile = _DICT_CONTAINER_LOCKS.setdefault(
                tKey, threading.Lock(),
            )
        return lockFile


# ------------------------------------------------------------------
# Snapshot adapter (one exec per poll)
# ------------------------------------------------------------------


# Collects the fixed envelope-file set (contents + mtimes + existence)
# plus hash entries for the requested script/output paths in one pass.
# Paths in ``listSkipTextPaths`` get mtime + bIsFile only — never their
# body. ``MANIFEST.sha256`` lives there because its body is hundreds of
# KB for a real sweep and is parsed lazily by a sha-keyed host cache
# once per manifest version, not once per poll.
# The legacy transport's preamble: args as base64-JSON in a repr
# literal. The BODY is dockerConnection.S_REPO_SNAPSHOT_PROGRAM_CORE,
# imported where the command is built -- one program, two transports,
# so the typed read and this embedded form cannot drift.
_S_SNAPSHOT_PAYLOAD_PREAMBLE = """
import base64, hashlib, json, os, sys
dictArgs = json.loads(base64.b64decode(%(payload)s).decode())
"""


# The fixed envelope-file set every snapshot fetch reads. Existence,
# contents, and mtimes for these drive the cheap L2/L3 conjuncts.
#
# This set is a CONTRACT, not a convenience list: a poll-path gate that
# probes a path absent from here gets a ``KeyError`` from
# ``_fdictFileEntry``, which surfaces as a 500 on the file-status poll
# and blanks every badge and level cell on the dashboard. Adding a path
# to ``publicationScope.TUPLE_LEVEL3_ENVELOPE_PATHS`` without adding it
# here did exactly that; the subset is now pinned by
# ``testPublicationScopeSeparatesTheLevels`` so it fails at the source
# rather than in the researcher's browser.
TUPLE_SNAPSHOT_CONTENT_PATHS = (
    "MANIFEST.sha256",
    "requirements.lock",
    "requirements.txt",
    "environment.yml",
    "pyproject.toml",
    "Dockerfile",
    "reproduce.sh",
    ".vaibify/rerunAssessment.py",
    ".vaibify/outputProvenance.json",
    ".vaibify/environment.json",
    ".vaibify/l3_attestation.json",
    ".vaibify/syncStatus.json",
    ".vaibify/overleafPushManifest.json",
    ".vaibify/ai_provenance.json",
    ".vaibify/AGENTS.md",
    ".vaibify/promptRecord/index.json",
    ".vaibify/promptRecord/attribution/events.jsonl",
    ".vaibify/promptRecord/attribution/flags.jsonl",
    "CLAUDE.md",
    "AGENTS.md",
)

# Paths whose body is intentionally excluded from the poll snapshot.
# Their mtime + bIsFile + sha (via the hash batch) are still collected
# so the gates can detect a change; their text is fetched lazily by an
# explicit caller (manifest viewer route, sha-keyed parse cache).
TUPLE_SNAPSHOT_SKIP_TEXT_PATHS = (
    "MANIFEST.sha256",
    ".vaibify/AGENTS.md",
    "CLAUDE.md",
    "AGENTS.md",
    # The dependency declarations are sampled for EXISTENCE only: the
    # envelope comparison asks whether they are on disk and whether
    # their published copy agrees (by sha), never what they say. Their
    # bodies are the largest files in a typical research repo after the
    # manifest, and carrying them over docker exec on every poll would
    # buy nothing. The lock compiler reads them, but on the write path
    # with a live adapter.
    "requirements.txt",
    "environment.yml",
    "pyproject.toml",
)


def _fsBuildSnapshotScriptCommand(
    sRootPath, listScriptRelPaths, listHashRelPaths,
    listAbsHashPaths=None, dictCachedKeys=None,
    bHashManifestEntries=False, bReadReproductions=False,
):
    """Return the one-exec command collecting the poll snapshot.

    ``listAbsHashPaths`` are absolute, out-of-repo paths (declared
    binaries) hashed in the SAME exec so the poll stays one round
    trip — the snapshot then answers ``fdictHashAbsolutePaths`` from
    pre-fetched values instead of a forbidden second exec.

    EVERYTHING THE SNAPSHOT READS IS ALSO HASHED. A path sampled for
    content but not for hash answers ``sSha256: None``, and
    ``fdictHashFiles`` is the one lenient accessor on this otherwise
    strict class -- it guesses ``None`` where its siblings raise -- so
    the gap arrives at a caller as a real answer about a real file.
    It did: ``.vaibify/AGENTS.md`` was a content path and not a hash
    path, so the AI-provenance stamp's own comparison hashed it to
    ``""``, never matched the stamp it had just written, and the poll
    rewrote that file every five seconds for weeks (measured
    2026-09-16). The Level 3 envelope paths were added here for the
    same reason one gate at a time; the content set closes the rest of
    the class. They are small files in an exec that already opens
    them. The import is deferred because ``publicationScope`` imports
    this module at its top level.
    """
    from vaibify.docker.dockerConnection import (
        S_REPO_SNAPSHOT_PROGRAM_CORE,
    )
    from vaibify.reproducibility.reproductionReport import (
        flistDecisiveVerdicts,
    )
    listHashPaths = _flistSnapshotHashPaths(
        listScriptRelPaths, listHashRelPaths,
    )
    return _fsBuildEmbeddedScriptCommand(
        _S_SNAPSHOT_PAYLOAD_PREAMBLE + S_REPO_SNAPSHOT_PROGRAM_CORE, {
            "sRoot": sRootPath,
            "listContentPaths": list(TUPLE_SNAPSHOT_CONTENT_PATHS),
            "listSkipTextPaths": list(TUPLE_SNAPSHOT_SKIP_TEXT_PATHS),
            "listHashPaths": listHashPaths,
            "listAbsHashPaths": sorted(set(listAbsHashPaths or [])),
            "dictCachedKeys": dict(dictCachedKeys or {}),
            "bHashManifestEntries": bool(bHashManifestEntries),
            "bReadReproductions": bool(bReadReproductions),
            "listDecisiveVerdicts": flistDecisiveVerdicts(),
        },
    )


def _flistSnapshotHashPaths(listScriptRelPaths, listHashRelPaths):
    """Return the full hash batch: EVERYTHING the snapshot reads.

    One derivation for both transports. The import is deferred
    because ``publicationScope`` imports this module at its top
    level.
    """
    from .publicationScope import TUPLE_LEVEL3_ENVELOPE_PATHS
    return sorted(
        set(["MANIFEST.sha256"])
        | set(TUPLE_SNAPSHOT_CONTENT_PATHS)
        | set(TUPLE_LEVEL3_ENVELOPE_PATHS)
        | set(listScriptRelPaths or [])
        | set(listHashRelPaths or []),
    )


def fnInjectManifestTextIntoSnapshot(filesSnapshot, sManifestText):
    """Splice a lazily-fetched manifest body into a snapshot entry.

    The snapshot script omits ``MANIFEST.sha256`` text by default so a
    100-step workflow does not pay the cost of carrying a multi-KB
    body over docker exec on every poll. Callers that need the body
    (gate logic, viewer route) fetch it once per manifest sha and pass
    the text in here so subsequent ``fsReadText`` calls on the
    snapshot return the same content a live read would have produced.
    """
    if not isinstance(filesSnapshot, SnapshotRepoFiles):
        return
    dictEntry = filesSnapshot._dictFiles.get("MANIFEST.sha256")
    if not isinstance(dictEntry, dict):
        return
    dictEntry["sText"] = sManifestText
    if sManifestText is not None and not dictEntry.get("bIsFile"):
        dictEntry["bIsFile"] = True


def _fdictSnapshotExtras(
    dictCachedKeys, bHashManifestEntries, bReadReproductions,
):
    """Return only the typed-read options this fetch actually asks for.

    A fetch that wants none of them (the readiness route) passes none,
    so a connection that predates them is called exactly as it always
    was.
    """
    dictExtras = {}
    if dictCachedKeys:
        dictExtras["dictCachedKeys"] = dictCachedKeys
    if bHashManifestEntries:
        dictExtras["bHashManifestEntries"] = True
    if bReadReproductions:
        dictExtras["bReadReproductions"] = True
    return dictExtras


def _fdictFillCacheHits(dictAnswered, dictCachedEntries):
    """Replace each ``bCacheHit`` answer with the hashes its key vouches for.

    The program answered a hit only for a path whose stat key equalled
    the key it was handed, so the cached SHA-256 and git blob digest are
    the ones taken under that very key. A hit the cache cannot back is a
    hash of ``None``: never a guess, and never a match.
    """
    dictFilled = {}
    for sRelPath, dictEntry in dictAnswered.items():
        dictEntry = dict(dictEntry)
        if dictEntry.get("bCacheHit"):
            dictCached = dictCachedEntries.get(sRelPath) or {}
            dictEntry["sSha256"] = dictCached.get("sSha256")
            dictEntry["sBlobSha"] = dictCached.get("sBlobSha")
        dictFilled[sRelPath] = dictEntry
    return dictFilled


def _fconnectionServingResource(connectionDocker, sContainerId):
    """Return the connection that actually holds a resource.

    A connection router owns a Docker leg and a host leg and picks one
    by the resource id; its ``__getattr__`` hands every call it does
    not route to the Docker leg. The typed snapshot read left to that
    default went, for a host project, to a Docker leg that has no
    container of that name, so every poll read conservative -- and with
    no Docker daemon it raised an error the poll does not catch. The
    leg is asked directly instead, which also keeps the "no typed read,
    use the legacy transport" duck-typing of a leg that predates it.
    Any other connection serves every resource itself.
    """
    from vaibify.gui.connectionRouter import ConnectionRouter
    if isinstance(connectionDocker, ConnectionRouter):
        return connectionDocker.fconnectionForResource(sContainerId)
    return connectionDocker


def ffilesConservativeSnapshot(sRootPath):
    """Return the all-absent snapshot for ONE degraded poll tick.

    The POLL's own degradation, built explicitly at its catch since
    ``ffilesFetch`` began raising on a failed exec (2026-09-16): the
    gates read "not verified" for one tick rather than the poll
    crashing — and rather than a fabricated answer reaching the
    readiness route, whose promise on failure is the slow live
    adapter, not this shape.
    """
    return SnapshotRepoFiles(sRootPath, {
        sRelPath: {"bIsFile": False, "sText": None, "iMtime": None}
        for sRelPath in TUPLE_SNAPSHOT_CONTENT_PATHS
    }, {})


class SnapshotRepoFiles:
    """Read-only RepoFiles backed by a single-poll snapshot dict.

    The snapshot's lifetime is exactly one poll request — every poll
    re-fetches the container truth, so there is no TTL and nothing to
    invalidate. Every write method raises ``NotImplementedError`` so
    a future code path can never silently "write" into a cache.
    Reads of paths outside the snapshot raise ``KeyError`` rather
    than guessing.
    """

    def __init__(
        self, sRootPath, dictFiles, dictHashes, dictAbsHashes=None,
    ):
        self.sRootPath = sRootPath or ""
        self._dictFiles = dictFiles or {}
        self._dictHashes = dictHashes or {}
        self._dictAbsHashes = dictAbsHashes or {}
        self.dictReproductionRecords = None
        self.sReproductionsError = ""
        self.bManifestHasEscapedPaths = False
        self.dictOwnershipFacts = None

    @classmethod
    def ffilesFetch(
        cls, connectionDocker, sContainerId, sRootPath,
        listScriptRelPaths=None, listHashRelPaths=None,
        dictSeedHashes=None, listAbsHashPaths=None,
        dictCachedEntries=None, bHashManifestEntries=False,
        bReadReproductions=False,
    ):
        """Fetch one snapshot with exactly ONE container exec.

        ``dictSeedHashes`` carries cache-validated hash entries (the
        caller revalidated each entry against the container mtime it
        fetched this same poll) for paths the exec does not need to
        rehash. Freshly fetched entries always win over seeds.
        ``listAbsHashPaths`` are out-of-repo absolute paths (declared
        binaries) hashed in the same exec and answered later via
        ``fdictHashAbsolutePaths``.

        ``dictCachedEntries`` maps a path to ``{listStatKey, sSha256,
        sBlobSha}``: the ``[mtime_ns, ctime_ns, size, inode]`` key a
        cached hash was taken under, and both digests. The program
        stats each path itself, hashes only when the key moved, and
        answers ``bCacheHit`` when it did not, which this method fills
        from the cache. Containment is checked on every path whether or
        not it is hashed. ``bHashManifestEntries`` adds every
        ``MANIFEST.sha256`` entry to the batch and ``bReadReproductions``
        reads the reproduction records, in the same single exec.
        """
        dictCachedKeys = {
            sRelPath: dictEntry["listStatKey"]
            for sRelPath, dictEntry in (dictCachedEntries or {}).items()
            if dictEntry.get("sSha256") and dictEntry.get("sBlobSha")
            and dictEntry.get("listStatKey")
        }
        fnTypedSnapshot = getattr(
            _fconnectionServingResource(connectionDocker, sContainerId),
            "ftReadRepoSnapshot", None,
        )
        if fnTypedSnapshot is not None:
            # The DECLARED read: no admission needed, so the fetch
            # can run outside any carrier -- which is what lets the
            # readiness route snapshot before its pausable probe.
            tExecResult = fnTypedSnapshot(
                sContainerId, sRootPath,
                list(TUPLE_SNAPSHOT_CONTENT_PATHS),
                list(TUPLE_SNAPSHOT_SKIP_TEXT_PATHS),
                _flistSnapshotHashPaths(
                    listScriptRelPaths, listHashRelPaths,
                ),
                sorted(set(listAbsHashPaths or [])),
                **_fdictSnapshotExtras(
                    dictCachedKeys, bHashManifestEntries,
                    bReadReproductions,
                ),
            )
        else:
            # Legacy transport for adapters without the typed read
            # (test doubles): the same program body over the general
            # exec primitive, which an enforced lane treats as
            # mutating.
            sCommand = _fsBuildSnapshotScriptCommand(
                sRootPath, listScriptRelPaths, listHashRelPaths,
                listAbsHashPaths=listAbsHashPaths,
                dictCachedKeys=dictCachedKeys,
                bHashManifestEntries=bHashManifestEntries,
                bReadReproductions=bReadReproductions,
            )
            tExecResult = connectionDocker.ftRunInContainerStreamed(
                sContainerId, sCommand,
            )
        # A failed exec RAISES rather than degrading here, because
        # the two callers own different degradations and this seam
        # cannot pick for them: the readiness route falls back to
        # the slow live adapter (its promise), while the poll shows
        # one conservative tick. Swallowing the failure into the
        # all-absent shape presented eighteen missing envelope files
        # as fact (external review, 2026-09-16).
        if tExecResult.iExitCode != 0:
            raise OSError(
                "the repository snapshot exec exited "
                f"{tExecResult.iExitCode}: "
                f"{(tExecResult.sStderr or '')[-300:]}"
            )
        dictParsed = _fdictParseEmbeddedScriptOutput(tExecResult.sStdout)
        if not isinstance(dictParsed.get("dictFiles"), dict) or (
            not dictParsed["dictFiles"]
        ):
            raise OSError(
                "the repository snapshot exec printed no parseable "
                "answer; refusing to fabricate one"
            )
        dictHashes = dict(dictSeedHashes or {})
        dictHashes.update(_fdictFillCacheHits(
            dictParsed.get("dictHashes") or {}, dictCachedEntries or {},
        ))
        filesSnapshot = cls(
            sRootPath,
            dictParsed["dictFiles"],
            dictHashes,
            dictAbsHashes=dictParsed.get("dictAbsHashes") or {},
        )
        filesSnapshot.dictReproductionRecords = dictParsed.get(
            "dictReproductionRecords")
        filesSnapshot.sReproductionsError = dictParsed.get(
            "sReproductionsError", "")
        filesSnapshot.bManifestHasEscapedPaths = bool(
            dictParsed.get("bManifestHasEscapedPaths"))
        filesSnapshot.dictOwnershipFacts = dictParsed.get(
            "dictOwnershipFacts")
        return filesSnapshot

    def fsLocalRootOrNone(self):
        """Return None: the snapshot mirrors container state."""
        return None

    def _fdictFileEntry(self, sRelPath):
        """Return the snapshot entry for a path; KeyError when unsampled."""
        if sRelPath not in self._dictFiles:
            raise KeyError(
                f"path not in poll snapshot: '{sRelPath}'"
            )
        return self._dictFiles[sRelPath]

    def fbIsFile(self, sRelPath):
        """Return the snapshotted existence of an envelope file.

        ``None`` in the snapshot means the reader was refused the path;
        that is "could not check", so it raises ``OSError`` like a failed
        live read, never answers absent.
        """
        if not self.sRootPath:
            return False
        bIsFile = self._fdictFileEntry(sRelPath).get("bIsFile")
        if bIsFile is None:
            raise OSError(
                f"could not check '{sRelPath}': the reader was refused "
                "the path at snapshot time"
            )
        return bool(bIsFile)

    def fbIsDir(self, sRelPath):
        """Directories are not sampled; snapshot has no honest answer."""
        raise NotImplementedError(
            "SnapshotRepoFiles does not sample directories"
        )

    def fsReadText(self, sRelPath):
        """Return snapshotted file text; FileNotFoundError when absent."""
        dictEntry = self._fdictFileEntry(sRelPath)
        if dictEntry.get("bIsFile") is None:
            raise OSError(
                f"could not read '{sRelPath}': the reader was refused "
                "the path at snapshot time"
            )
        if not dictEntry.get("bIsFile") or dictEntry.get("sText") is None:
            raise FileNotFoundError(
                f"not in container at snapshot time: '{sRelPath}'"
            )
        return dictEntry["sText"]

    def fbaReadBytes(self, sRelPath):
        """Return snapshotted file text as UTF-8 bytes."""
        return self.fsReadText(sRelPath).encode("utf-8")

    def fdictStatMtimes(self, listRelPaths):
        """Return snapshotted mtimes; unsampled paths are omitted.

        Omission (rather than raising) keeps the contract "missing
        files are omitted" and forces hash-based consumers down their
        conservative recompute path for paths the snapshot did not
        sample.
        """
        dictResult = {}
        for sRelPath in listRelPaths:
            dictEntry = self._dictFiles.get(sRelPath) or {}
            iMtime = dictEntry.get("iMtime")
            if iMtime is not None:
                dictResult[sRelPath] = iMtime
        return dictResult

    def fdictHashFiles(self, listRelPaths):
        """Return snapshotted hash entries; unsampled paths map to missing.

        ``bMissing`` is carried only when the program SAW the file
        missing; an unsampled path never claims it, so it reads as
        unknown rather than as deleted.
        """
        dictResult = {}
        for sRelPath in listRelPaths:
            dictEntry = self._dictHashes.get(sRelPath) or {}
            dictResult[sRelPath] = {
                "sSha256": dictEntry.get("sSha256"),
                "sSymlinkSegment": dictEntry.get("sSymlinkSegment"),
                "bEscapesRoot": bool(dictEntry.get("bEscapesRoot")),
            }
            if dictEntry.get("bMissing"):
                dictResult[sRelPath]["bMissing"] = True
        return dictResult

    def fdictAllHashEntries(self):
        """Return every hash entry the snapshot holds, keyed by path."""
        return dict(self._dictHashes)

    def flistListJsonFilenames(self, sRelDir):
        """Directory listings are not sampled in the poll snapshot."""
        raise NotImplementedError(
            "SnapshotRepoFiles does not sample directory listings"
        )

    def fdictReadDirJsonContents(self, sRelDir):
        """Directory contents are not sampled in the poll snapshot."""
        raise NotImplementedError(
            "SnapshotRepoFiles does not sample directory listings"
        )

    def fdictHashAbsolutePaths(self, listAbsPaths):
        """Return ``{sAbsPath: sSha256|None}`` from the pre-fetched batch.

        The poll hashes declared-binary absolute paths in its single
        exec (``listAbsHashPaths``), so this reads the snapshot rather
        than running a forbidden second exec. A path the snapshot did
        not sample maps to None — the honest "not measured" answer,
        never a guess.
        """
        return {
            sAbsPath: self._dictAbsHashes.get(sAbsPath)
            for sAbsPath in listAbsPaths
        }

    def ftRunCommand(
        self, saCommand, fTimeoutSeconds, sLane=S_EXEC_LANE_HUB_INTERNAL,
    ):
        """Command execution is a live-adapter operation."""
        raise NotImplementedError(
            "SnapshotRepoFiles cannot run commands"
        )

    def fnWriteTextAtomic(self, sRelPath, sContent):
        """Snapshots are read-only; writes must use a live adapter."""
        raise NotImplementedError("SnapshotRepoFiles is read-only")

    def fnWriteJsonAtomic(self, sRelPath, dictPayload):
        """Snapshots are read-only; writes must use a live adapter."""
        raise NotImplementedError("SnapshotRepoFiles is read-only")

    def fbRemoveFile(self, sRelPath):
        """Snapshots are read-only; writes must use a live adapter."""
        raise NotImplementedError("SnapshotRepoFiles is read-only")

    def flockAcquireForFile(self, sRelPath):
        """Snapshots are read-only; locking implies an intent to write."""
        raise NotImplementedError("SnapshotRepoFiles is read-only")
