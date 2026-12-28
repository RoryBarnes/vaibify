"""CLI subcommand: vaibify build."""

import hashlib
import json
import logging
import os
import pathlib
import platform
import re
import shutil
import subprocess
import sys
import tempfile

import click

from .configLoader import (
    fconfigResolveProject,
    fsDockerDir,
    fsResolveProjectConfigPath,
)
from .doctorHostChecks import fbInterpreterRunsTranslated
from .preflightChecks import fpreflightColimaVersion, fpreflightDaemon
from .daemonDiskPreflight import fpreflightDaemonFreeDisk
from .baseImagePreflight import fpreflightBaseImage
from .configFieldPreflight import fpreflightConfigurationFields
from .pythonPackagePreflight import fpreflightPythonPackageNames
from .repositoryPreflight import fpreflightRepositoryBranches
from .systemPackagePreflight import fpreflightSystemPackageNames
from .preflightResult import (
    S_LEVEL_NOT_CHECKED, PreflightResult, fnPrintPreflightReport,
)
from vaibify.config.projectConfig import fbBaseImageUsesDockerfilePin
from vaibify.resources import fnCopyPackagedTree


# Where a build assembles its context. The shipped context lives inside
# the installed package, which may sit in a directory the user cannot
# write and is shared by every project on the machine, so a build never
# writes there.
_S_BUILD_STAGING_DIRECTORY = os.path.expanduser("~/.vaibify/build")

logger = logging.getLogger("vaibify")


def fnBuildFromConfig(config, sDockerDir, bNoCache, sProjectDirectory=None):
    """Invoke the Docker image builder with the loaded configuration.

    ``sDockerDir`` is the read-only context shipped with the package.
    The generated part of the context (container.conf, the package
    lists, the staged scripts and docs) is written into a private
    staging copy instead, which is what the daemon is handed.

    The staging copy is discarded on success and kept on failure, with
    its path printed, because a failed image build is exactly when
    someone wants to read the context that produced it.

    The name's lifecycle lock is held for the whole build, because it
    rewrites every ``<name>:*`` tag; ``LifecycleLockedError`` is raised
    before anything is staged while another operation holds the name.
    """
    from vaibify.config.containerLock import fcontextHoldLifecycleLock
    sProjectRepo = fsResolveBuildProjectDirectory(sProjectDirectory)
    with fcontextHoldLifecycleLock(config.sProjectName, "built"):
        flistBuildChain(config, sDockerDir, bNoCache, sProjectRepo, "")
        fnRecordBuildOnHost(config, sProjectRepo)
        fnPruneDanglingImages()


def flistBuildStagedFromConfig(
    config, sDockerDir, bNoCache, sProjectDirectory=None,
):
    """Build beside the running container, under staged tags; return drift lines.

    Every tag is ``<name>:next-*`` and the final one ``<name>:next``, so
    ``:latest``, ``:base`` and the overlay tags go on describing the
    image the container runs. The name's STAGING lock is held, not its
    lifecycle lock: the researcher keeps working in the container, and
    can start, stop and reopen it, while the build runs. Nothing on the
    host is written; the build-argument hash and a floating base's
    digest are recorded at the switch (``fnSwitchToStagedImage``), so a
    failed staged build changes nothing a later build or the envelope
    reads.
    """
    from vaibify.config.containerLock import fcontextHoldStagingLock
    _ffnImportBuildOrExit()
    from vaibify.docker.imageBuilder import S_STAGED_TAG_PREFIX
    sProjectRepo = fsResolveBuildProjectDirectory(sProjectDirectory)
    with fcontextHoldStagingLock(config.sProjectName):
        return flistBuildChain(
            config, sDockerDir, bNoCache, sProjectRepo, S_STAGED_TAG_PREFIX)


def flistBuildChain(config, sDockerDir, bNoCache, sProjectRepo, sTagPrefix):
    """Build the image chain under ``sTagPrefix``; return the drift warning lines.

    Runs under a lock its caller holds: the lifecycle lock for a build
    of the live tags, the staging lock for a staged one.
    """
    fnBuildImage = _ffnImportBuildOrExit()
    from vaibify.docker.imageBuilder import fsFinalTag
    sStagedDir = fsStageBuildContext(config, sDockerDir)
    # Read the pin BEFORE the build: fnRecordBaseImageDigestIfFloating
    # afterwards rewrites environment.json, so a read then would
    # compare the new environment against itself.
    tPinnedBefore = _ftReadPinnedEnvironment(sProjectRepo)
    fnProtectPinnedEnvironment(config.sProjectName, tPinnedBefore[0])
    try:
        fnPrepareBuildContext(config, sStagedDir, sProjectRepo)
        bEffectiveNoCache = _fbResolveNoCache(config, bNoCache)
        fnWarnIfBaseImageFloating(config)
        fnBuildImage(config, sStagedDir, bNoCache=bEffectiveNoCache,
                     sTagPrefix=sTagPrefix)
    except BaseException:
        click.echo(f"[vaib] Build context retained at {sStagedDir}")
        fnPruneOlderBuildContexts(config)
        raise
    fnDiscardBuildContext(sStagedDir)
    return flistWarnIfRebuildChangedEnvironment(
        config, tPinnedBefore, fsFinalTag(sTagPrefix))


def fnRecordBuildOnHost(config, sProjectRepo):
    """Record what a build that is now live leaves on the host.

    A floating base image's resolved digest goes into the project's
    environment.json, and the build-argument hash into vaibify's cache,
    so the next build can tell whether its arguments changed. Called
    when the build's tags become the live ones: at once for a build of
    the live tags, at the switch for a staged one.
    """
    fnRecordBaseImageDigestIfFloating(config, sProjectRepo)
    fnRecordBuildArgHash(config)


def fnSwitchToStagedImage(config, sProjectDirectory=None):
    """Make the staged image the live one, under the name's lifecycle lock.

    The container must already be gone, by the daemon's word: the caller
    stops it first through the ordinary stop. Under the lock, every
    staged tag moves onto its live name by image ID (``:latest`` last),
    the build's host records are written for the project's own
    directory, the image the envelope pins is protected, and only then
    are dangling images pruned.
    """
    from vaibify.config.containerLock import fcontextHoldLifecycleLock
    sProjectRepo = fsResolveBuildProjectDirectory(sProjectDirectory)
    with fcontextHoldLifecycleLock(config.sProjectName, "switched"):
        bKeepsEnvironment = fbStagedImageKeepsTheEnvironment(
            config.sProjectName)
        _fnPromoteStagedTags(config.sProjectName)
        if not bKeepsEnvironment:
            fnRecordBuildOnHost(config, sProjectRepo)
        fnProtectPinnedEnvironment(
            config.sProjectName, _ftReadPinnedEnvironment(sProjectRepo)[0])
        fnPruneDanglingImages()


def fbStagedImageKeepsTheEnvironment(sProjectName):
    """True iff the staged image stands on the environment the live one does.

    The host records a switch writes -- the build arguments' hash and a
    floating base's digest -- describe an ENVIRONMENT build. An Update
    vaibify tools restacks on the very environment the container runs,
    so it has none to write, and writing them would tell the next full
    rebuild its arguments were already built. Anything undetermined
    reads as a new environment, which writes them as before.
    """
    from vaibify.docker.imageBuilder import S_STAGED_FINAL_TAG, fsReadImageId
    from vaibify.reproducibility.environmentSnapshot import (
        fsResolveEnvironmentImageId,
    )
    try:
        return fsResolveEnvironmentImageId(fsReadImageId(
            f"{sProjectName}:{S_STAGED_FINAL_TAG}")) == (
            fsResolveEnvironmentImageId(
                fsReadImageId(f"{sProjectName}:latest")))
    except Exception:  # noqa: BLE001 -- undetermined writes the records
        return False


# ---------------------------------------------------------------------
# Update vaibify tools: restack the tools tier (and the image's agents)
# on the environment the container already runs, never rebuilding it.
# ---------------------------------------------------------------------


def flistUpdateToolsStaged(config, sDockerDir, sProjectDirectory=None):
    """Restack this vaibify's tools and the image's agents, staged; return [].

    The environment is resolved from the image the project runs and is
    left exactly as it is: no environment Dockerfile runs, no apt
    snapshot is read for it, and vaibify.yml's agent choices are not
    applied, so the configuration label stays true. The result is
    ``<name>:next``, which the ordinary switch makes live. A restack
    whose layers would reach the environment is refused, and its staged
    image removed so it can never be switched to.
    """
    from vaibify.config.containerLock import fcontextHoldStagingLock
    sProjectRepo = fsResolveBuildProjectDirectory(sProjectDirectory)
    with fcontextHoldStagingLock(config.sProjectName):
        _fnRestackToolsOnTheEnvironment(config, sDockerDir, sProjectRepo)
    return []


