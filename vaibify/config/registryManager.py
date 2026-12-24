"""Global project registry at ~/.vaibify/registry.json."""

import asyncio
import contextlib
import contextvars
import fcntl
import stat
import json
import os
import shutil
import time
import uuid

_S_REGISTRY_DIRECTORY = os.path.expanduser("~/.vaibify")
_S_REGISTRY_PATH = os.path.join(_S_REGISTRY_DIRECTORY, "registry.json")
_S_LOCK_PATH = os.path.join(_S_REGISTRY_DIRECTORY, "registry.lock")
_F_COORDINATOR_WAIT_SECONDS = 1.0
_F_COORDINATOR_POLL_SECONDS = 0.01
_CONTEXT_COORDINATOR_DEADLINE = contextvars.ContextVar("coordinatorDeadline", default=None)


class RegistryCoordinationError(RuntimeError):
    """Canonical metadata cannot be observed or changed under its coordinator."""

    def __init__(self, sReason, bBusy=False):
        self.bBusy = bBusy
        super().__init__(sReason)


@contextlib.contextmanager
def fcontextLimitCoordinatorWait():
    """Share one deadline across a request and its asyncio.to_thread calls."""
    fDeadline = _CONTEXT_COORDINATOR_DEADLINE.get()
    if fDeadline is not None:
        yield fDeadline
        return
    fDeadline = time.monotonic() + _F_COORDINATOR_WAIT_SECONDS
    token = _CONTEXT_COORDINATOR_DEADLINE.set(fDeadline)
    try:
        yield fDeadline
    finally:
        _CONTEXT_COORDINATOR_DEADLINE.reset(token)


def _fbWaitToRetryCoordinator(fDeadline):
    """Yield only a worker or CLI thread. The hub must first drop its async locks."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        fRemaining = fDeadline - time.monotonic()
        if fRemaining > 0:
            time.sleep(min(_F_COORDINATOR_POLL_SECONDS, fRemaining))
            return time.monotonic() < fDeadline
    return False


def _fnAcquireRegistryCoordinator(fileHandle):
    """Retry only a contended metadata flock, before any protected work."""
    with fcontextLimitCoordinatorWait() as fDeadline:
        while True:
            try:
                fcntl.flock(fileHandle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return
            except BlockingIOError as error:
                if not _fbWaitToRetryCoordinator(fDeadline):
                    raise RegistryCoordinationError(
                        "Canonical lock metadata is busy; retry after the current "
                        "registry or handover operation finishes.", bBusy=True,
                    ) from error


def fnWaitForRegistryCoordinator():
    """Wait in a worker without carrying a lock into the hub's claim transaction."""
    with fcontextHoldRegistryCoordinator():
        pass


@contextlib.contextmanager
def fcontextHoldRegistryCoordinator():
    """Take the metadata coordinator without truncating it or sleeping on a loop."""
    sDirectory = os.path.dirname(_S_LOCK_PATH)
    iDirectory = None
    fileHandle = None
    try:
        os.makedirs(sDirectory, exist_ok=True)
        iDirectory = os.open(sDirectory, os.O_RDONLY | os.O_DIRECTORY)
        iDescriptor = os.open(
            os.path.basename(_S_LOCK_PATH),
            os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK,
            0o600, dir_fd=iDirectory,
        )
        try:
            fileHandle = os.fdopen(iDescriptor, "r+", encoding="utf-8")
        except BaseException:
            os.close(iDescriptor)
            raise
        _fnAssertCoordinatorCurrent(fileHandle, iDirectory, sDirectory)
        _fnAcquireRegistryCoordinator(fileHandle)
        iOwnerPid = os.getpid()
        try:
            _fnAssertCoordinatorCurrent(fileHandle, iDirectory, sDirectory)
            yield
            _fnAssertCoordinatorCurrent(fileHandle, iDirectory, sDirectory)
        finally:
            # A fork can keep the open file description alive after close.
            if os.getpid() == iOwnerPid:
                fcntl.flock(fileHandle, fcntl.LOCK_UN)
    except OSError as error:
        raise RegistryCoordinationError(
            "Canonical lock metadata could not be verified; no ownership "
            "or absence was established. Retry after resolving the filesystem error."
        ) from error
    finally:
        try:
            try:
                if fileHandle is not None:
                    fileHandle.close()
            finally:
                if iDirectory is not None:
                    os.close(iDirectory)
        except OSError as error:
            raise RegistryCoordinationError(
                "Canonical coordinator close failed; metadata ownership remains unknown."
            ) from error


def _fnAssertCoordinatorCurrent(fileHandle, iDirectory, sDirectory):
    """Refuse a replaced directory, symlink or unlinked coordinator inode."""
    tDirectory = os.fstat(iDirectory)
    tCurrentDirectory = os.stat(sDirectory)
    tHandle = os.fstat(fileHandle.fileno())
    tNamed = os.stat(
        os.path.basename(_S_LOCK_PATH), dir_fd=iDirectory,
        follow_symlinks=False,
    )
    if (tDirectory.st_dev, tDirectory.st_ino) != (
        tCurrentDirectory.st_dev, tCurrentDirectory.st_ino,
    ) or not stat.S_ISREG(tHandle.st_mode) or tHandle.st_nlink != 1 or (
        tHandle.st_dev, tHandle.st_ino,
    ) != (tNamed.st_dev, tNamed.st_ino):
        raise RegistryCoordinationError(
            "Canonical lock coordinator identity changed; ownership remains unverified."
        )


