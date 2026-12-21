"""Per-container exclusive lock at ~/.vaibify/locks/<name>.lock.

Each vaibify FastAPI process that attaches to a container holds an
exclusive ``fcntl.flock`` on a lock file whose contents identify the
holder (PID, port, project name). The kernel releases the flock
automatically if the process exits, so a crashed vaibify instance
does not permanently block its container. Consumers:

- ``fappCreateApplication`` (workflow viewer) acquires on startup,
  releases on shutdown — one container per process.
- ``fappCreateHubApplication`` (hub) acquires when a browser client
  opens a container, releases when the client navigates back or the
  hub exits.
- ``/api/registry`` reads holder info to report which containers are
  already being used elsewhere.

The file mechanism (no-follow open, payload read/write, 0o700
directory, stale reaper) lives in ``pidFileRegistry``; this module is
a thin wrapper that owns only the lock's divergent holder schema
``{iPid, iPort, sStartedIso, sProjectName}`` and the flock-arbitration
policy.
"""

import contextlib
import fcntl
import os
import logging
import stat

from vaibify.config import operationJournal, pidFileRegistry, registryManager
from vaibify.config.processLiveness import (
    fbIsProcessAliveSince, fbIsUsablePid, fsNowClaimIso,
)


_S_LOCK_DIRECTORY = os.path.expanduser("~/.vaibify/locks")
_S_LOCK_SUFFIX = ".lock"
_I_MAX_ACQUIRE_ATTEMPTS = 3
# The lifecycle locks live in a directory of their own, never as a
# suffix beside the session locks: "<name>.lifecycle.lock" would be the
# session lock of a valid environment named "<name>.lifecycle", and the
# session-lock scanners and reapers must never see a lifecycle lock.
_S_LIFECYCLE_LOCK_DIRECTORY = os.path.expanduser("~/.vaibify/lifecycleLocks")


class ContainerLockedError(RuntimeError):
    """Raised when another vaibify process already holds the lock."""

    def __init__(self, sProjectName, iHolderPid, iHolderPort):
        self.sProjectName = sProjectName
        self.iHolderPid = iHolderPid
        self.iHolderPort = iHolderPort
        sMessage = (
            f"Container '{sProjectName}' is already accessed by "
            f"vaibify pid={iHolderPid} on port={iHolderPort}."
        )
        super().__init__(sMessage)


class ContainerCoordinationError(ContainerLockedError):
    """Metadata contention or uncertainty, without an attributed live holder."""

    def __init__(self, sProjectName, error):
        self.sProjectName = sProjectName
        self.iHolderPid = None
        self.iHolderPort = None
        self.bBusy = error.bBusy
        RuntimeError.__init__(self, str(error))


@contextlib.contextmanager
def _fcontextHoldCanonicalMetadata(sProjectName):
    """Hold only registry/canonical metadata, never a journal probe or claim."""
    try:
        with registryManager.fcontextHoldRegistryCoordinator():
            try:
                iDirectory = os.open(_S_LOCK_DIRECTORY, os.O_RDONLY | os.O_DIRECTORY)
            except FileNotFoundError:
                yield None
                return
            try:
                _fnAssertLockDirectoryCurrent(iDirectory)
                yield iDirectory
                _fnAssertLockDirectoryCurrent(iDirectory)
            finally:
                os.close(iDirectory)
    except registryManager.RegistryCoordinationError as error:
        raise ContainerCoordinationError(sProjectName, error) from error
    except OSError as error:
        raise ContainerCoordinationError(
            sProjectName, registryManager.RegistryCoordinationError(
                "Canonical lock directory could not be verified; "
                "ownership remains unknown."
            ),
        ) from error


def _fnAssertLockDirectoryCurrent(iDirectory):
    """Keep metadata changes on the fresh directory opened for this operation."""
    tOpened = os.fstat(iDirectory)
    tNamed = os.stat(_S_LOCK_DIRECTORY)
    if (tOpened.st_dev, tOpened.st_ino) != (tNamed.st_dev, tNamed.st_ino):
        raise registryManager.RegistryCoordinationError(
            "Canonical lock directory identity changed; ownership remains unknown."
        )


