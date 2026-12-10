"""Hub routes that run a Docker image build and report its progress.

Split from ``registryRoutes`` along a real seam: the registry module
answers "what projects exist and what containers do they own", while
this module owns the long-running build — its execution thread, its
live progress record, and the two endpoints the dashboard uses to
start a build and to watch one. The two concerns change for different
reasons (registry CRUD versus build mechanics), and the build side
carries its own state.

The progress record is in-process only: a hub restart forgets it,
which is honest — the build it described died with the process. The
worker thread owns the record's lifecycle flags, because the POST
that started the build can be cancelled (tab closed) while the
docker build keeps running; only the thread knows when it actually
ended, and the polled GET lets a reopened tab re-attach to the same
build.
"""

__all__ = ["fnRegisterAll"]

import asyncio
import logging
import os
from collections import deque

from fastapi import HTTPException, Request

from vaibify.config.containerLock import LifecycleLockedError


logger = logging.getLogger(__name__)

_I_BUILD_PROGRESS_TAIL_LINES = 200
_DICT_BUILD_PROGRESS = {}


def fnRegisterAll(app, dictCtx):
    """Register the build, acquire, switch and build-progress routes."""
    from vaibify.gui.routes import rebuildRoutes
    rebuildRoutes.fnRegisterAll(app, dictCtx)
    _fnRegisterBuildContainer(app, dictCtx)
    _fnRegisterAcquireImage(app, dictCtx)
    _fnRegisterSwitchToBuilding(app, dictCtx)
    _fnRegisterSwitchToPinnedImage(app, dictCtx)
    _fnRegisterBuildProgress(app, dictCtx)


def _fnRefuseBuildOfObtainedImage(dictProject):
    """409 a plain build of a project whose image is OBTAINED.

    A build would replace ``<projectName>:latest`` with a rebuild of a
    different digest while the registry still said the image was the
    author's, and the origin record would go stale in silence. The way
    back is the explicit switch, which clears the source and the record
    in one locked mutation.
    """
    from vaibify.config.registryManager import fbProjectImageIsObtained
    if not fbProjectImageIsObtained(dictProject):
        return
    raise HTTPException(409, detail={"sMessage": (
        "This project's image is the author's pinned image, obtained "
        "rather than built. To build from the Dockerfile instead, choose "
        "'Switch to building from the Dockerfile' on the Rebuild menu; "
        "to obtain the pinned image again, choose 'Re-obtain the pinned "
        "image'."
    ), "sAction": "switch-to-building"})


def _fdictOpenBuildProgress(sName):
    """Create and register the live progress record for one build.

    The record carries when the build started and, once it ends, when
    it stopped: a failure card that cannot say when the attempt was
    reads the same an hour later as a minute later.
    """
    from vaibify.cli.commandBuild import fsNowIso
    dictProgress = {
        "bLive": True,
        "dequeTail": deque(maxlen=_I_BUILD_PROGRESS_TAIL_LINES),
        "iLineCount": 0,
        "sOutcome": "",
        "sFailureMessage": "",
        "bOfferDiagnosis": True,
        "sStartedIso": fsNowIso(),
        "sFinishedIso": "",
        "dictOutcome": None,
        "listDriftLines": [],
    }
    _DICT_BUILD_PROGRESS[sName] = dictProgress
    return dictProgress


def _fnRecordBuildLine(dictProgress, sLine):
    """Append one already-redacted build output line to the record."""
    dictProgress["dequeTail"].append(sLine.rstrip("\n"))
    dictProgress["iLineCount"] += 1


def _fnCloseBuildProgress(dictProgress, sOutcome):
    """Mark the build finished; outcome lands before the live flag drops."""
    from vaibify.cli.commandBuild import fsNowIso
    dictProgress["sFinishedIso"] = dictProgress.get("sFinishedIso") or (
        fsNowIso())
    dictProgress["sOutcome"] = sOutcome
    dictProgress["bLive"] = False


