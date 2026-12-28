"""The single Docker-SDK authority for every disposable container.

A *disposable* container is one vaibify creates for a single bounded
job, never hands to a researcher, and destroys with proof when the job
ends (see ``disposableSpecification`` for what a disposable is and why
its posture is fixed). Everything this machinery does to a daemon --
creating and starting a container, copying an archive in, executing a
bounded command, killing, probing absence, destroying with proof, and
discovering labeled survivors -- originates here. The pure half stays
in ``disposableSpecification``: it supplies the values, this module
supplies the daemon.

Three properties this module enforces, each of which the code it was
extracted from learned the hard way:

- **Opaque reservation handles.** Every created container is keyed by a
  server-minted ``secrets.token_hex(16)`` handle, and every subsequent
  per-container operation accepts ONLY a handle -- never a raw
  container id -- so a caller holding an arbitrary Docker id (the
  researcher's own project container, for instance) cannot drive a
  disposable operation at it.
- **Reserve-before-create, settle-on-every-exit.** A ledger reservation
  is written BEFORE the SDK create, so a crash between the two leaves a
  visible pending reservation rather than an untracked container. Any
  exception after the reserve settles the reservation honestly: pending
  with no container is dropped; created-but-unstartable is destroyed
  with proof or left visibly quarantined.
- **Identity-verified destruction.** A handle-keyed destroy inspects
  the target FIRST and refuses -- destroying nothing -- unless the
  container's ``vaibify-disposable`` label equals the handle's
  reservation id. That is what makes it impossible for this lane to
  touch the researcher's project container. An indeterminate daemon
  answer quarantines: the reservation stays visible rather than being
  reported as a clean completion.

**The ledger here is deliberately thin.** It records reservations and
their outcomes and nothing else -- no admission quotas, no per-provider
accounting, no idle-watchdog veto. Those are policies of whoever is
spending the resource, not of the daemon lane, and a caller that needs
them wraps this one.

Extracted from the Agent Council's Docker gateway so the shadow-rerun
lane and the council share one container lifecycle rather than two that
drift.
"""

import logging
import posixpath
import secrets
import socket
import time

from vaibify.docker.dockerConnection import (
    _fmoduleGetDocker,
    _fnEnsureDockerHost,
)
from vaibify.docker import disposableSpecification
from vaibify.docker.completeOutputRead import fdockerReadOutputCompletely

logger = logging.getLogger("vaibify")


__all__ = [
    "DisposableContainerError",
    "I_DAEMON_TIMEOUT_SECONDS",
    "S_RESERVATION_PENDING",
    "S_RESERVATION_LIVE",
    "S_RESERVATION_QUARANTINED",
    "fdockerCreateDisposableClient",
    "fdictCreateDisposableGateway",
    "fdictReserveAndCreateContainer",
    "fdictPullImage",
    "fiterReadInChunks",
    "fsLoadImageFromStream",
    "fdictInspectImage",
    "fnRemoveImageTag",
    "fdictReserveAndCreateVolumeCopier",
    "fnTagImage",
    "fsReadDaemonArchitecture",
    "fnCopyArchiveIntoContainer",
    "fdictExecuteBoundedCommand",
    "fdictDestroyAndSettle",
    "flistDescribeQuarantinedReservations",
    "fdictProbeContainerAbsence",
    "fdictDestroyContainerAndProveAbsence",
    "flistDiscoverLabeledContainers",
    "fdictSweepLabeledSurvivors",
    "fdictSweepSurvivorsOfVanishedResources",
    "fdictReclaimStrandedDisposables",
]


# Short on purpose: teardown must DETECT an unresponsive daemon and
# quarantine, not hang. Streaming reads are not governed by this
# timeout -- the bounded pump polls its raw socket.
I_DAEMON_TIMEOUT_SECONDS = 60

F_ARCHIVE_COPY_BUDGET_SECONDS = 600.0

S_RESERVATION_PENDING = "pending"
S_RESERVATION_LIVE = "live"
S_RESERVATION_QUARANTINED = "quarantined"


class DisposableContainerError(Exception):
    """An operation was refused before any Docker resource changed.

    Derives from ``Exception``, never ``OSError``: a refusal swallowed
    by an ``except OSError`` is how a control decision silently
    downgrades into an I/O hiccup.
    """


def fdockerCreateDisposableClient(iTimeoutSeconds=None):
    """Create a Docker client for disposable-container operations.

    Follows the ``DockerConnection`` acquisition pattern
    (context-derived ``DOCKER_HOST``, lazy docker-py import) with a
    much shorter per-call timeout, for the reason recorded on
    :data:`I_DAEMON_TIMEOUT_SECONDS`.
    """
    _fnEnsureDockerHost()
    if iTimeoutSeconds is None:
        iTimeoutSeconds = I_DAEMON_TIMEOUT_SECONDS
    return fdockerReadOutputCompletely(
        _fmoduleGetDocker().from_env(timeout=iTimeoutSeconds))


def fdictCreateDisposableGateway(dockerDisposable, sResourceName=""):
    """Create the gateway state: one client, its ledger, its handles.

    ``dockerDisposable`` may be None for a ledger-only view (a caller
    reading quarantined reservations needs no daemon); every
    SDK-touching operation requires a real client and fails loudly on a
    None one.

    ``sResourceName`` is the project container whose work this gateway
    serves. It lives HERE rather than on each create call because a
    gateway already serves exactly one project, so there is one place
    it can be forgotten instead of one per call site.
    """
    return {
        "dockerDisposable": dockerDisposable,
        "sResourceName": sResourceName,
        "dictHandlesById": {},
        "dictReservationsById": {},
    }


