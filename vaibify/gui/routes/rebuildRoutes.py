"""Hub routes for a Rebuild that builds beside the running container.

A Rebuild used to stop and remove the container before it built, so a
failed build left the researcher with no container at all. The build
now runs beside the container under staged tags (``<name>:next-*``),
and this module owns what follows: the switch that makes the staged
image the live one, and the memory answer that decides whether the
build can run beside the container or must stop it first.

The switch never stops the container itself. The page stops it through
the ordinary stop route, which owns that transition, and this route
refuses while the container still exists, as re-obtaining an image and
switching to building already do. It refuses first, and by name, while
a run is live, so a researcher's run is never ended by a switch.
"""

__all__ = [
    "fnRegisterAll", "fdictAssessBuildBesideForHub",
    "fdictDescribeRebuildConsequences",
]

import asyncio
import logging
import os
from datetime import datetime, timezone

from fastapi import HTTPException, Request

from vaibify.config.containerLock import LifecycleLockedError
from vaibify.config.mutationAdmission import fnReRaiseControlPlaneRefusal


logger = logging.getLogger(__name__)

S_REFUSAL_RUN_IN_PROGRESS = "run-in-progress"
S_REFUSAL_NO_REBUILT_IMAGE = "no-rebuilt-image"


def fnRegisterAll(app, dictCtx):
    """Register the rebuild routes on the hub."""
    _fnRegisterSwitchToRebuiltImage(app, dictCtx)
    _fnRegisterRebuildConsequences(app, dictCtx)
    _fnRegisterBuildSources(app, dictCtx)
    _fnRegisterUpdateTools(app, dictCtx)


def fdictAssessBuildBesideForHub(appState, dictProject):
    """Return whether a rebuild of the project can run beside its container.

    The hub knows one thing the command line does not: what an uncapped
    container was last measured using. A measurement older than the
    memory watch's own staleness bound is no measurement, and one taken
    from an earlier container of the same name is not this container's.
    """
    from vaibify.cli.commandBuild import (
        fdictAssessBuildBesideContainer, fdictDecideBuildBeside,
        S_RESERVE_UNKNOWN,
    )
    try:
        sContainerName = dictProject["sContainerName"]
        return fdictAssessBuildBesideContainer(
            sContainerName, _fdictFreshMemorySample(appState, sContainerName))
    except Exception as error:  # noqa: BLE001 -- undetermined, never a refusal
        fnReRaiseControlPlaneRefusal(error)
        logger.exception("Could not assess building beside the container")
        return dict(fdictDecideBuildBeside(None, None, S_RESERVE_UNKNOWN),
                    sMessage=_S_BESIDE_UNDETERMINED, sRemedy="", sCommand="")


_S_BESIDE_UNDETERMINED = (
    "vaibify could not tell how much memory Docker or your running "
    "container has, so it will stop the container before building. If the "
    "build fails, you'll need to start the container again.")


def _fdictFreshMemorySample(appState, sContainerName):
    """Return the name's latest fresh measurement, or None."""
    from vaibify.gui import containerMemoryWatch
    dictStore = getattr(appState, "dictContainerMemory", None) or {}
    dictCurrent = (dictStore.get(sContainerName) or {}).get("dictCurrent")
    if not dictCurrent or dictCurrent.get("sState") != (
            containerMemoryWatch.S_STATE_MEASURED):
        return None
    try:
        datetimeSampled = datetime.fromisoformat(dictCurrent["sSampledIso"])
    except (KeyError, TypeError, ValueError):
        return None
    fAgeSeconds = (
        datetime.now(timezone.utc) - datetimeSampled).total_seconds()
    if fAgeSeconds > containerMemoryWatch.F_MEMORY_STALE_AFTER_SECONDS:
        return None
    return dictCurrent


def _fnRegisterSwitchToRebuiltImage(app, dictCtx):
    """Register POST /api/containers/{sName}/switch-to-rebuilt-image."""

    @app.post("/api/containers/{sName}/switch-to-rebuilt-image")
    async def fdictSwitchToRebuiltImage(sName: str, requestHttp: Request):
        from vaibify.gui import buildRoutes
        from vaibify.gui.registryRoutes import _fdictRequireProject
        from vaibify.gui.routeContext import (
            fnRefuseContainerOnlyForHostProject, fnRejectAgentTokenLane,
        )
        fnRejectAgentTokenLane(requestHttp)
        fnRefuseContainerOnlyForHostProject(
            sName, "Switching to the rebuilt image")
        dictCtx["require"]()
        dictProject = _fdictRequireProject(sName)
        buildRoutes._fnRefuseWhileABuildIsLive(sName)
        await _fnRefuseWhileWorkIsLive(app, dictCtx, dictProject)
        await asyncio.to_thread(_fnRequireRebuiltImage, dictProject)
        buildRoutes._fnRefuseWhileTheContainerExists(
            await asyncio.to_thread(
                buildRoutes._fdictContainerStatusOrNone, dictProject),
            "Switching to the rebuilt image",
        )
        return await _fdictSwitchOrRefuse(dictProject)