def _fnRecordBuildFailureExplanation(dictProgress, error, dictProject):
    """Give the record the outcome the build route answers with.

    A page that re-attached to the build reads it from here, so both
    ways to the failure card say the same thing and offer the same
    next step. The safety line's facts are measured here, after the
    failure, because what is safe is a measurement and not a promise.
    A fault in the explaining keeps the defaults (no sentence,
    diagnosis offered) and is logged: it must never keep the record
    from closing, or a watching page would poll forever.
    """
    from vaibify.cli.commandBuild import fdictMeasureBuildFailureFacts, fsNowIso
    from vaibify.docker.dockerErrorDiagnosis import fdictDescribeBuildOutcome
    dictProgress["sFinishedIso"] = fsNowIso()
    try:
        sImageRepository = (
            dictProject.get("sContainerName") or dictProject["sName"])
        dictOutcome = fdictDescribeBuildOutcome(
            dictProject["sName"], error,
            getattr(error, "sStderrTail", "") or "",
            fdictMeasureBuildFailureFacts(sImageRepository),
            dictProgress["sStartedIso"], dictProgress["sFinishedIso"])
    except Exception:
        logger.exception("Could not explain a failed build")
        return
    dictProgress["dictOutcome"] = dictOutcome
    dictProgress["sFailureMessage"] = dictOutcome["sDetails"]
    dictProgress["bOfferDiagnosis"] = dictOutcome["bOfferDiagnosis"]


def _fnRegisterBuildContainer(app, dictCtx):
    """Register POST /api/containers/{sName}/build."""

    @app.post("/api/containers/{sName}/build")
    async def fdictBuildContainer(
        sName: str, bNoCache: bool = False, bPreflightOnly: bool = False,
        bStaged: bool = False,
    ):
        from vaibify.gui.registryRoutes import _fdictRequireProject
        from vaibify.gui.routeContext import (
            fnRefuseContainerOnlyForHostProject,
        )
        # Before the daemon check, deliberately. On a machine with no
        # Docker at all -- the researcher host mode exists for -- a
        # daemon-first order answers "Docker is unavailable" for a
        # project that never wanted Docker.
        fnRefuseContainerOnlyForHostProject(sName, "Building an image")
        dictCtx["require"]()
        dictProject = _fdictRequireProject(sName)
        _fnRefuseBuildOfObtainedImage(dictProject)
        _fnRefuseWhileABuildIsLive(sName)
        await asyncio.to_thread(_fnRefuseUnbuildableConfiguration, dictProject)
        await asyncio.to_thread(_fnRefuseWhenDaemonDiskIsFull)
        await asyncio.to_thread(_fnRefuseWhileTheNameIsLocked, sName)
        listHostWarnings = await asyncio.to_thread(
            _flistHostResourceWarnings, dictProject)
        await asyncio.to_thread(_fnRefuseWhenBuildxIsNeeded, dictProject)
        if bPreflightOnly:
            # A Rebuild may stop the container before it builds, so a
            # refusal raised only by the build left no container and no
            # build (2026-09-21). EVERY refusal is asked before this
            # answer, which also says whether the build fits beside it.
            from .routes.rebuildRoutes import fdictAssessBuildBesideForHub
            return {"bReady": True, "dictBuildBeside": await asyncio.to_thread(
                fdictAssessBuildBesideForHub, app.state, dictProject)}
        dictProgress = _fdictOpenBuildProgress(sName)
        for sWarning in listHostWarnings:
            _fnRecordBuildLine(dictProgress, sWarning)
        try:
            await asyncio.to_thread(
                _fnExecuteBuild, dictProject, bNoCache, dictProgress, bStaged,
            )
        except LifecycleLockedError as error:
            raise _ferrorLifecycleRefusal(error)
        except Exception as error:
            sTail = getattr(error, "sStderrTail", "") or ""
            logger.error(
                "Build failed for %s: %s%s",
                sName, error,
                "\nstderr tail:\n" + sTail if sTail else "",
            )
            dictDetail = _fdictBuildFailureDetail(error, sTail, sName)
            dictDetail["dictOutcome"] = dictProgress.get("dictOutcome")
            raise HTTPException(500, detail=dictDetail)
        return {"bSuccess": True, "sMessage": "Build complete",
                "listDriftLines": dictProgress["listDriftLines"]}



S_REFUSAL_LIFECYCLE_LOCKED = "lifecycle-locked"