def _fdictResolveHandle(dictGateway, sHandle):
    """Return the handle record, or refuse an identifier nobody minted.

    The refusal is the boundary: a raw container id, a guessed token, or
    a handle from another gateway instance all land here, so no gateway
    operation can ever be aimed at a container the gateway did not
    create.
    """
    dictHandle = dictGateway["dictHandlesById"].get(sHandle)
    if dictHandle is None:
        raise DisposableContainerError(
            "unknown disposable gateway handle; operations accept only "
            "a handle minted by fdictReserveAndCreateContainer, never a "
            "raw container identifier"
        )
    return dictHandle


# ----- the image store, for the reproduction lane -----------------------
#
# The three links of the acquisition chain that touch the daemon --
# pull, load, inspect -- live HERE because this module is the SDK
# authority for disposable work. The chain's ORDER and its verdicts
# belong to ``reproducibility.imageAcquisition``, which composes these
# and never reaches the SDK itself.


def fdictPullImage(dockerDisposable, sImageReference, sPlatform):
    """Pull one reference for one platform; ``{bPulled, sDetail}``.

    The platform is REQUESTED, never left to the daemon: a
    multi-architecture reference pulled without one yields this host's
    build. A failure is an answer, not an exception, because the
    acquisition chain reports every link it tried.
    """
    try:
        sPulledId = _fsSdkImageIdentity(dockerDisposable.images.pull(
            sImageReference, platform=sPlatform,
        ))
    except Exception as errorPull:  # noqa: BLE001 -- reported, not raised
        return {
            "bPulled": False,
            "sDetail": f"{type(errorPull).__name__}: {errorPull}",
        }
    return {"bPulled": True, "sDetail": sPulledId}


def _fsSdkImageIdentity(dockerImage):
    """Return an SDK image's id, or empty for an object that has none."""
    return str(getattr(dockerImage, "id", "") or "")


_I_LOAD_CHUNK_BYTES = 1024 * 1024


def fiterReadInChunks(fileStream):
    """Yield a stream's bytes in fixed-size chunks.

    The daemon upload has no length, and ``requests`` before 2.32 sends
    such a body by ITERATING it. zstandard's decompressing reader
    declares ``__iter__`` and raises ``UnsupportedOperation`` from it,
    so every zstd archive failed to load as "Connection aborted" on a
    host with an older ``requests`` -- after the whole download had
    succeeded (2026-09-26; reproduced against a real daemon with
    requests 2.31). Chunks read with ``read`` work on every version.
    """
    while True:
        baChunk = fileStream.read(_I_LOAD_CHUNK_BYTES)
        if not baChunk:
            return
        yield baChunk


def fsLoadImageFromStream(dockerDisposable, fileStream):
    """Load an image tarball stream; return the ID the daemon reports.

    Raises ``DisposableContainerError`` when the daemon reports no
    image, because an empty answer here would otherwise be run as an
    empty reference.
    """
    listIds = [
        sId for sId in map(
            _fsSdkImageIdentity,
            dockerDisposable.images.load(fiterReadInChunks(fileStream)) or [],
        ) if sId
    ]
    if not listIds:
        raise DisposableContainerError(
            "the daemon loaded the archived tarball but reported no "
            "image, so there is nothing to run"
        )
    return listIds[0]


def fdictInspectImage(dockerDisposable, sImageReference):
    """Return ``{sId, sOs, sArchitecture, dictLabels}`` for a held image, or ``None``.

    ``None`` means the daemon does not hold the reference -- the
    honest answer for "is a copy already here", and never a platform
    claim about an image nobody inspected. ``dictLabels`` is the
    image's own label map, which is how an obtained image PROVES which
    overlays it was built with.
    """
    try:
        dockerImage = dockerDisposable.images.get(sImageReference)
    except Exception:  # noqa: BLE001 -- absence is the answer
        return None
    dictAttributes = getattr(dockerImage, "attrs", None) or {}
    dictConfig = dictAttributes.get("Config") or {}
    dictLabels = dictConfig.get("Labels") if isinstance(dictConfig, dict) else None
    return {
        "sId": _fsSdkImageIdentity(dockerImage),
        "sOs": str(dictAttributes.get("Os") or ""),
        "sArchitecture": str(dictAttributes.get("Architecture") or ""),
        "dictLabels": {
            str(sKey): str(sValue) for sKey, sValue in (dictLabels or {}).items()
        },
    }


def fnTagImage(dockerDisposable, sImageId, sRepository, sTag):
    """Tag an image BY ID as ``<repository>:<tag>``.

    The SDK authority for the one mutation an acquisition makes to the
    image store's names: ``<projectName>:latest`` comes to mean the
    image the chain obtained (or the overlay result stacked on it).
    By ID, never by reference, so a tag that moved between the
    acquisition and this call cannot be re-tagged as the project's.
    Raises ``DisposableContainerError`` when the daemon does not hold
    the ID.
    """
    try:
        dockerImage = dockerDisposable.images.get(sImageId)
        dockerImage.tag(sRepository, tag=sTag)
    except Exception as errorTag:  # noqa: BLE001 -- one refusal, named
        raise DisposableContainerError(
            f"the image {sImageId} could not be tagged as "
            f"{sRepository}:{sTag}: {type(errorTag).__name__}: {errorTag}"
        ) from errorTag