def _fnRestackToolsOnTheEnvironment(config, sDockerDir, sProjectRepo):
    """Build tools and agents on the environment under staged tags; verify."""
    from vaibify.docker import disposableContainer, imageBuilder
    from vaibify.reproducibility.environmentSnapshot import (
        fsResolveEnvironmentImageId,
    )
    sName = config.sProjectName
    sRunningImageId = fsProjectsCurrentImageId(sName)
    sEnvironmentId = fsResolveEnvironmentImageId(sRunningImageId)
    listChain, listEnvironmentOverlays = ftToolsUpdateChain(
        sRunningImageId, sEnvironmentId)
    sStagedDir = fsStageBuildContext(config, sDockerDir)
    try:
        fnPrepareBuildContext(config, sStagedDir, sProjectRepo)
        sLast = imageBuilder.fsStackOverlaysOnObtainedBase(
            sName, sEnvironmentId, listChain, sStagedDir,
            _fsPlatformOf(sEnvironmentId), listEnvironmentOverlays,
            dictRestack=_DICT_TOOLS_RESTACK)
    finally:
        fnDiscardBuildContext(sStagedDir)
    dockerClient = disposableContainer.fdockerCreateDisposableClient()
    disposableContainer.fnTagImage(
        dockerClient, imageBuilder.fsReadImageId(sLast), sName,
        imageBuilder.S_STAGED_FINAL_TAG)
    _fnRefuseARestackThatReachesTheEnvironment(sName, sEnvironmentId)


_DICT_TOOLS_RESTACK = {
    "sBaseTag": "environment", "sTagPrefix": "next-",
    "bStampPinnedBase": False, "bStampRecipe": True,
}


def fsProjectsCurrentImageId(sProjectName):
    """Return the image the project's container runs, else ``<name>:latest``."""
    from vaibify.docker.imageBuilder import fsReadImageId
    from vaibify.reproducibility.environmentSnapshot import (
        fdictCaptureLiveImageIdentity,
    )
    try:
        sImageId = fdictCaptureLiveImageIdentity(sProjectName).get("sImageId")
    except Exception:  # noqa: BLE001 -- no container: the image it would run
        sImageId = ""
    return sImageId or fsReadImageId(f"{sProjectName}:latest")


def ftToolsUpdateChain(sRunningImageId, sEnvironmentId):
    """Return ``(listChain, listEnvironmentOverlays)`` for a tools restack.

    The chain is the tools tier plus every agent-side overlay the running
    image's own label says it holds; the environment's overlays are the
    environment image's label. An image whose label cannot be read
    cannot say which agents it holds, so nothing is restacked on it.
    """
    from vaibify.docker import imageBuilder
    from vaibify.reproducibility.environmentSnapshot import (
        _flistReadOverlaysLabel,
    )
    listRunning = _flistReadOverlaysLabel(sRunningImageId)
    if not listRunning and sRunningImageId != sEnvironmentId:
        raise RuntimeError(
            "This image carries no overlays label, so vaibify cannot tell "
            "which coding agents it holds and cannot restack them on its "
            "environment. Rebuild the image instead.")
    listAgentSide = [
        sOverlay for sOverlay in listRunning
        if not imageBuilder.fbOverlayBelongsToEnvironment(sOverlay)]
    listChain = imageBuilder.flistCanonicalizeOverlaySet(
        list(imageBuilder.T_TOOLS_OVERLAY_NAMES) + listAgentSide)
    return listChain, _flistReadOverlaysLabel(sEnvironmentId)


def _fsPlatformOf(sImageId):
    """Return ``linux/<arch>`` for an image, or ``""`` when unread."""
    from vaibify.reproducibility.environmentSnapshot import (
        fsReadImageArchitecture,
    )
    sArchitecture = fsReadImageArchitecture(sImageId)
    return f"linux/{sArchitecture}" if sArchitecture else ""


def _fnRefuseARestackThatReachesTheEnvironment(sProjectName, sEnvironmentId):
    """Refuse, and untag, a restack whose layers reach the environment."""
    from vaibify.docker import disposableContainer
    from vaibify.docker.imageBuilder import S_STAGED_FINAL_TAG
    from vaibify.reproducibility.agentLayerSeparation import (
        fdictCheckAgentLayerSeparation, fsDescribeViolations,
    )
    dictCheck = fdictCheckAgentLayerSeparation(
        sEnvironmentId, f"{sProjectName}:{S_STAGED_FINAL_TAG}")
    if not dictCheck["listViolations"]:
        return
    disposableContainer.fnRemoveImageTag(
        disposableContainer.fdockerCreateDisposableClient(), sProjectName,
        S_STAGED_FINAL_TAG)
    raise RuntimeError(
        "The restacked tools would change the environment, so nothing was "
        "switched: " + fsDescribeViolations(dictCheck["listViolations"]))


def _fnPromoteStagedTags(sProjectName):
    """Move every staged tag onto its live name, by image ID, then drop it.

    ``:latest`` moves LAST, because it is what a start runs: should a
    step fail midway, a start still runs the previous image, and the
    staged tags not yet moved are still there for another try. Through
    the SDK authority renames already use.
    """
    from vaibify.docker import disposableContainer
    from vaibify.docker.imageBuilder import flistStagedTags, fsLiveTagFor
    dockerClient = disposableContainer.fdockerCreateDisposableClient()
    for sStagedTag in flistStagedTags(sProjectName):
        dictImage = disposableContainer.fdictInspectImage(
            dockerClient, f"{sProjectName}:{sStagedTag}")
        if not dictImage:
            continue
        disposableContainer.fnTagImage(
            dockerClient, dictImage["sId"], sProjectName,
            fsLiveTagFor(sStagedTag))
        disposableContainer.fnRemoveImageTag(
            dockerClient, sProjectName, sStagedTag)


def fsResolveBuildProjectDirectory(sProjectDirectory):
    """Return the host directory of the project BEING BUILT.

    The caller's directory whenever it names one. Both real callers do:
    the hub passes the registered project's directory, and ``vaibify
    build`` the directory its project resolution chose. The working
    directory is consulted only when no caller said, because the hub
    serves every project from its own launch directory -- a pin read
    from there is another project's pin, and a base digest written
    there lands in another project's envelope.
    """
    return sProjectDirectory or _fsProjectDirectory()


def fnProtectPinnedEnvironment(sProjectName, sPinnedDigest):
    """Tag the image the project's Level 3 envelope pins, before any prune.

    A rebuild moves every tag the old environment held, the running
    container runs the agent image rather than the environment, and
    BuildKit images record no parent, so ``docker image prune -f``
    after the build deleted the very image the envelope pins.
    ``<name>:pinned-environment`` keeps it. A pin this daemon does not
    hold has nothing to protect, and the tag is a convenience to the
    prune: a failure is logged, never raised into a build.
    """
    from vaibify.docker.imageBuilder import fbTagPinnedEnvironment
    if not sPinnedDigest:
        return
    try:
        fbTagPinnedEnvironment(sProjectName, sPinnedDigest)
    except Exception as error:  # noqa: BLE001 -- never fails a build
        logger.error("Could not tag the pinned environment: %s", error)


def fsStageBuildContext(config, sDockerDir):
    """Return a private writable copy of the shipped build context.

    Each build gets its own directory rather than a per-project one.
    A shared path is unsafe here: the GUI starts builds in worker
    threads with no serialization, so two dashboard clicks — or a
    dashboard build and a CLI build — race. Refreshing a shared
    directory begins by removing it, which would delete the context out
    from under a ``docker build`` that is still archiving it. Private
    directories remove the shared state instead of arbitrating access
    to it, so no lock is needed and no build can disturb another.

    Starting from the shipped tree every time also means a file removed
    upstream cannot linger in a context and reach the image unnoticed.
    """
    pathRoot = pathlib.Path(_S_BUILD_STAGING_DIRECTORY)
    pathRoot.mkdir(parents=True, exist_ok=True)
    sStagedDir = tempfile.mkdtemp(
        prefix=f"{config.sProjectName}-", dir=str(pathRoot),
    )
    pathStaged = pathlib.Path(sStagedDir)
    # mkdtemp created the directory; copytree needs it absent.
    pathStaged.rmdir()
    fnCopyPackagedTree(pathlib.Path(sDockerDir), pathStaged)
    from vaibify.docker.vaibifyToolsTier import fnMarkToolsExecutable
    fnMarkToolsExecutable(sStagedDir)
    return sStagedDir