async def _fnRefuseWhileWorkIsLive(app, dictCtx, dictProject):
    """409, naming the work, while a run or guarded operation is live."""
    sLiveWork = await asyncio.to_thread(
        _fsDescribeLiveWork, app, dictCtx, dictProject["sContainerName"])
    if sLiveWork:
        raise HTTPException(409, detail={
            "sMessage": sLiveWork, "sRefusal": S_REFUSAL_RUN_IN_PROGRESS,
        })


def _fsDescribeLiveWork(app, dictCtx, sContainerName):
    """Return a sentence naming live work in the container, or ``""``."""
    from vaibify.gui import commitCarrier
    from vaibify.gui.pipelineRunSlots import flistLiveRuns
    from vaibify.gui.pipelineState import fbContainerHasLiveRun
    if commitCarrier.fbContainerHasLiveMutationWork(app.state, sContainerName):
        return (f"A guarded operation is still running in "
                f"'{sContainerName}'; switch when it has settled.")
    sContainerId = _fsRunningContainerId(dictCtx, sContainerName)
    if not sContainerId:
        return ""
    listWorkflows = sorted({
        getattr(taskRun, "sWorkflowName", "") or "a workflow"
        for taskRun in flistLiveRuns(
            dictCtx.get("pipelineTasks"), sContainerId)})
    if listWorkflows:
        return (f"A run of {', '.join(listWorkflows)} is in progress in "
                f"'{sContainerName}'; switch when it finishes.")
    if fbContainerHasLiveRun(dictCtx, sContainerId, bCountUnreadable=False):
        return (f"A run is in progress in '{sContainerName}'; switch when "
                "it finishes.")
    return ""


def _fsRunningContainerId(dictCtx, sContainerName):
    """Return the running container's Docker ID, or ``""`` when none runs."""
    connectionDocker = dictCtx.get("docker")
    if connectionDocker is None:
        return ""
    for dictRow in connectionDocker.flistGetRunningContainers():
        if dictRow.get("sName") == sContainerName:
            return dictRow.get("sContainerId", "")
    return ""


def _fnRequireRebuiltImage(dictProject):
    """409 when there is no staged image to switch to."""
    from vaibify.cli.configLoader import fconfigLoadFromPath
    from vaibify.docker.imageBuilder import fsReadStagedImageCreatedIso
    configProject = fconfigLoadFromPath(dictProject["sConfigPath"])
    if fsReadStagedImageCreatedIso(configProject.sProjectName):
        return
    raise HTTPException(409, detail={
        "sMessage": (
            f"There is no rebuilt image of '{dictProject['sName']}' to "
            "switch to. Rebuild it first."),
        "sRefusal": S_REFUSAL_NO_REBUILT_IMAGE,
    })


async def _fdictSwitchOrRefuse(dictProject):
    """Run the switch in a worker; a held name is a refusal, not a failure."""
    try:
        await asyncio.to_thread(_fnSwitch, dictProject)
    except LifecycleLockedError as error:
        raise HTTPException(409, detail={
            "sMessage": str(error), "sRefusal": "lifecycle-locked",
        })
    return {"bSwitched": True}


def _fnSwitch(dictProject):
    """Promote the staged tags and write the build's host records."""
    from vaibify.cli.commandBuild import fnSwitchToStagedImage
    from vaibify.cli.configLoader import fconfigLoadFromPath
    fnSwitchToStagedImage(
        fconfigLoadFromPath(dictProject["sConfigPath"]),
        os.path.dirname(dictProject["sConfigPath"]),
    )


# ---------------------------------------------------------------------
# What a rebuild stands to cost each project, for the second
# confirmation. Only the cheap Level 1 reading and the envelope's pin
# are read (approval A3): Levels 2 and 3 hash every published file
# through the container, and a confirmation must not take minutes.
# ---------------------------------------------------------------------

S_PIN_CONSEQUENCE = (
    "Its Level 3 envelope pins this environment. After the rebuild, "
    "verifications still grade the pinned image. To cover the new image "
    "you'll need to regenerate, rerun the Level 3 check, archive the image "
    "and publish again.")
S_TOOLS_ONLY_ALTERNATIVE = (
    "If you only need vaibify's updated tools, Update vaibify tools keeps "
    "your environment and Level 3.")