def _ffileOpenCanonicalMetadata(sPath, iDirectory, bCreate=False):
    """Open one regular canonical file relative to the held directory."""
    if iDirectory is None:
        raise registryManager.RegistryCoordinationError("Canonical lock directory is absent.")
    sName = os.path.basename(sPath)
    if sPath != os.path.join(_S_LOCK_DIRECTORY, sName):
        raise registryManager.RegistryCoordinationError("Invalid canonical metadata path.")
    iFlags = os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK
    if bCreate:
        iFlags |= os.O_CREAT
    iDescriptor = os.open(sName, iFlags, 0o600, dir_fd=iDirectory)
    try:
        tOpened = os.fstat(iDescriptor)
        if not stat.S_ISREG(tOpened.st_mode) or tOpened.st_nlink != 1:
            raise registryManager.RegistryCoordinationError(
                "Canonical lock metadata is not a single-link regular file."
            )
        return os.fdopen(iDescriptor, "r+", encoding="utf-8")
    except BaseException:
        os.close(iDescriptor)
        raise


def _fbCanonicalMetadataCurrent(fileHandle, sPath, iDirectory):
    """Compare the held canonical inode with its non-following directory entry."""
    _fnAssertLockDirectoryCurrent(iDirectory)
    tOpened = os.fstat(fileHandle.fileno())
    tNamed = os.stat(os.path.basename(sPath), dir_fd=iDirectory, follow_symlinks=False)
    return stat.S_ISREG(tNamed.st_mode) and tOpened.st_nlink == 1 and (
        tOpened.st_dev, tOpened.st_ino,
    ) == (tNamed.st_dev, tNamed.st_ino)


def _fdictReapOrReadCanonicalMetadata(fileHandle, sPath, iDirectory):
    """Re-read liveness and named identity under the coordinator before unlink."""
    dictHolder = _fdictReadHolderFromHandle(fileHandle)
    if not _fbClaimIsStale(dictHolder):
        return dictHolder
    if not _fbCanonicalMetadataCurrent(fileHandle, sPath, iDirectory):
        raise registryManager.RegistryCoordinationError(
            "Canonical lock inode changed before stale unlink; no absence established."
        )
    os.unlink(os.path.basename(sPath), dir_fd=iDirectory)
    return {}


class ContainerQuarantinedError(ContainerLockedError):
    """Raised when the operation journal quarantines a container.

    Subclasses :class:`ContainerLockedError` so every existing refusal
    path fails closed on a quarantine, while carrying the journal's
    reason instead of a holder PID (there is no live holder — the
    hazard is a PAST operation that cannot be proven settled).
    """

    def __init__(self, sProjectName, sReason):
        self.sProjectName = sProjectName
        self.iHolderPid = 0
        self.iHolderPort = 0
        self.sReason = sReason
        RuntimeError.__init__(
            self, _fsDescribeQuarantine(sProjectName, sReason),
        )


def _fsDescribeQuarantine(sProjectName, sReason):
    """Return the quarantine sentence, in the vocabulary of the mode.

    A containerized researcher is told a past operation could not be
    proven settled and that reconciliation must run first — the
    container is the thing being held.

    A HOST researcher is told something different and more alarming,
    because it is: the work vaibify cannot prove has ended is running
    on the machine they are sitting at. So the host sentence names what
    is still detected, why ownership stays locked, the three things
    they can do about it, and — required by the weaker guarantee host
    mode is allowed to make — that a command which detached into its
    own session is invisible to all of this. Telling that researcher to
    reconcile "this container" would send them looking for one that
    does not exist.
    """
    from vaibify.config.registryManager import fbIsHostProject
    if not fbIsHostProject(sProjectName):
        return (
            f"Container '{sProjectName}' is quarantined: {sReason}. A "
            "journaled operation from a previous session could not be "
            "proven settled; reconciliation is required before this "
            "container can be claimed."
        )
    return (
        f"Host run not settled. Vaibify still detects the process group "
        f"it started for project '{sProjectName}': {sReason}. To prevent "
        "overlapping work in this project, ownership remains locked. "
        "Wait for it to finish, run "
        f"'vaibify reconcile {sProjectName}' to retry verification, or "
        f"'vaibify reconcile {sProjectName} --terminate-recorded' to "
        "terminate the processes vaibify recorded. Vaibify cannot "
        "detect processes that detached into a new session."
    )