# How many retained build contexts one project keeps. A failed build
# retains its context on purpose; nothing ever collected them, so one
# project held four after a single evening. Three is the failure just
# seen plus the two before it -- the comparison a researcher makes.
_I_KEPT_BUILD_CONTEXT_LIMIT = 3


def fnPruneOlderBuildContexts(config):
    """Keep the newest retained contexts for this project, drop the rest.

    Runs on the path that CREATES the litter -- a retained context --
    so the collection cannot fall behind the accumulation. Scoped by
    ``hostResidue``, which already owns the rule for which directory
    belongs to which project; re-deriving that rule here is the prefix
    match that module exists to prevent.

    Never raises: this runs inside the handler for a build that has
    already failed, and replacing that failure with a housekeeping
    error would hide the thing the researcher came to read. It is
    LOGGED rather than swallowed, so a retention rule that has stopped
    working leaves a trace instead of looking like a project that
    never fails a build.
    """
    from vaibify.config import hostResidue, registryManager
    try:
        listRegisteredNames = [
            dictEntry["sName"]
            for dictEntry in registryManager.flistGetAllProjects()
        ]
        listPruned = hostResidue.flistPruneStagedContextsForProject(
            config.sProjectName, _I_KEPT_BUILD_CONTEXT_LIMIT,
            listRegisteredNames,
        )
    except Exception as error:  # noqa: BLE001 -- never masks the build
        logger.error("Could not prune older build contexts: %s", error)
        return
    if listPruned:
        click.echo(
            f"[vaib] Removed {len(listPruned)} older retained build "
            f"context(s); the newest {_I_KEPT_BUILD_CONTEXT_LIMIT} are kept."
        )


def fnDiscardBuildContext(sStagedDir):
    """Remove a staging directory, tolerating an already-gone path."""
    shutil.rmtree(sStagedDir, ignore_errors=True)


def fbBaseImageIsFloating(config):
    """Return True iff the build's base image is a tag with no @sha256: pin.

    A project that names no base image, or the shipped default, is
    built from the digest the Dockerfile pins, so it is never floating.
    """
    sBaseImage = getattr(config, "sBaseImage", "") or ""
    if fbBaseImageUsesDockerfilePin(sBaseImage):
        return False
    return "@sha256:" not in sBaseImage


def fnWarnIfBaseImageFloating(config):
    """Print a clear stdout warning when sBaseImage is a floating tag.

    L3 attestation requires a digest pin so a reproducer can pull the
    exact bytes that produced the figures. A floating tag such as
    ``ubuntu:noble`` silently drifts as upstream republishes it; we warn now
    and capture the resolved digest after the build so attestation has
    a record even when the user config is loose.
    """
    if not fbBaseImageIsFloating(config):
        return
    sBaseImage = getattr(config, "sBaseImage", "") or ""
    click.echo(
        f"[vaib] Warning: baseImage '{sBaseImage}' has no @sha256: "
        "digest pin. The resolved digest will be captured into "
        ".vaibify/environment.json so L3 attestation can record the "
        "exact bytes; for a stronger guarantee, pin the digest in "
        "vaibify.yml."
    )


def fnRecordBaseImageDigestIfFloating(config, sProjectDirectory=None):
    """Capture the resolved base-image digest into environment.json.

    Runs after the build so ``docker pull`` (implicit during build)
    has populated the local image cache with ``RepoDigests``. Silently
    skips when the image was already pinned or when the digest cannot
    be resolved — the warning printed earlier already told the user.
    ``sProjectDirectory`` is the project being built; see
    ``fsResolveBuildProjectDirectory``.
    """
    if not fbBaseImageIsFloating(config):
        return
    sDigest = _fsResolveBaseImageDigest(config)
    if not sDigest:
        return
    _fnPersistBaseImageDigest(config, sDigest, sProjectDirectory)


def _ftReadPinnedEnvironment(sProjectDirectory=None):
    """Return (pinned digest, pinned recipe fingerprint) for this project.

    Both empty when there is no project, no envelope, or no pin — which
    is every project that has not yet captured an L3 envelope, and reads
    downstream as "nothing determined" rather than as drift.
    """
    from vaibify.reproducibility.environmentSnapshot import (
        _fsExtractImageDigest,
        fdictReadEnvironmentJson,
        fsReadImageRecipeLabel,
    )
    try:
        sProjectRepo = fsResolveBuildProjectDirectory(sProjectDirectory)
    except Exception:  # noqa: BLE001 — no project reads as no pin
        return ("", "")
    if not sProjectRepo or not _fbHasVaibifyConfig(sProjectRepo):
        return ("", "")
    try:
        sPinnedDigest = _fsExtractImageDigest(
            fdictReadEnvironmentJson(sProjectRepo) or {},
        )
    except (OSError, ValueError, KeyError):
        return ("", "")
    if not sPinnedDigest:
        return ("", "")
    return (sPinnedDigest, fsReadImageRecipeLabel(sPinnedDigest))


def _fsBuiltEnvironmentReference(sProjectName, sFinalTag="latest"):
    """Return the agent-free environment image the fresh build stands on.

    The envelope pins the environment, never the coding agents stacked
    on it, so the rebuild is compared on the same footing -- comparing
    against ``:latest`` would report every build with agents as drift.
    Degrades to ``:latest`` when the environment cannot be resolved:
    this feeds a warning, which must never abort a finished build.
    """
    from vaibify.reproducibility.environmentSnapshot import (
        fsResolveEnvironmentImageId,
    )
    sLatest = f"{sProjectName}:{sFinalTag}"
    try:
        sImageId = subprocess.run(
            ["docker", "image", "inspect", "--format", "{{.Id}}", sLatest],
            capture_output=True, text=True, encoding="utf-8", timeout=30,
        ).stdout.strip()
        return fsResolveEnvironmentImageId(sImageId) or sLatest
    except Exception:  # noqa: BLE001 — a warning never aborts a build
        return sLatest


def flistWarnIfRebuildChangedEnvironment(
    config, tPinnedBefore, sFinalTag="latest",
):
    """Tell the researcher when a rebuild moved the environment; return the lines.

    The dashboard notices this eventually, at verify time. This says it
    at the moment the researcher causes it, which is the only moment
    they can still decide not to. Silent when nothing changed and when
    nothing could be determined -- a warning composed from an
    undetermined comparison is a claim about an image nobody compared.

    The lines go to the terminal AND to the build's line sink: a hub
    build runs with no terminal anyone reads, so a warning written only
    with ``click.echo`` reached the hub's stdout and never the
    researcher. They are returned so the message announcing the new
    image can repeat them.
    """
    from vaibify.reproducibility.environmentDrift import (
        fdictCompareRebuiltEnvironment,
        flistDescribeEnvironmentDrift,
    )
    from vaibify.reproducibility.environmentSnapshot import (
        fdictCaptureBuiltImageIdentity,
        fsReadImageRecipeLabel,
    )
    sPinnedDigest, sPinnedRecipe = tPinnedBefore
    if not sPinnedDigest:
        return []
    sImageReference = _fsBuiltEnvironmentReference(
        config.sProjectName, sFinalTag)
    dictBuilt = fdictCaptureBuiltImageIdentity(sImageReference)
    listLines = flistDescribeEnvironmentDrift(
        fdictCompareRebuiltEnvironment(
            sPinnedDigest, sPinnedRecipe,
            dictBuilt.get("sImageDigest") or dictBuilt.get("sImageId"),
            fsReadImageRecipeLabel(sImageReference),
        ),
    )
    if not listLines:
        return []
    _fnAnnounceEnvironmentDrift(listLines)
    return listLines


def _fnAnnounceEnvironmentDrift(listLines):
    """Print the drift warning and hand each line to the build's sink."""
    from vaibify.docker.imageBuilder import fnOfferLineToThreadSink
    sRule = "[vaib] " + "=" * 62
    listFramed = [""] + [sRule] + [
        f"[vaib] {sLine}" if sLine else "[vaib]" for sLine in listLines
    ] + [sRule]
    for sFramed in listFramed:
        click.echo(sFramed)
        fnOfferLineToThreadSink(sFramed + "\n")