class RegistryUnreadableError(RuntimeError):
    """The registry file exists but cannot be read as a registry.

    Raised instead of writing: a registration over an unreadable file
    would replace every project entry and every image-source record
    with a one-entry registry. Deliberately not a ``ValueError`` (the
    callers read that as "already registered") and not an ``OSError``.
    """


def _fdictParseRegistryFile():
    """Return the registry on disk; raise ValueError or OSError if unreadable."""
    with open(_S_REGISTRY_PATH, "r", encoding="utf-8") as fileHandle:
        dictRegistry = json.load(fileHandle)
    if not isinstance(dictRegistry, dict):
        raise ValueError("the registry is not a JSON object")
    dictRegistry.setdefault("listProjects", [])
    if not isinstance(dictRegistry["listProjects"], list):
        raise ValueError("the registry's listProjects is not a list")
    return dictRegistry


def fdictLoadRegistry():
    """Read the registry file and return its contents.

    A reader that cannot parse the file answers an empty registry and
    writes nothing, so the file on disk is untouched. Every writer goes
    through :func:`_fdictLoadRegistryForUpdate` instead.

    Returns
    -------
    dict
        Registry dict with key ``listProjects``.
    """
    if not os.path.isfile(_S_REGISTRY_PATH):
        return {"listProjects": []}
    try:
        return _fdictParseRegistryFile()
    except (ValueError, OSError):
        return {"listProjects": []}


def fdictLoadRegistryOrRaise():
    """Return the registry, raising ValueError or OSError if it is unreadable.

    For a reader whose safe answer to "unreadable" is not "no projects":
    :func:`fdictLoadRegistry` answers an empty registry for a file it
    cannot parse, which reads as "nothing is registered" to a caller
    that must then assume the worst. A missing file is a registry with
    nothing in it, as there.
    """
    if not os.path.isfile(_S_REGISTRY_PATH):
        return {"listProjects": []}
    return _fdictParseRegistryFile()


def _fdictLoadRegistryForUpdate():
    """Return the registry a writer will modify, refusing an unreadable file.

    Raises
    ------
    RegistryUnreadableError
        When the file exists but cannot be parsed or read. The file is
        copied beside itself first and left in place.
    """
    if not os.path.isfile(_S_REGISTRY_PATH):
        return {"listProjects": []}
    try:
        return _fdictParseRegistryFile()
    except (ValueError, OSError) as error:
        sBackupSentence = _fsBackUpUnreadableRegistry()
        raise RegistryUnreadableError(
            f"The project registry at {_S_REGISTRY_PATH} cannot be read "
            f"({error}), so nothing was written. {sBackupSentence} "
            "Repair or move the file, then try again."
        ) from error


def _fsBackUpUnreadableRegistry():
    """Copy the unreadable registry beside itself; name the copy in a sentence."""
    sBackupPath = (
        f"{_S_REGISTRY_PATH}.unreadable-"
        f"{time.strftime('%Y%m%dT%H%M%S', time.gmtime())}.bak"
    )
    try:
        shutil.copy2(_S_REGISTRY_PATH, sBackupPath)
    except OSError as error:
        return f"A backup copy could not be made ({error})."
    return f"A copy was kept at {sBackupPath}."


def fnSaveRegistry(dictRegistry):
    """Write the registry dict atomically to disk.

    Uses a file lock to prevent concurrent writes from
    losing updates.

    Parameters
    ----------
    dictRegistry : dict
        Registry dict with key ``listProjects``.
    """
    os.makedirs(_S_REGISTRY_DIRECTORY, exist_ok=True)
    with _ffileOpenRegistryLock():
        _fdictLoadRegistryForUpdate()
        _fnWriteRegistryAtomic(dictRegistry)


def _ffileOpenRegistryLock():
    """Open and acquire an exclusive lock for registry writes."""
    fileHandle = open(_S_LOCK_PATH, "w", encoding="utf-8")
    fcntl.flock(fileHandle, fcntl.LOCK_EX)
    return fileHandle


def _fnMutateRegistryLocked(fnMutateRegistry):
    """Run a read-modify-write of the registry under the exclusive lock.

    Reading before taking the lock lets two concurrent registrations
    both pass their duplicate checks against the same stale snapshot
    and the second write silently keep both entries — so the read, the
    check, the mutation, and the write must all happen while the lock
    is held. ``fnMutateRegistry`` may raise to abandon the write; the
    lock is released either way.
    """
    os.makedirs(_S_REGISTRY_DIRECTORY, exist_ok=True)
    with _ffileOpenRegistryLock():
        dictRegistry = _fdictLoadRegistryForUpdate()
        fnMutateRegistry(dictRegistry)
        _fnWriteRegistryAtomic(dictRegistry)


def _fnWriteRegistryAtomic(dictRegistry):
    """Write the registry so the new content survives a power loss.

    The registry is the one record of which projects exist and what
    mode each is in; a conversion's switch is a single write of it.
    Atomic replacement alone protects readers, not the disk, so the
    durable writer syncs the bytes, renames, and syncs the directory.
    """
    from vaibify.config.durableFile import fnWriteFileDurably
    sContent = json.dumps(dictRegistry, indent=2) + "\n"
    fnWriteFileDurably(_S_REGISTRY_PATH, sContent.encode("utf-8"), iMode=0o644)