S_NOTHING_VERIFIED = (
    "No project here has reached Level 1, so nothing verified depends on "
    "this environment yet.")


def _fnRegisterRebuildConsequences(app, dictCtx):
    """Register GET /api/containers/{sName}/rebuild-consequences."""

    @app.get("/api/containers/{sName}/rebuild-consequences")
    async def fdictGetRebuildConsequences(sName: str, requestHttp: Request):
        from vaibify.gui.registryRoutes import _fdictRequireProject
        from vaibify.gui.routeContext import (
            fnRefuseContainerOnlyForHostProject, fnRejectAgentTokenLane,
        )
        fnRejectAgentTokenLane(requestHttp)
        fnRefuseContainerOnlyForHostProject(sName, "Rebuilding an image")
        dictProject = _fdictRequireProject(sName)
        return await asyncio.to_thread(
            fdictDescribeRebuildConsequences, dictCtx, dictProject)


def fdictDescribeRebuildConsequences(dictCtx, dictProject):
    """Return each project's Level 1 state and pin, with the sentences to show.

    A running container lists the projects inside it. A stopped one
    cannot be asked, so the registry entry and the host clone's pin
    are all there is, and the answer says the projects inside could
    not be listed rather than claiming there are none.
    """
    sContainerId = _fsRunningContainerId(dictCtx, dictProject["sContainerName"])
    if not sContainerId:
        return _fdictConsequencesWhileStopped(dictProject)
    from vaibify.gui.agentClientFreshness import fbContainerToolsAreStale
    listProjects = [
        _fdictOneProjectsConsequences(dictCtx["docker"], sContainerId, dictFound)
        for dictFound in _flistWorkflowsInContainer(dictCtx, sContainerId)
    ]
    listSentences = _flistDescribeConsequences(listProjects, True)
    if fbContainerToolsAreStale(dictCtx, sContainerId, ""):
        listSentences.append(S_TOOLS_ONLY_ALTERNATIVE)
    return {"bProjectsListed": True, "listProjects": listProjects,
            "listSentences": listSentences}


def _flistWorkflowsInContainer(dictCtx, sContainerId):
    """Return the workflows discovery finds in the running container."""
    from vaibify.gui.workflowManager import flistFindWorkflowsInContainer
    return flistFindWorkflowsInContainer(dictCtx["docker"], sContainerId)


def _fdictOneProjectsConsequences(connectionDocker, sContainerId, dictFound):
    """Return one project's name, Level 1 reading and pin."""
    from vaibify.gui.workflowManager import fdictLoadWorkflowFromContainer
    from vaibify.reproducibility.environmentSnapshot import (
        fbEnvironmentDigestPinned,
    )
    from vaibify.reproducibility.levelGates import fiComputeProofLevelUpToOne
    from vaibify.reproducibility.repoFiles import ContainerRepoFiles
    dictWorkflow = fdictLoadWorkflowFromContainer(
        connectionDocker, sContainerId, dictFound["sPath"])
    dictWorkflow["sProjectRepoPath"] = dictFound["sProjectRepoPath"]
    filesRepo = ContainerRepoFiles(
        connectionDocker, sContainerId, dictFound["sProjectRepoPath"])
    return {
        "sName": dictFound.get("sName") or dictFound.get("sRepoName", ""),
        "bReachedLevelOne": fiComputeProofLevelUpToOne(
            dictWorkflow, filesRepo) >= 1,
        "bEnvironmentPinned": fbEnvironmentDigestPinned(filesRepo),
    }


def _fdictConsequencesWhileStopped(dictProject):
    """Return what can be said of a stopped container's projects."""
    from vaibify.reproducibility.environmentSnapshot import (
        fbEnvironmentDigestPinned,
    )
    dictOnly = {
        "sName": dictProject["sName"], "bReachedLevelOne": None,
        "bEnvironmentPinned": fbEnvironmentDigestPinned(
            dictProject.get("sDirectory") or ""),
    }
    return {"bProjectsListed": False, "listProjects": [dictOnly],
            "listSentences": _flistDescribeConsequences([dictOnly], False)}


def _flistDescribeConsequences(listProjects, bProjectsListed):
    """Return the second confirmation's sentences, one per finding.

    The page leads them with its own sentence: rebuilding changes the
    environment the results are computed in.
    """
    listSentences = []
    if not bProjectsListed:
        listSentences.append(
            "The container is stopped, so the projects inside it cannot be "
            "listed; this is what its registered repository says.")
    for dictProject in listProjects:
        listSentences.append(_fsDescribeOneProject(dictProject))
    if bProjectsListed and not any(
            dictProject["bReachedLevelOne"] for dictProject in listProjects):
        listSentences.append(S_NOTHING_VERIFIED)
    return listSentences