def _ffnImportBuildOrExit():
    """Lazy-import imageBuilder.fnBuildImage; exit cleanly on missing extra."""
    try:
        from vaibify.docker.imageBuilder import fnBuildImage
    except ImportError:
        click.echo(
            "Error: the docker Python package is missing. It installs "
            "with vaibify itself, so this vaibify installation is "
            "broken. Repair it with: pip install --force-reinstall vaibify"
        )
        sys.exit(1)
    return fnBuildImage


def _fbResolveNoCache(config, bNoCache):
    """Decide whether to force --no-cache and announce the override."""
    bForceNoCache = fbBuildArgsChangedSinceLastBuild(config)
    if bForceNoCache and not bNoCache:
        click.echo(
            "[vaib] Build args changed since last build; "
            "forcing --no-cache."
        )
    return bNoCache or bForceNoCache


_S_BUILD_HASH_DIRECTORY = os.path.expanduser("~/.vaibify/cache")


def fsBuildArgHashPathFor(sProjectName):
    """Return where a project's build-argument hash lives, present or not."""
    return _fsBuildArgHashPath(sProjectName)


def _fsBuildArgHashPath(sProjectName):
    """Return the cached build-arg hash file for sProjectName."""
    return os.path.join(
        _S_BUILD_HASH_DIRECTORY, f"{sProjectName}-arg-hash"
    )


def _fdictBuildArgInputs(config):
    """Collect ARG-affecting config values whose changes invalidate cache."""
    return {
        "PYTHON_VERSION": getattr(config, "sPythonVersion", ""),
        "BASE_IMAGE": getattr(config, "sBaseImage", ""),
        "PACKAGE_MANAGER": getattr(config, "sPackageManager", ""),
        "INSTALL_LATEX": str(
            getattr(getattr(config, "features", None), "bLatex", False)
        ).lower(),
        "INSTALL_X11": "true",
    }


def fsBuildArgHash(config):
    """Return a stable hash of ARG-affecting config values."""
    dictInputs = _fdictBuildArgInputs(config)
    sSerialized = json.dumps(dictInputs, sort_keys=True)
    return hashlib.sha256(sSerialized.encode()).hexdigest()


def fbBuildArgsChangedSinceLastBuild(config):
    """Return True iff the saved hash exists and disagrees with current."""
    sPath = _fsBuildArgHashPath(config.sProjectName)
    if not os.path.exists(sPath):
        return False
    try:
        with open(sPath, "r", encoding="utf-8") as fileHandle:
            sPrevious = fileHandle.read().strip()
    except OSError:
        return False
    return sPrevious != fsBuildArgHash(config)


def fnRecordBuildArgHash(config):
    """Persist the current ARG hash so the next build can detect drift."""
    pathlib.Path(_S_BUILD_HASH_DIRECTORY).mkdir(
        parents=True, exist_ok=True,
    )
    sPath = _fsBuildArgHashPath(config.sProjectName)
    with open(sPath, "w", encoding="utf-8") as fileHandle:
        fileHandle.write(fsBuildArgHash(config) + "\n")


def _fsResolveBaseImageDigest(config):
    """Return ``<image>@sha256:...`` for config.sBaseImage, or empty.

    Inspects the locally cached base image (``docker build`` will have
    pulled it as part of the base-layer build) and returns the first
    ``RepoDigests`` entry. An empty return value means the image was
    built locally and has no pinned upstream digest, or docker is not
    reachable on this host.
    """
    sBaseImage = getattr(config, "sBaseImage", "") or ""
    if not sBaseImage:
        return ""
    try:
        processResult = subprocess.run(
            ["docker", "image", "inspect",
             "--format", "{{.RepoDigests}}", sBaseImage],
            capture_output=True, text=True, timeout=30, encoding="utf-8",
        )
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return ""
    if processResult.returncode != 0:
        return ""
    return _fsFirstRepoDigest(processResult.stdout)


def _fsFirstRepoDigest(sRawOutput):
    """Extract the first ``image@sha256:...`` token from docker output."""
    sStripped = (sRawOutput or "").strip().strip("[]").strip()
    if not sStripped:
        return ""
    sFirst = sStripped.split()[0]
    if "@sha256:" not in sFirst:
        return ""
    return sFirst


def _fnPersistBaseImageDigest(config, sDigest, sProjectDirectory=None):
    """Update ``.vaibify/environment.json`` with the resolved digest.

    Reads the existing payload if any, merges the new pin under
    ``sBaseImageDigest`` (distinct from ``sImageDigest`` which is the
    final container's digest), and writes it back atomically. Silent
    on disk-write failure; this is best-effort capture.

    Only writes when the resolved project directory contains a
    ``vaibify.yml`` so accidental invocations from a stray cwd cannot
    litter unrelated trees with ``.vaibify/environment.json``.
    """
    from vaibify.reproducibility.environmentSnapshot import (
        fdictReadEnvironmentJson, fnWriteEnvironmentJson,
    )
    try:
        sProjectRepo = fsResolveBuildProjectDirectory(sProjectDirectory)
    except Exception:
        return
    if not sProjectRepo or not _fbHasVaibifyConfig(sProjectRepo):
        return
    dictExisting = fdictReadEnvironmentJson(sProjectRepo) or {}
    dictExisting["sBaseImageDigest"] = sDigest
    dictExisting["sConfiguredBaseImage"] = getattr(
        config, "sBaseImage", "") or ""
    try:
        fnWriteEnvironmentJson(sProjectRepo, dictExisting)
    except OSError:
        return


def _fbHasVaibifyConfig(sProjectRepo):
    """Return True iff the resolved project dir actually owns a vaibify.yml."""
    return os.path.isfile(os.path.join(sProjectRepo, "vaibify.yml"))


def fnPruneDanglingImages():
    """Remove dangling Docker images left by previous builds."""
    try:
        resultPrune = subprocess.run(
            ["docker", "image", "prune", "-f"],
            capture_output=True, text=True, timeout=30, encoding="utf-8",
        )
        if resultPrune.returncode == 0:
            listLines = resultPrune.stdout.strip().split("\n")
            sLastLine = listLines[-1] if listLines else ""
            if "reclaimed" in sLastLine.lower():
                click.echo(f"[vaib] {sLastLine}")
    except Exception:
        pass


def fnPrepareBuildContext(config, sDockerDir, sProjectDirectory=None):
    """Generate all config-derived files in the Docker build context.

    Works on a COPY of ``config``. Adding the project's own repository
    to the list the entrypoint clones is a fact about this build
    context, never about the researcher's ``vaibify.yml``; added to the
    caller's object it reached the configuration fingerprint the build
    stamps next, so the stamp never matched the file and every freshly
    built container announced it predated its own ``vaibify.yml``.
    """
    import copy
    from vaibify.config.containerConfig import (
        fnGenerateContainerConf,
    )
    configContext = copy.deepcopy(config)
    fnIncludeProjectRepo(configContext, sProjectDirectory)
    fnGenerateContainerConf(
        configContext, os.path.join(sDockerDir, "container.conf")
    )
    fnWriteSystemPackages(configContext, sDockerDir)
    fnWritePythonPackages(configContext, sDockerDir)
    fnWritePipInstallFlags(configContext, sDockerDir)
    fnWriteBinariesEnv(configContext, sDockerDir)
    fnCopyContainerScripts(sDockerDir)
    fnStageCuratedDocs(sDockerDir)


_RE_APT_PACKAGE_NAME = re.compile(r"^[a-z0-9][a-z0-9._+-]*$")


def fnWriteSystemPackages(config, sDockerDir):
    """Write listSystemPackages to system-packages.txt."""
    fnValidateSystemPackageNames(config.listSystemPackages)
    sPath = os.path.join(sDockerDir, "system-packages.txt")
    sContent = "\n".join(config.listSystemPackages) + "\n"
    _fnWriteFile(sPath, sContent)


def fnValidateSystemPackageNames(listPackages):
    """Reject any apt-package name that violates the standard schema."""
    for sName in listPackages or []:
        if not _RE_APT_PACKAGE_NAME.match(sName or ""):
            raise ValueError(
                f"Invalid system package name: '{sName}'. "
                f"Names must match the apt schema "
                f"^[a-z0-9][a-z0-9._+-]*$. Edit `systemPackages` "
                f"in vaibify.yml."
            )


def fnWritePythonPackages(config, sDockerDir):
    """Write the project's packages plus the analysis stack to requirements.txt."""
    from vaibify.config.analysisStack import flistImagePythonPackages
    sPath = os.path.join(sDockerDir, "requirements.txt")
    listPackages = flistImagePythonPackages(config.listPythonPackages)
    sContent = "\n".join(listPackages) + "\n"
    _fnWriteFile(sPath, sContent)