def fsDiscoverConfigInDirectory(sDirectory):
    """Find the vaibify config file in a project directory.

    Parameters
    ----------
    sDirectory : str
        Absolute path to the project directory.

    Returns
    -------
    str
        Absolute path to the config file found.

    Raises
    ------
    FileNotFoundError
        If no config file is found in the directory.
    """
    sPath = os.path.join(sDirectory, "vaibify.yml")
    if os.path.isfile(sPath):
        return sPath
    raise FileNotFoundError(
        f"No vaibify.yml found in {sDirectory}"
    )


def fnAddProject(sDirectory, sMode="container"):
    """Register a project directory in the global registry.

    Parameters
    ----------
    sDirectory : str
        Absolute path to the project directory.
    sMode : str
        ``"container"`` (the default) or ``"host"``. A host project's
        pipeline runs directly on this machine; its registry name is
        its resource id everywhere a container project carries a
        Docker id.

    Raises
    ------
    FileNotFoundError
        If no config file exists in the directory.
    ValueError
        If the project is already registered, or ``sMode`` is not a
        recognized mode.
    """
    if sMode not in ("container", "host"):
        raise ValueError(
            f"Unknown project mode {sMode!r}; expected 'container' "
            "or 'host'"
        )
    sAbsDirectory = os.path.abspath(sDirectory)
    sConfigPath = fsDiscoverConfigInDirectory(sAbsDirectory)
    sName = _fsProjectNameFromConfig(sConfigPath)
    sContainerName = sName
    dictProject = _fdictBuildProjectEntry(
        sName, sAbsDirectory, sConfigPath, sContainerName, sMode,
    )

    def fnAppendUnlessDuplicate(dictRegistry):
        _fnCheckNotDuplicate(dictRegistry, sName, sAbsDirectory)
        dictRegistry["listProjects"].append(dictProject)

    _fnMutateRegistryLocked(fnAppendUnlessDuplicate)


def _fsProjectNameFromConfig(sConfigPath):
    """Load config and return the project name the file declares.

    Registration is the one reader that asks the file for its name. A
    file already registered under another name is refused by the
    loader's name check; registering it again is the duplicate the
    caller refuses next, so the file's own name is answered and that
    refusal -- "already registered" -- is the one the researcher reads.
    """
    from vaibify.config.projectConfig import (
        EnvironmentNameDisagreementError, fconfigLoadFromFile,
    )
    try:
        return fconfigLoadFromFile(sConfigPath).sProjectName
    except EnvironmentNameDisagreementError as error:
        return error.sFileName


def _fnCheckNotDuplicate(dictRegistry, sName, sDirectory):
    """Raise ValueError on a name or physical-directory duplicate.

    Two registry entries must never resolve to one physical directory:
    locks, journals, and ownership are all name-keyed, so a directory
    registered under two names would grant two "exclusive" sessions on
    the same files.
    """
    for dictExisting in dictRegistry["listProjects"]:
        if dictExisting["sName"] == sName:
            raise ValueError(
                f"Container '{sName}' is already registered"
            )
        if _fbSamePhysicalDirectory(
            dictExisting["sDirectory"], sDirectory,
        ):
            raise ValueError(
                f"Directory '{sDirectory}' is already registered "
                f"as '{dictExisting['sName']}'"
            )


def _fbSamePhysicalDirectory(sExistingPath, sCandidatePath):
    """Return True when two paths name one physical directory.

    ``os.path.samefile`` compares inodes, which is what catches symlink
    aliases and case variants on macOS's case-insensitive filesystems —
    realpath *string* equality would miss the latter. The realpath
    fallback covers entries whose directory no longer exists on disk.
    """
    try:
        return os.path.samefile(sExistingPath, sCandidatePath)
    except OSError:
        return (
            os.path.realpath(sExistingPath)
            == os.path.realpath(sCandidatePath)
        )


def _fdictBuildProjectEntry(
    sName, sDirectory, sConfigPath, sContainerName, sMode,
):
    """Construct a registry entry dict.

    ``sMode`` is stored explicitly for new entries; entries written
    before host mode existed have no key, and an absent key reads as
    container mode everywhere (see :func:`fbIsHostProject`).
    """
    return {
        "sName": sName,
        "sDirectory": sDirectory,
        "sConfigPath": sConfigPath,
        "sContainerName": sContainerName,
        "sMode": sMode,
        # Random, immutable, host-only: the identity the remote-binding
        # record is keyed by. A rename keeps it; a re-registration
        # mints a new one with nothing attached (remoteBindings).
        "sProjectUuid": uuid.uuid4().hex,
    }


def fsProjectUuidFor(sName):
    """Return the project's stable identity, stamping it on first use.

    An entry written before the identity existed gets one the first
    time anything asks, under the registry lock, so every project has
    exactly one for the rest of its life. Never derived from the name.
    """
    dictProject = fdictGetProject(sName)
    if dictProject is None:
        raise KeyError(f"Project '{sName}' not found in registry")
    if dictProject.get("sProjectUuid"):
        return dictProject["sProjectUuid"]

    def fnStampMissingIdentities(dictRegistry):
        for dictEntry in dictRegistry["listProjects"]:
            if not dictEntry.get("sProjectUuid"):
                dictEntry["sProjectUuid"] = uuid.uuid4().hex

    _fnMutateRegistryLocked(fnStampMissingIdentities)
    return fdictGetProject(sName)["sProjectUuid"]