class ContainerBusyOperationError(ContainerLockedError):
    """Raised when a journaled operation's holder is still alive.

    The flock was free (its hub died), but a recorded worker — a helper
    process or a Docker exec — is provably still running, so the
    container is in use, not quarantined.
    """

    def __init__(self, sProjectName, listBusyOperationIds):
        self.sProjectName = sProjectName
        self.iHolderPid = 0
        self.iHolderPort = 0
        self.listBusyOperationIds = list(listBusyOperationIds)
        RuntimeError.__init__(
            self,
            f"Container '{sProjectName}' still has "
            f"{len(self.listBusyOperationIds)} journaled operation(s) "
            "running; it is in use until they finish.",
        )


class InvalidProjectNameError(ValueError):
    """Raised when a project name fails validation for lock operations."""


class LifecycleLockedError(RuntimeError):
    """Raised when another operation holds a name's lifecycle lock."""

    def __init__(self, sProjectName, sOperation, iHolderPid):
        self.sProjectName = sProjectName
        self.sOperation = sOperation
        self.iHolderPid = iHolderPid
        super().__init__(
            f"'{sProjectName}' is being {sOperation} by another vaibify "
            "process; try again when it finishes."
        )


def fbIsValidProjectName(sProjectName):
    """Return True if the name is safe to use in the lock file path."""
    return pidFileRegistry.fbIsSafeRegistryName(sProjectName)


def _fnValidateProjectName(sProjectName):
    """Raise InvalidProjectNameError when the name is unsafe."""
    if not fbIsValidProjectName(sProjectName):
        raise InvalidProjectNameError(
            f"Invalid project name for lock: {sProjectName!r}"
        )


def fsLockPathFor(sProjectName):
    """Return the lock file path for a given container name."""
    _fnValidateProjectName(sProjectName)
    return os.path.join(_S_LOCK_DIRECTORY, f"{sProjectName}{_S_LOCK_SUFFIX}")


def fsGetLockDirectory():
    """Return the lock directory, read at call time so a redirect applies.

    Every lock-file writer builds its path through this one constant;
    the test suite redirects the constant, so a writer that reads it
    here lands inside the redirect instead of the real home.
    """
    return _S_LOCK_DIRECTORY


def _fnEnsureLockDirectory():
    """Create ~/.vaibify/locks/ with mode 0o700 if missing."""
    pidFileRegistry.fnEnsureDirectory(_S_LOCK_DIRECTORY)


def _fdictBuildHolderPayload(sProjectName, iPort):
    """Return the JSON-serializable holder info for a new claim."""
    return {
        "iPid": os.getpid(),
        "iPort": iPort,
        "sStartedIso": fsNowClaimIso(),
        "sProjectName": sProjectName,
    }


def _ffileOpenLockFileNoFollow(sPath):
    """Open the lock path with O_NOFOLLOW so symlinks are rejected."""
    return pidFileRegistry.ffileOpenNoFollow(sPath)


def ffileAcquireContainerLock(sProjectName, iPort, connectionDocker=None):
    """Acquire an exclusive lock on the container and return the fd.

    Raises ``InvalidProjectNameError`` if ``sProjectName`` is unsafe,
    or ``ContainerLockedError`` if a live process holds the lock. A
    claim whose recorded holder PID no longer exists is reaped and
    taken over silently — UNLESS the container's operation journal is
    unsettled: the journal is examined while the fresh flock is held
    (atomically with it), and a quarantined container is refused with
    ``ContainerQuarantinedError`` despite the freed flock, overriding
    the silent dead-PID reap. A journaled operation whose holder is
    provably alive refuses with ``ContainerBusyOperationError``.
    ``connectionDocker``, when available, lets the journal's automatic
    tier verify Docker-side operations instead of failing closed.

    The returned file handle must be kept open for the duration of the
    claim; passing it to ``fnReleaseContainerLock`` releases it.
    """
    _fnValidateProjectName(sProjectName)
    _fnEnsureLockDirectory()
    sPath = fsLockPathFor(sProjectName)
    for _ in range(_I_MAX_ACQUIRE_ATTEMPTS):
        fileHandle = _ffileTryAcquireFlock(sPath, sProjectName, iPort)
        if fileHandle is not None:
            return _ffileRefuseUnsettledJournal(
                fileHandle, sProjectName, connectionDocker,
            )
    raise ContainerLockedError(sProjectName, 0, 0)