def fnWritePipInstallFlags(config, sDockerDir):
    """Write sPipInstallFlags to pip-flags.txt with --prefer-binary."""
    sPath = os.path.join(sDockerDir, "pip-flags.txt")
    sFlags = _fsEnsurePreferBinary(config.sPipInstallFlags)
    _fnWriteFile(sPath, sFlags + "\n")


_S_PREFER_BINARY_FLAG = "--prefer-binary"


def _fsEnsurePreferBinary(sFlags):
    """Prepend --prefer-binary to flags if not already present."""
    sStripped = (sFlags or "").strip()
    if _S_PREFER_BINARY_FLAG in sStripped.split():
        return sStripped
    if not sStripped:
        return _S_PREFER_BINARY_FLAG
    return f"{_S_PREFER_BINARY_FLAG} {sStripped}"


def fnWriteBinariesEnv(config, sDockerDir):
    """Write listBinaries to binaries.env as KEY=VALUE lines."""
    sPath = os.path.join(sDockerDir, "binaries.env")
    listLines = []
    for dictBinary in config.listBinaries:
        sName = dictBinary.get("name", "")
        sBinPath = dictBinary.get("path", "")
        if sName and sBinPath:
            listLines.append(f"{sName}={sBinPath}")
    sContent = "\n".join(listLines) + "\n"
    _fnWriteFile(sPath, sContent)


# ``director.py`` used to be staged here and installed into the
# workspace as a "standalone pipeline executor". It never worked: the
# file carries package-relative imports and the image staged none of
# its siblings, so `python director.py --help` died with ImportError
# before parsing an argument. The generated agent guide advertised the
# command anyway, so an agent following its own instructions was sent
# to something that could not start. The supported in-container path is
# `vaibify-do`. Staging it is gone rather than repaired: making it run
# would have meant shipping 700+ lines of workflow machinery, and an
# arbitrary shell-command runner is not something to install inside a
# container to satisfy a document nobody had executed. The module
# itself was later deleted: it had no entry point on any lane, so the
# feature had never once run for a user, and `vaibify reproduce
# --rerun` re-runs a project through the container instead.


# The reproducibility modules that ship into the image. Named here
# rather than inline so the build and the build-input hash read one
# list; a second copy is how a staged file starts being rebuilt
# without changing the image key.
T_CONTAINER_SCRIPT_SOURCES = (
    "overleafSync.py", "latexConnector.py", "zenodoClient.py",
    # zenodoClient's redaction helpers. Staged because it imports them,
    # and a staged module must be importable from this directory alone
    # -- it was not, and shipped that way.
    "credentialRedactor.py",
)


def fnCopyContainerScripts(sDockerDir):
    """Stage the reproducibility modules that ship into the image.

    Each of these runs inside the container at /usr/share/vaibify/
    without a vaibify package install; they import from each other
    as flat top-level names. Add new ship-ins to the tuple below
    and to the ``COPY`` block in ``vaibify/containerImage/Dockerfile``.
    """
    import shutil
    import pathlib
    pathReproducibility = (
        pathlib.Path(__file__).resolve().parents[1]
        / "reproducibility"
    )
    for sFileName in T_CONTAINER_SCRIPT_SOURCES:
        sSourcePath = str(pathReproducibility / sFileName)
        sDestPath = os.path.join(sDockerDir, sFileName)
        shutil.copy2(sSourcePath, sDestPath)


# Curated docs the in-container agent may need to consult. Staged into
# the build context and COPYed to /usr/share/vaibify/docs so the
# vaibify-doc-map skill can point at real files that cost zero context
# until read. When adding one, also extend the vaibify-doc-map skill's
# table.
#
# Every source lives under ``vaibify/docs/``, which is package data, so
# these resolve identically from a checkout and from an installed
# wheel. Five of them used to be named at the repository's top-level
# ``docs/``, which a wheel does not contain: a wheel-built image got
# one of the six documents while the shipped skill told the agent all
# six were there. In the repository those five are symlinks onto the
# Sphinx sources, so there is still exactly one copy to edit; both
# builders dereference them into real files in the distribution.
T_STAGED_DOCS = (
    ("vaibify/docs/environmentsAndProjects.md", "environmentsAndProjects.md"),
    ("vaibify/docs/proofLadder.md", "proofLadder.md"),
    ("vaibify/docs/reproducibility.md", "reproducibility.md"),
    ("vaibify/docs/testing.md", "testing.md"),
    ("vaibify/docs/forAgents.md", "forAgents.md"),
    ("vaibify/docs/agentCouncil.md", "agentCouncil.md"),
    ("vaibify/docs/scriptAuthoring.md", "scriptAuthoring.md"),
)


def fnStageCuratedDocs(sDockerDir):
    """Copy the curated agent doc set into ``<build>/docs-staged/``.

    A missing source is skipped with a warning rather than aborting
    the build — a doc the agent cannot read is a degraded skill, not
    a broken image. The Dockerfile COPYs the whole directory to
    /usr/share/vaibify/docs.

    Sources are resolved against the directory holding the ``vaibify``
    package, which is the repository root in a checkout and
    site-packages in a wheel. Every entry in ``T_STAGED_DOCS`` lives
    under ``vaibify/``, so all of them resolve in both.
    """
    import shutil
    import pathlib
    pathRepoRoot = pathlib.Path(__file__).resolve().parents[2]
    sStagedDir = os.path.join(sDockerDir, "docs-staged")
    os.makedirs(sStagedDir, exist_ok=True)
    for sRelSource, sDestName in T_STAGED_DOCS:
        pathSource = pathRepoRoot / sRelSource
        if not pathSource.is_file():
            print(
                f"[vaibify] warning: staged doc missing, skipped: "
                f"{sRelSource} (expected at '{pathSource}'); the "
                f"in-container agent will not be able to consult it"
            )
            continue
        shutil.copy2(str(pathSource), os.path.join(sStagedDir, sDestName))


def fnIncludeProjectRepo(config, sProjectDirectory=None):
    """Add the project directory as a reference repo if not listed.

    Detects the git remote and branch of the project directory
    and appends it to the repository list so the entrypoint
    clones it into the container automatically.

    ``sProjectDirectory`` is the directory of the project BEING BUILT.
    It is a parameter rather than a re-derivation because the fallback
    below answers "the current working directory", which is the right
    answer only when the build was started from inside the project.
    Neither of the two real callers satisfies that: the hub serves
    every project from its own launch directory, and ``vaibify build
    -p <name>`` resolves a project by name from anywhere. Both used to
    reach this fallback, so a build could read the git remote of an
    UNRELATED repository and hand the entrypoint that repository to
    clone into the researcher's container (2026-08-21).
    """
    sProjectDir = sProjectDirectory or _fsProjectDirectory()
    sUrl = _fsGitRemoteUrl(sProjectDir)
    if not sUrl:
        return
    if _fbRepoAlreadyListed(config, sUrl):
        return
    sName = _fsRepoNameFromUrl(sUrl)
    sBranch = _fsGitBranch(sProjectDir)
    config.listRepositories.append({
        "name": sName, "url": sUrl,
        "branch": sBranch, "installMethod": "reference",
    })


def _fsGitRemoteUrl(sDirectory):
    """Return the git remote origin URL, or empty string."""
    import subprocess
    try:
        processResult = subprocess.run(
            ["git", "-C", sDirectory, "remote",
             "get-url", "origin"],
            capture_output=True, text=True, timeout=5, encoding="utf-8",
        )
        if processResult.returncode == 0:
            return processResult.stdout.strip()
    except (FileNotFoundError, subprocess.TimeoutExpired):
        pass
    return ""


def _fsGitBranch(sDirectory):
    """Return the current git branch, defaulting to main."""
    import subprocess
    try:
        processResult = subprocess.run(
            ["git", "-C", sDirectory, "rev-parse",
             "--abbrev-ref", "HEAD"],
            capture_output=True, text=True, timeout=5, encoding="utf-8",
        )
        if processResult.returncode == 0:
            return processResult.stdout.strip()
    except (FileNotFoundError, subprocess.TimeoutExpired):
        pass
    return "main"


def _fsRepoNameFromUrl(sUrl):
    """Extract the repository name from a git URL."""
    sName = sUrl.rstrip("/").rsplit("/", 1)[-1]
    if sName.endswith(".git"):
        sName = sName[:-4]
    return sName