def fnRemoveProject(sName):
    """Remove a project from the registry by name.

    Parameters
    ----------
    sName : str
        Project name to remove.

    Raises
    ------
    KeyError
        If the project is not found.
    """
    from vaibify.config.imageOrigins import fnRemoveOriginRecord
    from vaibify.config.remoteBindings import flistDeleteBindings

    def fnRemoveByName(dictRegistry):
        listProjects = dictRegistry["listProjects"]
        listRemaining = [
            dictProject for dictProject in listProjects
            if dictProject["sName"] != sName
        ]
        if len(listRemaining) == len(listProjects):
            raise KeyError(
                f"Project '{sName}' not found in registry"
            )
        dictRegistry["listProjects"] = listRemaining
        # Un-registration is one of the three transitions that end an
        # origin record; the image itself is the daemon's to keep.
        fnRemoveOriginRecord(sName)
        # The remote bindings are the project's and end with it; a
        # re-registration mints a new identity with nothing attached.
        for dictProject in listProjects:
            if dictProject["sName"] == sName and dictProject.get("sProjectUuid"):
                flistDeleteBindings(dictProject["sProjectUuid"])

    _fnMutateRegistryLocked(fnRemoveByName)


S_IMAGE_SOURCE_KEY = "dictImageSource"
S_IMAGE_SOURCE_ARCHIVE = "archive"


def fnConvertProjectToContainer(
    sOldName, sNewName, dictImageSource=None, dictImageTrust=None,
    dictPendingSeed=None, dictReachApproval=None,
):
    """Re-register a host project as a container under a new name.

    Conversion is the one path that changes a registered project's mode
    after creation. The lock, lease, and journal are all keyed by the
    registry name, so the rename is the load-bearing edge: the entry's
    ``sName`` and ``sContainerName`` both become ``sNewName`` while its
    ``sDirectory`` and ``sConfigPath`` stay put — the files do not move.

    ``dictImageSource`` records HOW the image is obtained when it is not
    built from the Dockerfile: written in the same locked mutation,
    because after this call (and after a hub restart) the author's
    original feature set exists nowhere else on this host.
    ``dictImageTrust`` is the answer the wizard gave about the image
    (see :mod:`vaibify.config.imageTrust`), written in the same
    mutation so a converted project never exists without it.
    ``dictReachApproval`` is the approval of the reach-widening settings
    the conversion itself wrote into the file (see
    :mod:`vaibify.config.reachApproval`), written in the same mutation
    because the file is rewritten BEFORE the entry exists under the new
    name, so nothing could record it there.
    ``dictPendingSeed`` names the files the first start still has to
    copy in; it rides the same write so the SWITCH from host to
    container is one atomic registry write and nothing else. A
    conversion that copies files in also records that the project's
    folder comes from the researcher's directory, for every start after
    the copy (see :func:`fsSeededWorkspaceDirectoryName`).

    Parameters
    ----------
    sOldName : str
        The host project's current registry name (its directory
        basename).
    sNewName : str
        The new Docker-safe container name.

    Raises
    ------
    KeyError
        If no project named ``sOldName`` is registered.
    ValueError
        If ``sOldName`` is not a host project, or ``sNewName`` collides
        with a DIFFERENT registered project.
    """
    def fnRewriteEntry(dictRegistry):
        dictEntry = _fdictFindEntryByName(dictRegistry, sOldName)
        if dictEntry is None:
            raise KeyError(f"Project '{sOldName}' not found in registry")
        if dictEntry.get("sMode") != "host":
            raise ValueError(
                f"Project '{sOldName}' is not a host project; only a "
                "host sandbox can be converted to a container"
            )
        _fnRequireNewNameFree(dictRegistry, dictEntry, sNewName)
        dictEntry["sMode"] = "container"
        dictEntry["sName"] = sNewName
        dictEntry["sContainerName"] = sNewName
        dictEntry.pop(S_IMAGE_SOURCE_KEY, None)
        if dictImageSource:
            dictEntry[S_IMAGE_SOURCE_KEY] = dict(dictImageSource)
        dictEntry.pop(S_IMAGE_TRUST_KEY, None)
        if dictImageTrust:
            dictEntry[S_IMAGE_TRUST_KEY] = dict(dictImageTrust)
        dictEntry.pop(S_REACH_APPROVAL_KEY, None)
        if dictReachApproval:
            dictEntry[S_REACH_APPROVAL_KEY] = dict(dictReachApproval)
        dictEntry.pop(S_WORKSPACE_SEEDED_KEY, None)
        if dictPendingSeed:
            dictEntry[S_PENDING_SEED_KEY] = dict(dictPendingSeed)
            dictEntry[S_WORKSPACE_SEEDED_KEY] = True

    _fnMutateRegistryLocked(fnRewriteEntry)


def fsWorkspaceDirectoryNameOf(sHostDirectory):
    """Return the workspace folder a project directory is copied into."""
    return os.path.basename(
        os.path.realpath(sHostDirectory).rstrip(os.sep))