def fnRemoveImageTag(dockerDisposable, sRepository, sTag):
    """Remove the name ``<repository>:<tag>`` from whatever image holds it.

    The SDK authority for the other name mutation an acquisition makes:
    a STAGING tag is dropped once the project's own tag points at the
    image, and a rolled-back commit drops the tag it had just written.
    Docker untags when the image has other names and removes the image
    when this was its last one, which is the intended meaning of
    "nothing of this transaction remains" either way. A name the daemon
    does not hold is not an error: the tag may never have been written.
    """
    try:
        dockerDisposable.images.remove(f"{sRepository}:{sTag}")
    except Exception as errorRemove:  # noqa: BLE001 -- absence is fine; refusal named
        if "404" in str(errorRemove) or "No such image" in str(errorRemove):
            return
        raise DisposableContainerError(
            f"the tag {sRepository}:{sTag} could not be removed: "
            f"{type(errorRemove).__name__}: {errorRemove}"
        ) from errorRemove


def fsReadDaemonArchitecture(dockerDisposable):
    """Return the DAEMON's architecture in Go's spelling, or ``""``.

    Asked of the daemon itself (``docker version``'s server ``Arch``),
    never of the host Python: on macOS the daemon is a virtual machine
    whose architecture is a property of that machine, and inspecting
    an obtained image cannot reveal it either -- an image reports its
    own architecture on any host. Empty means nobody could ask.
    """
    try:
        dictVersion = dockerDisposable.version()
    except Exception:  # noqa: BLE001 -- unanswerable reads as unknown
        return ""
    return str((dictVersion or {}).get("Arch") or "")


# ----- reserve-before-create lifecycle ----------------------------------


def fdictReserveAndCreateContainer(
    dictGateway, sRole, sImageReference,
    dictLimits=None, sNetworkName=None, bReadOnlyRootFilesystem=False,
    sPlatform=None,
):
    """Reserve, then create and start one disposable container.

    The write-ahead order is the contract: the ledger reservation is
    recorded BEFORE the SDK create. On success the reservation goes
    live and an opaque handle is minted; on ANY exception after the
    reserve the reservation is settled honestly before the exception
    propagates. Returns the handle plus the container's name and role.
    """
    return _fdictReserveAndCreateFromSpecification(
        dictGateway, sRole, sImageReference,
        lambda sReservationId: (
            disposableSpecification.fdictComposeCreateSpecification(
                sImageReference, sReservationId, sRole, dictLimits,
                sNetworkName, dictGateway.get("sResourceName", ""),
                bReadOnlyRootFilesystem, sPlatform)),
        bReadOnlyRootFilesystem,
    )


def fdictReserveAndCreateVolumeCopier(
    dictGateway, sImageId, sSourceVolume, sDestinationVolume,
):
    """Reserve, then create and start the volume copier (ruling D13).

    The one disposable that runs as root, with the profile
    ``disposableSpecification`` fixes; the caller names the image ID
    and the two volumes and nothing else.
    """
    return _fdictReserveAndCreateFromSpecification(
        dictGateway, disposableSpecification.S_ROLE_VOLUME_COPIER, sImageId,
        lambda sReservationId: (
            disposableSpecification.fdictComposeVolumeCopierSpecification(
                sImageId, sReservationId, sSourceVolume, sDestinationVolume,
                dictGateway.get("sResourceName", ""))),
        True,
    )


def _fdictReserveAndCreateFromSpecification(
    dictGateway, sRole, sImageReference, fdictCompose,
    bReadOnlyRootFilesystem,
):
    """The reserve, create, start and mint shared by every profile."""
    sReservationId = f"disposable-{sRole}-{secrets.token_hex(6)}"
    iEpoch = _fiReserve(dictGateway, sReservationId, sRole)
    containerDisposable = None
    try:
        dictSpecification = fdictCompose(sReservationId)
        containerDisposable = (
            dictGateway["dockerDisposable"].containers.create(
                sImageReference,
                **dictSpecification["dictCreateKeywords"]))
        containerDisposable.start()
    except Exception:
        _fnSettleFailedCreation(
            dictGateway, sReservationId, iEpoch, containerDisposable)
        raise
    sHandle = secrets.token_hex(16)
    dictGateway["dictReservationsById"][sReservationId].update({
        "sStatus": S_RESERVATION_LIVE,
        "sContainerId": containerDisposable.id,
    })
    dictGateway["dictHandlesById"][sHandle] = {
        "sReservationId": sReservationId,
        "sContainerId": containerDisposable.id,
        "sContainerName": dictSpecification["sContainerName"],
        "sRole": sRole,
        "bReadOnlyRootFilesystem": bool(bReadOnlyRootFilesystem),
        "sExecUser": dictSpecification["sExecUser"],
        "iEpoch": iEpoch,
    }
    return {"bCreated": True, "sHandle": sHandle,
            "sReservationId": sReservationId,
            "sContainerName": dictSpecification["sContainerName"],
            "sRole": sRole}


def _fiReserve(dictGateway, sReservationId, sRole):
    """Write the pending reservation ahead of the create; return its epoch."""
    iEpoch = len(dictGateway["dictReservationsById"]) + 1
    dictGateway["dictReservationsById"][sReservationId] = {
        "sReservationId": sReservationId,
        "sRole": sRole,
        "sStatus": S_RESERVATION_PENDING,
        "sContainerId": "",
        "sReason": "",
        "iEpoch": iEpoch,
    }
    return iEpoch