def _fbRepoAlreadyListed(config, sUrl):
    """Return True if the URL is already in the repo list."""
    sNormalized = sUrl.rstrip("/")
    for dictRepo in config.listRepositories:
        sExisting = dictRepo.get("url", "").rstrip("/")
        if sExisting == sNormalized:
            return True
    return False


def _fsProjectDirectory():
    """Return the host project directory for the current build."""
    from .configLoader import fsConfigPath
    return str(os.path.dirname(os.path.abspath(fsConfigPath())))


def _fnWriteFile(sPath, sContent):
    """Write string content to a file."""
    with open(sPath, "w", encoding="utf-8") as fileHandle:
        fileHandle.write(sContent)


def _fnHandleBuildError(error, sProjectName="", sAttemptedIso=""):
    """Print a clean error message for build failures and exit.

    A build failure is described by ``fdictDescribeBuildOutcome``, the
    function the dashboard's failure card renders, so the terminal and
    the page never describe one failure differently. A refusal raised
    before the build (the name's lifecycle lock) prints its own sentence.
    """
    from vaibify.config.containerLock import LifecycleLockedError
    if isinstance(error, LifecycleLockedError):
        click.echo(f"Error: {error}", err=True)
    elif isinstance(error, RuntimeError):
        _fnPrintBuildOutcome(error, sProjectName, sAttemptedIso)
    elif isinstance(error, (FileNotFoundError, OSError)):
        click.echo(
            f"Error: Build context preparation failed: {error}",
            err=True,
        )
    elif isinstance(error, ValueError):
        click.echo(f"Error: {error}", err=True)
    else:
        click.echo(f"Error: Build failed: {error}", err=True)
    sys.exit(1)


def _fnPrintBuildOutcome(error, sProjectName, sAttemptedIso):
    """Print the build outcome: what happened, what is safe, what to do."""
    from vaibify.docker.dockerErrorDiagnosis import fdictDescribeBuildOutcome
    dictOutcome = fdictDescribeBuildOutcome(
        sProjectName, error, getattr(error, "sStderrTail", "") or "",
        fdictMeasureBuildFailureFacts(sProjectName),
        sAttemptedIso, fsNowIso(),
    )
    sAction = dictOutcome["sNextAction"]
    if dictOutcome["sCommand"]:
        sAction += f" Command: {dictOutcome['sCommand']}"
    for sLine in (dictOutcome["sHeadline"], dictOutcome["sSafety"], sAction,
                  "Details:", dictOutcome["sDetails"]):
        click.echo(sLine, err=True)


def fsNowIso():
    """Return the current time, UTC, as an ISO 8601 string."""
    from datetime import datetime, timezone
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


_T_FAILURE_FACT_KEYS = (
    "bContainerRunning", "bPreviousImagePresent", "bWorkspaceVolumePresent",
)


def fdictMeasureBuildFailureFacts(sProjectName):
    """Measure what a failed build left behind; each fact True, False or None.

    Asked of the daemon AFTER the failure, because the line telling a
    researcher what is safe must be a measurement and never a promise.
    An unreachable daemon answers ``False`` to every probe below, which
    would read as "your image is gone", so every fact is ``None`` unless
    the daemon answers first.
    """
    from vaibify.docker import fbDockerDaemonReachable, fbImageExists
    from vaibify.docker.containerManager import fdictGetContainerStatus
    from vaibify.docker.volumeManager import (
        fbVolumeExists, fsWorkspaceVolumeNameForProject,
    )
    dictUnknown = dict.fromkeys(_T_FAILURE_FACT_KEYS)
    try:
        if not sProjectName or not fbDockerDaemonReachable():
            return dictUnknown
        return {
            "bContainerRunning": bool(
                fdictGetContainerStatus(sProjectName)["bRunning"]),
            "bPreviousImagePresent": fbImageExists(f"{sProjectName}:latest"),
            "bWorkspaceVolumePresent": fbVolumeExists(
                fsWorkspaceVolumeNameForProject(sProjectName)),
        }
    except Exception:  # noqa: BLE001 -- an unmeasured fact claims nothing
        return dictUnknown


_DICT_ARCH_NORMALIZATION = {
    "aarch64": "arm64",
    "arm64": "arm64",
    "x86_64": "amd64",
    "amd64": "amd64",
}


def _fsNormalizeArch(sArch):
    """Map raw arch labels to a canonical 'arm64'/'amd64' form."""
    return _DICT_ARCH_NORMALIZATION.get((sArch or "").strip().lower(), "")


def fsHostArch():
    """Return the canonical host architecture, '' if unrecognized.

    ``platform.machine()`` names the INTERPRETER's architecture, which
    is the machine's only when the interpreter runs natively. An x86_64
    Python under Rosetta answers x86_64 on an arm64 Mac, so the arch
    preflight compared the wrong pair and never warned about the
    emulated build it was there to catch (measured, 2026-09-18). Only
    macOS translates, and it translates one way, so a translated
    interpreter proves an arm64 machine.
    """
    if fbInterpreterRunsTranslated():
        return "arm64"
    return _fsNormalizeArch(platform.machine())


def fsDockerVmArch():
    """Return the canonical Docker VM architecture, '' on any error."""
    try:
        processResult = subprocess.run(
            ["docker", "info", "--format", "{{.Architecture}}"],
            capture_output=True,
            text=True,
            timeout=10, encoding="utf-8",
        )
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return ""
    if processResult.returncode != 0:
        return ""
    return _fsNormalizeArch(processResult.stdout)


def _fsArchRemediation():
    """Return remediation text for an arch mismatch (Colima-aware)."""
    from vaibify.docker.dockerContext import fbColimaActive
    if fbColimaActive():
        return "Run `colima delete && colima start --arch aarch64`."
    return (
        "Recreate your Docker VM/context with an aarch64 (arm64) "
        "architecture to avoid QEMU emulation."
    )


def _fpreflightArchGpuFail():
    """Return a fail-level PreflightResult for arm64 host with GPU feature."""
    return PreflightResult(
        sName="arch-gpu",
        sLevel="fail",
        sMessage=(
            "NVIDIA CUDA images are amd64-only; the GPU feature is "
            "not supported on Apple Silicon."
        ),
        sRemediation="Disable in vaibify.yml: `features: { gpu: false }`.",
    )


def _fpreflightArchQemuWarn(sHost, sVm):
    """Return a warn-level PreflightResult for QEMU-emulated builds."""
    return PreflightResult(
        sName="arch-mismatch",
        sLevel="warn",
        sMessage=(
            f"Host arch {sHost} differs from Docker VM arch {sVm}. "
            "Build will use QEMU emulation (5-10x slower)."
        ),
        sRemediation=_fsArchRemediation(),
    )


def _flistArchMismatchResults(config, sHost, sVm):
    """Build PreflightResult list for an arm64 host paired with amd64 VM."""
    if getattr(getattr(config, "features", None), "bGpu", False):
        return [_fpreflightArchGpuFail()]
    return [_fpreflightArchQemuWarn(sHost, sVm)]


def _flistPreflightArch(config):
    """Return list of PreflightResult records for arch checks."""
    sHost = fsHostArch()
    sVm = fsDockerVmArch()
    if not sHost or not sVm:
        return []
    if sHost == "arm64" and sVm == "amd64":
        return _flistArchMismatchResults(config, sHost, sVm)
    return []


_I_DOCKER_DISK_WARN_BYTES = 50 * (2 ** 30)


def _fiDockerDfBytes():
    """Return total bytes used reported by `docker system df`, or -1."""
    try:
        processResult = subprocess.run(
            ["docker", "system", "df", "--format", "{{json .}}"],
            capture_output=True,
            text=True,
            timeout=10, encoding="utf-8",
        )
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return -1
    if processResult.returncode != 0:
        return -1
    return _fiSumDfSizeBytes(processResult.stdout)


def _fiParseDfRowBytes(sLine):
    """Parse one docker-df JSON row to bytes; -1 on any error."""
    try:
        dictRow = json.loads(sLine)
    except (ValueError, TypeError):
        return -1
    return _fiParseHumanSize(str(dictRow.get("Size", "")).strip())


def _fiSumDfSizeBytes(sJsonLines):
    """Sum Size across docker-df JSON rows; -1 on parse failure or empty."""
    iTotalBytes = 0
    bAnyParsed = False
    for sLine in (sJsonLines or "").splitlines():
        sLine = sLine.strip()
        if not sLine:
            continue
        iBytes = _fiParseDfRowBytes(sLine)
        if iBytes < 0:
            return -1
        iTotalBytes += iBytes
        bAnyParsed = True
    return iTotalBytes if bAnyParsed else -1