def fsSeededWorkspaceDirectoryName(dictEntry):
    """Return the workspace folder copied from the researcher's directory, or "".

    Non-empty for a project converted with files copied in, from the
    conversion itself onward: the first start races the copy, which is
    the reason the answer cannot wait for the copy to land. Empty for a
    project whose folder the image clones, which is every other one.
    """
    dictEntry = dictEntry or {}
    if not (dictEntry.get(S_WORKSPACE_SEEDED_KEY)
            or dictEntry.get(S_PENDING_SEED_KEY)):
        return ""
    sDirectory = dictEntry.get("sDirectory") or ""
    return fsWorkspaceDirectoryNameOf(sDirectory) if sDirectory else ""


def fsReturnProjectToHost(sName):
    """Re-register a container entry as the host project it was converted from.

    The way back for an entry v0.1.0 converted BEFORE the image was in
    hand and then stranded: a container in name that cannot start and
    cannot be built. The entry's name returns to its directory's
    basename, the registry name a host project carries; the image
    source, trust answer and pending seed are dropped; the origin record
    goes with them. The clone's files are the caller's to restore.
    Returns the host name the entry now carries.
    """
    from vaibify.config.imageOrigins import fnRemoveOriginRecord
    dictOutcome = {}

    def fnRewriteEntry(dictRegistry):
        dictEntry = _fdictFindEntryByName(dictRegistry, sName)
        if dictEntry is None:
            raise KeyError(f"Project '{sName}' not found in registry")
        if dictEntry.get("sMode", "container") != "container":
            raise ValueError(f"Project '{sName}' is already a host project")
        sHostName = os.path.basename(dictEntry["sDirectory"].rstrip(os.sep))
        _fnRequireNewNameFree(dictRegistry, dictEntry, sHostName)
        dictEntry["sMode"] = "host"
        dictEntry["sName"] = sHostName
        dictEntry["sContainerName"] = sHostName
        for sKey in (S_IMAGE_SOURCE_KEY, S_IMAGE_TRUST_KEY, S_REACH_APPROVAL_KEY,
                     S_PENDING_SEED_KEY, S_WORKSPACE_SEEDED_KEY):
            dictEntry.pop(sKey, None)
        fnRemoveOriginRecord(sName)
        dictOutcome["sHostName"] = sHostName

    _fnMutateRegistryLocked(fnRewriteEntry)
    return dictOutcome["sHostName"]


def fbProjectImageIsObtained(dictEntry):
    """True iff the entry says its image is OBTAINED, never built."""
    dictSource = (dictEntry or {}).get(S_IMAGE_SOURCE_KEY)
    return (
        isinstance(dictSource, dict)
        and dictSource.get("sSource") == S_IMAGE_SOURCE_ARCHIVE
    )


def fnUpdateImageSource(sName, dictUpdate):
    """Merge fields into a project's image-source record, under the lock."""
    def fnMergeSource(dictRegistry):
        dictEntry = _fdictFindEntryByName(dictRegistry, sName)
        if dictEntry is None:
            raise KeyError(f"Project '{sName}' not found in registry")
        dictSource = dict(dictEntry.get(S_IMAGE_SOURCE_KEY) or {})
        dictSource.update(dictUpdate)
        dictEntry[S_IMAGE_SOURCE_KEY] = dictSource

    _fnMutateRegistryLocked(fnMergeSource)


S_IMAGE_TRUST_KEY = "dictImageTrust"


def fnRecordImageTrust(sName, dictTrustRecord):
    """Write the researcher's answer about one image digest, under the lock.

    The record carries the digest it answers for, so an image that
    changes under the same tag is a different question; the launch path
    compares digests and asks again. Host-held: nothing inside a
    container can reach this file.
    """
    def fnWriteRecord(dictRegistry):
        dictEntry = _fdictFindEntryByName(dictRegistry, sName)
        if dictEntry is None:
            raise KeyError(f"Project '{sName}' not found in registry")
        dictEntry[S_IMAGE_TRUST_KEY] = dict(dictTrustRecord)

    _fnMutateRegistryLocked(fnWriteRecord)


S_REACH_APPROVAL_KEY = "dictReachApproval"


def fnRecordReachApproval(sName, dictApprovalRecord):
    """Write the researcher's approval of the file's reach-widening settings.

    Under the lock, on the entry, host-held: nothing inside a container
    can reach this file. ``None`` removes the record, which is what a
    file that widens nothing leaves behind. The record carries the
    fingerprint it answers for, so a changed file is a new question.
    """
    def fnWriteRecord(dictRegistry):
        dictEntry = _fdictFindEntryByName(dictRegistry, sName)
        if dictEntry is None:
            raise KeyError(f"Project '{sName}' not found in registry")
        dictEntry.pop(S_REACH_APPROVAL_KEY, None)
        if dictApprovalRecord:
            dictEntry[S_REACH_APPROVAL_KEY] = dict(dictApprovalRecord)

    _fnMutateRegistryLocked(fnWriteRecord)


S_PUSHED_GITHUB_REMOTES_KEY = "dictPushedGithubRemotes"