def _fnSettleReservation(dictGateway, sReservationId, sOutcome, iEpoch,
                         sReason=""):
    """Settle one reservation, refusing a settle that names a stale epoch.

    Every reservation carries an epoch so a late callback from a
    destroyed container can never erase a successor. A proven
    destruction drops the record; anything else leaves it visibly
    quarantined with the reason attached.
    """
    dictReservation = dictGateway["dictReservationsById"].get(sReservationId)
    if dictReservation is None or dictReservation["iEpoch"] != iEpoch:
        return
    if sOutcome == disposableSpecification.S_OUTCOME_DESTROYED:
        del dictGateway["dictReservationsById"][sReservationId]
        return
    dictReservation["sStatus"] = S_RESERVATION_QUARANTINED
    dictReservation["sReason"] = sReason


def _fnSettleFailedCreation(dictGateway, sReservationId, iEpoch,
                            containerDisposable):
    """Settle the reservation of a creation that raised.

    Pending with no container is dropped -- there is nothing to prove
    gone. A created-but-unstartable container is destroyed with proof;
    an unproven destruction leaves the reservation visibly quarantined,
    exactly as a live container's would.
    """
    if containerDisposable is None:
        _fnSettleReservation(
            dictGateway, sReservationId,
            disposableSpecification.S_OUTCOME_DESTROYED, iEpoch)
        return
    dictGateway["dictReservationsById"][sReservationId]["sContainerId"] = (
        containerDisposable.id)
    dictDestroyed = fdictDestroyContainerAndProveAbsence(
        dictGateway["dockerDisposable"], containerDisposable.id)
    _fnSettleReservation(
        dictGateway, sReservationId, dictDestroyed["sOutcome"], iEpoch,
        dictDestroyed["sReason"])


# ----- handle-keyed container operations --------------------------------


def _ftStartExecStream(dockerDisposable, dictHandle, listCommand,
                       bStdin, sWorkingDirectory=None):
    """Create an exec in a handle's container; return (execId, rawSocket).

    The ONE place an exec's user is chosen, and it is read from the
    profile recorded with the handle's reservation -- the unprivileged
    container user for every profile but the volume copier. A handle
    minted any other way has no recorded user and is refused.
    """
    dictExecCreated = dockerDisposable.api.exec_create(
        dictHandle["sContainerId"], listCommand,
        stdin=bStdin, stdout=True, stderr=True,
        user=dictHandle["sExecUser"],
        workdir=sWorkingDirectory,
    )
    socketExec = dockerDisposable.api.exec_start(
        dictExecCreated["Id"], socket=True,
    )
    socketRaw = getattr(socketExec, "_sock", socketExec)
    socketRaw.settimeout(disposableSpecification.F_STREAM_POLL_SECONDS)
    return (dictExecCreated["Id"], socketRaw)


def _fiReadOomKillCount(dockerDisposable, dictHandle):
    """Read the container cgroup's oom_kill counter; None if unreadable.

    Runs through the same exec-stream helpers as every other command,
    so no new daemon surface is reached. Any failure -- a dead
    container, a missing shell, a truncated stream -- answers None,
    which the pure combiner treats as "cannot conclude", never as 0.
    """
    try:
        tExecStarted = _ftStartExecStream(
            dockerDisposable, dictHandle,
            disposableSpecification.LIST_OOM_COUNTER_COMMAND,
            bStdin=False,
        )
        socketRaw = tExecStarted[1]
        try:
            dictPumped = disposableSpecification.fdictPumpBoundedExecStream(
                socketRaw, 65536, time.monotonic() + 10.0)
        finally:
            socketRaw.close()
        return disposableSpecification.fiParseOomKillCount(
            dictPumped["baCaptured"].decode("utf-8", errors="replace"))
    except Exception:
        return None


def _fbConcludeOomKilledForContainer(dockerDisposable, dictHandle,
                                     iOomKillsBefore):
    """Combine the cgroup counter and the daemon flag into one verdict.

    The counter re-read happens FIRST: it needs a live container, and
    the inspect below works either way. The rationale for the two
    halves lives on ``disposableSpecification.fbConcludeOomKilled``.
    """
    iOomKillsAfter = _fiReadOomKillCount(dockerDisposable, dictHandle)
    bStateOomKilled = False
    try:
        dictInspected = dockerDisposable.api.inspect_container(
            dictHandle["sContainerId"])
        bStateOomKilled = bool(dictInspected["State"]["OOMKilled"])
    except Exception:
        pass
    return disposableSpecification.fbConcludeOomKilled(
        iOomKillsBefore, iOomKillsAfter, bStateOomKilled)


def fnCopyArchiveIntoContainer(
    dictGateway, sHandle, baArchiveTar,
    sDestinationDirectory="/", sPathPrefix="",
):
    """Copy a tarball into a handle's container, validated and stamped.

    Every member is validated against extraction-root escape and
    stamped to the unprivileged container user (both pure, in the
    specification module), then delivered by whichever mechanism the
    container's own posture admits.

    **Which mechanism, and why it is not a preference.** The Docker
    archive endpoint (``put_archive`` / ``docker cp``) is a daemon API
    write that executes NO command in the container -- the daemon
    itself unpacks -- so nothing caller-supplied can become program
    text and the container gains no process. It is therefore the
    default. It is also refused wholesale by the daemon against a
    read-only-rootfs container ("container rootfs is marked
    read-only"), tmpfs target included, so a container created with
    that posture is served instead by streaming the tarball through an
    exec's stdin and untarring it INSIDE the container as the
    unprivileged user -- which makes a root-owned copy impossible by
    construction, because a non-root ``tar`` cannot chown. The choice
    reads the posture recorded on the handle at create time, never a
    caller's argument.
    """
    dictHandle = _fdictResolveHandle(dictGateway, sHandle)
    if not posixpath.isabs(sDestinationDirectory):
        raise ValueError(
            "Archive destination must be an absolute container path, "
            f"got {sDestinationDirectory!r}."
        )
    bufferRepacked = disposableSpecification.fbufferRepackArchiveStamped(
        baArchiveTar, sPathPrefix)
    if dictHandle["bReadOnlyRootFilesystem"]:
        _fnStreamArchiveThroughExec(
            dictGateway, dictHandle, bufferRepacked.getvalue(),
            sDestinationDirectory)
        return
    dictGateway["dockerDisposable"].api.put_archive(
        dictHandle["sContainerId"], sDestinationDirectory,
        bufferRepacked.getvalue(),
    )