def _ffileRefuseUnsettledJournal(fileHandle, sProjectName, connectionDocker):
    """Refuse a freshly-flocked container whose journal is not settled.

    Runs while the flock is held, so it can never race a normal
    completion clearing its own record. On refusal the flock is
    released before raising, leaving the container for reconciliation.
    """
    try:
        dictResolution = operationJournal.fdictResolveContainerJournal(
            sProjectName, connectionDocker,
        )
    except Exception:
        fnReleaseContainerLock(fileHandle)
        raise
    if dictResolution["sResolution"] == operationJournal.S_RESOLUTION_QUARANTINED:
        fnReleaseContainerLock(fileHandle)
        raise ContainerQuarantinedError(
            sProjectName, dictResolution["sQuarantineReason"],
        )
    if dictResolution["sResolution"] == operationJournal.S_RESOLUTION_BUSY:
        fnReleaseContainerLock(fileHandle)
        raise ContainerBusyOperationError(
            sProjectName, dictResolution["listBusyOperationIds"],
        )
    return fileHandle


def ffileAcquireReconciliationLock(sProjectName, iPort):
    """Acquire the exclusive reconciliation lock and return the handle.

    The reconciliation lock IS the same cross-process arbitration
    primitive the claim path uses — this container's flock — taken in
    the same stated order: both paths acquire the flock FIRST, then act
    on the journal (a claim examines it and refuses an unsettled set; a
    reconciliation proves the set settled and clears the marker LAST,
    before releasing). Serializing on one flock is what makes
    reconcile-versus-claim atomic (design §8, case 35): while a
    reconciliation holds it, a concurrent claim is refused as locked;
    while a live hub holds it, this acquisition raises
    ``ContainerLockedError`` and the caller must route the
    reconciliation to that hub over its host control socket instead.

    Unlike :func:`ffileAcquireContainerLock`, the journal gate is NOT
    applied — refusing a quarantined container here would make every
    quarantine permanently unclearable.
    """
    _fnValidateProjectName(sProjectName)
    _fnEnsureLockDirectory()
    sPath = fsLockPathFor(sProjectName)
    for _ in range(_I_MAX_ACQUIRE_ATTEMPTS):
        fileHandle = _ffileTryAcquireFlock(sPath, sProjectName, iPort)
        if fileHandle is not None:
            return fileHandle
    raise ContainerLockedError(sProjectName, 0, 0)