def _ferrorLifecycleRefusal(error):
    """Return the 409 for a name another operation holds, as a REFUSAL.

    It carries a refusal code because the page reads a bare 409 from
    this route as "a build is already running" and attaches to it: a
    rename or a deletion holding the name is not a build.
    """
    return HTTPException(409, detail={
        "sMessage": str(error), "sRefusal": S_REFUSAL_LIFECYCLE_LOCKED,
    })


def _fnRefuseWhileTheNameIsLocked(sName):
    """409 before anything starts when another operation holds the name."""
    from vaibify.config.containerLock import fnRefuseWhileLifecycleLockHeld
    try:
        fnRefuseWhileLifecycleLockHeld(sName)
    except LifecycleLockedError as error:
        raise _ferrorLifecycleRefusal(error)


S_REFUSAL_UNKNOWN_PYTHON_PACKAGE = "unknown-python-package"
S_REFUSAL_UNSUPPORTED_BASE_IMAGE = "unsupported-base-image"
S_REFUSAL_DAEMON_DISK_FULL = "daemon-disk-full"
S_REFUSAL_UNKNOWN_REPOSITORY_BRANCH = "unknown-repository-branch"
S_REFUSAL_UNKNOWN_SYSTEM_PACKAGE = "unknown-system-package"
S_REFUSAL_UNUSABLE_CONFIGURATION = "unusable-configuration"


def _flistConfigurationPreflights():
    """Return ``(check, refusal code)`` for every config-scoped preflight.

    One table rather than a helper per check: five checks with the same
    shape were copies of the same twelve lines away from being
    unmaintainable, and a sixth would have been written the same way.
    Each check answers for the researcher's vaibify.yml and is the same
    one ``vaibify build`` runs; the set must match
    ``commandBuild.T_CONFIGURATION_PREFLIGHTS``, which a test enforces.
    """
    from vaibify.cli.baseImagePreflight import fpreflightBaseImage
    from vaibify.cli.configFieldPreflight import fpreflightConfigurationFields
    from vaibify.cli.pythonPackagePreflight import (
        fpreflightPythonPackageNames,
    )
    from vaibify.cli.repositoryPreflight import fpreflightRepositoryBranches
    from vaibify.cli.systemPackagePreflight import fpreflightSystemPackageNames
    return [
        (fpreflightConfigurationFields, S_REFUSAL_UNUSABLE_CONFIGURATION),
        (fpreflightBaseImage, S_REFUSAL_UNSUPPORTED_BASE_IMAGE),
        (fpreflightSystemPackageNames, S_REFUSAL_UNKNOWN_SYSTEM_PACKAGE),
        (fpreflightPythonPackageNames, S_REFUSAL_UNKNOWN_PYTHON_PACKAGE),
        (fpreflightRepositoryBranches, S_REFUSAL_UNKNOWN_REPOSITORY_BRANCH),
    ]


def _fnRefuseOnFailedPreflight(preflightResult, sRefusal, iStatus=409):
    """409 a build on a failed preflight; log anything weaker and go on.

    The refusal carries a CODE because the dashboard reads a bare 409
    from this route as "a build is already running" and attaches to it:
    a refusal that is not a build must say so or it renders as one. A
    not-checked answer -- an index, archive or remote that could not be
    asked -- is never a refusal. ``iStatus`` exists for the acquire
    route, whose page reads a 409 naming no action the same way and
    has no reader of the code.
    """
    from vaibify.cli.preflightResult import S_LEVEL_FAIL
    if preflightResult is None:
        return
    if preflightResult.sLevel != S_LEVEL_FAIL:
        logger.info("Build preflight: %s", preflightResult.sMessage)
        return
    raise HTTPException(iStatus, detail={
        "sMessage": (
            f"{preflightResult.sMessage} {preflightResult.sRemediation}"
        ),
        "sRefusal": sRefusal,
    })


def _fnRefuseUnbuildableConfiguration(dictProject):
    """409 a build whose own vaibify.yml cannot produce a container.

    The config is loaded ONCE for every check. An unreadable or missing
    vaibify.yml is refused here, by name, before anything happens: it
    used to be left for the build to report, which it did only after
    the Rebuild had already removed the container.
    """
    configProject = _fconfigLoadOrRefuse(dictProject)
    for fnPreflight, sRefusal in _flistConfigurationPreflights():
        _fnRefuseOnFailedPreflight(fnPreflight(configProject), sRefusal)