def _fnStreamArchiveThroughExec(dictGateway, dictHandle, baRepacked,
                                sDestinationDirectory):
    """Stream a repacked tarball through an exec's stdin and untar it."""
    dockerDisposable = dictGateway["dockerDisposable"]
    fDeadlineMonotonic = (
        time.monotonic() + F_ARCHIVE_COPY_BUDGET_SECONDS)
    sExecId, socketRaw = _ftStartExecStream(
        dockerDisposable, dictHandle,
        ["tar", "-xf", "-", "-C", sDestinationDirectory],
        bStdin=True,
    )
    try:
        disposableSpecification.fnSendAllBounded(
            socketRaw, baRepacked, fDeadlineMonotonic)
        socketRaw.shutdown(socket.SHUT_WR)
        dictPumped = disposableSpecification.fdictPumpBoundedExecStream(
            socketRaw, disposableSpecification.I_DEFAULT_OUTPUT_CAP_BYTES,
            fDeadlineMonotonic, bExitCodeIsTheAnswer=True)
    finally:
        socketRaw.close()
    if dictPumped["bDeadlineExceeded"]:
        raise RuntimeError(
            "Archive copy exceeded its "
            f"{F_ARCHIVE_COPY_BUDGET_SECONDS:.0f}s budget."
        )
    dictExecInspected = dockerDisposable.api.exec_inspect(sExecId)
    iExitCode = dictExecInspected["ExitCode"]
    if iExitCode != 0:
        sOutputTail = dictPumped["baCaptured"][-2048:].decode(
            "utf-8", errors="replace")
        raise RuntimeError(
            "Archive extraction failed inside the container "
            f"(exit {iExitCode}): {sOutputTail}"
        )


def _fnKillContainerQuietly(dockerDisposable, sContainerId):
    """Kill the container until the DAEMON confirms it stopped.

    One kill is not enough: a daemon wedged on an abandoned exec
    stream absorbs the first kill -- the API blocks ~10 seconds,
    answers OK, and the container keeps running, while a second
    identical kill lands (measured live, back to back, 2026-09-02).
    Success is therefore the daemon's own Running answer, never the
    kill call's return. Bounded so a pathological daemon cannot hold
    the breach path forever; a container that survives every attempt
    is left to the caller's destroy, which force-removes. An inspect
    that raises means the container is already gone, which is the
    outcome this function exists to reach.
    """
    for _ in range(3):
        try:
            dockerDisposable.api.kill(sContainerId)
        except Exception:
            pass
        time.sleep(0.2)
        try:
            dictInspected = dockerDisposable.api.inspect_container(sContainerId)
        except Exception:
            return
        dictState = dictInspected.get("State") or {}
        if dictState.get("Running") is False:
            return


def fdictExecuteBoundedCommand(
    dictGateway, sHandle, listCommand,
    iOutputByteCap=None, fWallClockSeconds=None, sWorkingDirectory=None,
    baStdinPayload=None,
):
    """Execute one bounded command in a handle's container.

    Output is captured under a byte cap and the whole command under a
    wall-clock budget, both enforced host-side. Breaching either bound
    kills the CONTAINER, not just the exec -- the container is
    disposable and a job that broke its budget has ended; the caller
    settles it with :func:`fdictDestroyAndSettle`. ``iExitCode`` is
    ``None`` when no exit code could be established (a killed command),
    never a fabricated zero. ``bOomKilled`` is concluded BEFORE anything
    destroys the container, from the cgroup's own oom_kill counter
    (snapshotted here, re-read after) combined with the daemon's State
    flag, because an exit code of 137 is SIGKILL and says nothing about
    who sent it: this module kills on a breached bound and the kernel
    kills on memory pressure, and without that field the two are
    indistinguishable.
    """
    dictHandle = _fdictResolveHandle(dictGateway, sHandle)
    dockerDisposable = dictGateway["dockerDisposable"]
    if iOutputByteCap is None:
        iOutputByteCap = disposableSpecification.I_DEFAULT_OUTPUT_CAP_BYTES
    if fWallClockSeconds is None:
        fWallClockSeconds = (
            disposableSpecification.F_DEFAULT_WALL_CLOCK_SECONDS)
    fStartedMonotonic = time.monotonic()
    fDeadlineMonotonic = fStartedMonotonic + fWallClockSeconds
    iOomKillsBefore = _fiReadOomKillCount(dockerDisposable, dictHandle)
    sExecId, socketRaw = _ftStartExecStream(
        dockerDisposable, dictHandle, listCommand,
        bStdin=baStdinPayload is not None,
        sWorkingDirectory=sWorkingDirectory,
    )
    try:
        if baStdinPayload is not None:
            disposableSpecification.fnSendAllBounded(
                socketRaw, baStdinPayload, fDeadlineMonotonic)
            socketRaw.shutdown(socket.SHUT_WR)
        dictPumped = disposableSpecification.fdictPumpBoundedExecStream(
            socketRaw, iOutputByteCap, fDeadlineMonotonic)
    finally:
        socketRaw.close()
    bBreached = (
        dictPumped["bOutputCapExceeded"] or dictPumped["bDeadlineExceeded"]
    )
    if bBreached:
        _fnKillContainerQuietly(
            dockerDisposable, dictHandle["sContainerId"])
    return _fdictDescribeCommandOutcome(
        dockerDisposable, dictHandle, sExecId, dictPumped,
        fStartedMonotonic, iOomKillsBefore, bBreached)