_DICT_SIZE_SUFFIX_MULTIPLIER = {
    "B": 1,
    "KB": 1000, "K": 1000,
    "MB": 1000 ** 2, "M": 1000 ** 2,
    "GB": 1000 ** 3, "G": 1000 ** 3,
    "TB": 1000 ** 4, "T": 1000 ** 4,
    "KIB": 1024, "MIB": 1024 ** 2,
    "GIB": 1024 ** 3, "TIB": 1024 ** 4,
}


def _fiParseHumanSize(sSize):
    """Parse '1.2GB'-style strings to bytes; -1 on parse failure."""
    sUpper = (sSize or "").upper().strip()
    if not sUpper:
        return 0
    for sSuffix in sorted(_DICT_SIZE_SUFFIX_MULTIPLIER, key=len, reverse=True):
        if sUpper.endswith(sSuffix):
            sNumber = sUpper[:-len(sSuffix)].strip()
            try:
                fValue = float(sNumber)
            except ValueError:
                return -1
            return int(fValue * _DICT_SIZE_SUFFIX_MULTIPLIER[sSuffix])
    try:
        return int(float(sUpper))
    except ValueError:
        return -1


def _fpreflightDiskWarn(iBytes):
    """Return a warn-level PreflightResult for high daemon storage USAGE.

    Usage, never headroom, and the wording says so. ``docker system
    df`` reports what the daemon is holding; it says nothing about
    what is left. The old wording ("the VM may run out of space
    mid-build") warned a roomy 1 TB daemon and stayed silent on a
    nearly full 40 GB one, which is the exact opposite of the reading
    a researcher takes from it. Real headroom needs runtime-specific
    evidence that this check does not have, so it does not claim any.
    """
    from vaibify.docker.dockerContext import fdictClassifyDockerRuntime
    from vaibify.docker.runtimeRemedies import (
        S_SITUATION_RECLAIM_DISK, ftRemedyForSituation,
    )
    fGigabytes = iBytes / (2 ** 30)
    sRemediation, sCommand = ftRemedyForSituation(
        S_SITUATION_RECLAIM_DISK, fdictClassifyDockerRuntime(),
    )
    return PreflightResult(
        sName="docker-storage-usage",
        sLevel="warn",
        sMessage=(
            f"Docker is holding {fGigabytes:.1f} GB of images, volumes "
            "and build cache. This is how much it is USING; it is not "
            "a measurement of how much room is left."
        ),
        sRemediation=sRemediation,
        sCommand=sCommand,
        sMechanism=(
            "Sums the Size column of `docker system df --format "
            "'{{json .}}'`. The daemon reports no free-space figure "
            "there, so no headroom claim can be derived from it."
        ),
    )


def _flistPreflightDisk():
    """Return list of PreflightResult records for daemon storage usage."""
    iBytes = _fiDockerDfBytes()
    if iBytes < 0:
        return [PreflightResult(
            sName="docker-storage-usage",
            sLevel=S_LEVEL_NOT_CHECKED,
            sMessage="`docker system df` did not answer.",
        )]
    if iBytes >= _I_DOCKER_DISK_WARN_BYTES:
        return [_fpreflightDiskWarn(iBytes)]
    return []


_I_DOCKER_MEMORY_MIN_BYTES = 4 * (2 ** 30)


def _fiDockerVmMemoryBytes():
    """Return Docker VM total memory in bytes, or -1 on any error."""
    try:
        processResult = subprocess.run(
            ["docker", "info", "--format", "{{.MemTotal}}"],
            capture_output=True,
            text=True,
            timeout=10, encoding="utf-8",
        )
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return -1
    if processResult.returncode != 0:
        return -1
    sValue = (processResult.stdout or "").strip()
    try:
        return int(sValue)
    except ValueError:
        return -1


def _ftMemoryRemediation():
    """Return ``(sRemediation, sCommand)`` for a small daemon memory."""
    from vaibify.docker.dockerContext import fdictClassifyDockerRuntime
    from vaibify.docker.runtimeRemedies import (
        S_SITUATION_MORE_DAEMON_MEMORY, ftRemedyForSituation,
    )
    return ftRemedyForSituation(
        S_SITUATION_MORE_DAEMON_MEMORY, fdictClassifyDockerRuntime(),
    )


def _flistPreflightMemory():
    """Return list of PreflightResult records for daemon memory."""
    iBytes = _fiDockerVmMemoryBytes()
    if iBytes < 0:
        return [PreflightResult(
            sName="docker-memory",
            sLevel=S_LEVEL_NOT_CHECKED,
            sMessage="the daemon did not report its total memory.",
        )]
    if iBytes >= _I_DOCKER_MEMORY_MIN_BYTES:
        return []
    fGigabytes = iBytes / (2 ** 30)
    sRemediation, sCommand = _ftMemoryRemediation()
    return [PreflightResult(
        sName="docker-memory",
        sLevel="warn",
        sMessage=(
            f"The Docker daemon has {fGigabytes:.1f} GB RAM. Builds "
            "with heavy Python packages may be OOM-killed (exit 137)."
        ),
        sRemediation=sRemediation,
        sCommand=sCommand,
        sMechanism=(
            "Reads `docker info --format '{{.MemTotal}}'`, which is "
            "the DAEMON's memory. On macOS that is a virtual machine "
            "with its own allocation, routinely half the host's."
        ),
    )]


def flistRunBuildPreflight(config):
    """Return ordered list of PreflightResult records for `vaibify build`."""
    listResults = [fpreflightDaemon("build")]
    if any(r.sLevel == "fail" and r.sName == "docker-daemon"
           for r in listResults):
        return listResults
    listResults.extend(_flistPreflightArch(config))
    listResults.extend(_flistPreflightDisk())
    listResults.extend(_flistPreflightMemory())
    resultColimaVersion = fpreflightColimaVersion()
    if resultColimaVersion is not None:
        listResults.append(resultColimaVersion)
    listResults.extend(_flistPreflightConfiguration(config))
    preflightFreeDisk = fpreflightDaemonFreeDisk()
    if preflightFreeDisk is not None:
        listResults.append(preflightFreeDisk)
    return listResults


# The config-scoped checks. The dashboard's build route re-lists the
# SAME set, with refusal codes, in buildRoutes._flistConfigurationPreflights:
# two lanes that drifted would leave the lane a researcher used missing
# a check, so tests/testBothBuildLanesPreflightAlike.py::
# test_both_build_lanes_run_the_same_configuration_checks binds them.
T_CONFIGURATION_PREFLIGHTS = (
    fpreflightConfigurationFields,
    fpreflightBaseImage,
    fpreflightSystemPackageNames,
    fpreflightPythonPackageNames,
    fpreflightRepositoryBranches,
)


def _flistPreflightConfiguration(config):
    """Return every config-scoped preflight result, in reporting order.

    The same checks the dashboard's build route runs, named here once:
    each asks an authority (the field's own format, the image's
    toolchain, Ubuntu's archive, pypi.org, each git remote) whether the
    build's inputs resolve, so an hour is not spent discovering that
    one does not.
    """
    listConfigurationResults = []
    for fnPreflight in T_CONFIGURATION_PREFLIGHTS:
        preflightResult = fnPreflight(config)
        if preflightResult is not None:
            listConfigurationResults.append(preflightResult)
    return listConfigurationResults


def _fnPrintWarningsIfAny(listResults):
    """Print warn-level results so users see them before the build."""
    listWarnings = [r for r in listResults if r.sLevel == "warn"]
    if not listWarnings:
        return
    fnPrintPreflightReport(listWarnings)


def _fnEnforceBuildPreflight(config):
    """Run pre-flight checks; exit on fail, print warnings on warn."""
    listPreflight = flistRunBuildPreflight(config)
    if any(r.sLevel == "fail" for r in listPreflight):
        fnPrintPreflightReport(listPreflight)
        sys.exit(1)
    _fnPrintWarningsIfAny(listPreflight)