def _fconfigLoadOrRefuse(dictProject):
    """Return the project's loaded vaibify.yml, or 409 naming why it cannot be."""
    from vaibify.cli.configLoader import fconfigLoadFromPath
    try:
        return fconfigLoadFromPath(dictProject["sConfigPath"])
    except BaseException as error:  # noqa: BLE001 -- the loader may exit
        sReason = str(error) or type(error).__name__
        raise HTTPException(409, detail={
            "sMessage": (
                f"vaibify.yml for '{dictProject.get('sName', '')}' could not "
                f"be read: {sReason}. Fix it, then rebuild."),
            "sRefusal": S_REFUSAL_UNUSABLE_CONFIGURATION,
        })


S_REFUSAL_BUILDX_MISSING = "buildx-missing"


def _fnRefuseWhenBuildxIsNeeded(dictProject):
    """409 a build whose chain only buildx can build, on a machine without it.

    The build raises the same refusal, but only once it reaches the
    Dockerfile in question -- after the Rebuild has stopped the
    container. Asked here, it costs a file read, and a buildx probe
    only when some Dockerfile in the chain needs one.
    """
    from vaibify.cli.configLoader import fsDockerDir
    from vaibify.docker.buildKitRequirement import BuildKitRequiredError
    from vaibify.docker.imageBuilder import fnRefuseWhenChainNeedsBuildKit
    try:
        fnRefuseWhenChainNeedsBuildKit(
            _fconfigLoadOrRefuse(dictProject), fsDockerDir())
    except BuildKitRequiredError as error:
        raise HTTPException(409, detail={
            "sMessage": str(error), "sRefusal": S_REFUSAL_BUILDX_MISSING,
        })


S_REFUSAL_HOST_CANNOT_BUILD = "host-cannot-build"


def _flistHostResourceWarnings(dictProject):
    """Return the machine checks ``vaibify build`` prints, as log lines.

    The daemon's memory and the virtual machine's architecture: a build
    on an undersized or emulating machine is one the researcher should
    hear about before it starts, not an hour into it, and the GUI build
    used to skip both (alpha tester, 2026-10-24). A failure (the GPU
    feature on an Apple Silicon Mac) refuses the build as the CLI does;
    a warning is written at the top of the build log, where the build
    window shows it, and the build goes on.
    """
    from vaibify.cli.commandBuild import (
        _flistPreflightArch, _flistPreflightMemory,
    )
    from vaibify.cli.configLoader import fconfigLoadFromPath
    try:
        configProject = fconfigLoadFromPath(dictProject["sConfigPath"])
    except Exception:  # noqa: BLE001 -- the build reports an unreadable file
        configProject = None
    listLines = []
    for preflightResult in (
            _flistPreflightArch(configProject) + _flistPreflightMemory()):
        _fnRefuseOnFailedPreflight(
            preflightResult, S_REFUSAL_HOST_CANNOT_BUILD)
        if preflightResult.sLevel == "warn":
            listLines.append(
                f"[vaib] WARNING: {preflightResult.sMessage} "
                f"{preflightResult.sRemediation}".rstrip())
    return listLines


def _fnRefuseWhenDaemonDiskIsFull():
    """409 a build the daemon's disk cannot hold, before a layer is written.

    Host-scoped rather than config-scoped: it answers for the machine,
    not the project, which is why it stands outside the table above.
    """
    from vaibify.cli.daemonDiskPreflight import fpreflightDaemonFreeDisk
    _fnRefuseOnFailedPreflight(
        fpreflightDaemonFreeDisk(), S_REFUSAL_DAEMON_DISK_FULL,
    )


def _fnRefuseAcquisitionWhenDaemonDiskIsFull():
    """507 an acquisition the daemon's disk cannot hold, before a byte moves.

    Obtaining loads the pinned image into the daemon and then BUILDS
    the agent overlays on it, so it needs the room a build needs (a
    full daemon disk was first noticed by an agent inside the started
    container, 2026-10-11). The status is 507 because the page reads a
    409 from this route that names no action as an acquisition already
    running, and would attach to a progress record that does not exist.
    """
    from vaibify.cli.daemonDiskPreflight import fpreflightDaemonFreeDisk
    _fnRefuseOnFailedPreflight(
        fpreflightDaemonFreeDisk(), S_REFUSAL_DAEMON_DISK_FULL, iStatus=507,
    )