def _fdictDescribeCommandOutcome(dockerDisposable, dictHandle, sExecId,
                                 dictPumped, fStartedMonotonic,
                                 iOomKillsBefore, bGatewayKilled):
    """Assemble the bounded command's outcome from the daemon's answers.

    Each inspect result is bound before it is read. A ``.get()`` chained
    onto a docker-py call counts as its own unreadable site in the
    mutation inventory, because the scan sees a call whose chain passes
    through ``.api`` and cannot trace the client root -- so a fluent
    one-liner spends blind-spot budget per link. Subscripting a bound
    dict is not a call at all, and a missing key raises into the same
    ``except`` the chain's ``None`` already fell through to.

    A command this gateway killed for a breach is never asked for an
    exit code. The daemon's answer for a SIGKILL'd exec is a RACE --
    137 when the exec has settled, an inspect that blocks out the
    whole 60-second client timeout when it has not (both measured
    live, back to back, 2026-09-02) -- and the contract above already
    promises None for a killed command. Skipping the ask makes that
    promise true by construction and keeps the breach path fast.
    """
    iExitCode = None
    if not bGatewayKilled:
        try:
            dictExecInspected = dockerDisposable.api.exec_inspect(sExecId)
            iExitCode = dictExecInspected["ExitCode"]
        except Exception:
            pass
    bOomKilled = _fbConcludeOomKilledForContainer(
        dockerDisposable, dictHandle, iOomKillsBefore)
    return {
        "iExitCode": iExitCode,
        "sOutput": dictPumped["baCaptured"].decode(
            "utf-8", errors="replace"),
        "bOutputCapExceeded": dictPumped["bOutputCapExceeded"],
        "bWallClockExceeded": dictPumped["bDeadlineExceeded"],
        "iOutputBytes": len(dictPumped["baCaptured"]),
        "bOomKilled": bOomKilled,
        "fElapsedSeconds": time.monotonic() - fStartedMonotonic,
    }


def fdictDestroyAndSettle(dictGateway, sHandle):
    """Destroy a handle's container, identity-verified, and settle it.

    The inspect comes FIRST: destruction proceeds only when the target
    container's ``vaibify-disposable`` label equals the handle's
    reservation id. A missing or mismatched label refuses -- destroying
    nothing -- because a daemon answer that does not carry this lane's
    own stamp means the id no longer names the container the gateway
    created, and the researcher's project container is the canonical
    thing that protects. ``NotFound`` at inspect settles as destroyed
    (already gone); any other inspect fault quarantines with NO removal
    attempt.
    """
    dictHandle = _fdictResolveHandle(dictGateway, sHandle)
    dockerDisposable = dictGateway["dockerDisposable"]
    dictProbe = fdictProbeContainerAbsence(
        dockerDisposable, dictHandle["sContainerId"])
    if dictProbe["sAnswer"] == disposableSpecification.S_ABSENCE_ABSENT:
        return _fdictSettleHandleOutcome(dictGateway, sHandle, {
            "sOutcome": disposableSpecification.S_OUTCOME_DESTROYED,
            "sReason": "the container was already gone before removal",
            "dictProbe": dictProbe,
        })
    if dictProbe["sAnswer"] == (
            disposableSpecification.S_ABSENCE_INDETERMINATE):
        return _fdictSettleHandleOutcome(dictGateway, sHandle, {
            "sOutcome": disposableSpecification.S_OUTCOME_QUARANTINED,
            "sReason": (
                "the identity inspect did not answer; no removal was "
                f"attempted: {dictProbe['sDetail']}"
            ),
            "dictProbe": dictProbe,
        })
    if dictProbe["dictLabels"].get(
            disposableSpecification.S_DISPOSABLE_LABEL) != (
            dictHandle["sReservationId"]):
        raise DisposableContainerError(
            "destruction refused: the target container does not carry "
            "the disposable label matching this handle's reservation "
            f"({dictHandle['sReservationId']!r}); the id no longer names "
            "a container this gateway created, so nothing was destroyed"
        )
    dictDestroyed = fdictDestroyContainerAndProveAbsence(
        dockerDisposable, dictHandle["sContainerId"])
    return _fdictSettleHandleOutcome(dictGateway, sHandle, dictDestroyed)


def _fdictSettleHandleOutcome(dictGateway, sHandle, dictOutcome):
    """Settle a destruction outcome against the ledger and the handle.

    A proven destruction drops the reservation and retires the handle;
    a quarantine keeps both -- the reservation stays visible and the
    handle stays resolvable so a retry can re-verify and re-attempt.
    """
    dictHandle = dictGateway["dictHandlesById"][sHandle]
    _fnSettleReservation(
        dictGateway, dictHandle["sReservationId"],
        dictOutcome["sOutcome"], dictHandle["iEpoch"],
        dictOutcome["sReason"])
    if dictOutcome["sOutcome"] == (
            disposableSpecification.S_OUTCOME_DESTROYED):
        del dictGateway["dictHandlesById"][sHandle]
    return dictOutcome