def _fsDescribeOneProject(dictProject):
    """Return one project's line: its Level 1 state and its pin."""
    sName = dictProject["sName"]
    bLevelOne = dictProject["bReachedLevelOne"]
    listParts = []
    if bLevelOne is not None:
        listParts.append(
            f"{sName} has {'' if bLevelOne else 'not '}reached Level 1.")
    if dictProject["bEnvironmentPinned"]:
        listParts.append(
            S_PIN_CONSEQUENCE if listParts else f"{sName}: {S_PIN_CONSEQUENCE}")
    elif not listParts:
        listParts.append(f"{sName}: its repository pins no environment.")
    return " ".join(listParts)


# ---------------------------------------------------------------------
# Whether the servers a build downloads from are answering, for the
# failure card's "Check whether it's back". Sent only on that click
# (approval A2): never from a poll, never with a credential.
# ---------------------------------------------------------------------


def _fnRegisterBuildSources(app, dictCtx):
    """Register GET /api/containers/{sName}/build-sources."""

    @app.get("/api/containers/{sName}/build-sources")
    async def fdictGetBuildSources(sName: str, requestHttp: Request):
        from vaibify.gui.registryRoutes import _fdictRequireProject
        from vaibify.gui.routeContext import (
            fnRefuseContainerOnlyForHostProject, fnRejectAgentTokenLane,
        )
        fnRejectAgentTokenLane(requestHttp)
        fnRefuseContainerOnlyForHostProject(sName, "Checking build sources")
        dictProject = _fdictRequireProject(sName)
        return {"listSources": await asyncio.to_thread(
            _flistProbeProjectsBuildSources, dictProject)}


def _flistProbeProjectsBuildSources(dictProject):
    """Probe the build sources of the project's own vaibify.yml."""
    from vaibify.cli.buildSourcesProbe import flistProbeBuildSources
    from vaibify.cli.configLoader import fconfigLoadFromPath
    return flistProbeBuildSources(
        fconfigLoadFromPath(dictProject["sConfigPath"]))


# ---------------------------------------------------------------------
# Update vaibify tools: restack the tools tier and the image's agents on
# the environment the container already runs. One confirmation, no
# level warnings: the environment, and with it Level 3, is kept. The
# page then switches through the same route a Rebuild uses.
# ---------------------------------------------------------------------


def _fnRegisterUpdateTools(app, dictCtx):
    """Register POST /api/containers/{sName}/update-tools."""

    @app.post("/api/containers/{sName}/update-tools")
    async def fdictUpdateTools(sName: str, requestHttp: Request):
        from vaibify.gui import buildRoutes
        from vaibify.gui.registryRoutes import _fdictRequireProject
        from vaibify.gui.routeContext import (
            fnRefuseContainerOnlyForHostProject, fnRejectAgentTokenLane,
        )
        fnRejectAgentTokenLane(requestHttp)
        fnRefuseContainerOnlyForHostProject(sName, "Updating vaibify's tools")
        dictCtx["require"]()
        dictProject = _fdictRequireProject(sName)
        buildRoutes._fnRefuseWhileABuildIsLive(sName)
        await asyncio.to_thread(buildRoutes._fnRefuseWhileTheNameIsLocked, sName)
        return await _fdictRunToolsUpdate(dictProject, sName)


async def _fdictRunToolsUpdate(dictProject, sName):
    """Run the restack on the build's own progress record and failure card."""
    from vaibify.gui import buildRoutes
    dictProgress = buildRoutes._fdictOpenBuildProgress(sName)
    try:
        await asyncio.to_thread(
            buildRoutes._fnExecuteBuild, dictProject, False, dictProgress,
            True, _flistRestackTheTools)
    except LifecycleLockedError as error:
        raise buildRoutes._ferrorLifecycleRefusal(error)
    except Exception as error:
        fnReRaiseControlPlaneRefusal(error)
        sTail = getattr(error, "sStderrTail", "") or ""
        logger.error("Updating vaibify's tools failed for %s: %s", sName, error)
        dictDetail = buildRoutes._fdictBuildFailureDetail(error, sTail, sName)
        dictDetail["dictOutcome"] = dictProgress.get("dictOutcome")
        raise HTTPException(500, detail=dictDetail)
    return {"bSuccess": True, "listDriftLines": []}


def _flistRestackTheTools(config, sDockerDir, bNoCache=False,
                          sProjectDirectory=None):
    """The tools restack, in the build worker's calling convention."""
    from vaibify.cli.commandBuild import flistUpdateToolsStaged
    del bNoCache
    return flistUpdateToolsStaged(config, sDockerDir, sProjectDirectory)