def _fnRefuseWhileABuildIsLive(sName):
    """409 when a build or an acquisition already owns this project's record."""
    dictExisting = _DICT_BUILD_PROGRESS.get(sName)
    if dictExisting is not None and dictExisting["bLive"]:
        raise HTTPException(409, detail={
            "sMessage": (
                "A build for this project is already running."
            ),
        })


S_ACTION_STOP_FIRST = "stop-first"


def _fdictContainerStatusOrNone(dictProject):
    """Ask the daemon whether the project's container exists; ``None`` if it cannot say."""
    from vaibify.docker.containerManager import fdictGetContainerStatus
    try:
        return fdictGetContainerStatus(dictProject["sContainerName"])
    except OSError:
        return None


def _fnRefuseWhileTheContainerExists(dictContainerStatus, sVerb):
    """409 unless the daemon has confirmed the project's container is gone.

    Re-obtaining and switching both rewrite what the project's name
    resolves to -- the tag, the registry entry, the origin record --
    so doing either under a container that still exists leaves the
    old image on screen described as the new one. The frontend stops
    the container first, but a stop it could not complete must not
    let the transition through, so the daemon is asked here and an
    answer that cannot be had refuses too.
    """
    if dictContainerStatus is None:
        raise HTTPException(409, detail={
            "sMessage": (
                f"{sVerb} needs the daemon to confirm the container is "
                "gone, and it could not be asked."
            ),
            "sAction": S_ACTION_STOP_FIRST,
        })
    if dictContainerStatus.get("bExists"):
        raise HTTPException(409, detail={
            "sMessage": (
                f"{sVerb} is refused while the container exists "
                f"({dictContainerStatus.get('sStatus')}). Stop it first; a "
                "stop that failed has to be fixed, not skipped."
            ),
            "sAction": S_ACTION_STOP_FIRST,
        })


def _fnRegisterAcquireImage(app, dictCtx):
    """Register POST /api/containers/{sName}/acquire-image.

    The twin of ``/build`` for a project whose image is the author's
    PINNED one: same progress record, same shape, so the dashboard's
    build modal polls it unchanged. The worker obtains the image
    through the published chain, proves which overlays it holds,
    stacks the additions the wizard asked for, tags the result as the
    project's, describes it in ``vaibify.yml`` and the registry, and
    only then writes the origin record the launch guard admits a start
    on. Emulation is consented twice -- the entry from the wizard and
    the body from the button -- and refused unless both agree.
    """

    @app.post("/api/containers/{sName}/acquire-image")
    async def fdictAcquireImage(
        sName: str, requestHttp: Request, bAllowEmulation: bool = False,
        bWithoutAdditions: bool = False,
    ):
        from vaibify.config.registryManager import fbProjectImageIsObtained
        from vaibify.gui.registryRoutes import _fdictRequireProject
        from vaibify.gui.routeContext import (
            fnRefuseContainerOnlyForHostProject,
            fnRejectAgentTokenLane,
        )
        fnRejectAgentTokenLane(requestHttp)
        fnRefuseContainerOnlyForHostProject(sName, "Obtaining an image")
        dictCtx["require"]()
        dictProject = _fdictRequireProject(sName)
        if not fbProjectImageIsObtained(dictProject):
            raise HTTPException(409, detail={"sMessage": (
                "This project builds its image from the Dockerfile; "
                "there is no pinned image to obtain. Use Rebuild."
            )})
        _fnRefuseWhileABuildIsLive(sName)
        _fnRefuseWhileTheContainerExists(
            await asyncio.to_thread(_fdictContainerStatusOrNone, dictProject),
            "Obtaining the pinned image",
        )
        await asyncio.to_thread(_fnRefuseAcquisitionWhenDaemonDiskIsFull)
        dictProgress = _fdictOpenBuildProgress(sName)
        try:
            dictOrigin = await asyncio.to_thread(
                _fdictExecuteAcquisition, dictProject, bAllowEmulation,
                dictProgress, bWithoutAdditions,
            )
        except Exception as error:
            logger.error("Acquisition failed for %s: %s", sName, error)
            raise HTTPException(500, detail=await asyncio.to_thread(
                _fdictAcquisitionFailureDetail, error, sName,
            ))
        return {
            "bSuccess": True, "sMessage": "Image obtained",
            "dictImageOrigin": dictOrigin,
        }