def fnRecordPushedGithubRemote(
    sName, sProjectRepoPath, sOwner, sRepo, sBranch,
):
    """Record, HOST-side, the GitHub remote a project's push just reached.

    Held in the registry the hub owns rather than in any file the
    container can write: it is what a later verify is bound to, so a
    remote the container names afterwards cannot widen what the
    researcher's token is used to read. Keyed by the project repository
    because one container can hold several.
    """
    def fnWriteRemote(dictRegistry):
        dictEntry = _fdictFindEntryByName(dictRegistry, sName)
        if dictEntry is None:
            return
        dictRemotes = dict(dictEntry.get(S_PUSHED_GITHUB_REMOTES_KEY) or {})
        dictRemotes[sProjectRepoPath] = {
            "sOwner": sOwner, "sRepo": sRepo, "sBranch": sBranch}
        dictEntry[S_PUSHED_GITHUB_REMOTES_KEY] = dictRemotes

    _fnMutateRegistryLocked(fnWriteRemote)


def fdictGetPushedGithubRemotes(sName):
    """Return ``{repoPath: {sOwner, sRepo, sBranch}}`` recorded for a project.

    Empty when nothing was pushed from this hub (or the project is not
    registered). The whole map, not one repository's entry, so a caller
    that learns its repository path later still finds its record.
    """
    dictEntry = fdictGetProject(sName) or {}
    dictRemotes = dictEntry.get(S_PUSHED_GITHUB_REMOTES_KEY) or {}
    return dict(dictRemotes) if isinstance(dictRemotes, dict) else {}


S_PENDING_SEED_KEY = "dictPendingSeed"
S_WORKSPACE_SEEDED_KEY = "bWorkspaceSeeded"


def fnSetPendingSeed(sName, dictPendingSeed):
    """Record, or with ``None`` clear, the files a conversion still has to copy in.

    A converted container's workspace is a fresh volume that exists
    only once the container runs, so the files the researcher chose on
    the wizard's Files page are copied after the first successful
    start. Held here rather than in the browser page, because that
    first start may come from a later retry -- a failed download
    followed by Re-obtain lost the choice entirely and opened an empty
    workspace (2026-09-26). Cleared when a copy succeeds.
    """
    def fnWriteSeed(dictRegistry):
        dictEntry = _fdictFindEntryByName(dictRegistry, sName)
        if dictEntry is None:
            raise KeyError(f"Project '{sName}' not found in registry")
        if dictPendingSeed:
            dictEntry[S_PENDING_SEED_KEY] = dict(dictPendingSeed)
        else:
            dictEntry.pop(S_PENDING_SEED_KEY, None)

    _fnMutateRegistryLocked(fnWriteSeed)


def fnSwitchProjectToBuilding(sName):
    """Clear the image source AND the origin record in one locked mutation.

    The one transition that turns an obtained environment back into a
    built one. Splitting the two writes is how a project could carry an
    origin record with no source (the launch guard would then admit a
    start from the archive's provenance for an image the Dockerfile
    built) or a source with no record (every start refused with no way
    back). Under the registry lock so a concurrent acquisition cannot
    interleave.
    """
    from vaibify.config.imageOrigins import fnRemoveOriginRecord

    def fnClearSource(dictRegistry):
        dictEntry = _fdictFindEntryByName(dictRegistry, sName)
        if dictEntry is None:
            raise KeyError(f"Project '{sName}' not found in registry")
        dictEntry.pop(S_IMAGE_SOURCE_KEY, None)
        fnRemoveOriginRecord(sName)

    _fnMutateRegistryLocked(fnClearSource)


def fnSwitchProjectToObtaining(sName, dictImageSource):
    """Record that a BUILT container project will obtain its image instead.

    The inverse of ``fnSwitchProjectToBuilding``, for a clone that was
    containerized by building before the pinned-image lane existed (or
    by choosing build): the source record is written under the registry
    lock, and nothing else moves. The origin record is NOT written here
    -- the acquisition lane writes it last, after the image is obtained
    and proven, exactly as conversion leaves it to the acquisition --
    so a project between this call and a successful acquire reads as
    "obtained, not built yet", which the launch guard refuses to start
    and the tile offers to acquire.

    Raises
    ------
    KeyError
        If no project named ``sName`` is registered.
    ValueError
        If the entry is not a container project, or already obtains
        its image (there is nothing to switch).
    """
    if not isinstance(dictImageSource, dict) or (
        dictImageSource.get("sSource") != S_IMAGE_SOURCE_ARCHIVE
    ):
        raise ValueError(
            "an image source that obtains the image must say so"
        )

    def fnWriteSource(dictRegistry):
        dictEntry = _fdictFindEntryByName(dictRegistry, sName)
        if dictEntry is None:
            raise KeyError(f"Project '{sName}' not found in registry")
        if dictEntry.get("sMode") != "container":
            raise ValueError(
                f"Project '{sName}' is a host project; only a container "
                "project can switch to an obtained image"
            )
        if fbProjectImageIsObtained(dictEntry):
            raise ValueError(
                f"Project '{sName}' already obtains the author's pinned "
                "image"
            )
        dictEntry[S_IMAGE_SOURCE_KEY] = dict(dictImageSource)

    _fnMutateRegistryLocked(fnWriteSource)


def _fdictFindEntryByName(dictRegistry, sName):
    """Return the registry entry whose ``sName`` matches, or None."""
    for dictEntry in dictRegistry["listProjects"]:
        if dictEntry["sName"] == sName:
            return dictEntry
    return None