def _ffileTryAcquireFlock(sPath, sProjectName, iPort):
    """Publish a claim or inspect/reap its holder under the short coordinator."""
    fileHandle = None
    bRetained = False
    try:
        with _fcontextHoldCanonicalMetadata(sProjectName) as iDirectory:
            fileHandle = _ffileOpenCanonicalMetadata(sPath, iDirectory, bCreate=True)
            try:
                fcntl.flock(fileHandle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                _fnReapDeadHolderOrRaise(fileHandle, sPath, sProjectName, iDirectory)
                return None
            if not _fbCanonicalMetadataCurrent(fileHandle, sPath, iDirectory):
                return None
            pidFileRegistry.fnWritePayload(
                fileHandle, _fdictBuildHolderPayload(sProjectName, iPort),
            )
            if not _fbCanonicalMetadataCurrent(fileHandle, sPath, iDirectory):
                return None
        bRetained = True
        return fileHandle
    finally:
        if fileHandle is not None and not bRetained:
            fileHandle.close()


def _fnReapDeadHolderOrRaise(fileHandle, sPath, sProjectName, iDirectory):
    """Retain the descriptor through stale revalidation and any canonical unlink."""
    try:
        dictHolder = _fdictReapOrReadCanonicalMetadata(fileHandle, sPath, iDirectory)
        if dictHolder:
            raise ContainerLockedError(
                sProjectName, dictHolder.get("iPid", 0), dictHolder.get("iPort", 0),
            )
    finally:
        fileHandle.close()


def _fbClaimIsStale(dictHolder):
    """Return True when the recorded holder process has exited.

    A payload without a positive integer PID is treated as live: it
    may belong to a holder that flocked but has not yet written its
    identity, and breaking that lock would race a real acquisition.
    The recorded ``sStartedIso`` lets a recycled PID be detected; a
    payload missing it falls back to the bare PID-existence check.
    """
    iPid = dictHolder.get("iPid", 0)
    if not fbIsUsablePid(iPid):
        return False
    return not fbIsProcessAliveSince(iPid, dictHolder.get("sStartedIso"))


def _fbHandleMatchesPath(fileHandle, sPath):
    """Return True when the open handle is still the file at sPath."""
    try:
        statHandle = os.fstat(fileHandle.fileno())
        statPath = os.stat(sPath)
    except OSError:
        return False
    return (statHandle.st_ino, statHandle.st_dev) == (
        statPath.st_ino, statPath.st_dev,
    )


def fnReapStaleContainerLocks(
    connectionDocker=None, fnTerminateOrphanedTerminals=None,
):
    """Remove lock files whose recorded holder process has exited.

    Called at hub startup and on every container-list refresh so a
    claim orphaned by a killed vaibify server (its flock leaked into
    a surviving file descriptor) never blocks a fresh session. Live
    claims are never touched.

    Also runs the operation journal's automatic probe tier over every
    journaled container. Reaping frees only the FLOCK of a dead
    holder; a journal record that cannot be proven settled keeps the
    container quarantined regardless, because acquisition consults the
    journal itself. This pass exists so provably-dead, provably-settled
    leftovers are cleared (with a logged note) on the same cadence the
    lock reaper already runs: startup and each container-list refresh.

    ``fnTerminateOrphanedTerminals(sProjectName, connectionDocker)``,
    when given, is called for every container whose flock is FREE
    before its journal is resolved: a free flock is proof that the hub
    owning the container has died, so the terminals it left are ended,
    with proof, instead of holding the container "busy" forever. It
    is injected because this module must not import the gui package.
    """
    try:
        _fnReapCanonicalMetadata()
    except ContainerCoordinationError as error:
        logging.getLogger(__name__).warning(
            "Canonical metadata reap and journal probe held: %s", error,
        )
        return
    _fnAutoProbeJournaledContainers(
        connectionDocker, fnTerminateOrphanedTerminals,
    )


def _fnReapCanonicalMetadata():
    """Re-read each stale candidate under the same metadata coordinator."""
    with _fcontextHoldCanonicalMetadata("") as iDirectory:
        if iDirectory is None:
            return
        for sName in sorted(os.listdir(iDirectory)):
            if not sName.endswith(_S_LOCK_SUFFIX):
                continue
            sPath = os.path.join(_S_LOCK_DIRECTORY, sName)
            try:
                fileHandle = _ffileOpenCanonicalMetadata(sPath, iDirectory)
            except FileNotFoundError:
                continue
            try:
                _fdictReapOrReadCanonicalMetadata(fileHandle, sPath, iDirectory)
            finally:
                fileHandle.close()


def _fnAutoProbeJournaledContainers(
    connectionDocker, fnTerminateOrphanedTerminals=None,
):
    """Run the journal's automatic resolution for every journaled name."""
    for sProjectName in operationJournal.flistJournaledContainerNames():
        if not fbIsValidProjectName(sProjectName):
            continue
        _fnAutoProbeOneJournaledContainer(
            sProjectName, connectionDocker, fnTerminateOrphanedTerminals,
        )


def _fnAutoProbeOneJournaledContainer(
    sProjectName, connectionDocker, fnTerminateOrphanedTerminals=None,
):
    """Resolve one container's journal, under its flock when one exists.

    A held flock means a live vaibify process owns the container and
    manages its own journal, so the probe skips it; a free flock is
    taken for the duration of the resolution so the probe can never
    race an acquisition examining the same records. When no lock file
    exists at all there is no holder to race beyond the atomicity the
    journal's own writes provide, so the resolution runs directly
    rather than creating a lock file as a side effect.

    The orphan terminator runs BETWEEN taking the flock and the
    resolve, never inside it: the resolve holds the journal's
    non-reentrant write lock, and settling a record takes it again.
    """
    sPath = fsLockPathFor(sProjectName)
    if not os.path.exists(sPath):
        _fnTerminateOrphansThenResolve(
            sProjectName, connectionDocker, fnTerminateOrphanedTerminals,
        )
        return
    try:
        fileHandle = _ffileOpenLockFileNoFollow(sPath)
    except OSError:
        return
    try:
        try:
            fcntl.flock(fileHandle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return
        try:
            _fnTerminateOrphansThenResolve(
                sProjectName, connectionDocker, fnTerminateOrphanedTerminals,
            )
        finally:
            fcntl.flock(fileHandle, fcntl.LOCK_UN)
    finally:
        fileHandle.close()


def _fnTerminateOrphansThenResolve(
    sProjectName, connectionDocker, fnTerminateOrphanedTerminals,
):
    """End a dead hub's terminals, with proof, then resolve the journal."""
    if fnTerminateOrphanedTerminals is not None:
        fnTerminateOrphanedTerminals(sProjectName, connectionDocker)
    operationJournal.fdictResolveContainerJournal(
        sProjectName, connectionDocker,
    )


def _fbLockFileIsStale(sPath):
    """Return True when a lock file's recorded holder process has exited."""
    try:
        fileHandle = _ffileOpenLockFileNoFollow(sPath)
    except OSError:
        return False
    try:
        dictHolder = _fdictReadHolderFromHandle(fileHandle)
    finally:
        fileHandle.close()
    return _fbClaimIsStale(dictHolder)


def fnReleaseContainerLock(fileHandle):
    """Release a lock previously acquired via ffileAcquireContainerLock."""
    try:
        fcntl.flock(fileHandle, fcntl.LOCK_UN)
    finally:
        fileHandle.close()


def _fdictReadHolderFromHandle(fileHandle):
    """Best-effort read of holder JSON from an open lock file."""
    return pidFileRegistry.fdictReadPayloadFromHandle(fileHandle)


def flistReadAllLockHolders():
    """Return a complete holder observation, or explicitly refuse metadata contention."""
    listHolders = []
    with _fcontextHoldCanonicalMetadata("") as iDirectory:
        if iDirectory is None:
            return []
        for sName in sorted(os.listdir(iDirectory)):
            if sName.endswith(_S_LOCK_SUFFIX):
                _fnAppendLockHolderRecord(
                    listHolders, os.path.join(_S_LOCK_DIRECTORY, sName), iDirectory,
                )
    return listHolders


def _fnAppendLockHolderRecord(listHolders, sPath, iDirectory=None):
    """Append a record only for a lock genuinely held by a live process.

    Held-ness is decided by the flock (matching ``fdictReadLockHolder``
    and the GUI): a released lock whose file still lingers is not
    reported, so ``vaibify sessions`` never shows a freed container as
    held.
    """
    dictHolder = (
        _fdictHeldLockHolder(sPath) if iDirectory is None
        else _fdictHeldCanonicalMetadata(sPath, iDirectory)
    )
    if not dictHolder:
        return
    listHolders.append({
        "sProjectName": dictHolder.get("sProjectName"),
        "iPid": dictHolder.get("iPid"),
        "iPort": dictHolder.get("iPort"),
        "sStartedIso": dictHolder.get("sStartedIso"),
    })


def fdictReadLockHolder(sProjectName):
    """Return holder info if another live process holds the lock.

    Returns an empty dict when the lock file is absent, stale, held
    by the current process (comparing against ``os.getpid()``), or
    the name fails validation. A held flock whose recorded holder
    PID is dead is reaped on the spot and reported as unheld, so a
    container-list refresh recovers orphaned claims by itself.
    """
    if not fbIsValidProjectName(sProjectName):
        return {}
    sPath = fsLockPathFor(sProjectName)
    dictHolder = _fdictHeldLockHolder(sPath)
    if dictHolder.get("iPid") == os.getpid():
        return {}
    return dictHolder


def _fdictHeldLockHolder(sPath):
    """Read a holder under the coordinator; contention is explicitly unknown."""
    with _fcontextHoldCanonicalMetadata(os.path.basename(sPath)[:-len(_S_LOCK_SUFFIX)]) as iDirectory:
        if iDirectory is None:
            return {}
        return _fdictHeldCanonicalMetadata(sPath, iDirectory)


def _fdictHeldCanonicalMetadata(sPath, iDirectory):
    """Inspect the current canonical inode under an already-held coordinator."""
    try:
        fileHandle = _ffileOpenCanonicalMetadata(sPath, iDirectory)
    except FileNotFoundError:
        return {}
    try:
        if not _fbCanonicalMetadataCurrent(fileHandle, sPath, iDirectory):
            raise registryManager.RegistryCoordinationError(
                "Canonical lock identity changed; holder remains unknown."
            )
        try:
            fcntl.flock(fileHandle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return _fdictHolderUnlessStale(fileHandle, sPath, iDirectory)
        fcntl.flock(fileHandle, fcntl.LOCK_UN)
        return {}
    finally:
        fileHandle.close()


def _fdictHolderUnlessStale(fileHandle, sPath, iDirectory):
    """Use fresh liveness/identity; stale holder removal never escapes the coordinator."""
    return _fdictReapOrReadCanonicalMetadata(fileHandle, sPath, iDirectory)


def fbContainerLockIsHeld(sProjectName):
    """Return True when some process holds the container's flock now.

    A read for the remnant scanner's peer-hub safety: a container whose
    flock is held, by this hub or another, has a live owner, and
    nothing in it may be listed for removal. No lock file means no
    holder. The probe takes the flock non-blockingly and releases it
    at once, so it never waits and never keeps anything.
    """
    sPath = fsLockPathFor(sProjectName)
    if not os.path.exists(sPath):
        return False
    try:
        fileHandle = _ffileOpenLockFileNoFollow(sPath)
    except OSError:
        return True
    try:
        try:
            fcntl.flock(fileHandle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return True
        fcntl.flock(fileHandle, fcntl.LOCK_UN)
        return False
    finally:
        fileHandle.close()


# ---------------------------------------------------------------------
# The per-name lifecycle lock.
#
# The session lock above says which hub is USING an environment. The
# lifecycle lock says that an operation is changing what the name owns
# -- creating or removing its container, its volumes or its image tags,
# or rewriting its registry entry -- so that two such operations, or a
# rename and a start, can never interleave. It is taken non-blocking, so
# it cannot deadlock, and its files are never unlinked: unlinking a
# file whose flock is held lets another process lock a new inode at the
# same path, which is the race the lock exists to close.
# ---------------------------------------------------------------------


def fsGetLifecycleLockDirectory():
    """Return the lifecycle-lock directory, read at call time."""
    return _S_LIFECYCLE_LOCK_DIRECTORY


def fsLifecycleLockPathFor(sProjectName):
    """Return the lifecycle-lock file path for a given name."""
    _fnValidateProjectName(sProjectName)
    return os.path.join(
        fsGetLifecycleLockDirectory(), f"{sProjectName}{_S_LOCK_SUFFIX}",
    )


def ffileTakeLifecycleLock(sProjectName, sOperation):
    """Take the name's lifecycle lock without waiting; return its handle.

    ``sOperation`` is the past participle a refusal reads back to the
    researcher ("started", "renamed"). Raises ``LifecycleLockedError``
    naming the operation in progress when any open file description --
    in another process or in this one -- holds the lock.
    """
    sPath = fsLifecycleLockPathFor(sProjectName)
    pidFileRegistry.fnEnsureDirectory(fsGetLifecycleLockDirectory())
    fileHandle = pidFileRegistry.ffileOpenNoFollow(sPath)
    try:
        fcntl.flock(fileHandle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        dictHolder = pidFileRegistry.fdictReadPayloadFromHandle(fileHandle)
        fileHandle.close()
        raise LifecycleLockedError(
            sProjectName, dictHolder.get("sOperation") or "changed",
            dictHolder.get("iPid", 0),
        )
    if sOperation in SET_OPERATIONS_REFUSED_WHILE_STAGING and (
            fbStagingLockHeld(sProjectName)):
        fnReleaseLifecycleLock(fileHandle)
        raise StagedBuildInProgressError(sProjectName)
    pidFileRegistry.fnWritePayload(fileHandle, {
        "iPid": os.getpid(),
        "sOperation": sOperation,
        "sStartedIso": fsNowClaimIso(),
        "sProjectName": sProjectName,
    })
    return fileHandle


def fnReleaseLifecycleLock(fileHandle):
    """Release a lifecycle lock; the file itself is left in place."""
    try:
        fcntl.flock(fileHandle, fcntl.LOCK_UN)
    finally:
        fileHandle.close()


@contextlib.contextmanager
def fcontextHoldLifecycleLock(sProjectName, sOperation):
    """Hold the name's lifecycle lock for the body of a ``with``."""
    fileHandle = ffileTakeLifecycleLock(sProjectName, sOperation)
    try:
        yield fileHandle
    finally:
        fnReleaseLifecycleLock(fileHandle)


def flistTakeLifecycleLocks(listProjectNames, sOperation):
    """Take several names' lifecycle locks in the order given; return them.

    A transaction over two names (a rename, a promotion) takes the OLD
    name's lock and then the NEW name's, always in that order; with
    non-blocking acquisition no order can deadlock, and a fixed one
    makes a refusal name the same operation every time. A name listed
    twice is taken once. When one is refused, those already taken are
    released before ``LifecycleLockedError`` propagates.
    """
    listHandles = []
    try:
        for sProjectName in dict.fromkeys(listProjectNames):
            listHandles.append(
                ffileTakeLifecycleLock(sProjectName, sOperation))
    except LifecycleLockedError:
        fnReleaseLifecycleLocks(listHandles)
        raise
    return listHandles


def fnReleaseLifecycleLocks(listHandles):
    """Release locks from ``flistTakeLifecycleLocks``, newest first."""
    for fileHandle in reversed(listHandles):
        fnReleaseLifecycleLock(fileHandle)


@contextlib.contextmanager
def fcontextHoldLifecycleLocks(listProjectNames, sOperation):
    """Hold several names' lifecycle locks for the body of a ``with``."""
    listHandles = flistTakeLifecycleLocks(listProjectNames, sOperation)
    try:
        yield listHandles
    finally:
        fnReleaseLifecycleLocks(listHandles)


def fnRefuseWhileLifecycleLockHeld(sProjectName):
    """Raise ``LifecycleLockedError`` if an operation holds the name now.

    For an entry point that changes nothing the name owns but must not
    begin while something else does (a claim): the lock is taken and
    released at once, so nothing waits and nothing is kept.
    """
    fnReleaseLifecycleLock(ffileTakeLifecycleLock(sProjectName, "checked"))


# ---------------------------------------------------------------------
# The staging lock
# ---------------------------------------------------------------------
# A Rebuild builds beside the running container, under staged tags
# (``<name>:next-*``), and switches only when the build has succeeded.
# Holding the LIFECYCLE lock for that build would lock the researcher
# out of reopening, starting or stopping the container they are still
# working in, so a staged build holds this second lock instead. The
# operations that rewrite what the name's tags, container or registry
# entry mean refuse while it is held; start, stop and claim do not,
# because a staged build touches none of what they touch. Each lock is
# checked by the other's holder after it is taken, so neither order of
# arrival lets the two interleave.

_S_STAGING_LOCK_DIRECTORY = os.path.expanduser("~/.vaibify/stagingLocks")

# The past participles ``ffileTakeLifecycleLock`` is given by the
# operations a staged build must not run beside.
SET_OPERATIONS_REFUSED_WHILE_STAGING = frozenset({
    "renamed", "deleted", "removed", "containerized",
    "returned to host mode", "promoted", "tagged", "switched",
    "reconciled", "repaired", "built",
})


class StagedBuildInProgressError(LifecycleLockedError):
    """Raised when a staged rebuild holds the name an operation needs."""

    def __init__(self, sProjectName):
        RuntimeError.__init__(
            self, f"A rebuild of '{sProjectName}' is in progress.")
        self.sProjectName = sProjectName
        self.sOperation = "rebuilt"
        self.iHolderPid = 0


def fsStagingLockPathFor(sProjectName):
    """Return the staging-lock file path for a given name."""
    _fnValidateProjectName(sProjectName)
    return os.path.join(
        _S_STAGING_LOCK_DIRECTORY, f"{sProjectName}{_S_LOCK_SUFFIX}",
    )


def fbStagingLockHeld(sProjectName):
    """Return True while a staged rebuild of the name holds its lock."""
    sPath = fsStagingLockPathFor(sProjectName)
    if not os.path.exists(sPath):
        return False
    fileHandle = pidFileRegistry.ffileOpenNoFollow(sPath)
    try:
        fcntl.flock(fileHandle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        fileHandle.close()
        return True
    fnReleaseLifecycleLock(fileHandle)
    return False


def ffileTakeStagingLock(sProjectName):
    """Take the name's staging lock without waiting; return its handle.

    Refused when a staged rebuild already holds it, and when an
    operation holds the name's lifecycle lock: that operation may be
    moving the very tags a staged build is about to write beside.
    """
    sPath = fsStagingLockPathFor(sProjectName)
    pidFileRegistry.fnEnsureDirectory(_S_STAGING_LOCK_DIRECTORY)
    fileHandle = pidFileRegistry.ffileOpenNoFollow(sPath)
    try:
        fcntl.flock(fileHandle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        fileHandle.close()
        raise StagedBuildInProgressError(sProjectName)
    try:
        fnRefuseWhileLifecycleLockHeld(sProjectName)
    except LifecycleLockedError:
        fnReleaseLifecycleLock(fileHandle)
        raise
    return fileHandle


@contextlib.contextmanager
def fcontextHoldStagingLock(sProjectName):
    """Hold the name's staging lock for the body of a ``with``."""
    fileHandle = ffileTakeStagingLock(sProjectName)
    try:
        yield fileHandle
    finally:
        fnReleaseLifecycleLock(fileHandle)