def _fdictExecuteAcquisition(
    dictProject, bAllowEmulation, dictProgress, bWithoutAdditions=False,
):
    """Run the acquisition lane in a worker thread, feeding the progress record."""
    from vaibify.cli.configLoader import fsDockerDir
    from vaibify.docker.pinnedImageAcquisition import fdictAcquireForProject
    try:
        dictOrigin = fdictAcquireForProject(
            dictProject, bAllowEmulation,
            lambda sLine: _fnRecordBuildLine(dictProgress, sLine),
            sDockerDir=fsDockerDir(), bWithoutAdditions=bWithoutAdditions,
        )
    except BaseException as error:
        _fnRecordBuildLine(dictProgress, f"error: {error}")
        _fnCloseBuildProgress(dictProgress, "failed")
        raise
    _fnCloseBuildProgress(dictProgress, "succeeded")
    return dictOrigin


def _fnRegisterSwitchToBuilding(app, dictCtx):
    """Register POST /api/containers/{sName}/switch-to-building.

    The way back from an obtained image: clears the registry's image
    source AND the origin record in one locked mutation, then the
    frontend runs the ordinary build. Never a silent build over an
    entry that still says the image is the author's.
    """

    @app.post("/api/containers/{sName}/switch-to-building")
    async def fdictSwitchToBuilding(sName: str, requestHttp: Request):
        from vaibify.config.registryManager import (
            fbProjectImageIsObtained,
            fnSwitchProjectToBuilding,
        )
        from vaibify.gui.registryRoutes import _fdictRequireProject
        from vaibify.gui.routeContext import (
            fnRefuseContainerOnlyForHostProject,
            fnRejectAgentTokenLane,
        )
        fnRejectAgentTokenLane(requestHttp)
        fnRefuseContainerOnlyForHostProject(sName, "Switching to building")
        dictProject = _fdictRequireProject(sName)
        if not fbProjectImageIsObtained(dictProject):
            return {"bSwitched": False, "sMessage": (
                "This project already builds its image from the Dockerfile."
            )}
        _fnRefuseWhileABuildIsLive(sName)
        _fnRefuseWhileTheContainerExists(
            await asyncio.to_thread(_fdictContainerStatusOrNone, dictProject),
            "Switching to building",
        )
        await asyncio.to_thread(fnSwitchProjectToBuilding, sName)
        return {
            "bSwitched": True,
            "sBuildPath": f"/api/containers/{sName}/build",
        }


def _fnRegisterSwitchToPinnedImage(app, dictCtx):
    """Register POST /api/containers/{sName}/switch-to-pinned-image.

    The way FORWARD from a built image, for a clone containerized by
    building while its envelope pins the author's image (the state a
    researcher lands in by pressing Next through the wizard before the
    pinned image was its default). It restores the author's
    image-defining fields into ``vaibify.yml`` from the committed copy,
    writes the registry's image source, and hands the frontend the
    acquire lane; the origin record is the acquisition's to write.
    The container must be gone first, by the daemon's word, exactly
    as for the two transitions beside it.
    """

    @app.post("/api/containers/{sName}/switch-to-pinned-image")
    async def fdictSwitchToPinnedImage(
        sName: str, requestHttp: Request, bAllowEmulation: bool = False,
    ):
        from vaibify.config.registryManager import (
            fbProjectImageIsObtained,
            fnSwitchProjectToObtaining,
        )
        from vaibify.gui.pinnedEnvironmentConversion import (
            fdictBuildArchiveImageSourceForSwitch,
        )
        from vaibify.gui.registryRoutes import _fdictRequireProject
        from vaibify.gui.routeContext import (
            fnRefuseContainerOnlyForHostProject,
            fnRejectAgentTokenLane,
        )
        fnRejectAgentTokenLane(requestHttp)
        fnRefuseContainerOnlyForHostProject(
            sName, "Switching to the pinned image",
        )
        dictProject = _fdictRequireProject(sName)
        sAcquirePath = f"/api/containers/{sName}/acquire-image"
        if fbProjectImageIsObtained(dictProject):
            return {"bSwitched": False, "sAcquirePath": sAcquirePath,
                    "sMessage": (
                        "This project already obtains the author's "
                        "pinned image."
                    )}
        _fnRefuseWhileABuildIsLive(sName)
        _fnRefuseWhileTheContainerExists(
            await asyncio.to_thread(_fdictContainerStatusOrNone, dictProject),
            "Switching to the pinned image",
        )
        dictSource = await asyncio.to_thread(
            fdictBuildArchiveImageSourceForSwitch, dictProject, bAllowEmulation,
        )
        await asyncio.to_thread(fnSwitchProjectToObtaining, sName, dictSource)
        return {"bSwitched": True, "sAcquirePath": sAcquirePath}