def _fnRequireNewNameFree(dictRegistry, dictEntrySelf, sNewName):
    """Raise ValueError when ``sNewName`` names a DIFFERENT entry.

    The entry being converted is skipped by identity so its own
    directory and name never false-positive against themselves.
    """
    for dictExisting in dictRegistry["listProjects"]:
        if dictExisting is dictEntrySelf:
            continue
        if dictExisting["sName"] == sNewName:
            raise ValueError(
                f"Container '{sNewName}' is already registered"
            )


def fsGetContainerUser(sContainerName):
    """Return the container user for a registered container.

    Parameters
    ----------
    sContainerName : str
        Container name to look up in the registry.

    Returns
    -------
    str
        The container user, or ``"researcher"`` as fallback.
    """
    dictProject = fdictGetProject(sContainerName)
    if dictProject is None:
        return "researcher"
    try:
        from vaibify.cli.configLoader import fconfigLoadFromPath
        configProject = fconfigLoadFromPath(dictProject["sConfigPath"])
        return configProject.sContainerUser
    except Exception:
        return "researcher"


def fbIsHostProject(sResourceId):
    """Return True when the resource id names a registered host project.

    A host project's resource id is its registry name; a container's
    resource id is a Docker container id, which is not a registry key,
    so a missing entry reads as container mode. An entry without
    ``sMode`` also reads as container mode — every entry written before
    host mode existed is a container project.
    """
    dictProject = fdictGetProject(sResourceId)
    if dictProject is None:
        return False
    return dictProject.get("sMode") == "host"


def fbIsProject(dictEntry):
    """Return True when a registry entry has graduated to a Project.

    An entry is a "Project" when it runs in a container (a container is
    a Project by definition, whatever the stored flag says) OR when a
    host sandbox has been explicitly promoted (``bIsProject`` true).
    Otherwise it is a sandbox. A host entry written before promotion
    existed has no ``bIsProject`` key and reads as a sandbox, mirroring
    how a missing ``sMode`` reads as container mode. The argument is the
    registry ENTRY, not a name, so this is the single place the whole
    codebase asks the sandbox/Project question -- never a scattered
    ``sMode == 'container' or bIsProject``.
    """
    if dictEntry.get("sMode") != "host":
        return True
    return bool(dictEntry.get("bIsProject"))


def fnPromoteHostProject(sOldName, sNewName):
    """Promote a host sandbox to a host-based Project under a new name.

    The host twin of :func:`fnConvertProjectToContainer`: it graduates a
    sandbox to a named Project while ``sMode`` STAYS ``"host"`` -- no
    container, no image, no build. Like conversion it renames the
    load-bearing edge, because the lock, lease, and journal are all keyed
    by the registry name: the entry's ``sName`` and ``sContainerName``
    both become ``sNewName`` while ``sDirectory`` and ``sConfigPath``
    stay put -- the files do not move -- and ``bIsProject`` is set true.

    Parameters
    ----------
    sOldName : str
        The host sandbox's current registry name (its directory
        basename).
    sNewName : str
        The new host-safe Project name (spaces allowed).

    Raises
    ------
    KeyError
        If no project named ``sOldName`` is registered.
    ValueError
        If ``sOldName`` is not a host project, is already a host
        Project, or ``sNewName`` collides with a DIFFERENT registered
        project.
    """
    def fnRewriteEntry(dictRegistry):
        dictEntry = _fdictFindEntryByName(dictRegistry, sOldName)
        if dictEntry is None:
            raise KeyError(f"Project '{sOldName}' not found in registry")
        if dictEntry.get("sMode") != "host":
            raise ValueError(
                f"Project '{sOldName}' is not a host project; only a "
                "host sandbox can be promoted to a host Project"
            )
        if fbIsProject(dictEntry):
            raise ValueError(
                f"Project '{sOldName}' is already a Project"
            )
        _fnRequireNewNameFree(dictRegistry, dictEntry, sNewName)
        dictEntry["sName"] = sNewName
        dictEntry["sContainerName"] = sNewName
        dictEntry["bIsProject"] = True

    _fnMutateRegistryLocked(fnRewriteEntry)


S_RENAME_COMMIT_KEY = "dictRenameCommit"


def fnCommitEnvironmentRename(sOldName, sNewName, sTransactionId):
    """Switch an entry to its new name: the rename's ONE commit point.

    In a single locked registry write the entry's ``sName`` and
    ``sContainerName`` become ``sNewName`` and it is stamped with the
    transaction that did it, which is how recovery knows the rename
    committed: the registry, and nothing else, decides. The new name
    is checked free inside the same lock, so a registration racing the
    rename cannot leave two entries with one name.
    """
    def fnRewriteEntry(dictRegistry):
        dictEntry = _fdictFindEntryByName(dictRegistry, sOldName)
        if dictEntry is None:
            raise KeyError(f"Project '{sOldName}' not found in registry")
        _fnRequireNewNameFree(dictRegistry, dictEntry, sNewName)
        dictEntry["sName"] = sNewName
        dictEntry["sContainerName"] = sNewName
        dictEntry[S_RENAME_COMMIT_KEY] = {
            "sTransactionId": sTransactionId, "sFromName": sOldName,
        }

    _fnMutateRegistryLocked(fnRewriteEntry)