def flistDescribeQuarantinedReservations(dictGateway):
    """List reservations whose container the daemon could not prove gone.

    The "a container may still exist" surface. Read-only over the
    ledger; no daemon is consulted.
    """
    return [
        {"sReservationId": dictReservation["sReservationId"],
         "sRole": dictReservation["sRole"],
         "sContainerId": dictReservation["sContainerId"],
         "sReason": dictReservation["sReason"]}
        for dictReservation
        in dictGateway["dictReservationsById"].values()
        if dictReservation["sStatus"] == S_RESERVATION_QUARANTINED
    ]


# ----- container-id primitives (drain, reconcile, crash recovery) ------


def fdictProbeContainerAbsence(dockerDisposable, sContainerId):
    """Positively establish whether a disposable container is gone.

    Three distinct answers, because "absent" and "the daemon errored"
    must never be conflated: ``absent`` is the daemon POSITIVELY
    answering 404 for the identifier; ``present`` is the daemon
    returning the container; anything else -- timeout, transport error,
    daemon fault -- is ``indeterminate``, which callers must treat as
    quarantine, never as completion. A ``present`` answer also carries
    the container's labels, which is how the handle-keyed destruction
    verifies identity from the SAME daemon answer it decides on.
    """
    moduleDocker = _fmoduleGetDocker()
    try:
        dictInspect = dockerDisposable.api.inspect_container(sContainerId)
        return {"sAnswer": disposableSpecification.S_ABSENCE_PRESENT,
                "sDetail": "",
                "dictLabels": (
                    (dictInspect.get("Config") or {}).get("Labels") or {})}
    except moduleDocker.errors.NotFound:
        return {"sAnswer": disposableSpecification.S_ABSENCE_ABSENT,
                "sDetail": "", "dictLabels": {}}
    except Exception as error:
        return {
            "sAnswer": disposableSpecification.S_ABSENCE_INDETERMINATE,
            "sDetail": f"{type(error).__name__}: {error}",
            "dictLabels": {},
        }


def fdictDestroyContainerAndProveAbsence(dockerDisposable, sContainerId):
    """Destroy a disposable container and settle only on proven absence.

    Namespace destruction is the containment: force-removal kills every
    process in the container's PID namespace, detached descendants
    included, and ``v=True`` takes the anonymous volumes with it. The
    transaction settles as ``destroyed`` only when the absence probe
    positively answers ``absent``; a daemon error during removal or an
    indeterminate probe answer yields ``quarantined`` -- the caller must
    keep the reservation visible and retry, never report a clean
    completion. This container-id form serves drain and crash recovery,
    whose survivors predate any in-memory handle; the operation lane
    uses the handle-keyed :func:`fdictDestroyAndSettle`.
    """
    moduleDocker = _fmoduleGetDocker()
    try:
        dockerDisposable.api.remove_container(
            sContainerId, force=True, v=True)
    except moduleDocker.errors.NotFound:
        pass
    except Exception as error:
        return {
            "sOutcome": disposableSpecification.S_OUTCOME_QUARANTINED,
            "sReason": (
                "Removal did not complete; the container may still be "
                f"running: {type(error).__name__}: {error}"
            ),
            "dictProbe": {
                "sAnswer": (
                    disposableSpecification.S_ABSENCE_INDETERMINATE),
                "sDetail": "removal failed before the probe",
            },
        }
    dictProbe = fdictProbeContainerAbsence(dockerDisposable, sContainerId)
    if dictProbe["sAnswer"] == disposableSpecification.S_ABSENCE_ABSENT:
        return {"sOutcome": disposableSpecification.S_OUTCOME_DESTROYED,
                "sReason": "", "dictProbe": dictProbe}
    return {
        "sOutcome": disposableSpecification.S_OUTCOME_QUARANTINED,
        "sReason": (
            "The absence probe answered "
            f"{dictProbe['sAnswer']!r}, not "
            f"{disposableSpecification.S_ABSENCE_ABSENT!r}; the "
            "container is not proven gone."
        ),
        "dictProbe": dictProbe,
    }


def flistDiscoverLabeledContainers(dockerDisposable):
    """Discover every disposable-labeled container, running or not.

    The crash-recovery entry point: a restarted hub calls this before
    any new disposable work starts and settles each survivor through
    :func:`fdictDestroyContainerAndProveAbsence`.
    """
    listContainers = dockerDisposable.containers.list(
        all=True,
        filters={"label": disposableSpecification.S_DISPOSABLE_LABEL},
    )
    listDiscovered = []
    for containerFound in listContainers:
        dictLabels = containerFound.labels or {}
        listDiscovered.append({
            "sContainerId": containerFound.id,
            "sContainerName": containerFound.name,
            "sReservationId": dictLabels.get(
                disposableSpecification.S_DISPOSABLE_LABEL, ""),
            "sRole": dictLabels.get(
                disposableSpecification.S_DISPOSABLE_ROLE_LABEL, ""),
            "sResourceName": dictLabels.get(
                disposableSpecification.S_DISPOSABLE_RESOURCE_LABEL, ""),
            "sStatus": containerFound.status,
        })
    return listDiscovered


def fdictReclaimStrandedDisposables():
    """Connect, sweep vanished-resource survivors, and log what went.

    The hub's ten-minute reclaim calls exactly this. Silent about an
    unreachable daemon on purpose: a hub with no Docker is an ordinary
    state (host mode), and a warning every ten minutes about a lane
    with nothing to clean is noise a researcher learns to ignore. A
    pass that DID destroy something says so, because a container
    disappearing with no record of who removed it is the sort of thing
    that gets blamed on the science.
    """
    try:
        dockerDisposable = fdockerCreateDisposableClient()
        dictSwept = fdictSweepSurvivorsOfVanishedResources(dockerDisposable)
    except Exception:
        return {"listSettled": [], "iQuarantined": 0}
    if dictSwept["listSettled"]:
        logger.info(
            "Reclaimed %d disposable container(s) stranded by a crash; "
            "%d could not be proven gone.",
            len(dictSwept["listSettled"]), dictSwept["iQuarantined"],
        )
    return dictSwept