def _fnRegisterBuildProgress(app, dictCtx):
    """Register GET /api/containers/{sName}/build/progress.

    Read-only view of the live (or most recent) build for one project.
    A tab that started a build and was closed can re-open, get a 409
    from a duplicate build click, and re-attach here to watch the same
    build to completion — the docker build outlives the request that
    started it.
    """

    @app.get("/api/containers/{sName}/build/progress")
    async def fdictGetBuildProgress(sName: str):
        dictCtx["require"]()
        dictProgress = _DICT_BUILD_PROGRESS.get(sName) or {}
        dictView = {
            sKey: dictProgress.get(sKey, _DICT_PROGRESS_VIEW_DEFAULTS[sKey])
            for sKey in _DICT_PROGRESS_VIEW_DEFAULTS
        }
        dictView["bKnown"] = bool(dictProgress)
        dictView["saTailLines"] = list(dictProgress.get("dequeTail", []))
        return dictView


# What the progress view shows of a record, and what it shows with none.
_DICT_PROGRESS_VIEW_DEFAULTS = {
    "bLive": False, "iLineCount": 0, "sOutcome": "", "sFailureMessage": "",
    "bOfferDiagnosis": True, "dictOutcome": None, "sStartedIso": "",
    "sFinishedIso": "", "listDriftLines": (),
}


def _fnExecuteBuild(
    dictProject, bNoCache=False, dictProgress=None, bStaged=False,
    fnBuild=None,
):
    """Load config and run the Docker image build.

    Runs in a worker thread. When ``dictProgress`` is given, this
    thread routes each redacted docker output line into it and closes
    it on the way out — in this function rather than the route,
    because the route's await can be cancelled by a disconnecting
    client while the build (and this thread) carry on. ``bStaged``
    builds beside the running container under staged tags, which the
    switch makes live; its drift warning lands on the record.
    """
    from vaibify.cli.configLoader import (
        fconfigLoadFromPath, fsDockerDir,
    )
    from vaibify.cli import commandBuild
    from vaibify.docker.imageBuilder import fnSetThreadBuildLineSink
    try:
        configProject = fconfigLoadFromPath(
            dictProject["sConfigPath"],
        )
        sDockerDir = fsDockerDir()
        if dictProgress is not None:
            fnSetThreadBuildLineSink(
                lambda sLine: _fnRecordBuildLine(dictProgress, sLine)
            )
        try:
            # The hub serves every project from its OWN launch
            # directory, so the build must be told which project it is
            # building; left to resolve for itself it reads the git
            # remote of whatever directory the hub was started in.
            fnBuild = fnBuild or (
                commandBuild.flistBuildStagedFromConfig if bStaged
                else commandBuild.fnBuildFromConfig)
            listDrift = fnBuild(
                configProject, sDockerDir, bNoCache=bNoCache,
                sProjectDirectory=os.path.dirname(
                    dictProject["sConfigPath"],
                ),
            )
        finally:
            if dictProgress is not None:
                fnSetThreadBuildLineSink(None)
    except BaseException as error:
        if dictProgress is not None:
            _fnRecordBuildFailureExplanation(dictProgress, error, dictProject)
            _fnCloseBuildProgress(dictProgress, "failed")
        raise
    if dictProgress is not None:
        dictProgress["listDriftLines"] = list(listDrift or [])
        _fnCloseBuildProgress(dictProgress, "succeeded")