def fnClearRenameCommit(sName, sTransactionId):
    """Remove a finished rename's stamp, only if it is that rename's."""
    def fnClearStamp(dictRegistry):
        dictEntry = _fdictFindEntryByName(dictRegistry, sName)
        dictStamp = (dictEntry or {}).get(S_RENAME_COMMIT_KEY) or {}
        if dictStamp.get("sTransactionId") == sTransactionId:
            del dictEntry[S_RENAME_COMMIT_KEY]

    _fnMutateRegistryLocked(fnClearStamp)


def fdictGetProject(sName):
    """Return the registry entry for a project, or None.

    Parameters
    ----------
    sName : str
        Project name to look up.

    Returns
    -------
    dict or None
        The project entry, or None if not found.
    """
    dictRegistry = fdictLoadRegistry()
    for dictProject in dictRegistry["listProjects"]:
        if dictProject["sName"] == sName:
            return dictProject
    return None


def flistGetAllProjects():
    """Return the list of all registered projects.

    Returns
    -------
    list
        List of project entry dicts.
    """
    dictRegistry = fdictLoadRegistry()
    return dictRegistry["listProjects"]


def fdictFindProjectByConfigPath(sConfigPath):
    """Return the entry registered at this ``vaibify.yml``, or None.

    Two spellings of one file -- a symlinked directory, a relative path
    -- belong to one environment, so resolved paths are compared, never
    strings. This is how a ``vaibify.yml`` reached by path (the current
    directory, ``--config``) learns which environment it belongs to
    without trusting the ``projectName`` written inside it.
    """
    if not sConfigPath:
        return None
    sResolved = os.path.realpath(sConfigPath)
    for dictProject in flistGetAllProjects():
        if not isinstance(dictProject, dict):
            continue
        sRegistered = dictProject.get("sConfigPath") or ""
        if sRegistered and os.path.realpath(sRegistered) == sResolved:
            return dictProject
    return None


def flistGetAllProjectsWithStatus():
    """Return all projects enriched with container status.

    Returns
    -------
    list
        Each entry has added keys: ``bImageExists``,
        ``bRunning``, ``sStatus``.
    """
    listProjects = flistGetAllProjects()
    listEnriched = []
    for dictProject in listProjects:
        dictEnriched = _fdictEnrichWithStatus(dictProject)
        listEnriched.append(dictEnriched)
    return listEnriched


def _fdictEnrichWithStatus(dictProject):
    """Add status fields to a project entry copy, branching by mode."""
    if dictProject.get("sMode") == "host":
        return _fdictEnrichHostProjectStatus(dictProject)
    from vaibify.docker.imageBuilder import (
        fbImageExists, fsReadStagedImageCreatedIso,
    )
    from vaibify.docker.containerManager import (
        fdictGetContainerStatus,
    )
    dictEnriched = dict(dictProject)
    dictEnriched["bIsProject"] = fbIsProject(dictProject)
    sContainerName = dictProject["sContainerName"]
    sImageTag = f"{sContainerName}:latest"
    dictEnriched["bImageExists"] = fbImageExists(sImageTag)
    # A rebuild's staged image that was never switched to (a hub that
    # restarted, a switch declined); the Rebuild menu offers it.
    dictEnriched["sRebuiltImageIso"] = fsReadStagedImageCreatedIso(
        sContainerName)
    dictStatus = fdictGetContainerStatus(sContainerName)
    dictEnriched["bRunning"] = dictStatus["bRunning"]
    dictEnriched["sStatus"] = _fsResolveDisplayStatus(
        dictEnriched["bImageExists"], dictStatus,
    )
    return dictEnriched


def _fdictEnrichHostProjectStatus(dictProject):
    """Add status fields to a host entry copy; Docker is never consulted.

    Host picker vocabulary (host-mode plan §9): ``ready`` when the
    project directory and its config are both present, ``missing``
    when either is gone (the tile renders red with the path shown).
    ``in use`` is not decided here — it is the existing name-keyed
    lock annotation, which works unchanged for host names. There is
    no image and no container, so those fields are honestly False.
    """
    from vaibify.config import preferencesStore
    dictEnriched = dict(dictProject)
    dictEnriched["bIsProject"] = fbIsProject(dictProject)
    dictEnriched["bImageExists"] = False
    dictEnriched["bRunning"] = False
    sDirectory = dictProject.get("sDirectory", "")
    bProjectPresent = (
        os.path.isdir(sDirectory)
        and os.path.isfile(dictProject.get("sConfigPath", ""))
    )
    dictEnriched["sStatus"] = "ready" if bProjectPresent else "missing"
    # Whether the uncontained-execution warning was acknowledged is
    # answered HERE rather than by the dashboard comparing paths: the
    # acknowledgement is keyed by canonical directory, and a frontend
    # doing its own realpath would key a symlinked alias differently
    # and warn again for a project the researcher already accepted.
    dictEnriched["bHostWarningAcknowledged"] = (
        bool(sDirectory)
        and preferencesStore.fbHostWarningAcknowledged(sDirectory)
    )
    return dictEnriched


def _fsResolveDisplayStatus(bImageExists, dictContainerStatus):
    """Return a human-readable status string."""
    if dictContainerStatus["bRunning"]:
        return "running"
    if bImageExists:
        return "stopped"
    return "not built"