I_DOCKER_CONTAINER_ID_LENGTH = 64


def _fbStampNamesAContainerId(sResourceName):
    """Return True when a resource stamp is a Docker container id.

    The project-container lane stamps its shadows with the container id
    the rerun was driven from; the published-reproduction lane stamps a
    job token instead. Only the first kind names something the daemon
    can be asked about, and this predicate is what separates them. It
    is deliberately strict: the full 64 lowercase-hex characters the
    daemon writes, because a project NAME that happens to be twelve or
    more hex characters is not an id the daemon will ever list, and
    reading it as one called a live project's shadow "stranded". The
    cost of a false positive is destroying a container on evidence the
    daemon never gave.
    """
    sStamp = str(sResourceName or "")
    if len(sStamp) != I_DOCKER_CONTAINER_ID_LENGTH:
        return False
    return all(sCharacter in "0123456789abcdef" for sCharacter in sStamp)


def _fbStampedResourceIsGone(sResourceName, setContainerIds):
    """Return True when the daemon holds no container answering this stamp."""
    for sContainerId in setContainerIds:
        if sContainerId.startswith(sResourceName) or (
            sResourceName.startswith(sContainerId)
        ):
            return False
    return True


def fdictSweepSurvivorsOfVanishedResources(dockerDisposable):
    """Destroy survivors whose stamped container the daemon no longer holds.

    The crash path the narrowed sweep cannot reach. A disposable is
    destroyed in a ``finally``, so the only survivors are the ones a
    killed process left behind, and
    :func:`fdictSweepLabeledSurvivors` reclaims those at the START of
    the next job for the SAME resource -- which, for a project whose
    researcher never runs another attestation, is never. One shadow
    from a crashed rerun sat on a researcher's daemon for a fortnight
    that way.

    What makes a sweep safe without a resource to narrow it to is
    evidence the daemon itself supplies: a survivor stamped with a
    container id that no longer exists cannot belong to any live job,
    because the job it was stamped for was driven from a container
    that is gone. A live peer hub's shadows are protected by
    construction -- their stamp names a container the daemon still
    holds -- which is the property that makes this safe to run on a
    shared daemon, and the reason it does not simply sweep everything
    old.

    Survivors whose stamp is NOT a container id (the published
    reproduction lane stamps a job token) are left alone: the daemon
    cannot adjudicate them, and destroying on no evidence is the
    mistake this whole module is written to avoid. Unstamped survivors
    are left to the narrowed sweep for the same reason -- it knows
    whose they are not.
    """
    listSurvivors = flistDiscoverLabeledContainers(dockerDisposable)
    if not listSurvivors:
        return {"listSettled": [], "iQuarantined": 0}
    setContainerIds = {
        containerFound.id
        for containerFound in dockerDisposable.containers.list(all=True)
    }
    listSettled = []
    for dictSurvivor in listSurvivors:
        sStamped = dictSurvivor["sResourceName"]
        if not _fbStampNamesAContainerId(sStamped):
            continue
        if not _fbStampedResourceIsGone(sStamped, setContainerIds):
            continue
        dictOutcome = fdictDestroyContainerAndProveAbsence(
            dockerDisposable, dictSurvivor["sContainerId"])
        listSettled.append({
            "sContainerId": dictSurvivor["sContainerId"],
            "sContainerName": dictSurvivor["sContainerName"],
            "sOutcome": dictOutcome["sOutcome"],
            "sReason": dictOutcome["sReason"],
        })
    return {"listSettled": listSettled,
            "iQuarantined": len([
                dictSettled for dictSettled in listSettled
                if dictSettled["sOutcome"]
                == disposableSpecification.S_OUTCOME_QUARANTINED])}


def fdictSweepLabeledSurvivors(dockerDisposable, sResourceName=""):
    """Destroy every labeled survivor this hub is entitled to remove.

    ``sResourceName`` narrows the sweep to containers stamped with one
    project container's name. Passing it is what keeps a booting hub
    from destroying a live peer's work on a shared daemon; the empty
    default sweeps every labeled survivor and is correct only for a
    caller that owns the whole daemon. A survivor carrying NO resource
    stamp is always swept, because an unattributable container is
    exactly the leak this exists to clean.
    """
    listSurvivors = flistDiscoverLabeledContainers(dockerDisposable)
    listSettled = []
    for dictSurvivor in listSurvivors:
        sStamped = dictSurvivor["sResourceName"]
        if sResourceName and sStamped and sStamped != sResourceName:
            continue
        dictOutcome = fdictDestroyContainerAndProveAbsence(
            dockerDisposable, dictSurvivor["sContainerId"])
        listSettled.append({
            "sContainerId": dictSurvivor["sContainerId"],
            "sContainerName": dictSurvivor["sContainerName"],
            "sOutcome": dictOutcome["sOutcome"],
            "sReason": dictOutcome["sReason"],
        })
    return {"listSettled": listSettled,
            "iQuarantined": len([
                dictSettled for dictSettled in listSettled
                if dictSettled["sOutcome"]
                == disposableSpecification.S_OUTCOME_QUARANTINED])}