def _fdictBuildFailureDetail(error, sStderrTail, sName):
    """Format the FastAPI detail payload for a build failure.

    The tail has already been credential-redacted by imageBuilder's
    ``fsRedactBuildOutputCredentials`` before it lands on the
    exception, so it is safe to surface to the GUI. ``sMessage`` used
    to be the two words "Build failed" while the reason sat in
    ``sError``, which nothing rendered; the reason now rides in the
    message, translated where the catalog knows the daemon's text.
    """
    from vaibify.docker.dockerErrorDiagnosis import fdictExplainBuildFailure
    dictExplanation = fdictExplainBuildFailure(sName, str(error), sStderrTail)
    return {
        "sMessage": dictExplanation["sMessage"],
        "bOfferDiagnosis": dictExplanation["bOfferDiagnosis"],
        "sError": str(error),
        "sStderrTail": sStderrTail,
        # The one recovery a refusal offers, when it offers one (an
        # acquisition that cannot prove its baseline names the retry
        # without the added agents); empty for every other failure.
        "sAction": str(getattr(error, "sAction", "") or ""),
    }


def _fdictAcquisitionFailureDetail(error, sName):
    """Format the detail payload for a failed pinned-image acquisition.

    NOT the build formatter: that one reads Docker build output and,
    when it recognises none, keeps the first 240 characters of the
    error -- which for an acquisition is the registry miss every
    archived image produces, cut off before the reasons the archived
    copy and the local copy gave (2026-09-26). The chain's refusal
    names every source it tried, and all of it is the message.

    When an overlay stage's build failed, the error names only the
    command; Docker's decisive lines are appended untranslated, since
    the build catalog's hints speak of vaibify.yml and the pinned image
    is not built from it. A full disk is the one cause translated here,
    because its remedy is the same whatever wrote the bytes.
    """
    sStderrTail = str(getattr(error, "sStderrTail", "") or "")
    return {
        "sMessage": _fsExplainAcquisitionFailure(error, sName, sStderrTail),
        "sError": str(error),
        "sStderrTail": sStderrTail,
        "sAction": str(getattr(error, "sAction", "") or ""),
    }


def _fsExplainAcquisitionFailure(error, sName, sStderrTail):
    """Return the sentence a researcher reads for a failed acquisition.

    WHOSE disk is full is decided before the daemon's is assumed: the
    deposit lands on this machine before the daemon sees a byte, a host
    write that ran out of room says the same words Docker does, and
    pruning Docker frees nothing on a host disk that is full.
    """
    from vaibify.docker.dockerErrorDiagnosis import (
        fbErrorIsDiskFull, fdictDiagnoseDaemonDiskFull,
        flistDecisiveBuildLines,
    )
    from vaibify.docker.runtimeRemedies import (
        S_SITUATION_MORE_HOST_DISK, ftRemedyForSituation,
    )
    sFailed = f"Obtaining the author's pinned image for '{sName}' failed"
    sDecisive = " | ".join(flistDecisiveBuildLines(sStderrTail, 3))
    if _fbHostWriteRanOutOfRoom(error):
        sRemedy, _ = ftRemedyForSituation(S_SITUATION_MORE_HOST_DISK, None)
        return f"{sFailed}. {sRemedy} (the write failed: {error})"
    if fbErrorIsDiskFull(f"{error}\n{sStderrTail}"):
        dictDiagnosis = fdictDiagnoseDaemonDiskFull()
        sEvidence = " | ".join(filter(None, [str(error), sDecisive]))
        return (
            f"{sFailed}. {dictDiagnosis['sHint']} Command: "
            f"{dictDiagnosis['sCommand']} (Docker said: {sEvidence})"
        )
    if sDecisive:
        return f"{sFailed}: {error} (Docker said: {sDecisive})"
    return f"{sFailed}: {error}"


def _fbHostWriteRanOutOfRoom(error):
    """True if THIS process's own write failed for want of space.

    Read from the exception, never from its text, which is the same
    whichever disk was full. A daemon's refusal arrives as an SDK or
    subprocess error carrying no ``errno``.
    """
    import errno
    setSeen = set()
    while error is not None and id(error) not in setSeen:
        if isinstance(error, OSError) and error.errno == errno.ENOSPC:
            return True
        setSeen.add(id(error))
        error = error.__cause__ or error.__context__
    return False