@click.command("build")
@click.option(
    "--no-cache",
    "bNoCache",
    is_flag=True,
    default=False,
    help="Build the image without using Docker cache.",
)
@click.option(
    "--project", "-p", "sProjectName", default=None,
    help="Project name (omit if in a project directory "
    "or only one project exists).",
)
def fnBuildCommand(bNoCache, sProjectName):
    """Build the Vaibify Docker image from vaibify.yml."""
    config = fconfigResolveProject(sProjectName)
    sDockerDir = fsDockerDir()
    _fnEnforceBuildPreflight(config)
    click.echo(f"Building image {config.sProjectName}:latest ...")
    # `-p <name>` resolves a project from ANYWHERE, so the directory
    # must come from the same resolution the config did -- not from
    # the working directory, which names a different project's repo.
    sProjectDirectory = os.path.dirname(
        fsResolveProjectConfigPath(sProjectName),
    )
    sAttemptedIso = fsNowIso()
    try:
        fnBuildFromConfig(
            config, sDockerDir, bNoCache, sProjectDirectory,
        )
    except (RuntimeError, FileNotFoundError, OSError,
            ValueError) as error:
        _fnHandleBuildError(error, config.sProjectName, sAttemptedIso)
    click.echo("Build complete.")
    click.echo(
        "Run `vaibify stop && vaibify start` to pick up the new "
        "image in your container."
    )


# ---------------------------------------------------------------------
# Building beside the running container: is there memory for both?
# ---------------------------------------------------------------------

S_RESERVE_NOT_RUNNING = "not-running"
S_RESERVE_CAP = "cap"
S_RESERVE_SAMPLED = "sampled"
S_RESERVE_UNKNOWN = "unknown"


def fdictDecideBuildBeside(iDaemonBytes, iReserveBytes, sReserveKind):
    """Decide whether a build may run beside the container; three-state.

    ``iReserveBytes`` is what the running container may hold: its
    memory cap, or what it was measured using when it has no cap. The
    build may run beside it when the daemon's total, less that reserve,
    still leaves the ``_I_DOCKER_MEMORY_MIN_BYTES`` a build is assumed
    to need. The rule is conservative: a cap is an upper bound, not a
    reservation, and ``docker build`` itself runs uncapped. ``bBeside``
    is ``None`` when either figure could not be read.
    """
    dictDecision = {
        "iDaemonBytes": iDaemonBytes, "iReserveBytes": iReserveBytes,
        "sReserveKind": sReserveKind,
        "iBuildBytes": _I_DOCKER_MEMORY_MIN_BYTES,
    }
    if sReserveKind == S_RESERVE_NOT_RUNNING:
        dictDecision["bBeside"] = True
    elif iDaemonBytes is None or iDaemonBytes < 0 or iReserveBytes is None:
        dictDecision["bBeside"] = None
    else:
        dictDecision["bBeside"] = (
            iDaemonBytes - iReserveBytes >= _I_DOCKER_MEMORY_MIN_BYTES)
    return dictDecision


def fdictAssessBuildBesideContainer(sContainerName, dictMemorySample=None):
    """Measure and decide whether a rebuild can run beside the container.

    The same answer serves the dashboard's Rebuild and ``vaibify doctor
    --build``. ``dictMemorySample`` is the hub's latest measurement of
    an uncapped container's memory, which the command line does not
    have. The decision carries the sentence and command to show.
    """
    from vaibify.docker.dockerContext import fdictClassifyDockerRuntime
    iReserveBytes, sReserveKind = _ftReadContainerMemoryReserve(
        sContainerName, dictMemorySample)
    if sReserveKind == S_RESERVE_NOT_RUNNING:
        dictDecision = fdictDecideBuildBeside(None, 0, sReserveKind)
        return dict(dictDecision, **_fdictDescribeBuildBeside(dictDecision, {}))
    dictDecision = fdictDecideBuildBeside(
        _fiDockerVmMemoryBytes(), iReserveBytes, sReserveKind)
    dictDecision.update(_fdictDescribeBuildBeside(
        dictDecision, fdictClassifyDockerRuntime()))
    return dictDecision


def _ftReadContainerMemoryReserve(sContainerName, dictMemorySample):
    """Return ``(iReserveBytes or None, sReserveKind)`` for the container."""
    from vaibify.config.resourceLimits import (
        S_KIND_FINITE, fdictParseRunningLimits,
    )
    from vaibify.docker.containerManager import (
        fdictGetContainerStatus, fjsonInspectContainer,
    )
    if not fdictGetContainerStatus(sContainerName)["bRunning"]:
        return 0, S_RESERVE_NOT_RUNNING
    jsonInspect = fjsonInspectContainer(sContainerName) or {}
    dictHostConfig = jsonInspect.get("HostConfig")
    if not dictHostConfig:
        return None, S_RESERVE_UNKNOWN
    dictMemory = fdictParseRunningLimits(dictHostConfig)["dictMemory"]
    if dictMemory["sKind"] == S_KIND_FINITE:
        return dictMemory["iBytes"], S_RESERVE_CAP
    iSampledUseBytes = _fiSampledUseOfContainer(
        dictMemorySample, jsonInspect.get("Id"))
    if iSampledUseBytes is not None:
        return iSampledUseBytes, S_RESERVE_SAMPLED
    return None, S_RESERVE_UNKNOWN


def _fiSampledUseOfContainer(dictMemorySample, sContainerId):
    """Return the sample's working set only if it is this container's.

    A container recreated under the same name keeps the name's record
    until it is measured itself, so the name alone proves nothing.
    """
    if not sContainerId or not dictMemorySample:
        return None
    if dictMemorySample.get("sContainerId") != sContainerId:
        return None
    return dictMemorySample.get("iWorkingSetBytes")


_DICT_RUNTIME_DISPLAY_NAME = {
    "colima": "Colima", "docker-desktop": "Docker Desktop",
}


def _fsGigabytes(iBytes):
    """Return a byte count in GB with one decimal, as the page reads it."""
    return f"{iBytes / (2 ** 30):.1f} GB"


def _fdictDescribeBuildBeside(dictDecision, dictRuntime):
    """Return ``{sMessage, sRemedy, sCommand}`` for a build-beside decision."""
    if dictDecision["sReserveKind"] == S_RESERVE_NOT_RUNNING:
        return {"sMessage": (
            "The container is not running, so the build stops nothing."),
            "sRemedy": "", "sCommand": ""}
    if dictDecision["bBeside"] is None:
        return {"sMessage": (
            "vaibify could not tell how much memory Docker or your running "
            "container has, so it will stop the container before building. "
            "If the build fails, you'll need to start the container again."),
            "sRemedy": "", "sCommand": ""}
    sSentence = _fsDescribeMemoryFigures(dictDecision, dictRuntime)
    if dictDecision["bBeside"]:
        return {"sMessage": sSentence + (
            " vaibify will build beside it and switch when the build "
            "succeeds."), "sRemedy": "", "sCommand": ""}
    return dict(_fdictMoreMemoryRemedy(dictDecision, dictRuntime), sMessage=(
        sSentence + " vaibify will stop the container before building. If "
        "the build fails, you'll need to start the container again."))


def _fsDescribeMemoryFigures(dictDecision, dictRuntime):
    """Say how much memory the daemon has and the container may hold."""
    sRuntime = _DICT_RUNTIME_DISPLAY_NAME.get(
        (dictRuntime or {}).get("sRuntime"), "Docker")
    sReserve = _fsGigabytes(dictDecision["iReserveBytes"])
    sHolds = (f"is using {sReserve} now" if dictDecision["sReserveKind"]
              == S_RESERVE_SAMPLED else f"may use up to {sReserve}")
    return (
        f"{sRuntime} has {_fsGigabytes(dictDecision['iDaemonBytes'])}. "
        f"Your running container {sHolds}, and a build needs about "
        f"{_fsGigabytes(dictDecision['iBuildBytes'])}.")


def _fdictMoreMemoryRemedy(dictDecision, dictRuntime):
    """Name how to give the daemon enough memory to build beside next time."""
    import math
    from vaibify.docker.dockerContext import S_RUNTIME_COLIMA
    from vaibify.docker.runtimeRemedies import fsColimaCommand
    if (dictRuntime or {}).get("sRuntime") != S_RUNTIME_COLIMA:
        sRemedy, sCommand = _ftMemoryRemediation()
        return {"sRemedy": sRemedy, "sCommand": sCommand}
    iGigabytes = math.ceil((
        dictDecision["iReserveBytes"] + dictDecision["iBuildBytes"])
        / (2 ** 30)) + 1
    return {"sRemedy": (
        "To build beside the container next time, give Colima more memory; "
        "stopping Colima stops every container it hosts."),
        "sCommand": fsColimaCommand("stop", dictRuntime) + " && "
        + fsColimaCommand("start", dictRuntime, f"--memory {iGigabytes}")}
