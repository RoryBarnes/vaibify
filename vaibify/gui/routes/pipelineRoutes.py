"""Pipeline control route handlers."""

__all__ = ["fnRegisterAll", "fdictComputeFileStatus"]

import asyncio
import hashlib
import json
import logging
import posixpath
import re

from fastapi import HTTPException, Request, Response, WebSocket, WebSocketDisconnect

from ...config.registryManager import fbIsHostProject
from ...docker.dockerConnection import fbErrorMeansContainerUnreachable
from ...docker.execLane import (
    S_EXEC_LANE_INTEGRITY_READ, S_HUB_PYTHON_COMMAND,
)
from ...reproducibility import lockSatisfaction, remoteCheckState
from ...reproducibility.manifestPaths import (
    fdictWorkflowTemplateValues,
    flistStepOutputRepoPaths,
)
from ...reproducibility.reproductionLabel import (
    fdictBuildReproductionLabel,
    fsRelativeWorkflowPath,
)

from .. import archiveProgress
from .. import containerOwnership
from .. import outputProvenance
from .. import researcherNotices
from .. import runOutputBaseline
from .. import verificationProgress
from ..actionCatalog import ffnAgentAction
from ..agentClientFreshness import fsStaleClientWarningForSocket
from ..pipelineRunner import fsShellQuote
from ..pipelineUtils import fbStepIsInteractive, fsLabelFromStepIndex
from ..templateManager import fbIsVaibifyTemplateHash
from ..pipelineServer import (
    WORKSPACE_ROOT,
    fbPinnedImageIsInLocalStore,
    fdictBuildImageArchiveDetail,
    fdictAssessEnvelopeImageCurrency,
    fdictRequireWorkflow,
    fiGetSyncEpoch,
    fnHandlePipelineWs,
    fsContainerNameForId,
    fsSanitizeExceptionForClient,
)
from ..serverLifespan import (
    fnDecrementWebSocketCount,
    fnIncrementWebSocketCount,
)
from ..webSocketAuthorization import (
    I_REJECT_POISONED,
    fbContainerIsPoisoned,
    ffnBuildPerFrameCredentialCheck,
    fiContainerSessionRejectionCode,
    fnCloseWithCode,
    fnServeUnderLiveConnectionCounters,
)
from ..fileStatusManager import (
    _fbCheckStaleUserVerification,
    _fdictBuildScriptStatus,
    _fdictComputeMarkerMtimeByStep,
    _fdictComputeMaxDataMtimeByStep,
    _fdictComputeMaxInputMtimeByStep,
    _fdictComputeMaxMtimeByStep,
    _fdictComputeMaxPlotMtimeByStep,
    _fdictComputeMaxTestSourceMtimeByStep,
    _fdictComputeTestCategoryMtimes,
    _fdictGetModTimes,
    ftGetModTimesAndFingerprint,
    _flistResolveTestSourcePaths,
    _flistCollectOutputPaths,
    _fdictDetectAndInvalidate as _fdictInvalidateDriftedStepsAndSave,
    _fnClearStepModificationState,
    _fnMergeIntoModTimeBaseline,
    fbDropContentVouchedModifications,
    fbReconcileUpstreamFlags,
    fbReconcileUserVerificationTimestamps,
    fdictCollectInputPathsByStep,
    fdictCollectOutputPathsByStep,
    fdictHandleCollectMarkerPathsByStep,
    fdictHashDriftToInvalidate,
    fdictContentVouchedPathsByStep,
    fdictUpstreamEvidenceByEdge,
    fdictWithSignedOffPlots,
    fdictMarkerVerdictsByStep,
    fdictMatchedPathsByStep,
    fdictOutputMtimesByStep,
    fsMarkerNameFromStepDirectory,
    fsWorkflowSlugFromPath,
)
from ..fileIntegrity import flistExtractAllScriptPaths
from ..testStatusManager import fbRefreshAggregateTestStates
# Module-qualified so a test double patched onto routeContext
# reaches BOTH callers of the manifest-text fetch.
from .. import routeContext
from ..routeContext import (
    WorkflowSaveRefusedError,
    fdictCarryARefusalBackInsteadOfRaising,
    fdictRequireLaneTupleForCommit,
    ffilesForWorkflow,
    fdictCommitWorkflowSave,
    fgenericRunWorkerUnderTheDrain,
)
from ..routeScope import (
    S_CARRIER_MODE_A_SYNCHRONOUS,
    S_CARRIER_MODE_B_LOCK_HELD,
    ffnDeclareCarrierMode,
)
from ..pathContract import fdictAbsKeysToRepoRelative
from ..randomnessLint import fnApplyRandomnessLintToWorkflow
from ..llmInvoker import fsReadFileFromContainer
from ..workflowReloadDetector import (
    fdictDetectNewlyAvailableWorkflows,
    fdictMaybeReloadWorkflow as _fdictMaybeReloadWorkflow,
    fiCountSavesStarted,
    fiGetWorkflowEpoch,
    fsGetWorkflowEpochOrigin,
)

logger = logging.getLogger("vaibify")


def _flistExtractKillPatterns(dictWorkflow):
    """Extract unique command patterns from workflow steps."""
    setPatterns = set()
    for dictStep in dictWorkflow.get("listSteps", []):
        for sKey in ("saDataCommands", "saPlotCommands",
                     "saSetupCommands", "saCommands"):
            for sCommand in dictStep.get(sKey, []):
                listTokens = sCommand.split()
                if not listTokens:
                    continue
                if listTokens[0] in ("python", "python3"):
                    if len(listTokens) > 1:
                        setPatterns.add(listTokens[1])
                elif listTokens[0] not in (
                    "cp", "cd", "echo", "rm", "mkdir",
                ):
                    setPatterns.add(listTokens[0])
    return sorted(setPatterns)


def _ftaskRunToStop(dictCtx, sContainerId):
    """Return the live run a Stop ends: the OPEN project's, or None.

    A container may run several projects at once, and Stop is pressed
    in one project's dashboard; it ends that project's run and never
    another's. With no project open (a hub restarted under a live tab)
    the container's only live run is the one to stop; with several,
    none is, because guessing would stop somebody else's work.
    """
    from .. import pipelineRunSlots
    dictWorkflow = (dictCtx.get("workflows") or {}).get(sContainerId)
    if dictWorkflow is not None:
        return pipelineRunSlots.ftaskLiveRunOfProject(
            dictCtx["pipelineTasks"], sContainerId,
            dictWorkflow.get("sProjectRepoPath", ""),
        )
    listLive = pipelineRunSlots.flistLiveRuns(
        dictCtx["pipelineTasks"], sContainerId,
    )
    return listLive[0] if len(listLive) == 1 else None


def _fsProjectRepoPathOfRunToStop(dictCtx, sContainerId, taskRun):
    """Return the project whose run state a Stop marks stopped."""
    from .. import pipelineState
    if taskRun is not None:
        return getattr(taskRun, "sProjectRepoPath", "")
    return pipelineState.fsResolveRunStateProjectRepoPath(
        dictCtx, sContainerId,
    ) or ""


def _fdictWorkflowOfRunToStop(dictCtx, sContainerId, taskRun):
    """Return the workflow whose processes a Stop sweeps: the run's."""
    dictRunWorkflow = getattr(taskRun, "dictWorkflow", None)
    if dictRunWorkflow is not None:
        return dictRunWorkflow
    return fdictRequireWorkflow(dictCtx["workflows"], sContainerId)


def _fsWorkflowPathOfRunToStop(dictCtx, sContainerId, taskRun):
    """Return the workflow file of the run a Stop ends, or the open one."""
    sRunPath = getattr(taskRun, "sWorkflowPath", "")
    return sRunPath or (dictCtx.get("paths") or {}).get(sContainerId, "")


def _flistRunIdsSparedByStop(dictCtx, sContainerId, taskRun):
    """Return the process markers of every OTHER project's live run."""
    from .. import pipelineRunSlots
    return [
        taskLive.sRunId for taskLive in pipelineRunSlots.flistLiveRuns(
            dictCtx["pipelineTasks"], sContainerId,
        )
        if taskLive is not taskRun and getattr(taskLive, "sRunId", "")
    ]


def _fbCancelPipelineTask(taskRun):
    """Cancel the run's asyncio task; return whether one was live."""
    if taskRun is None or taskRun.done():
        return False
    taskRun.cancel()
    return True


def _ffnBuildCarriedStatePersister(dictCtx, sContainerId, requestHttp):
    """Return a persister that carries the reconcile write on this request.

    The reconciling reader is kept — not traded for a plain read — so a
    Kill issued against a container whose runner already died still
    records the runner's real exit code and ``sFailureCauseHost``
    instead of overwriting them with a flat "killed (130)". The read is
    a typed read and needs no admission; its WRITE does, so it gets its
    own mode-(b) invocation here rather than sharing the kill's, which
    has already released the drain by then.
    """
    from .. import pipelineState

    async def fnPersistReconciledUnderTheDrain(dictReconciled):
        def fdictWriteTheReconciledState(supervisor=None):
            del supervisor
            # No 4xx is reachable inside this worker — the write raises
            # docker errors, never an HTTPException — so the carry-back
            # is a pass-through here and a docker failure mid-write
            # propagates, which is exactly the unknown state the
            # quarantine exists for. The call stays because the shape
            # is the drain helper's contract, and because the judgement
            # about which statuses are decided belongs at a call site.
            return fdictCarryARefusalBackInsteadOfRaising(
                lambda: pipelineState.fnWriteState(
                    dictCtx["docker"], sContainerId, dictReconciled,
                ),
            )
        await fgenericRunWorkerUnderTheDrain(
            sContainerId, fdictWriteTheReconciledState,
            "pipeline-state-reconcile", requestHttp,
        )
    return fnPersistReconciledUnderTheDrain


async def _fiMarkPipelineStopped(
    dictCtx, sContainerId, requestHttp, sProjectRepoPath,
):
    """Write a stopped state file so the UI shows not running.

    ``sProjectRepoPath`` is the project of the run being stopped, which
    the caller reads off the live task BEFORE cancelling it: the
    researcher may have opened another project since the run began,
    and marking that one stopped would leave the real run's file
    claiming it is still running.

    Reads through the reconciling reader so a kill issued against a
    container whose runner already vanished does not double-write —
    the watchdog will have already flipped ``bRunning`` to False.
    At most one of the two writes can happen per call: a reconcile
    returns ``bRunning: False``, and this returns without the second.
    """
    from .. import pipelineState
    dictState = await pipelineState.fdictReadReconciledState(
        dictCtx, sContainerId,
        fnPersistReconciled=_ffnBuildCarriedStatePersister(
            dictCtx, sContainerId, requestHttp,
        ),
        sProjectRepoPath=sProjectRepoPath,
    )
    if dictState is None or not dictState.get("bRunning"):
        return 0
    # The step the stop interrupted, recorded DURABLY as "stopped":
    # when the kill's task-cancellation side wins the race, the run is
    # torn down before it can emit any result, and a step that ran for
    # minutes then displayed the same hollow circle as one that never
    # started — the dashboard lying by omission (live ruling,
    # 2026-08-14: stopped is its own state, never conflated with
    # failed). The number is returned so the kill response can paint
    # the light without waiting for a poll.
    iStoppedStepNumber = int(dictState.get("iActiveStep") or 0)
    if iStoppedStepNumber >= 1:
        dictState.setdefault("dictStepResults", {})[
            str(iStoppedStepNumber)
        ] = {"sStatus": "stopped", "iExitCode": 130}

    def fdictWriteTheStoppedState(supervisor=None):
        del supervisor
        return fdictCarryARefusalBackInsteadOfRaising(
            lambda: pipelineState.fnUpdateState(
                dictCtx["docker"], sContainerId, dictState,
                pipelineState.fdictBuildCompletedState(130),
            ),
        )
    await fgenericRunWorkerUnderTheDrain(
        sContainerId, fdictWriteTheStoppedState,
        "pipeline-state-kill", requestHttp,
    )
    return iStoppedStepNumber


def _flistBuildCleanCommands(dictWorkflow):
    """Build rm commands for all output files and reset step stats.

    Declared output paths are resolved through the SAME
    ``fdictWorkflowTemplateValues`` + ``flistStepOutputRepoPaths``
    helpers the manifest writer uses, then joined with
    ``sProjectRepoPath`` so the rm targets land in the project repo
    rather than the container's default CWD.

    Resolving rather than skipping is load-bearing. This builder used
    to drop any declaration beginning with ``{``, so a workflow that
    declares its figures the ordinary way
    (``{sPlotDirectory}/figure.{sFigureType}``) had every figure
    survive a clean — and the next run overwrote them, which made the
    end state look right and the intermediate state a lie: the badges
    said nothing was there while the figure viewer still showed the
    previous run's plot, and a plot step that then FAILED left a stale
    figure standing as a current result. The manifest layer carried
    the identical bug and fixed it the same way
    (``manifestPaths.flistStepOutputRepoPaths``); a second resolver
    here would be a second authority on what a step writes.
    """
    sRepoRoot = dictWorkflow.get("sProjectRepoPath", "")
    dictTemplateValues = fdictWorkflowTemplateValues(dictWorkflow)
    listCleanCommands = []
    for dictStep in dictWorkflow.get("listSteps", []):
        if fbStepIsInteractive(dictStep):
            continue
        for sRepoRel in flistStepOutputRepoPaths(
            dictStep, dictTemplateValues,
        ):
            sPath = sRepoRel if (
                sRepoRel.startswith("/") or not sRepoRoot
            ) else posixpath.join(sRepoRoot, sRepoRel)
            listCleanCommands.append(
                f"rm -f {fsShellQuote(sPath)} 2>/dev/null")
        dictStep["dictRunStats"] = {}
        dictStep["dictVerification"] = {
            "sUnitTest": "untested",
            "sUser": "untested",
            "sIntegrity": "untested",
            "sQualitative": "untested",
            "sQuantitative": "untested",
        }
    return listCleanCommands


def _flistDescribeClearedSteps(dictWorkflow):
    """Return the blocks the clean wrote, one entry per cleared step.

    The client applies these rather than mirroring the reset itself.
    Its mirror set every key of the old block to "untested", which
    turned ``listModifiedFiles`` (a list) into a string and broke the
    next render, while the route had written a fresh five-axis block
    and dropped every other key -- two authorities on one block,
    disagreeing on every non-axis key (tracker row 59, 2026-10-13).
    """
    return [
        {
            "iStepIndex": iStepIndex,
            "dictVerification": dict(dictStep["dictVerification"]),
            "dictRunStats": dict(dictStep["dictRunStats"]),
        }
        for iStepIndex, dictStep in enumerate(dictWorkflow.get("listSteps", []))
        if not fbStepIsInteractive(dictStep)
    ]


def _fsRunProcessSweep(connectionDocker, sContainerId, sCommand):
    """Run one process-table command for Stop; return its output.

    Every Stop sweep -- counting by name, killing by name, killing by
    run marker -- goes through this one call, so Stop reaches the
    container at one site.
    """
    _, sOutput = connectionDocker.ftResultExecuteCommand(
        sContainerId, sCommand,
    )
    return sOutput


def _fiCountMatchingProcesses(
    connectionDocker, sContainerId, sGrepPattern,
):
    """Count processes matching the grep pattern in the container."""
    sCountCommand = (
        f"ps aux | grep -E '{sGrepPattern}' "
        f"| grep -v grep | wc -l"
    )
    sCountOutput = _fsRunProcessSweep(
        connectionDocker, sContainerId, sCountCommand,
    )
    try:
        return int(sCountOutput.strip())
    except ValueError:
        return 0


def _fnKillMatchingProcesses(
    connectionDocker, sContainerId, listPatterns,
):
    """Kill all processes matching the given patterns."""
    for sPattern in listPatterns:
        sBracket = "[" + sPattern[0] + "]" + sPattern[1:]
        sKill = (
            f"ps aux | grep '{sBracket}' "
            f"| awk '{{print $2}}' "
            f"| xargs kill -9 2>/dev/null"
        )
        _fsRunProcessSweep(connectionDocker, sContainerId, sKill)


def _fiKillMatchingProcessesSparingRuns(
    connectionDocker, sContainerId, sGrepPattern, listSparedRunIds,
):
    """Kill name-matched processes that belong to no spared run."""
    sScript = (
        "iKilled=0; for sPid in $(ps -eo pid=,args= "
        f"| grep -E '{sGrepPattern}' | grep -v grep "
        "| awk '{print $1}'); do "
        f"if ! {_fsProcessCarriesRunTest(listSparedRunIds)}; then "
        "kill -9 $sPid 2>/dev/null && iKilled=$((iKilled+1)); fi; "
        f"done; echo \"{S_KILLED_COUNT_TAG} $iKilled\""
    )
    return _fiParseKilledCount(
        _fsRunProcessSweep(connectionDocker, sContainerId, sScript),
    )


async def _fiCountThenKillUnderTheDrain(
    dictCtx, sContainerId, fiKillProcesses, requestHttp,
):
    """Count the workflow's processes and kill them holding one drain.

    Mode (b), and the count and the kill share ONE held drain because
    the count IS the guard: the kill runs only when the count is
    non-zero, and the number the response reports is the number that
    was killed. With the drain dropped between them, an ownership
    hand-over could commit against a container this request was still
    about to send ``kill -9`` into.

    The worker is synchronous because the carrier runs workers in a
    thread and refuses an ``async def`` outright; the two helpers it
    calls therefore lost their own ``asyncio.to_thread`` wrappers
    rather than gaining a second thread hop inside one.
    """
    def fdictCountThenKill(supervisor=None):
        del supervisor
        # Nothing in here raises an HTTPException, so the carry-back is
        # a pass-through; a docker failure part-way through a kill
        # sweep is genuinely unknown state and must poison rather than
        # be carried back as an ordinary refusal.
        return fdictCarryARefusalBackInsteadOfRaising(fiKillProcesses)
    return await fgenericRunWorkerUnderTheDrain(
        sContainerId, fdictCountThenKill, "kill-pipeline", requestHttp,
    )


async def _fiSweepContainerProcesses(
    dictCtx, sContainerId, dictWorkflow, requestHttp,
    sRunId="", listSparedRunIds=(),
):
    """Return how many of the run's container processes were killed.

    A live run is found by its process marker, which every command it
    started exported, so the sweep kills that run and nothing else --
    not another project's run with a same-named script. With no live
    run to name (a hub restarted under the run), the workflow's command
    names are the only handle; that sweep spares every process carrying
    another live run's marker. A workflow whose steps name no killable
    command yields no pattern, and no name sweep runs -- an empty grep
    alternation matches every line.
    """
    connectionDocker = dictCtx["docker"]
    if sRunId:
        return await _fiCountThenKillUnderTheDrain(
            dictCtx, sContainerId,
            lambda: _fiKillRunProcesses(connectionDocker, sContainerId, sRunId),
            requestHttp,
        )
    listPatterns = _flistExtractKillPatterns(dictWorkflow)
    sGrepPattern = "|".join(re.escape(sPattern) for sPattern in listPatterns)
    if not sGrepPattern:
        return 0
    return await _fiCountThenKillUnderTheDrain(
        dictCtx, sContainerId,
        lambda: _fiCountAndKillMatchingProcesses(
            connectionDocker, sContainerId, listPatterns, sGrepPattern,
            listSparedRunIds,
        ),
        requestHttp,
    )


def _fsProcessCarriesRunTest(listRunIds):
    """Return a shell test true when process $sPid carries one of the runs.

    The ids are the hub's own hex tokens, checked here before they are
    written into a command, so no workflow text reaches this shell.
    """
    from ..pipelineRunner import S_RUN_ID_VARIABLE
    for sRunId in listRunIds:
        if not re.fullmatch(r"[0-9a-f]+", sRunId):
            raise ValueError(f"not a run marker: {sRunId!r}")
    return (
        "{ tr '\\0' '\\n' < /proc/$sPid/environ; } 2>/dev/null | grep -qxE "
        f"'{S_RUN_ID_VARIABLE}=({'|'.join(listRunIds)})'"
    )


S_KILLED_COUNT_TAG = "__VAIBIFY_KILLED__"


def _fiParseKilledCount(sOutput):
    """Return the count a sweep script tagged, or 0.

    Tagged rather than read from the last line: the exec's stderr is
    appended after its stdout, so a process that exits mid-scan leaves
    an error line behind the count.
    """
    for sLine in (sOutput or "").splitlines():
        listWords = sLine.split()
        if len(listWords) == 2 and listWords[0] == S_KILLED_COUNT_TAG:
            try:
                return int(listWords[1])
            except ValueError:
                return 0
    return 0


def _fiKillRunProcesses(connectionDocker, sContainerId, sRunId):
    """Kill every process carrying the run's marker; return how many."""
    sScript = (
        "iKilled=0; for sPid in $(ls /proc | grep -E '^[0-9]+$'); do "
        f"if {_fsProcessCarriesRunTest([sRunId])}; then "
        "kill -9 $sPid 2>/dev/null && iKilled=$((iKilled+1)); fi; "
        f"done; echo \"{S_KILLED_COUNT_TAG} $iKilled\""
    )
    return _fiParseKilledCount(
        _fsRunProcessSweep(connectionDocker, sContainerId, sScript),
    )


async def _fdictCancelHostRunUnderTheDrain(sResourceName, requestHttp):
    """Terminate the project's journaled process groups under one drain.

    The host counterpart of the count-then-kill sweep above, and it is
    a REPLACEMENT rather than a variant: that sweep pattern-matches a
    process table, which is safe inside a container whose whole process
    table belongs to vaibify and catastrophic on the researcher's own
    machine, where the same script name may be open in their editor.
    What may be signalled on the host is only what vaibify journaled
    when it started it — see ``vaibify/host/hostCancellation.py`` for
    why an unprovable identity is refused rather than guessed.

    Mode (b) and the drain is held for the same reason the container
    sweep holds it: an ownership hand-over must not commit against a
    project this request is still sending signals into.

    An unreadable journal raises out of the worker and poisons, which
    is correct — a Cancel that cannot read the record of what is
    running has produced genuinely unknown state, and that is what
    reconciliation exists for.
    """
    from vaibify.host import hostCancellation

    def fdictTerminateJournaledGroups(supervisor=None):
        del supervisor
        return fdictCarryARefusalBackInsteadOfRaising(
            lambda: hostCancellation.fdictCancelJournaledHostRun(
                sResourceName,
            ),
        )
    return await fgenericRunWorkerUnderTheDrain(
        sResourceName, fdictTerminateJournaledGroups, "kill-pipeline",
        requestHttp,
    )


def _fiCountAndKillMatchingProcesses(
    connectionDocker, sContainerId, listPatterns, sGrepPattern,
    listSparedRunIds=(),
):
    """Return how many matching processes there were, having killed them.

    With other projects' runs live, the processes carrying their
    markers are spared, however their commands are named.
    """
    if listSparedRunIds:
        return _fiKillMatchingProcessesSparingRuns(
            connectionDocker, sContainerId, sGrepPattern, listSparedRunIds,
        )
    iCountBefore = _fiCountMatchingProcesses(
        connectionDocker, sContainerId, sGrepPattern,
    )
    if iCountBefore > 0:
        _fnKillMatchingProcesses(
            connectionDocker, sContainerId, listPatterns,
        )
    return iCountBefore


def _fnRegisterPipelineState(app, dictCtx):
    """Register GET /api/pipeline/{id}/state endpoint.

    Also exposed as the ``get-pipeline-state`` agent action so an
    in-container Claude can read the same post-reconciliation view the
    dashboard sees without re-implementing the stale-heartbeat
    reconciliation against the raw pipeline_state.json file.

    Deliberately answers 200 with no workflow loaded, where sibling
    routes 404 through ``fdictRequireWorkflow``. Pipeline state is
    PROJECT-scoped: the open project's file, or with none open the file
    of the run this hub has in flight, so an agent-lane run stays
    visible after the researcher leaves its project. With neither there
    is no project to report on and the answer is "not running" -- the
    resource root holds no file a run writes, only whatever a hub from
    before per-project state left there.
    """

    # mode-b, and the carrier is opened on a branch this route usually
    # does not take. The READ is a typed read needing no admission; the
    # RECONCILE is a real container write, and it happens only when a
    # runner's heartbeat has gone stale. So the poll — every ten
    # seconds, for as long as a workflow is open — holds no drain at
    # all on its ordinary path, and takes one only in the moment it has
    # to record that a runner died. Passing the carried persister is
    # what makes that write legal on the enforced branch; without it
    # the reconcile leaks onto the background lane, where the gate is a
    # documented no-op and nothing records the write.
    @ffnAgentAction("get-pipeline-state")
    @app.get("/api/pipeline/{sContainerId}/state")
    @ffnDeclareCarrierMode(S_CARRIER_MODE_B_LOCK_HELD)
    async def fdictGetPipelineState(
        sContainerId: str, requestHttp: Request,
    ):
        from ..pipelineState import fdictReadReconciledState
        dictCtx["require"](sContainerId)
        iSyncEpoch = fiGetSyncEpoch(dictCtx, sContainerId)
        sProjectRepoPath = _fsRunStateProjectForRequest(
            dictCtx, sContainerId, requestHttp,
        )
        if sProjectRepoPath is None:
            return {"bRunning": False, "iSyncEpoch": iSyncEpoch}
        dictState = await fdictReadReconciledState(
            dictCtx, sContainerId,
            fnPersistReconciled=_ffnBuildCarriedStatePersister(
                dictCtx, sContainerId, requestHttp,
            ),
            sProjectRepoPath=sProjectRepoPath,
        )
        if dictState is None:
            return {"bRunning": False, "iSyncEpoch": iSyncEpoch}
        dictState["iSyncEpoch"] = iSyncEpoch
        dictState.pop(runOutputBaseline.S_RUN_OUTPUT_MODTIMES_KEY, None)
        return dictState


def _fsRunStateProjectForRequest(dictCtx, sContainerId, requestHttp):
    """Return the project whose run state this request reads, or None.

    An agent working in a project other than the open one reads ITS
    project's run -- the one it may be running right now -- found
    through the hub's own record of that project's last run, never by
    opening a path the agent named. Everyone else reads the project
    the dashboard serves.
    """
    from .. import agentProjectScope, pipelineRunSlots
    from ..pipelineState import fsResolveRunStateProjectRepoPath
    sAgentProject = agentProjectScope.fsAgentProjectBesideTheOpenOne(
        requestHttp.headers, dictCtx, sContainerId,
    )
    if not sAgentProject:
        return fsResolveRunStateProjectRepoPath(dictCtx, sContainerId)
    dictLastRun = pipelineRunSlots.fdictLastRunOfProject(
        dictCtx.get("dictLastRunByProject"), sContainerId, sAgentProject,
    )
    return dictLastRun["sProjectRepoPath"] if dictLastRun else None


I_HOST_LOG_TAIL_DEFAULT_LINES = 200
I_HOST_LOG_TAIL_MAX_LINES = 1000


def _fsResolveHostLogPath():
    """Return the absolute path to the host vaibify.log file."""
    import os
    return os.path.expanduser("~/.vaibify/vaibify.log")


def _fiClampLineCount(iRequested):
    """Clamp the requested tail-line count to [1, MAX]."""
    iLines = iRequested if isinstance(iRequested, int) else (
        I_HOST_LOG_TAIL_DEFAULT_LINES
    )
    if iLines < 1:
        return 1
    if iLines > I_HOST_LOG_TAIL_MAX_LINES:
        return I_HOST_LOG_TAIL_MAX_LINES
    return iLines


def _flistTailLogLinesForContainer(sLogPath, sContainerId, iLines):
    """Return the last iLines log lines that mention sContainerId.

    Walks the file once and keeps a bounded deque so a multi-megabyte
    rotated log never loads in full. Filtering on substring keeps the
    contract simple: any log line that names the container (the
    ``_fnSafeDispatch`` ``extra={"sContainerId": cid}`` tag is included
    by the default formatter via ``%(message)s`` references) qualifies.
    """
    from collections import deque
    import os
    if not os.path.isfile(sLogPath):
        return []
    dequeMatches = deque(maxlen=iLines)
    with open(sLogPath, "r", encoding="utf-8", errors="replace") as fileLog:
        for sLine in fileLog:
            if sContainerId in sLine:
                dequeMatches.append(sLine.rstrip("\n"))
    return list(dequeMatches)


# Levels a sanitized incident may carry. Any other value is reported as
# "UNKNOWN" rather than passed through, so the agent-lane payload has a
# closed, enumerable shape.
_SET_SAFE_INCIDENT_LEVELS = frozenset(
    {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}
)


def _flistSanitizedIncidents(sContainerId, listIncidents):
    """Return incidents reduced to an allowlisted, non-free-text shape.

    A raw incident carries ``sMessage`` (``record.getMessage()``) and
    ``sExceptionRepr``, either of which may contain host paths, tokens,
    command text, or ANOTHER container's identifiers. The agent lane must
    never receive those, so it gets a stable, enumerable shape instead: a
    timestamp, a bounded level, and its own container id — an allowlist of
    safe fields, not a scrub of arbitrary strings (which is a blocklist
    and leaks).
    """
    listSafe = []
    for dictIncident in listIncidents:
        sLevel = dictIncident.get("sLevel", "")
        listSafe.append({
            "sIso": dictIncident.get("sIso", ""),
            "sLevel": (
                sLevel if sLevel in _SET_SAFE_INCIDENT_LEVELS else "UNKNOWN"
            ),
            "sContainerId": sContainerId,
        })
    return listSafe


def _fnRegisterHostLogTail(app, dictCtx):
    """Register GET /api/pipeline/{id}/host-log-tail endpoint."""

    @ffnAgentAction("get-host-log-tail")
    @app.get("/api/pipeline/{sContainerId}/host-log-tail")
    async def fdictHandleGetHostLogTail(
        request: Request,
        sContainerId: str,
        iLines: int = I_HOST_LOG_TAIL_DEFAULT_LINES,
    ):
        from vaibify.gui.hostIncidents import flistIncidentsForContainer
        from vaibify.gui import serverMiddleware
        iEffectiveLines = _fiClampLineCount(iLines)
        listIncidents = flistIncidentsForContainer(sContainerId)
        if serverMiddleware.fbRequestRidesAgentLane(request):
            # The raw host log spans every project/container and carries
            # host paths; the raw incidents carry free-text message and
            # exception repr. The agent lane receives NEITHER — only an
            # allowlisted per-container incident view. This is the
            # host-lane rejection the catalog cannot express on its own.
            return {
                "bSanitized": True,
                "listIncidents": _flistSanitizedIncidents(
                    sContainerId, listIncidents,
                )[-iEffectiveLines:],
            }
        sLogPath = _fsResolveHostLogPath()
        listLines = await asyncio.to_thread(
            _flistTailLogLinesForContainer,
            sLogPath, sContainerId, iEffectiveLines,
        )
        return {
            "sLogPath": sLogPath,
            "iRequestedLines": iLines,
            "iEffectiveLines": iEffectiveLines,
            "listLines": listLines,
            "listIncidents": listIncidents[-iEffectiveLines:],
        }


def _fnRegisterPipelineKill(app, dictCtx):
    """Register POST /api/pipeline/{id}/kill endpoint."""

    @ffnAgentAction("kill-pipeline")
    @app.post("/api/pipeline/{sContainerId}/kill")
    @ffnDeclareCarrierMode(S_CARRIER_MODE_B_LOCK_HELD)
    async def fdictHandleKillRunningTasks(sContainerId: str, requestHttp: Request):
        dictCtx["require"](sContainerId)
        # The workflow is required INSIDE the container branch, which is
        # the only branch that reads it (the sweep needs the step
        # directories). Requiring it up front made the stop button
        # depend on the hub's in-memory session bookkeeping, and a
        # researcher whose hub had restarted under a live tab was
        # answered "Not connected to container" -- naming a container a
        # host project does not have -- while their processes kept
        # running with no way to stop them from the dashboard.
        #
        # The stop control must not depend on session state, because
        # the situation where it is most needed is the one where
        # something has already gone wrong. A host cancellation reads
        # the operation JOURNAL, which is on disk and survives a
        # restart, so it needs nothing from the cache at all.
        taskRun = _ftaskRunToStop(dictCtx, sContainerId)
        sStoppedProjectRepoPath = _fsProjectRepoPathOfRunToStop(
            dictCtx, sContainerId, taskRun,
        )
        sStoppedWorkflowPath = _fsWorkflowPathOfRunToStop(
            dictCtx, sContainerId, taskRun,
        )
        dictWorkflow = None
        if not fbIsHostProject(sContainerId):
            dictWorkflow = _fdictWorkflowOfRunToStop(
                dictCtx, sContainerId, taskRun,
            )
        listSparedRunIds = _flistRunIdsSparedByStop(
            dictCtx, sContainerId, taskRun,
        )
        bTaskCancelled = _fbCancelPipelineTask(taskRun)
        listRefused = []
        if fbIsHostProject(sContainerId):
            dictCancelled = await _fdictCancelHostRunUnderTheDrain(
                sContainerId, requestHttp,
            )
            iCountBefore = dictCancelled["iGroupsTerminated"]
            listRefused = dictCancelled["listRefused"]
        else:
            iCountBefore = await _fiSweepContainerProcesses(
                dictCtx, sContainerId, dictWorkflow, requestHttp,
                sRunId=getattr(taskRun, "sRunId", ""),
                listSparedRunIds=listSparedRunIds,
            )
        iStoppedStepNumber = await _fiMarkPipelineStopped(
            dictCtx, sContainerId, requestHttp, sStoppedProjectRepoPath,
        )
        return {
            "bSuccess": True,
            "iProcessesKilled": iCountBefore,
            "bTaskCancelled": bTaskCancelled,
            # The step this stop interrupted (0 = none was mid-flight,
            # or the runner had already finalized). The dashboard
            # paints its purple "stopped" light from this, without
            # waiting for a poll.
            "iStoppedStepNumber": iStoppedStepNumber or 0,
            # Which project that step number counts in: the stopped run
            # need not be the open one, and step numbers repeat across
            # the projects a container hosts.
            "sStoppedWorkflowPath": sStoppedWorkflowPath,
            # A refusal to signal is reported, never folded into the
            # count: "0 processes" for a run vaibify declined to touch
            # would tell the researcher their machine is quiet when it
            # may not be. Always present, empty on the container leg,
            # so the dashboard reads one shape.
            "listCancellationRefusals": listRefused,
        }


def _fnRegisterPipelineClean(app, dictCtx):
    """Register POST /api/pipeline/{id}/clean endpoint."""

    @ffnAgentAction("clean-outputs")
    @app.post("/api/pipeline/{sContainerId}/clean")
    @ffnDeclareCarrierMode(
        S_CARRIER_MODE_B_LOCK_HELD, S_CARRIER_MODE_A_SYNCHRONOUS,
    )
    async def fdictHandleCleanOutputs(sContainerId: str, requestHttp: Request):
        dictCtx["require"](sContainerId)
        dictWorkflow = fdictRequireWorkflow(
            dictCtx["workflows"], sContainerId)
        listCleanCommands = _flistBuildCleanCommands(
            dictWorkflow)
        if listCleanCommands:
            await _fdictDeleteOutputsUnderTheDrain(
                dictCtx, sContainerId, listCleanCommands, requestHttp,
            )
        fdictCommitWorkflowSave(
            dictCtx, sContainerId, dictWorkflow, requestHttp,
            "Recording the cleaned outputs",
        )
        return {
            "bSuccess": True,
            "listClearedSteps": _flistDescribeClearedSteps(dictWorkflow),
        }


async def _fdictDeleteOutputsUnderTheDrain(
    dictCtx, sContainerId, listCleanCommands, requestHttp,
):
    """Delete the workflow's outputs holding the container's drain.

    THE NAMED LIVE EXPLOIT this migration exists to close. The delete
    used to run on a bare ``asyncio.to_thread``: it held no mutation
    lock and registered no durable work, so an ownership transfer
    arriving mid-delete saw an unlocked, idle-looking container,
    committed the hand-over, and the FORMER owner's ``rm`` carried on
    running — against a workspace that now belonged to somebody else.

    Mode (b) rather than mode (a) because the effect crosses a
    worker-thread ``await``: a shielded supervisor holds the drain for
    the WORKER's whole life, not the requesting coroutine's, so
    cancelling the request cannot release the lock out from under a
    thread that is still deleting. The supervisor also registers the
    operation kind and target, which is what lets the refusal say
    "clean-outputs is running" instead of "busy" — an ``asyncio.Lock``
    knows only that it is held.

    The worker is synchronous because the carrier runs workers in a
    thread; it refuses an ``async def`` outright, for the reasons
    ``commitCarrier._fgenericCallWorkerSynchronously`` records.
    """
    from .. import commitCarrier
    dictLaneTuple = fdictRequireLaneTupleForCommit(
        requestHttp, sContainerId, "Cleaning the workflow's outputs",
    )
    sCommand = " ; ".join(listCleanCommands)

    def ftDeleteTheOutputs(supervisor=None):
        del supervisor
        return dictCtx["docker"].ftResultExecuteCommand(
            sContainerId, sCommand,
        )

    return await commitCarrier.fdictRunLockHeldMutation(
        requestHttp.app.state, dictLaneTuple["sContainerName"],
        sContainerId, dictLaneTuple, "helper", "clean-outputs",
        ftDeleteTheOutputs,
    )


def _fnRegisterPipelineWs(app, dictCtx):
    """Register pipeline WebSocket endpoint."""

    @app.websocket("/ws/pipeline/{sContainerId}")
    async def fnPipelineWs(
        websocket: WebSocket, sContainerId: str
    ):
        sName = fsContainerNameForId(
            dictCtx.get("docker"), sContainerId,
        )
        iRejectCode = fiContainerSessionRejectionCode(
            websocket, dictCtx, sName,
        )
        if iRejectCode:
            await fnCloseWithCode(websocket, iRejectCode)
            return
        dictContainerOwners = dictCtx.get("dictContainerOwners", {})
        # The pipeline socket is a mutation channel, so a poisoned
        # container refuses it -- the caller's standing is fine, the
        # container is not, and the recovery is 'vaibify reconcile'.
        # Safe reads and the host reconciliation lane are deliberately
        # NOT fenced: fencing those would fence off the poison's cure.
        if fbContainerIsPoisoned(dictContainerOwners, sName):
            await fnCloseWithCode(websocket, I_REJECT_POISONED)
            return
        dictCtx["require"](sContainerId)
        iAcceptedGeneration = containerOwnership.fiOwnerGenerationForName(
            dictContainerOwners, sName,
        )

        async def fnServe():
            await fnHandlePipelineWs(
                websocket, dictCtx, sContainerId,
                fbFrameCredentialStillActive=(
                    ffnBuildPerFrameCredentialCheck(
                        websocket, dictCtx.get("dictBrowserSessions"),
                        dictContainerOwners=dictContainerOwners,
                        sName=sName,
                        iAcceptedGeneration=iAcceptedGeneration,
                    )
                ),
                sClientWarning=fsStaleClientWarningForSocket(websocket),
            )

        await fnServeUnderLiveConnectionCounters(
            websocket, dictCtx.get("dictContainerOwners", {}), sName,
            fnServe, lambda: fnIncrementWebSocketCount(app),
            lambda: fnDecrementWebSocketCount(app),
            bExclusivePipelineLane=True,
            dictSessionSockets=dictCtx.get("dictSessionSockets"),
            dictBrowserSessions=dictCtx.get("dictBrowserSessions"),
        )


async def _fdictRebaselineModTimesUnderTheDrain(
    dictCtx, sContainerId, listPaths, requestHttp,
):
    """Stat the step's outputs under the drain; return their mtimes.

    This LOOKS like a read and is not. ``_fdictGetModTimes`` batches its
    stat by WRITING the path list into the container as a scratch file
    (``fnWriteFileViaTar``) and then running ``xargs … stat`` through the
    general exec primitive, so acknowledging a step reaches both
    mutation-capable primitives. A carrier around only the workflow save
    would leave the probe refused, which is the shape that makes a
    "read-only-looking" route the easiest one to migrate wrongly.

    Mode (b) rather than (a): the probe already ran in a worker thread,
    and the write-then-exec pair must not be split by an ownership
    hand-over — a successor that landed between them would find the
    former owner's path file and answer the stat from it.
    """
    from .. import commitCarrier
    dictLaneTuple = fdictRequireLaneTupleForCommit(
        requestHttp, sContainerId, "Re-baselining the step's outputs",
    )

    def fdictStatTheOutputs(supervisor=None):
        del supervisor
        return _fdictGetModTimes(
            dictCtx["docker"], sContainerId, listPaths,
        )

    dictOutcome = await commitCarrier.fdictRunLockHeldMutation(
        requestHttp.app.state, dictLaneTuple["sContainerName"],
        sContainerId, dictLaneTuple, "helper", "acknowledge-step",
        fdictStatTheOutputs,
    )
    return dictOutcome["result"]


def _fnRegisterAcknowledgeStep(app, dictCtx):
    """Register POST endpoint to acknowledge step completion."""

    @ffnAgentAction("acknowledge-step")
    @app.post(
        "/api/pipeline/{sContainerId}"
        "/acknowledge-step/{iStepIndex}"
    )
    @ffnDeclareCarrierMode(
        S_CARRIER_MODE_B_LOCK_HELD, S_CARRIER_MODE_A_SYNCHRONOUS,
    )
    async def fdictAcknowledgeStep(
        sContainerId: str, iStepIndex: int, requestHttp: Request,
    ):
        from .. import syncDispatcher as _syncDispatcher  # noqa: F401
        dictCtx["require"](sContainerId)
        dictWorkflow = fdictRequireWorkflow(
            dictCtx["workflows"], sContainerId)
        _fnClearStepModificationState(
            dictWorkflow, iStepIndex,
        )
        dictVars = dictCtx["variables"](sContainerId)
        listPaths = _flistCollectOutputPaths(
            dictWorkflow, dictVars)
        dictModTimes = await _fdictRebaselineModTimesUnderTheDrain(
            dictCtx, sContainerId, listPaths, requestHttp,
        )
        _fnMergeIntoModTimeBaseline(
            dictCtx, sContainerId, dictModTimes, dictWorkflow)
        fdictCommitWorkflowSave(
            dictCtx, sContainerId, dictWorkflow, requestHttp,
            "Recording the acknowledged step",
        )
        return {"bSuccess": True}


# Private to the poll: the per-run hash verdicts the file-status half
# computed, handed to the test-status half and popped before the answer
# leaves, like the level ratchet's flag. They are never on the wire.
_S_RUN_VERDICTS_PRIVATE_KEY = "_dictRunVerdictsByStep"
_S_MATCHED_PATHS_PRIVATE_KEY = "_dictMatchedPathsByStep"


async def fdictComputeFileStatus(
    dictCtx, sContainerId, dictWorkflow, dictVars,
):
    """Return merged output-status and test-status payload."""
    dictOutputStatus = await _fdictFetchOutputStatus(
        dictCtx, sContainerId, dictWorkflow, dictVars,
    )
    if dictOutputStatus.get("bWorkflowReloaded"):
        dictWorkflow = dictCtx["workflows"][sContainerId]
    dictRunVerdictsByStep = dictOutputStatus.pop(
        _S_RUN_VERDICTS_PRIVATE_KEY, {})
    dictMatchedPathsByStep = dictOutputStatus.pop(
        _S_MATCHED_PATHS_PRIVATE_KEY, {})
    dictTestStatus = await _fdictFetchTestStatus(
        dictCtx, sContainerId, dictWorkflow,
        dictOutputMtimesByStep=fdictOutputMtimesByStep(
            dictWorkflow, dictOutputStatus.get("dictModTimes", {}),
        ),
        dictRunVerdictsByStep=dictRunVerdictsByStep,
        dictMatchedPathsByStep=dictMatchedPathsByStep,
    )
    dictOutputStatus.update(dictTestStatus)
    dictOutputStatus["dictSignOffByStep"] = _fdictSignOffByStep(dictWorkflow)
    dictOutputStatus["dictModifiedFilesByStep"] = (
        _fdictModifiedFilesByStep(dictWorkflow))
    return dictOutputStatus


def _fdictSignOffByStep(dictWorkflow):
    """Return every step's stored sign-off, as this poll leaves it.

    The server alone decides whether a sign-off survives (the mtime
    pass, the content pass and the AI Declaration latch all run inside
    the poll), and the dashboard renders this answer on EVERY poll
    rather than re-deriving it. Shipping it each time makes delivery
    at-least-once: a client that missed the poll on which a sign-off
    went stale still learns it on the next, and nothing depends on the
    one-shot invalidation list or on the workflow epoch moving.
    """
    dictResult = {}
    for iIndex, dictStep in enumerate(dictWorkflow.get("listSteps", [])):
        dictVerification = dictStep.get("dictVerification") or {}
        dictResult[str(iIndex)] = {
            "sUser": dictVerification.get("sUser", "untested"),
            "sLastUserUpdate": dictVerification.get("sLastUserUpdate"),
        }
    return dictResult


def _fdictModifiedFilesByStep(dictWorkflow):
    """Return every step's stored modified-output list, as this poll leaves it.

    The poll adds a file whose bytes changed and drops one whose bytes
    match the step's newest test record again; the page renders this
    answer on every poll, as it renders the sign-off, so a dropped entry
    leaves the screen without waiting for an invalidation or a reload.
    """
    return {
        str(iIndex): list(
            (dictStep.get("dictVerification") or {}).get(
                "listModifiedFiles") or [])
        for iIndex, dictStep in enumerate(dictWorkflow.get("listSteps", []))
    }


def _fbApplyRandomnessLint(dictCtx, sContainerId, dictWorkflow):
    """Run the unseeded-randomness lint, return True if any flag changed.

    The lint reads referenced configuration files from the container
    via ``fsReadFileFromContainer`` (a docker-exec round-trip), so it
    blocks. Always invoke through :func:`_fbApplyRandomnessLintAsync`
    from async code; calling it directly on the event loop reintroduces
    the audit-HIGH #14 stall. Skipped entirely when the workflow
    declares no ``dictRandomnessLint`` block.
    """
    if not dictWorkflow.get("dictRandomnessLint"):
        return False
    listSnapshot = [
        dictStep.get("dictVerification", {}).get(
            "bUnseededRandomnessWarning", False,
        )
        for dictStep in dictWorkflow.get("listSteps", [])
    ]

    def fsReadLintFile(sPath):
        return fsReadFileFromContainer(
            dictCtx["docker"], sContainerId, sPath,
        )

    fnApplyRandomnessLintToWorkflow(dictWorkflow, fsReadLintFile)
    listAfter = [
        dictStep.get("dictVerification", {}).get(
            "bUnseededRandomnessWarning", False,
        )
        for dictStep in dictWorkflow.get("listSteps", [])
    ]
    return listAfter != listSnapshot


async def _fbApplyRandomnessLintAsync(
    dictCtx, sContainerId, dictWorkflow,
):
    """Run the lint off the event loop via asyncio.to_thread."""
    return await asyncio.to_thread(
        _fbApplyRandomnessLint, dictCtx, sContainerId, dictWorkflow,
    )


S_FILE_STATUS_CACHE_CONTROL = "no-store"

# Response keys that change on their own without any observable state
# having changed. Nothing qualifies today — the seed is empty on
# purpose. A key belongs here only when it is genuinely request-scoped
# noise; anything a researcher can SEE must stay inside the stamp, or
# a stale body will be served for it.
_SET_ETAG_VOLATILE_KEYS = frozenset()


def _fsBuildFileStatusEtag(dictResponse, iSyncEpoch):
    """Return a stable ETag stamp for a file-status response payload.

    Derived from the WHOLE serialized payload (minus
    ``_SET_ETAG_VOLATILE_KEYS``) plus ``iSyncEpoch``, so a manual sync
    bump invalidates the badge cache even when no file moved. Hashing
    an enumerated signal list is what let ``dictRunState`` and the
    Replay envelope fall outside the stamp for a month each: both were
    added to the response by authors who had no reason to know a
    hand-maintained list existed, and two payloads differing only in
    run state hashed identically. Whole-payload derivation makes the
    default safe — a new field is covered the moment it is added, and
    excluding one is a deliberate, reviewable act.

    The cost is one extra JSON serialization per poll, which is the
    honest price of a freshness stamp that cannot silently go blind.
    """
    dictStable = {
        sKey: dictValue
        for sKey, dictValue in dictResponse.items()
        if sKey not in _SET_ETAG_VOLATILE_KEYS
    }
    sBody = json.dumps(
        {"syncEpoch": int(iSyncEpoch), "dictPayload": dictStable},
        sort_keys=True, default=str,
    )
    sDigest = hashlib.sha256(sBody.encode("utf-8")).hexdigest()
    return '"' + sDigest + '"'


def _fnRegisterFileStatus(app, dictCtx):
    """Register GET /api/pipeline/{id}/file-status endpoint.

    Supports ``If-None-Match``: clients pass the prior ETag and a
    matching server-side stamp short-circuits to a 304 with an empty
    body. The stamp covers the whole payload + iSyncEpoch so every
    observable transition still produces a fresh body.

    ``Cache-Control: no-store`` rides every response, 200 and 304
    alike. The poll URL is byte-stable across ticks, so without it a
    private HTTP cache may store the body, revalidate on the next
    tick, and hand the STALE body back to ``response.json()`` — the
    JavaScript never sees the 304 and cannot tell. Belt and braces:
    the stamp is the correctness fix, no-store keeps a cache from
    participating at all.

    Carrier status (examined 2026-08-15): this route is UNDECLARED and
    its call tree holds six conditional ``dictCtx["save"]`` container
    writes riding the ambient admission — the randomness-lint flag and
    the hash reconcile in ``_fdictFetchOutputStatus``, the
    stale-verification reset and the upstream reconcile in
    ``_flistRunPollSideEffects``, and the digest ratchet and flag
    append in ``_fnRunSupervisionWatchdog``. Each fires only when
    state actually changed, so the migration shape is the one the
    state route demonstrates: declare mode-b, thread a carried
    persister to each site, hold no drain on the ordinary path. That
    is a migration group of its own — it needs its
    ``testCarrierMigratedRoutes`` entry asserting the live mode at
    every site — and is recorded here rather than half-done.
    """

    @app.get("/api/pipeline/{sContainerId}/file-status")
    async def fresponseHandleGetFileStatus(
        sContainerId: str, request: Request, response: Response,
        iWorkflowEpoch: int = -1, iLastNoticeId: int = -1,
    ):
        dictCtx["require"](sContainerId)
        dictWorkflow = fdictRequireWorkflow(
            dictCtx["workflows"], sContainerId)
        dictVars = dictCtx["variables"](sContainerId)
        dictResponse = await fdictComputeFileStatus(
            dictCtx, sContainerId, dictWorkflow, dictVars,
        )
        _fnReconcileWorkflowEpoch(
            dictCtx, sContainerId, dictResponse, iWorkflowEpoch,
        )
        researcherNotices.fnAttachNoticesToPoll(
            dictCtx, sContainerId, dictResponse, iLastNoticeId,
        )
        sEtag = _fsBuildFileStatusEtag(
            dictResponse, fiGetSyncEpoch(dictCtx, sContainerId),
        )
        sIfNoneMatch = request.headers.get("if-none-match", "")
        if sIfNoneMatch and sIfNoneMatch == sEtag:
            return Response(status_code=304, headers={
                "ETag": sEtag, "Cache-Control": S_FILE_STATUS_CACHE_CONTROL,
            })
        response.headers["ETag"] = sEtag
        response.headers["Cache-Control"] = S_FILE_STATUS_CACHE_CONTROL
        # Carried in the BODY as well as the ETag (2026-08-26). The
        # epoch was reachable only on /pipeline/{id}/state, which is
        # polled only while a run is live -- so the dashboard's one
        # poll-free invalidation signal was unobservable in exactly
        # the situation it exists for: a researcher clicking Verify
        # now with nothing running, whose badges then never repainted.
        # Stamped AFTER the ETag so the 304 comparison is unchanged; a
        # bump alters the ETag anyway, so the full body that follows
        # always carries the new value.
        dictResponse["iSyncEpoch"] = fiGetSyncEpoch(
            dictCtx, sContainerId,
        )
        return dictResponse


def _fnReconcileWorkflowEpoch(
    dictCtx, sContainerId, dictResponse, iClientEpoch,
):
    """Attach the cached workflow whenever the client's epoch is stale.

    The reload detector's one-shot ``bReplaced`` flag is consumed by
    whichever single request observes the content change; if that
    response is dropped mid-flight or a second polling client wins the
    race, every other client stays stale forever. Comparing the
    client-reported epoch against the server's per-container epoch
    turns delivery into per-client reconciliation: a stale client
    receives the full workflow on every poll until it confirms the
    new epoch back, so delivery is at-least-once and idempotent.
    """
    iServerEpoch = fiGetWorkflowEpoch(dictCtx, sContainerId)
    bClientStale = iClientEpoch != iServerEpoch
    dictResponse["iWorkflowEpoch"] = iServerEpoch
    dictResponse["bWorkflowReloaded"] = bClientStale
    dictResponse["sWorkflowReloadOrigin"] = fsGetWorkflowEpochOrigin(
        dictCtx, sContainerId,
    )
    dictWorkflow = dictCtx["workflows"].get(sContainerId)
    if bClientStale and dictWorkflow:
        from ..pipelineUtils import fdictWorkflowWithLabels
        dictResponse["dictWorkflow"] = fdictWorkflowWithLabels(
            dictWorkflow,
        )
    else:
        dictResponse["dictWorkflow"] = None


def _fnRegisterWorkflowDiscovery(app, dictCtx):
    """Register GET /api/pipeline/{id}/workflow-discovery endpoint.

    Discovery is mode-agnostic — toolkit (no workflow loaded) and
    workflow modes both poll it so a project.json appearing inside
    the container surfaces in the dashboard within one tick. The
    endpoint deliberately does not call ``fdictRequireWorkflow``.
    """

    @app.get("/api/pipeline/{sContainerId}/workflow-discovery")
    async def fdictGetWorkflowDiscovery(sContainerId: str):
        dictCtx["require"](sContainerId)
        dictResult = await asyncio.to_thread(
            fdictDetectNewlyAvailableWorkflows,
            dictCtx, sContainerId,
        )
        # One-shot handoff: an agent's create-project request waits
        # here until the single browser session's next poll, which
        # opens the New Project wizard. Popping keeps the wizard from
        # reopening on every subsequent tick.
        dictCreationRequest = dictCtx[
            "dictProjectCreationRequests"
        ].pop(sContainerId, None)
        return {
            "listAvailableWorkflows": dictResult["listWorkflows"],
            "bWorkflowsChanged": dictResult["bChangedSinceLastPoll"],
            "listNewWorkflowPaths": dictResult["listNewWorkflowPaths"],
            "dictProjectCreationRequest": dictCreationRequest,
        }


async def _fdictReconcilePipelineState(dictCtx, sContainerId):
    """Reconcile pipeline state and return the post-reconciliation dict.

    The reconciling reader runs ahead of poll side-effects so a vanished
    runner is reflected before invalidation logic asks "is a pipeline
    still running?" — without this the watchdog would suppress
    file-change invalidation for hours after the runner crashed.
    Returns ``{}`` when no state exists.
    """
    from ..pipelineState import fdictReadReconciledState
    return await fdictReadReconciledState(dictCtx, sContainerId) or {}


def _fdictRunStateForWire(dictPipelineState, sOpenWorkflowPath=""):
    """Return the compact run-state the poll payload carries.

    The continuously-polled ``/status`` payload surfaces the reconciled
    run state so the dashboard reflects ANY dispatched run — including
    an in-container agent's ``run-step`` / ``runSelected`` — without a
    separate pipeline-state poll it only starts for runs it initiates.
    ``iActiveStep`` is 1-based (0/-1 mean "no active step").

    ``dictStepResults`` is the run's per-step verdicts, keyed by the
    same 1-based step number. Without them the dashboard learned only
    which step was active, so an agent's multi-step run left every
    finished step pulsing and ended with no step marked passed or
    failed (researcher-reported, 2026-09-23).

    A run recorded against a DIFFERENT workflow than the one open here
    is reported as no run: its step numbers index another step list,
    and painting them onto this one would light steps that never ran.

    The over-budget fields are computed live here (never persisted as
    terminal state) so an active step that has outrun its declared
    wall-clock budget shows honestly on every poll while still running.
    """
    from ..pipelineState import fdictActiveStepBudgetStatus
    sRunWorkflowPath = dictPipelineState.get("sWorkflowPath") or ""
    if sRunWorkflowPath and sOpenWorkflowPath and (
        sRunWorkflowPath != sOpenWorkflowPath
    ):
        dictPipelineState = {}
    dictBudget = fdictActiveStepBudgetStatus(dictPipelineState)
    return {
        "bRunning": bool(dictPipelineState.get("bRunning")),
        "iActiveStep": dictPipelineState.get("iActiveStep", -1),
        "dictStepResults": dict(
            dictPipelineState.get("dictStepResults") or {}
        ),
        "bActiveStepOverBudget": dictBudget["bActiveStepOverBudget"],
        "fActiveStepElapsedSeconds": dictBudget[
            "fActiveStepElapsedSeconds"
        ],
        "fActiveStepBudgetSeconds": dictBudget["fActiveStepBudgetSeconds"],
    }


def _fdictOtherProjectRunsForWire(dictCtx, sContainerId, dictWorkflow):
    """Return the live runs of projects other than this one, or {}.

    Read from the hub's live tasks alone -- no container exec, as the
    poll requires -- which covers every run vaibify dispatched, from
    the dashboard or from an in-container agent. Without it the open
    project reads as idle while the container is busy.
    """
    from .. import pipelineRunSlots
    sThisProject = (dictWorkflow or {}).get("sProjectRepoPath", "")
    listOtherRuns = [
        taskRun for taskRun in pipelineRunSlots.flistLiveRuns(
            dictCtx.get("pipelineTasks"), sContainerId,
        )
        if taskRun.sProjectRepoPath != sThisProject
    ]
    if not listOtherRuns:
        return {}
    return {
        "iRunningProjectCount": len(listOtherRuns),
        "listRunningProjects": [
            {
                "sWorkflowName": taskRun.sWorkflowName,
                "sProjectRepoPath": taskRun.sProjectRepoPath,
                "sWorkflowPath": taskRun.sWorkflowPath,
            }
            for taskRun in listOtherRuns
        ],
    }


async def _fdictFetchOutputStatus(
    dictCtx, sContainerId, dictWorkflow, dictVars,
):
    """Fetch output + script mtimes, invalidations, and staleness.

    ``dictModTimes`` is collected and threaded through every helper in
    absolute-key form; the ``fdictAbsKeysToRepoRelative`` call below is
    the last transformation before the wire — enforced by
    ``testWireFormatPathsAreRepoRelative``.
    """
    dictPipelineState = await _fdictReconcilePipelineState(
        dictCtx, sContainerId,
    )
    runOutputBaseline.fnAbsorbFinishedRunOutputs(
        dictCtx, sContainerId, dictWorkflow, dictPipelineState)
    bPipelineRunning = bool(dictPipelineState.get("bRunning"))
    dictModTimes, dictReload, sWorkflowPath = await _ftFetchAndReload(
        dictCtx, sContainerId, dictWorkflow, dictVars,
    )
    if dictReload["bReplaced"]:
        dictWorkflow = dictReload["dictWorkflow"]
    dictMarkersByStep = await asyncio.to_thread(
        _fdictLoadMarkersForPoll, dictCtx, sContainerId, dictWorkflow,
    )
    _fnRunPollStaleUserCheck(
        dictCtx, sContainerId, dictWorkflow, dictModTimes, dictVars,
    )
    if await _fbApplyRandomnessLintAsync(
        dictCtx, sContainerId, dictWorkflow,
    ):
        _fnSaveFromThePoll(dictCtx, sContainerId, dictWorkflow)
    sRepoRoot = dictWorkflow.get("sProjectRepoPath", "")
    filesPoll = await asyncio.to_thread(
        _ffilesFetchPollSnapshot, dictCtx, sContainerId, dictWorkflow,
        dictModTimes, sWorkflowPath, dictMarkersByStep,
    )
    if not bPipelineRunning and await asyncio.to_thread(
        _fbFinishUnfinishedRenames, dictCtx, sContainerId, dictWorkflow,
        dictMarkersByStep, filesPoll,
    ):
        _fnSaveFromThePoll(dictCtx, sContainerId, dictWorkflow)
    # After the snapshot, because the marker digests are judged against
    # what the snapshot hashed inside the container.
    dictMarkerVerdicts = fdictMarkerVerdictsByStep(
        dictWorkflow, dictMarkersByStep, filesPoll,
    )
    dictMatchedPathsByStep = fdictMatchedPathsByStep(
        dictWorkflow, dictMarkersByStep, filesPoll,
    )
    dictContentVouchedByStep = fdictContentVouchedPathsByStep(
        dictMarkersByStep, dictMatchedPathsByStep,
    )
    listInvalidated = _flistRunPollSideEffects(
        dictCtx, sContainerId, dictWorkflow, dictModTimes, dictVars,
        fdictHashDriftToInvalidate(
            dictWorkflow, dictMarkerVerdicts, filesPoll,
        ),
        bPipelineRunning=bPipelineRunning,
        dictContentVouchedByStep=dictContentVouchedByStep,
        dictUpstreamEvidenceByEdge=fdictUpstreamEvidenceByEdge(
            dictWorkflow, dictModTimes, dictVars, filesPoll,
        ),
    )
    if _fbReconcileUserVerificationByHash(
        dictCtx, sContainerId, dictWorkflow, filesPoll, sRepoRoot,
    ):
        _fnSaveFromThePoll(dictCtx, sContainerId, dictWorkflow)
    if _fbLatchStaleAiDeclaration(dictWorkflow, filesPoll):
        logger.info(
            "POLL latched a stale AI Declaration for container=%s",
            sContainerId,
        )
        _fnSaveFromThePoll(dictCtx, sContainerId, dictWorkflow)
    await _fnMaintainAiProvenanceStamp(
        dictCtx, sContainerId, dictWorkflow, filesPoll,
    )
    await _fnRunSupervisionWatchdog(
        dictCtx, sContainerId, dictWorkflow, dictModTimes, filesPoll,
        bPipelineRunning,
    )
    dictImageCurrency = fdictAssessEnvelopeImageCurrency(
        dictCtx, sContainerId, filesPoll,
    )
    dictRest = _fdictBuildPollResponseRest(
        dictWorkflow, dictModTimes, dictVars, dictReload,
        sWorkflowPath, listInvalidated, sRepoRoot, filesPoll,
        fbIsHostProject(sContainerId),
        dictUnknownFreshnessByStep=_fdictPathsByStepForVerdict(
            dictMarkerVerdicts, "listUnknown",
        ),
        # After the sign-off pass, so a plot is vouched for only by the
        # baseline this poll leaves standing.
        dictContentVouchedByStep=fdictWithSignedOffPlots(
            dictWorkflow, dictContentVouchedByStep, filesPoll,
        ),
        bVerificationRunning=verificationProgress.fbVerificationIsLive(
            sContainerId, sRepoRoot,
        ),
        sRunningRecordKind=verificationProgress.
        fsRecordKindOfLiveVerification(sContainerId, sRepoRoot),
        dictImageCurrency=dictImageCurrency,
        dictImageArchive=fdictBuildImageArchiveDetail(
            dictWorkflow, filesPoll, sContainerId,
            fbPinnedImageIsInLocalStore(dictCtx, sContainerId),
        ),
        # Computed where the container id lives and threaded as a
        # value, exactly as dictImageCurrency is: the payload builder
        # has no other business with a container id.
        dictLastNoVerdict=verificationProgress.fdictReadNoVerdict(
            sContainerId, sRepoRoot,
        ),
        # The cached verdict, compared against the state it was
        # measured over. The fingerprint costs no exec -- the lock is
        # one of the envelope paths this snapshot already hashed --
        # and it is what makes a rewritten lock or a rebuilt image
        # read as unknown rather than as a stale answer.
        dictLockSatisfaction=lockSatisfaction.fdictReadLockSatisfaction(
            lockSatisfaction.ftLockVerdictKey(sContainerId, sRepoRoot),
            lockSatisfaction.fsFingerprintLockState(
                filesPoll,
                dictImageCurrency.get("sLiveImageDigest") or "",
            ),
        ),
    )
    # Which steps' outputs another context produced, against the newest
    # context THIS hub observed -- the poll makes no exec of its own.
    dictRest["dictOutputContextNotes"] = (
        outputProvenance.fdictBuildOutputContextNotes(
            dictWorkflow, filesPoll,
            outputProvenance.fdictCurrentContext(sContainerId)))
    _fnSaveIfLevelHighWaterChanged(
        dictCtx, sContainerId, dictWorkflow, dictRest,
    )
    return {
        "dictModTimes": fdictAbsKeysToRepoRelative(
            dictModTimes, sRepoRoot,
        ),
        "dictRunState": _fdictRunStateForWire(
            dictPipelineState, sWorkflowPath,
        ),
        # The project this answer describes. A container hosts several,
        # and an answer computed before the dashboard switched projects
        # must be recognizable as another project's, not applied.
        "sServedWorkflowPath": sWorkflowPath,
        # Runs in OTHER projects of this container, which this
        # project's own run state never reports.
        "dictOtherProjectRuns": _fdictOtherProjectRunsForWire(
            dictCtx, sContainerId, dictWorkflow,
        ),
        # Which remote checks this hub process has in flight for this
        # project. REPORTED here, never RUN here: the refresh is its
        # own route (remoteRefreshRoutes) precisely because this poll
        # is built with no extra container execs and no network I/O.
        # Read at the top level rather than inside the envelope detail
        # because the container id is what keys it, and the envelope
        # builder is given the workflow alone.
        "dictRemoteChecks": remoteCheckState.fdictDescribeChecks(
            remoteCheckState.ftProjectCheckKey(sContainerId, sRepoRoot),
        ),
        _S_RUN_VERDICTS_PRIVATE_KEY: _fdictRunVerdictsByStep(
            dictMarkerVerdicts),
        _S_MATCHED_PATHS_PRIVATE_KEY: dictMatchedPathsByStep,
        **dictRest,
    }


def _flistCollectPollPaths(dictWorkflow, dictVars, sWorkflowPath):
    """Return the deduplicated union of paths the poller needs mtimes for."""
    from vaibify.reproducibility.levelGates import flistWorkflowBinaryPaths
    sRepoRoot = dictWorkflow.get("sProjectRepoPath", "")
    listOutputPaths = _flistCollectOutputPaths(dictWorkflow, dictVars)
    listScriptPaths = flistExtractAllScriptPaths(dictWorkflow)
    listMarkerPaths = list(fdictHandleCollectMarkerPathsByStep(
        dictWorkflow, sRepoRoot, sWorkflowPath,
    ).values())
    listTestSourcePaths = []
    for dictStep in dictWorkflow.get("listSteps", []):
        listTestSourcePaths.extend(
            _flistResolveTestSourcePaths(dictStep, dictVars),
        )
    listWorkflowPaths = [sWorkflowPath] if sWorkflowPath else []
    listInputPaths = []
    for listStepInputs in fdictCollectInputPathsByStep(
        dictWorkflow, dictVars,
    ).values():
        listInputPaths.extend(listStepInputs)
    # Declared binaries are absolute, out-of-repo paths; their mtimes
    # drive the L1 binary-changed warning (the L3 drift check uses the
    # snapshot-carried hashes instead).
    listBinaryPaths = flistWorkflowBinaryPaths(dictWorkflow)
    return list(set(
        listOutputPaths + listScriptPaths + listMarkerPaths
        + listTestSourcePaths + listWorkflowPaths + listBinaryPaths
        + listInputPaths,
    ))


def _fsWorkflowPathOfPoll(dictCtx, sContainerId, dictWorkflow):
    """Return the file of the workflow this poll describes.

    Read from the workflow itself, not from the container's open path:
    a poll that awaited across a project switch holds the previous
    project's workflow, and pairing it with the new project's path
    would describe neither.
    """
    from ..workflowManager import S_LOADED_FROM_KEY
    return (dictWorkflow or {}).get(S_LOADED_FROM_KEY) or (
        dictCtx["paths"].get(sContainerId, "")
    )


async def _ftFetchAndReload(
    dictCtx, sContainerId, dictWorkflow, dictVars,
):
    """Fetch the union of poll mtimes and the maybe-reloaded workflow.

    Returns ``(dictModTimes, dictReload, sWorkflowPath)``. The mtime dict
    is absolute-keyed; the response builder is the boundary at which the
    keys are converted to repo-relative for the wire.
    """
    sWorkflowPath = _fsWorkflowPathOfPoll(dictCtx, sContainerId, dictWorkflow)
    listUnionPaths = _flistCollectPollPaths(
        dictWorkflow, dictVars, sWorkflowPath,
    )
    dictModTimes, sPolledFingerprint, iSavesBeforeRead = (
        await asyncio.to_thread(
            _ftCountSavesThenReadFingerprint, dictCtx, sContainerId,
            listUnionPaths, sWorkflowPath,
        )
    )
    dictReload = await asyncio.to_thread(
        _fdictMaybeReloadWorkflow, dictCtx, sContainerId,
        sWorkflowPath, dictModTimes, sPolledFingerprint,
        iSavesBeforeRead=iSavesBeforeRead,
    )
    return dictModTimes, dictReload, sWorkflowPath


def _ftCountSavesThenReadFingerprint(
    dictCtx, sContainerId, listUnionPaths, sWorkflowPath,
):
    """Return ``(dictModTimes, sFingerprint, iSavesBeforeRead)``.

    The save count is read FIRST, so the reload detector can tell a
    difference the hub's own save made after this reading from an edit
    made outside the hub.
    """
    iSavesBeforeRead = fiCountSavesStarted(dictCtx, sContainerId)
    dictModTimes, sPolledFingerprint = ftGetModTimesAndFingerprint(
        dictCtx["docker"], sContainerId, listUnionPaths, sWorkflowPath,
    )
    return dictModTimes, sPolledFingerprint, iSavesBeforeRead


def _fdictDetectAndInvalidate(
    dictCtx, sContainerId, dictWorkflow, dictNewModTimes, dictVars=None,
    **dictKeywords,
):
    """Invalidate the steps whose files drifted; skip a refused save.

    ``fileStatusManager`` saves the copy at the end of the invalidation.
    That save is the poll's own write, so a refusal of it is skipped as
    :func:`_fnSaveFromThePoll` skips one, and the next poll redoes the
    invalidation from the current copy.
    """
    try:
        return _fdictInvalidateDriftedStepsAndSave(
            dictCtx, sContainerId, dictWorkflow, dictNewModTimes, dictVars,
            **dictKeywords,
        )
    except WorkflowSaveRefusedError as errorRefused:
        logger.info(
            "POLL skipped its invalidation save for container=%s (%s); "
            "the next poll redoes it", sContainerId,
            (errorRefused.detail or {}).get("sRefusal", ""),
        )
        return {}


def _fnSaveFromThePoll(dictCtx, sContainerId, dictWorkflow):
    """Save the poll's copy, or skip the write when the seam refuses it.

    The poll holds its copy across several awaits, so a reload or an
    edit made in the container can overtake it, and the seam then
    refuses a save that would erase that work. The poll leaves its own
    write to the next poll, which starts from the current copy, rather
    than failing the dashboard's refresh.
    """
    try:
        dictCtx["save"](sContainerId, dictWorkflow)
    except WorkflowSaveRefusedError as errorRefused:
        logger.info(
            "POLL skipped its save for container=%s (%s); the next poll "
            "redoes it", sContainerId,
            (errorRefused.detail or {}).get("sRefusal", ""),
        )


def _fnLogInvalidations(sContainerId, listInvalidated):
    """Emit per-step invalidation log lines for the polling cycle."""
    if not listInvalidated:
        return
    logger.info(
        "POLL invalidated steps=%s container=%s",
        list(listInvalidated.keys()), sContainerId,
    )
    for sIdx, dictV in listInvalidated.items():
        logger.info(
            "  step %s sUser=%s listModifiedFiles=%s",
            sIdx, dictV.get("sUser"),
            dictV.get("listModifiedFiles", []),
        )


def _fdictLoadMarkersForPoll(dictCtx, sContainerId, dictWorkflow):
    """Return ``{iStepIndex: dictMarker_or_None}`` for the live workflow.

    Reuses :func:`stateManager._flistFetchMarkers` so the marker on-disk
    contract has one reader. Missing markers map to ``None`` and the
    hash-staleness pass skips them gracefully.
    """
    from .. import stateManager
    sProjectRepoPath = dictWorkflow.get("sProjectRepoPath", "")
    if not sProjectRepoPath:
        return {}
    from ..workflowManager import fsWorkflowLoadedFromPath
    sWorkflowSlug = fsWorkflowSlugFromPath(
        fsWorkflowLoadedFromPath(dictWorkflow),
    )
    if not sWorkflowSlug:
        return {}
    listSteps = dictWorkflow.get("listSteps", []) or []
    listMarkers = stateManager._flistFetchMarkers(
        dictCtx["docker"], sContainerId, sProjectRepoPath,
        sWorkflowSlug, listSteps,
    )
    return _fdictMarkersByStepIndex(listMarkers, listSteps)


def _fbFinishUnfinishedRenames(
    dictCtx, sContainerId, dictWorkflow, dictMarkersByStep, filesPoll,
):
    """Finish an earlier rename that left a marker's digests behind.

    After the snapshot, which says which recorded paths are gone, and
    before the marker verdicts, so this poll judges the moved digests.
    The repository adapter is built only when there is one to finish.
    """
    from .. import hashStaleness, renameRepair
    from ..workflowManager import fsWorkflowLoadedFromPath
    dictHashEntries = hashStaleness.fdictHashEntriesOfSnapshot(filesPoll)
    listRenames = renameRepair.flistInferUnfinishedRenames(
        dictWorkflow, dictMarkersByStep, dictHashEntries)
    if not listRenames:
        return False
    return renameRepair.fbApplyUnfinishedRenames(
        ffilesForWorkflow(dictCtx, sContainerId, dictWorkflow),
        dictWorkflow, dictMarkersByStep, dictHashEntries,
        fsWorkflowLoadedFromPath(dictWorkflow), listRenames,
    )


def _fdictMarkersByStepIndex(listMarkers, listSteps):
    """Map ``[(dictStep, dictMarker)]`` onto live step indices.

    The shape is the one :func:`stateManager._flistFetchMarkers`
    produces: the step dict rides with its marker. The loader never set
    the key this poll once derived its marker namespace from, so the
    marker lane never ran and the mismatch between the two shapes was
    never reached.
    """
    dictByDirectory = {
        dictMarkedStep.get("sDirectory", ""): dictMarker
        for dictMarkedStep, dictMarker in listMarkers
    }
    dictResult = {}
    for iIndex, dictStep in enumerate(listSteps):
        sDirectory = dictStep.get("sDirectory", "")
        if sDirectory and sDirectory in dictByDirectory:
            dictResult[iIndex] = dictByDirectory[sDirectory]
    return dictResult


def _fnRunPollStaleUserCheck(
    dictCtx, sContainerId, dictWorkflow, dictModTimes, dictVars,
):
    """Reset ``sUser`` where an attested step's outputs outran its sign-off."""
    if _fbCheckStaleUserVerification(dictWorkflow, dictModTimes, dictVars):
        logger.info(
            "POLL stale-check reset sUser for container=%s", sContainerId,
        )
        _fnSaveFromThePoll(dictCtx, sContainerId, dictWorkflow)


def _fdictRunVerdictsByStep(dictMarkerVerdicts):
    """Project ``{iStep: {listDrifted, ..., dictRunVerdicts}}`` onto run verdicts."""
    return {
        iStep: dictVerdicts["dictRunVerdicts"]
        for iStep, dictVerdicts in dictMarkerVerdicts.items()
    }


def _fdictPathsByStepForVerdict(dictMarkerVerdicts, sVerdictKey):
    """Project ``{iStep: {sVerdictKey: [paths]}}`` onto ``{iStep: [paths]}``."""
    return {
        iStep: dictVerdicts[sVerdictKey]
        for iStep, dictVerdicts in dictMarkerVerdicts.items()
        if dictVerdicts[sVerdictKey]
    }


def _flistRunPollSideEffects(
    dictCtx, sContainerId, dictWorkflow, dictModTimes, dictVars,
    dictHashStaleByStep, bPipelineRunning=False,
    dictContentVouchedByStep=None, dictUpstreamEvidenceByEdge=None,
):
    """Invalidate on mtime and hash drift, log, reconcile; return invalidated.

    Runs AFTER the poll snapshot, whose hashes decide
    ``dictHashStaleByStep``, and in this order: ``fbReconcileUpstreamFlags``
    clears ``bUpstreamModified`` wherever mtimes say nothing is stale,
    including on downstream steps the invalidation has just flagged, so
    it must follow the invalidation or a persistent drift would be
    flagged by one poll and cleared by the next.

    Does NOT run the unseeded-randomness lint or read the test markers —
    both block on a docker exec round-trip, so the async caller runs
    them off the event loop (audit HIGH #14; the marker read froze the
    whole hub for ~5 s per poll on a 73-step project, 2026-10-05). The
    async caller persists any randomness-flag change.
    """
    listInvalidated = _fdictDetectAndInvalidate(
        dictCtx, sContainerId, dictWorkflow, dictModTimes, dictVars,
        dictHashStaleByStep=dictHashStaleByStep,
        bPipelineRunning=bPipelineRunning,
        dictContentVouchedByStep=dictContentVouchedByStep,
    )
    _fnLogInvalidations(sContainerId, listInvalidated)
    dictPathsByStep = fdictCollectOutputPathsByStep(dictWorkflow, dictVars)
    dictMaxMtimeByStep = _fdictComputeMaxMtimeByStep(
        dictPathsByStep, dictModTimes,
    )
    bAnyReconciled = (
        fbReconcileUpstreamFlags(
            dictWorkflow, dictMaxMtimeByStep, dictUpstreamEvidenceByEdge)
        | fbReconcileUserVerificationTimestamps(dictWorkflow)
        | fbDropContentVouchedModifications(
            dictWorkflow, dictContentVouchedByStep)
    )
    if bAnyReconciled:
        _fnSaveFromThePoll(dictCtx, sContainerId, dictWorkflow)
    return listInvalidated


def _fbReconcileUserVerificationByHash(
    dictCtx, sContainerId, dictWorkflow, filesPoll, sRepoRoot,
):
    """Run the content-hash pass over researcher attestations.

    Runs AFTER the poll snapshot rather than inside the side-effect
    block, because the mtime pass there has no hashes to consult. The
    ordering is deliberate: mtime marks a step stale first, and this
    pass restores it only when the bytes prove nothing changed.
    """
    if not sRepoRoot or filesPoll is None:
        return False
    from ..fileStatusManager import (
        fbReconcileUserVerificationByContentHash,
    )
    from vaibify.reproducibility.repoFiles import ffilesEnsureRepoFiles
    try:
        return fbReconcileUserVerificationByContentHash(
            dictWorkflow, ffilesEnsureRepoFiles(filesPoll), sRepoRoot,
        )
    except (OSError, ValueError) as errorCaught:  # noqa: BLE001 — poll survives
        logger.warning(
            "User-verification hash pass failed for %s: %s",
            sContainerId, errorCaught,
        )
        return False


def _fbLatchStaleAiDeclaration(dictWorkflow, filesPoll):
    """Make a stale AI Declaration sign-off sticky; True iff it changed.

    The evaluator is pure, so a change it sees and a later revert would
    otherwise read fresh again; latching here, and persisting, is what
    keeps the sign-off stale until the researcher signs off again.
    """
    from vaibify.reproducibility.declarationFreshness import (
        fbLatchStaleDeclaration,
    )
    from vaibify.reproducibility.levelGates import fdictDeclarationFreshness
    return fbLatchStaleDeclaration(
        dictWorkflow, fdictDeclarationFreshness(dictWorkflow, filesPoll),
    )


async def _fnMaintainAiProvenanceStamp(
    dictCtx, sContainerId, dictWorkflow, filesPoll,
):
    """Keep ``.vaibify/ai_provenance.json`` machine-written and current.

    The staleness check is exec-free (it reads this poll's snapshot);
    the rewrite — which costs container execs — runs only when the
    stamp is missing or drifted from the declaration, so a hand-edited
    stamp does not survive the next poll. Failures are logged, never
    raised: a broken stamp must not take down polling.
    """
    from vaibify.reproducibility.levelGates import (
        fbWorkflowAiDeclarationAttested,
    )
    from vaibify.reproducibility.aiProvenanceStamp import (
        fbStampMatchesDeclaration,
    )
    if not dictWorkflow.get("sProjectRepoPath"):
        return
    if not fbWorkflowAiDeclarationAttested(dictWorkflow, filesPoll):
        return
    dictStamp = _fdictReadStampFromSnapshot(filesPoll)
    if fbStampMatchesDeclaration(dictStamp, dictWorkflow, filesPoll):
        return
    try:
        await asyncio.to_thread(
            _fnRewriteAiProvenanceStamp, dictCtx, sContainerId,
            dictWorkflow,
        )
    except Exception as errorCaught:  # noqa: BLE001 — poll must survive
        logger.warning(
            "AI-provenance stamp rewrite failed for %s: %s",
            sContainerId, errorCaught,
        )


def _fdictReadStampFromSnapshot(filesPoll):
    """Parse the stamp from the poll snapshot; ``None`` when unreadable."""
    import json as jsonModule
    from vaibify.reproducibility.aiProvenanceStamp import (
        fsStampRelativePath,
    )
    from vaibify.reproducibility.repoFiles import ffilesEnsureRepoFiles
    filesRepo = ffilesEnsureRepoFiles(filesPoll)
    sRelPath = fsStampRelativePath()
    if not filesRepo.fbIsFile(sRelPath):
        return None
    try:
        dictStamp = jsonModule.loads(filesRepo.fsReadText(sRelPath))
    except (OSError, ValueError):
        return None
    return dictStamp if isinstance(dictStamp, dict) else None


async def _fnRunSupervisionWatchdog(
    dictCtx, sContainerId, dictWorkflow, dictModTimes, filesPoll,
    bPipelineRunning,
):
    """Flag repo changes with no recorded cause (Supervised mode).

    Exec-free check path: recent mtimes come from this poll's stat
    batch and the attribution events from the snapshot; the flag
    WRITE (rare) is the only container IO. A live pipeline run is
    itself a recorded channel, so its ticks are skipped. Flags are
    permanent — nothing here ever clears one.

    The whole judgment sits inside the try, not just the write. A
    malformed record in the container-writable events log used to
    raise out of the JUDGMENT and 500 the poll for that container —
    supervision is a side effect of a read path and must never be able
    to take the read path down.
    """
    from vaibify.gui import attributionLog
    if not attributionLog.fbSupervisionEnabled(dictWorkflow):
        return
    if bPipelineRunning:
        return
    try:
        tPriorJudgment = _ftCaptureJudgmentState(dictWorkflow)
        bDigestRatcheted = _fbRatchetSupervisedDigest(
            dictWorkflow, filesPoll,
        )
        listUnattributed = _flistUnattributedRecentPaths(
            dictWorkflow, dictModTimes, filesPoll,
        )
        bChainBroken = _fbEventChainNewlyBroken(dictWorkflow, filesPoll)
        if not listUnattributed and not bChainBroken:
            if bDigestRatcheted:
                _fnSaveFromThePoll(dictCtx, sContainerId, dictWorkflow)
            return
        try:
            await asyncio.to_thread(
                _fnAppendSupervisionFlags, dictCtx, sContainerId,
                dictWorkflow, listUnattributed, bChainBroken,
            )
        except Exception:
            _fnRestoreJudgmentState(dictWorkflow, tPriorJudgment)
            raise
        _fnSaveFromThePoll(dictCtx, sContainerId, dictWorkflow)
    except Exception as errorCaught:  # noqa: BLE001 — poll must survive
        logger.warning(
            "Supervision watchdog failed for %s: %s",
            sContainerId, errorCaught,
        )


_T_JUDGMENT_STATE_KEYS = ("fLastJudgedMtime", "bEventChainBroken")


def _ftCaptureJudgmentState(dictWorkflow):
    """Return the watermark and latch values as they stood before judging."""
    dictSupervision = dictWorkflow.setdefault(
        "dictAiProvenance", {},
    ).setdefault("dictSupervision", {})
    return tuple(
        dictSupervision.get(sKey) for sKey in _T_JUDGMENT_STATE_KEYS
    )


def _fnRestoreJudgmentState(dictWorkflow, tPriorJudgment):
    """Undo the judged-once advance after a flag write failed.

    A change counts as judged only once its flag is durable; restoring
    the watermark and the chain-broken latch lets the next tick judge
    the same change again instead of losing it.
    """
    dictSupervision = dictWorkflow["dictAiProvenance"]["dictSupervision"]
    for sKey, jsonPriorValue in zip(_T_JUDGMENT_STATE_KEYS, tPriorJudgment):
        if jsonPriorValue is None:
            dictSupervision.pop(sKey, None)
        else:
            dictSupervision[sKey] = jsonPriorValue


def _fbRatchetSupervisedDigest(dictWorkflow, filesPoll):
    """Keep the watched manifest digest current while the hub watches.

    Legitimate manifest changes under supervision advance the digest
    so a later reconnect compares against the last WATCHED state —
    only changes made while nobody watched can breach the interval.
    """
    from vaibify.reproducibility.l3Attestation import (
        fsCurrentManifestDigest,
    )
    sLiveDigest = fsCurrentManifestDigest(filesPoll)
    dictProvenance = dictWorkflow.setdefault("dictAiProvenance", {})
    dictSupervision = dictProvenance.setdefault("dictSupervision", {})
    if dictSupervision.get("sLastManifestDigest") == sLiveDigest:
        return False
    dictSupervision["sLastManifestDigest"] = sLiveDigest
    return True


def _flistUnattributedRecentPaths(dictWorkflow, dictModTimes, filesPoll):
    """Return recently-changed watched paths with no recorded cause.

    "Watched" is the declared-path set this poll already stats, not
    every file in the repository — an undeclared file the poll never
    looks at cannot be judged here. The watermark
    (``fLastJudgedMtime`` in the supervision block) guarantees each
    change is judged exactly once: attributed changes advance it
    silently, unattributed ones advance it AND flag. Vaibify-internal
    files (``.vaibify/``) are the backend's own writes and are
    excluded from the watch set.

    Each change is judged against ITS OWN mtime rather than against
    the moment of the poll. A tick delayed past the attribution window
    — a background tab whose timers Chrome throttles to about one a
    minute, a slow exec, the tick after a run clears — used to flag
    ordinary work whose explaining event was exactly as old as the
    change it explained.
    """
    from vaibify.gui import attributionLog
    from vaibify.reproducibility.repoFiles import ffilesEnsureRepoFiles
    dictSupervision = (
        (dictWorkflow.get("dictAiProvenance") or {})
        .get("dictSupervision") or {}
    )
    listRecent = _flistRecentWatchedChanges(dictModTimes, dictSupervision)
    if not listRecent:
        return []
    dictProvenance = dictWorkflow.setdefault("dictAiProvenance", {})
    dictProvenance["dictSupervision"] = dictSupervision
    listEvents = attributionLog.flistLoadAttributionEvents(
        ffilesEnsureRepoFiles(filesPoll),
    )
    return sorted(
        sAbsPath
        for fMtimeValue, sAbsPath in listRecent
        if not attributionLog.fbEventsAccountForChange(
            listEvents, fMtimeValue,
        )
    )


def _flistRecentWatchedChanges(dictModTimes, dictSupervision):
    """Return ``(mtime, path)`` for unjudged watched changes; advance state.

    Advances the judged-once watermark and records whether the
    container's filesystem clock runs ahead of the host clock the
    events are stamped with. Skew degrades attribution in both
    directions, so it is surfaced to the dashboard rather than left to
    quietly widen or narrow the window.
    """
    import time as timeModule
    from vaibify.gui.attributionLog import (
        F_ATTRIBUTION_MTIME_CUTOFF_SECONDS,
        F_ATTRIBUTION_WINDOW_SECONDS,
    )
    fWatermark = float(dictSupervision.get("fLastJudgedMtime") or 0.0)
    fNow = timeModule.time()
    fCutoff = fNow - F_ATTRIBUTION_MTIME_CUTOFF_SECONDS
    listRecent = []
    fMaxSeen = fWatermark
    fMaxObserved = 0.0
    for sAbsPath, fMtime in dictModTimes.items():
        try:
            fMtimeValue = float(fMtime)
        except (TypeError, ValueError):
            continue
        if "/.vaibify/" in sAbsPath:
            continue
        fMaxObserved = max(fMaxObserved, fMtimeValue)
        if fMtimeValue <= fWatermark or fMtimeValue < fCutoff:
            continue
        listRecent.append((fMtimeValue, sAbsPath))
        fMaxSeen = max(fMaxSeen, fMtimeValue)
    dictSupervision["bClockSkewSuspected"] = (
        fMaxObserved > fNow + F_ATTRIBUTION_WINDOW_SECONDS
    )
    if listRecent:
        dictSupervision["fLastJudgedMtime"] = fMaxSeen
    return listRecent


def _fbSnapshotHasRecentEvent(filesPoll, fChangeEpoch=None):
    """Judge one change against the snapshot-carried events log.

    A thin adapter over the single derivation of the attribution rule
    in :mod:`vaibify.gui.attributionLog`; the rule itself is never
    restated here.
    """
    from vaibify.gui import attributionLog
    from vaibify.reproducibility.repoFiles import ffilesEnsureRepoFiles
    return attributionLog.fbAnyEventWithinWindow(
        ffilesEnsureRepoFiles(filesPoll), fChangeEpoch=fChangeEpoch,
    )


def _fbEventChainNewlyBroken(dictWorkflow, filesPoll):
    """Return True on the tick the attribution event chain first breaks.

    Latched in the supervision block so a breach flags once rather
    than on every five-second tick. Clearing the latch by hand only
    produces a SECOND flag — the latch can make the record louder,
    never quieter.
    """
    from vaibify.gui import attributionLog
    from vaibify.reproducibility.repoFiles import ffilesEnsureRepoFiles
    bIntact = attributionLog.fbVerifyEventChain(
        attributionLog.flistLoadAttributionEvents(
            ffilesEnsureRepoFiles(filesPoll),
        ),
    )
    dictSupervision = dictWorkflow.setdefault(
        "dictAiProvenance", {},
    ).setdefault("dictSupervision", {})
    bWasBroken = dictSupervision.get("bEventChainBroken") is True
    dictSupervision["bEventChainBroken"] = not bIntact
    return not bIntact and not bWasBroken


def _fnAppendSupervisionFlags(
    dictCtx, sContainerId, dictWorkflow, listUnattributed, bChainBroken,
):
    """Append the permanent flags this tick discovered.

    A flag written before a later write in the same tick failed is
    remembered by kind and detail, so the retry writes it only once.
    """
    from vaibify.gui import attributionLog
    from ..routeContext import ffilesForWorkflow
    filesRepo = ffilesForWorkflow(dictCtx, sContainerId, dictWorkflow)
    dictSupervision = dictWorkflow.setdefault(
        "dictAiProvenance", {},
    ).setdefault("dictSupervision", {})
    listWritten = dictSupervision.setdefault("listFlagsWrittenForInterval", [])
    if bChainBroken:
        _fnAppendFlagOnce(
            filesRepo, listWritten, "attribution-log-tampered",
            "the recorded-event chain no longer verifies",
        )
        logger.warning(
            "SUPERVISION attribution event chain broken in %s",
            sContainerId,
        )
    if listUnattributed:
        sDetail = ", ".join(
            _flistRepoRelativePaths(dictWorkflow, listUnattributed),
        )
        _fnAppendFlagOnce(
            filesRepo, listWritten, "unattributed-modification", sDetail,
        )
        logger.warning(
            "SUPERVISION unattributed modification in %s: %s",
            sContainerId, sDetail,
        )
    dictSupervision.pop("listFlagsWrittenForInterval", None)
    dictSupervision["iUnattributedFlagCount"] = len(
        attributionLog.flistLoadFlags(filesRepo),
    )


def _fnAppendFlagOnce(filesRepo, listWritten, sFlagKind, sDetail):
    """Append one flag unless this interval already wrote it."""
    from vaibify.gui import attributionLog
    sFlagIdentity = sFlagKind + "|" + sDetail
    if sFlagIdentity in listWritten:
        return
    attributionLog.fdictAppendFlag(filesRepo, sFlagKind, sDetail)
    listWritten.append(sFlagIdentity)


def _flistRepoRelativePaths(dictWorkflow, listAbsolutePaths):
    """Return the first 20 flagged paths, relative to the project repo."""
    sRepoRoot = dictWorkflow.get("sProjectRepoPath", "")
    return [
        sPath[len(sRepoRoot):].lstrip("/") if sRepoRoot
        and sPath.startswith(sRepoRoot) else sPath
        for sPath in listAbsolutePaths[:20]
    ]


def _fnRewriteAiProvenanceStamp(dictCtx, sContainerId, dictWorkflow):
    """Capture live provenance facts and rewrite the stamp file."""
    from ..aiProvenanceCapture import fdictCaptureAiProvenanceStamp
    from ..routeContext import ffilesForWorkflow
    from vaibify.reproducibility.aiProvenanceStamp import (
        fnWriteAiProvenanceStamp,
    )
    filesRepo = ffilesForWorkflow(dictCtx, sContainerId, dictWorkflow)
    dictStamp = fdictCaptureAiProvenanceStamp(
        dictWorkflow, filesRepo, sContainerId, dictCtx["docker"],
    )
    fnWriteAiProvenanceStamp(filesRepo, dictStamp)
    logger.info(
        "AI-provenance stamp rewritten for container=%s", sContainerId,
    )


def _fdictComputeAllPerStepMtimes(
    dictWorkflow, dictModTimes, dictVars, dictMarkerPathsByStep,
):
    """Compute every per-step mtime grouping consumed by the wire response."""
    dictPathsByStep = fdictCollectOutputPathsByStep(dictWorkflow, dictVars)
    return {
        "dictMaxMtimeByStep": _fdictComputeMaxMtimeByStep(
            dictPathsByStep, dictModTimes,
        ),
        "dictMaxPlotMtimeByStep": _fdictComputeMaxPlotMtimeByStep(
            dictWorkflow, dictModTimes, dictVars,
        ),
        "dictMaxDataMtimeByStep": _fdictComputeMaxDataMtimeByStep(
            dictWorkflow, dictModTimes, dictVars,
        ),
        "dictMaxInputMtimeByStep": _fdictComputeMaxInputMtimeByStep(
            dictWorkflow, dictModTimes, dictVars,
        ),
        "dictMarkerMtimeByStep": _fdictComputeMarkerMtimeByStep(
            dictMarkerPathsByStep, dictModTimes,
        ),
        "dictTestSourceMtimeByStep":
            _fdictComputeMaxTestSourceMtimeByStep(
                dictWorkflow, dictModTimes, dictVars,
            ),
        "dictTestCategoryMtimes": _fdictComputeTestCategoryMtimes(
            dictWorkflow, dictModTimes, dictVars,
        ),
    }




def _fdictManifestShaCache(dictCtx, sContainerId, sRepoRoot):
    """Return the project's in-memory mtime->sha output cache.

    One per PROJECT, not per container: a container hosts several, and
    a single cache hydrated from the first project opened was persisted
    into every project opened after it, carrying one project's hashes
    into another's cache file, where a same-named output with the same
    mtime second would reuse the other project's hash.

    Every entry is revalidated against the container mtime fetched
    this same poll before it is reused, so a stale entry can never
    outlive its file. The cache is hydrated from the container-side
    ``.vaibify/container_mtime_cache.json`` on first access so a
    server restart pays at most a single batch rehash for files whose
    mtime changed while the host was down, rather than rehashing
    every multi-GB output from scratch.
    """
    dictByProject = dictCtx.setdefault("dictManifestShaCache", {}).setdefault(
        sContainerId, {},
    )
    if sRepoRoot not in dictByProject:
        dictByProject[sRepoRoot] = _fdictHydrateShaCacheFromContainer(
            dictCtx, sContainerId, sRepoRoot,
        )
    return dictByProject[sRepoRoot]


def _fdictHydrateShaCacheFromContainer(dictCtx, sContainerId, sRepoRoot):
    """Load the persisted container-side cache on first access; {} on miss."""
    if not sRepoRoot:
        return {}
    from .. import mtimeCache
    try:
        return mtimeCache.fdictLoadContainerCache(
            dictCtx["docker"], sContainerId, sRepoRoot,
        )
    except Exception:
        logger.info(
            "container sha cache hydrate failed for %s", sContainerId,
        )
        return {}


def _flistAllOutputRepoPaths(dictWorkflow, sRepoRoot):
    """Return deduplicated repo-relative declared outputs across steps.

    The files each sign-off covers (the declared plots, or a plot-less
    step's data outputs) are also sampled as ``fsStepFileRepoRelative``
    resolves them, with the workflow's variables filled: the sign-off
    content pass judges each file by that key, and a file the snapshot
    never hashed would read as unreadable and void the sign-off.
    """
    from ..fileStatusManager import (
        _flistStepOutputsRepoRelative, flistStepSignedOffFilesRepoRelative,
    )
    setPaths = set()
    for dictStep in dictWorkflow.get("listSteps", []) or []:
        setPaths.update(
            _flistStepOutputsRepoRelative(dictStep, sRepoRoot),
        )
        setPaths.update(
            flistStepSignedOffFilesRepoRelative(dictWorkflow, dictStep))
    return sorted(sPath for sPath in setPaths if sPath)


def _fdictCachedEntriesForSnapshot(dictShaCache):
    """Return the cache entries the snapshot may trust, keyed by path.

    An entry is offered only when it carries the four-integer stat key
    it was hashed under and BOTH digests (the SHA-256 and the git blob
    digest a test marker records). The program re-stats every path
    itself and hashes anything whose key moved, so what is offered is a
    claim to be checked, never an answer: an entry from before the key
    existed (whole-second mtime only), or before the blob digest did, is
    simply never offered, and its file is hashed once more.
    """
    dictOffered = {}
    for sRelPath, dictEntry in dictShaCache.items():
        if not isinstance(dictEntry, dict):
            continue
        listKey = dictEntry.get("listStatKey")
        if (
            dictEntry.get("sSha256") and dictEntry.get("sBlobSha")
            and isinstance(listKey, list) and len(listKey) == 4
            and all(
                isinstance(iPart, int) and not isinstance(iPart, bool)
                for iPart in listKey
            )
        ):
            dictOffered[sRelPath] = dictEntry
    return dictOffered


I_RACY_CLEAN_WINDOW_NS = 1_000_000_000


def _fbHashWasTakenAfterTheFileSettled(dictEntry, listKey):
    """Return True iff the digest was taken a whole second after the last change.

    The racy-clean rule (J. C. Hamano, git ``Documentation/technical/
    racy-git.txt``): a stat key cannot see a same-size in-place rewrite
    that lands in the clock tick the cached hash was taken in, because
    no timestamp has advanced yet. Caching only a digest taken at least
    one second after the newer of the file's mtime and ctime means any
    later write must move a timestamp, so the key can tell. The hash
    time is the CONTAINER's clock (``iHashedAtNs``); an entry without
    one cannot be judged and is not settled.
    """
    iHashedAtNs = dictEntry.get("iHashedAtNs")
    if not isinstance(iHashedAtNs, int):
        return False
    return iHashedAtNs - max(listKey[0], listKey[1]) >= I_RACY_CLEAN_WINDOW_NS


def _fbUpdateShaCache(dictShaCache, filesPoll):
    """Record every freshly hashed, settled, steady file in the cache.

    Returns True iff any cache entry was added or refreshed; the
    caller uses the flag to decide whether the container-side
    persistence layer needs a fresh write. A torn read (a file that
    changed while it was hashed) and an unhashable path are never
    cached, neither is an entry that lacks either digest, and neither
    is a digest taken within a second of the file's last change
    (``_fbHashWasTakenAfterTheFileSettled``): such a digest is still
    USED for the poll that took it, only not remembered.

    What stays undetectable, by design: a change that keeps all four
    key fields equal, which needs the system clock set back or a write
    to the raw block device; and a filesystem whose timestamps are
    coarser than one second, on which the one-second window is not
    enough.
    """
    bAnyChange = False
    for sRelPath, dictEntry in filesPoll.fdictAllHashEntries().items():
        sSha256 = dictEntry.get("sSha256")
        sBlobSha = dictEntry.get("sBlobSha")
        listKey = dictEntry.get("listStatKey")
        if (
            not sSha256 or not sBlobSha or not listKey
            or dictEntry.get("bTornRead")
            or dictEntry.get("sSymlinkSegment")
            or dictEntry.get("bEscapesRoot")
            or not _fbHashWasTakenAfterTheFileSettled(dictEntry, listKey)
        ):
            continue
        dictNew = {
            "listStatKey": list(listKey), "sSha256": sSha256,
            "sBlobSha": sBlobSha,
        }
        if dictShaCache.get(sRelPath) != dictNew:
            bAnyChange = True
            dictShaCache[sRelPath] = dictNew
    return bAnyChange


def _fnPersistShaCacheToContainer(
    dictCtx, sContainerId, sProjectRepoPath, dictShaCache,
):
    """Save the sha cache into the container; best-effort, never raises."""
    if not sProjectRepoPath:
        return
    from .. import mtimeCache
    try:
        mtimeCache.fnSaveContainerCache(
            dictCtx["docker"], sContainerId,
            sProjectRepoPath, dictShaCache,
        )
    except Exception:
        logger.info(
            "container sha cache persist failed for %s", sContainerId,
        )


def _flistPollHashRelPaths(
    dictWorkflow, sRepoRoot, sWorkflowPath, dictMarkersByStep=None,
):
    """Return the paths the poll hashes beside the manifest's own entries.

    The declared outputs; the workflow file itself, because a
    reproduction record binds the workflow it ran and the label
    compares it with the file as it is now; every path a test marker
    recorded a digest for, declared or not, so a marker's claim is
    always judged against what the container hashed; and, while an AI
    Declaration sign-off is live, every file it covers, so its
    freshness is read from this snapshot rather than from a second
    exec.
    """
    from vaibify.reproducibility.reproductionLabel import (
        fsRelativeWorkflowPath,
    )
    from vaibify.reproducibility.declarationFreshness import (
        flistPathsToHashForFreshness,
    )
    from .. import hashStaleness
    listPaths = _flistAllOutputRepoPaths(dictWorkflow, sRepoRoot)
    listPaths.extend(flistPathsToHashForFreshness(dictWorkflow))
    sWorkflowRelative = fsRelativeWorkflowPath(sWorkflowPath, sRepoRoot)
    if sWorkflowRelative:
        listPaths.append(sWorkflowRelative)
    listPaths.extend(hashStaleness.flistMarkerHashedPaths(dictMarkersByStep))
    return listPaths


def _ffilesFetchPollSnapshot(
    dictCtx, sContainerId, dictWorkflow, dictModTimes,
    sWorkflowPath="", dictMarkersByStep=None,
):
    """Fetch the one-exec container snapshot every poll gate reads.

    Returns the raw repo path string (host dual-accept; a misnaming tracked in
    LIST_REVIEW_TRACKED_MISNAMINGS) when there is no project repo or the
    context predates the ``files`` callable, so legacy callers and tests keep
    host-clone semantics. The manifest body is no longer carried inline on
    every poll; it is fetched once per manifest sha by the lazy cache below.
    """
    from vaibify.reproducibility.levelGates import (
        _flistAllStepScriptPaths, flistWorkflowBinaryPaths,
    )
    from vaibify.reproducibility.repoFiles import SnapshotRepoFiles
    sRepoRoot = dictWorkflow.get("sProjectRepoPath", "")
    if not sRepoRoot or dictCtx.get("files") is None:
        return sRepoRoot
    dictShaCache = _fdictManifestShaCache(dictCtx, sContainerId, sRepoRoot)
    try:
        filesPoll = SnapshotRepoFiles.ffilesFetch(
            dictCtx["docker"], sContainerId, sRepoRoot,
            listScriptRelPaths=_flistAllStepScriptPaths(dictWorkflow),
            listHashRelPaths=_flistPollHashRelPaths(
                dictWorkflow, sRepoRoot, sWorkflowPath, dictMarkersByStep,
            ),
            listAbsHashPaths=flistWorkflowBinaryPaths(dictWorkflow),
            dictCachedEntries=_fdictCachedEntriesForSnapshot(dictShaCache),
            bHashManifestEntries=True, bReadReproductions=True,
        )
    except (OSError, ValueError) as errorSnapshot:
        # ONE conservative tick, said out loud. The fetch raises so
        # each caller owns its degradation; the poll's is "not
        # verified until the next tick", never a fabricated answer.
        # A ValueError is the over-budget refusal: more marker paths
        # make it likelier, and the verdicts then read unknown.
        logger.warning(
            "Poll snapshot failed for %s (%s); this tick reads "
            "conservative and the next poll asks again",
            sContainerId, errorSnapshot,
        )
        from vaibify.reproducibility.repoFiles import (
            ffilesConservativeSnapshot,
        )
        return ffilesConservativeSnapshot(sRepoRoot)
    if _fbUpdateShaCache(dictShaCache, filesPoll):
        _fnPersistShaCacheToContainer(
            dictCtx, sContainerId, sRepoRoot, dictShaCache,
        )
    routeContext.fnHydrateManifestText(
        dictCtx, sContainerId, sRepoRoot, filesPoll,
    )
    return filesPoll


def _fdictBuildPollResponseRest(
    dictWorkflow, dictModTimes, dictVars, dictReload,
    sWorkflowPath, listInvalidated, sRepoRoot, filesPoll=None,
    bHostProject=False, *, bVerificationRunning, sRunningRecordKind,
    dictImageCurrency, dictImageArchive, dictUnknownFreshnessByStep,
    dictContentVouchedByStep, dictLastNoVerdict=None,
    dictLockSatisfaction=None,
):
    """Return every poll-response key except ``dictModTimes``.

    The outer ``_fdictFetchOutputStatus`` owns the ``dictModTimes``
    normalization so the wire-format invariant has a single
    inspect-this-function home. Helpers here operate on the
    absolute-keyed mtimes dict. ``filesPoll`` is the per-poll container
    snapshot (one docker exec, fetched by the caller); every level
    gate and the manifest short-circuit read it so the dashboard
    reflects container truth. ``sRepoRoot`` remains for path math.

    ``bVerificationRunning`` is keyword-only with NO default. It is
    computed three hops up, where the container id lives, and a
    defaulted parameter dropped at any hop is indistinguishable from
    one that arrived False -- the attestation row silently never
    pulses, and every function in the chain still reads correctly.
    Requiring it makes a dropped hop a TypeError instead.
    ``dictImageCurrency`` and ``dictImageArchive`` travel the same way
    and for the same reason, and so do ``sRunningRecordKind`` and
    ``dictUnknownFreshnessByStep``
    (``{iStepIndex: [paths]}``): a dropped hop would read as "every
    marker's freshness was checked", which is the claim it denies.
    ``dictContentVouchedByStep`` (``{iStepIndex: set of paths}`` whose
    bytes a recorded digest vouches for) is keyword-only for the same
    reason: dropped, every touched file would read as stale again.
    """
    if filesPoll is None:
        filesPoll = sRepoRoot
    dictMtimes, dictScriptStatus = _ftComputePollScriptContext(
        dictWorkflow, dictModTimes, dictVars, sWorkflowPath,
        sRepoRoot, filesPoll, dictContentVouchedByStep,
    )
    dictGates = _fdictComputePollLevelGates(
        dictWorkflow, dictMtimes, dictScriptStatus, filesPoll,
        bHostProject, dictUnknownFreshnessByStep,
    )
    dictResponse = _fdictAssemblePollResponse(
        dictWorkflow, dictModTimes, dictReload, listInvalidated,
        dictMtimes, dictScriptStatus, dictGates, filesPoll,
        dictUnknownFreshnessByStep=dictUnknownFreshnessByStep,
        bVerificationRunning=bVerificationRunning,
        sRunningRecordKind=sRunningRecordKind,
        dictImageCurrency=dictImageCurrency,
        dictImageArchive=dictImageArchive,
        dictLastNoVerdict=dictLastNoVerdict,
        dictLockSatisfaction=dictLockSatisfaction,
    )
    dictResponse["dictReproductionLabel"] = fdictBuildReproductionLabel(
        filesPoll, dictWorkflow,
        fsRelativeWorkflowPath(sWorkflowPath, sRepoRoot), dictLastNoVerdict,
    )
    return dictResponse


def _ftComputePollScriptContext(
    dictWorkflow, dictModTimes, dictVars, sWorkflowPath,
    sRepoRoot, filesPoll, dictContentVouchedByStep=None,
):
    """Compute the per-step mtimes and script status for one poll."""
    dictMarkerPathsByStep = fdictHandleCollectMarkerPathsByStep(
        dictWorkflow, sRepoRoot, sWorkflowPath,
    )
    dictMtimes = _fdictComputeAllPerStepMtimes(
        dictWorkflow, dictModTimes, dictVars, dictMarkerPathsByStep,
    )
    dictScriptStatus = _fdictBuildScriptStatus(
        dictWorkflow, dictModTimes, dictVars,
        dictMarkerMtimeByStep=dictMtimes["dictMarkerMtimeByStep"],
        filesRepo=filesPoll,
        dictContentVouchedByStep=dictContentVouchedByStep,
    )
    return dictMtimes, dictScriptStatus


def _fdictComputePollLevelGates(
    dictWorkflow, dictMtimes, dictScriptStatus, filesPoll,
    bHostProject, dictUnknownFreshnessByStep,
):
    """Evaluate the PROOF level and the three blocker lists for one poll."""
    from vaibify.reproducibility.levelGates import (
        fiProofLevel, flistLevel1Blockers, flistLevel2Blockers,
        flistLevel3Blockers,
    )
    dictWorkflow["iProofLevel"] = fiProofLevel(
        dictWorkflow, filesPoll, dictScriptStatus,
        bHostProject=bHostProject,
        dictUnknownFreshnessByStep=dictUnknownFreshnessByStep,
    )
    return {
        "listBlockers": flistLevel1Blockers(
            dictWorkflow, dictMtimes["dictMaxMtimeByStep"], filesPoll,
            dictScriptStatus, dictUnknownFreshnessByStep,
        ),
        "listLevel2Blockers": flistLevel2Blockers(
            dictWorkflow, filesPoll,
        ),
        "listLevel3Blockers": flistLevel3Blockers(
            dictWorkflow, filesPoll, bHostProject,
        ),
    }


def _fdictAssemblePollResponse(
    dictWorkflow, dictModTimes, dictReload, listInvalidated,
    dictMtimes, dictScriptStatus, dictGates, filesPoll,
    *, bVerificationRunning, sRunningRecordKind, dictImageCurrency,
    dictImageArchive, dictUnknownFreshnessByStep, dictLastNoVerdict=None,
    dictLockSatisfaction=None,
):
    """Assemble the poll wire payload from the computed pieces.

    ``bVerificationRunning``, ``sRunningRecordKind`` and
    ``dictUnknownFreshnessByStep`` are
    keyword-only with no default, for the reason given in
    ``_fdictBuildPollResponseRest``.
    """
    from vaibify.reproducibility import levelGates as levelGatesModule
    from vaibify.reproducibility.levelGates import fdictBinaryStaleByStep
    from .. import workflowManager
    dictBinaryStaleByStep = fdictBinaryStaleByStep(
        dictWorkflow, dictModTimes, dictMtimes["dictMaxMtimeByStep"],
    )
    dictLevelPayload = _fdictBuildLevelStatePayload(
        dictWorkflow, dictGates["listBlockers"],
        dictGates["listLevel2Blockers"], dictGates["listLevel3Blockers"],
        dictMtimes["dictMaxMtimeByStep"], dictBinaryStaleByStep,
        dictUnknownFreshnessByStep,
    )
    return {
        **dictLevelPayload,
        **_fdictBuildBlockerWireKeys(dictGates),
        **dictMtimes,
        "dictWorkflowEnvelopeDetail": _fdictBuildWorkflowEnvelopeDetail(
            dictWorkflow, filesPoll,
            bVerificationRunning=bVerificationRunning,
            sRunningRecordKind=sRunningRecordKind,
            dictImageCurrency=dictImageCurrency,
            dictImageArchive=dictImageArchive,
            dictLastNoVerdict=dictLastNoVerdict,
            dictLockSatisfaction=dictLockSatisfaction,
        ),
        "iProofLevel": dictWorkflow["iProofLevel"],
        # The AI Declaration sign-off's freshness, from the one
        # evaluator the Level 2 gate calls; the step renders this
        # verdict and its sentence, never a derivation of its own.
        "dictAiDeclarationFreshness": (
            levelGatesModule.fdictDeclarationFreshnessForDisplay(
                dictWorkflow, filesPoll)
        ),
        "dictInvalidatedSteps": listInvalidated,
        "dictScriptStatus": dictScriptStatus,
        "sWorkflowFingerprint": (
            workflowManager.fsComputeWorkflowFingerprint(dictWorkflow)
        ),
        # The EXACT-SOURCE fingerprint (sha256 of the file's bytes) is
        # the dispatch freshness authority; the canonical one above
        # serves the edit CAS. Never conflated — they differ for any
        # hand-edited or migrated project.
        "sExactSourceFingerprint": dictWorkflow.get(
            "_sSourceFingerprint", "",
        ),
        **_fdictBuildReloadWireKeys(dictReload),
    }


def _fdictBuildBlockerWireKeys(dictGates):
    """Build the blocker-list and unique-step-count wire keys."""
    return {
        "listBlockers": dictGates["listBlockers"],
        "iL1BlockerCount": _fiCountUniqueBlockingSteps(
            dictGates["listBlockers"],
        ),
        "listLevel2Blockers": dictGates["listLevel2Blockers"],
        "iL2BlockerCount": _fiCountUniqueBlockingSteps(
            dictGates["listLevel2Blockers"],
        ),
        "listLevel3Blockers": dictGates["listLevel3Blockers"],
        "iL3BlockerCount": _fiCountUniqueBlockingSteps(
            dictGates["listLevel3Blockers"],
        ),
    }


def _fdictBuildReloadWireKeys(dictReload):
    """Build the workflow-reload wire keys of the poll payload."""
    return {
        "bWorkflowReloaded": dictReload["bReplaced"],
        "sWorkflowReloadError": dictReload["sError"],
        "dictWorkflow": _fdictBuildReloadedWorkflowShape(dictReload),
    }


_S_LEVEL_RATCHET_FLAG_KEY = "_bLevelHighWaterChanged"


def _ftComputeLevelStates(
    dictWorkflow, listBlockers, listLevel2Blockers, listLevel3Blockers,
    dictMaxMtimeByStep=None, dictUnknownFreshnessByStep=None,
):
    """Project blocker lists into per-step and workflow-scope states."""
    from vaibify.reproducibility.levelGates import (
        fdictComputeStepLevelStates,
        fdictComputeWorkflowScopeLevelStates,
    )
    dictStepStates = fdictComputeStepLevelStates(
        dictWorkflow, listBlockers, listLevel2Blockers,
        listLevel3Blockers, dictMaxMtimeByStep,
        dictUnknownFreshnessByStep,
    )
    dictScopeStates = fdictComputeWorkflowScopeLevelStates(
        dictWorkflow, listLevel2Blockers, listLevel3Blockers,
    )
    return dictStepStates, dictScopeStates


def _fdictKeyStatesByStepString(dictStepStates):
    """Re-key per-step level states by step-index string for the wire."""
    return {
        str(iIndex): dictStates
        for iIndex, dictStates in dictStepStates.items()
    }


def _fdictProjectStepLevelHighWater(dictWorkflow):
    """Project each step's high-water stamps, keyed by step-index string.

    Sourced from the merged step dicts so the frontend reads
    regression memory straight off the poll payload — a step whose
    levels regressed keeps its first-attainment timestamps here.
    """
    dictResult = {}
    listSteps = dictWorkflow.get("listSteps", []) or []
    for iIndex, dictStep in enumerate(listSteps):
        if isinstance(dictStep, dict):
            dictResult[str(iIndex)] = dict(
                dictStep.get("dictLevelHighWater") or {},
            )
    return dictResult


def _fdictBuildLevelStatePayload(
    dictWorkflow, listBlockers, listLevel2Blockers, listLevel3Blockers,
    dictMaxMtimeByStep=None, dictBinaryStaleByStep=None,
    dictUnknownFreshnessByStep=None,
):
    """Build the level-state wire keys plus the private ratchet flag.

    ``dictStepLevels`` / ``dictWorkflowScopeLevels`` carry the
    independent-level cell dicts (``{"sState", "iSatisfied",
    "iTotal", "bRegression"}`` per level — see
    ``levelGates.fdictComputeStepLevelStates``);
    ``dictStepLevelWarnings`` carries the consolidated per-step
    regression-column warning (``{"iLowestNonAttainedLevel",
    "iWarningLevel", "sWarningSeverity", "sWarningHint"}``). The
    ratchet runs here so a freshly attained level appears in the
    same poll payload that attained it; only ``attained`` cells
    stamp. The private flag key is popped by
    ``_fnSaveIfLevelHighWaterChanged`` before the response is
    returned — it must never reach the wire.
    """
    from .. import stateManager
    dictStepStates, dictScopeStates = _ftComputeLevelStates(
        dictWorkflow, listBlockers, listLevel2Blockers,
        listLevel3Blockers, dictMaxMtimeByStep,
        dictUnknownFreshnessByStep,
    )
    bChanged = stateManager.fbRatchetLevelHighWater(
        dictWorkflow, dictStepStates, dictScopeStates,
    )
    dictPayload = _fdictBuildLevelStateWireKeys(
        dictWorkflow, dictStepStates, dictScopeStates, listBlockers,
        dictBinaryStaleByStep,
    )
    dictPayload[_S_LEVEL_RATCHET_FLAG_KEY] = bChanged
    return dictPayload


def _fdictBuildLevelStateWireKeys(
    dictWorkflow, dictStepStates, dictScopeStates, listBlockers,
    dictBinaryStaleByStep=None,
):
    """Build the public level-state keys of the poll payload.

    Runs after the ratchet so freshly stamped high-water marks are
    already on the workflow when the projection reads them.
    """
    from vaibify.reproducibility.levelGates import (
        fdictComputeStepLevelWarnings,
    )
    dictStepWarnings = fdictComputeStepLevelWarnings(
        dictWorkflow, dictStepStates, listBlockers,
        dictBinaryStaleByStep,
    )
    return {
        "dictStepLevels": _fdictKeyStatesByStepString(dictStepStates),
        "dictStepLevelWarnings":
            _fdictKeyStatesByStepString(dictStepWarnings),
        "dictStepLevelHighWater":
            _fdictProjectStepLevelHighWater(dictWorkflow),
        "dictWorkflowScopeLevels": dictScopeStates,
        "dictWorkflowLevelHighWater": dict(
            dictWorkflow.get("dictWorkflowLevelHighWater") or {},
        ),
    }


def _fnSaveIfLevelHighWaterChanged(
    dictCtx, sContainerId, dictWorkflow, dictRest,
):
    """Pop the private ratchet flag and persist at most one save.

    Mirrors the ``bAnyReconciled`` conditional-save precedent in
    ``_flistRunPollSideEffects``: a level transition stamps new
    high-water timestamps onto the workflow, which must be saved
    exactly once; steady-state polls save nothing.
    """
    if dictRest.pop(_S_LEVEL_RATCHET_FLAG_KEY, False):
        _fnSaveFromThePoll(dictCtx, sContainerId, dictWorkflow)


_T_ENVELOPE_SYNC_SERVICES = ("github", "zenodo", "overleaf", "arxiv")


def _fdictSummarizeAttestation(filesRepo, dictWorkflow):
    """Return the wire summary of the last attestation, or ``None``.

    Reads the same snapshot ``fbL3AttestationCurrent`` already reads,
    so this adds no container work to the poll. The failure record is
    passed through verbatim rather than pre-formatted: the row decides
    how to say it, and a second phrasing here would be a second
    authority on what the attestation means.
    """
    from ...reproducibility.l3Attestation import (
        fbAttestationIsHistorical,
        fdictReadAttestation,
        fsDescribeProfileMismatch,
    )
    dictAttestation = fdictReadAttestation(filesRepo)
    if not dictAttestation:
        return None
    return {
        # Why a passed record no longer counts when the reason is the
        # execution profile, in the server's words: the row's default
        # "the envelope has changed since" would be false here (F8).
        "sProfileId": dictAttestation.get("sProfileId"),
        "sProfileMismatch": fsDescribeProfileMismatch(
            dictAttestation, dictWorkflow),
        # The assessed rerun's verdict, worded by the policy that graded
        # it and always shipped with its tally. A historical record --
        # the byte-only verifier's, or one graded under a policy that is
        # no longer current -- says so, and is never shown as current.
        "sVerdict": dictAttestation.get("sVerdict"),
        "sVerdictRendered": dictAttestation.get("sVerdictRendered"),
        "sTallyRendered": (
            dictAttestation.get("dictAssessmentReport") or {}).get(
                "sTallyRendered"),
        "dictTally": dictAttestation.get("dictTally"),
        "sComparisonPolicy": dictAttestation.get("sComparisonPolicy"),
        "bHistorical": fbAttestationIsHistorical(dictAttestation),
        "sStatus": dictAttestation.get("sStatus") or "",
        "sAttestedAtUtc": dictAttestation.get("sAttestedAtUtc") or "",
        "iOutputHashesMatched": dictAttestation.get(
            "iOutputHashesMatched") or 0,
        "iOutputHashesTotal": dictAttestation.get(
            "iOutputHashesTotal") or 0,
        "iPinnedInputsUnchanged": dictAttestation.get(
            "iPinnedInputsUnchanged"),
        "iPinnedInputsTotal": dictAttestation.get("iPinnedInputsTotal"),
        "listCarriedPaths": dictAttestation.get("listCarriedPaths"),
        "listDivergedHashes": dictAttestation.get(
            "listDivergedHashes") or [],
        "dictRerunFailure": dictAttestation.get("dictRerunFailure"),
    }


def _fdictBuildWorkflowEnvelopeDetail(
    dictWorkflow, filesPoll, bVerificationRunning=False,
    dictImageCurrency=None, *, dictImageArchive,
    dictLastNoVerdict=None, dictLockSatisfaction=None,
    sRunningRecordKind="",
):
    """Assemble the expandable Workflow-row envelope payload.

    Built entirely from sources this poll already fetched (the one-exec
    container snapshot plus the workflow dict) — NO additional container execs.
    Wire shape (partial; scriptWorkflowRequirements.js reads the full dict)::

        {"listBinaries": [...per-binary capture status...],
         "dictArtifacts": {sName: {"bPresent", "bSatisfied"}}
             (empty dict when there is no project repo),
         "dictNextOrderedStep": {"sRowKey", "sReason",
             "listBlockedRowKeys"} or None,
         "dictBlockedRows": {sRowKey: sReason} for every endgame
             row premature right now (empty below Level 2),
         "dictDeterminism": declared dict or None,
         "dictRemoteSyncs": {sService: dictSummary or None},
         "bAiDeclarationAttested": bool,
         "bRebuildAttestationCurrent": bool,
         "bRebuildAttestationRunning": bool,
         "sRunningRecordKind": "attestation" | "reproduction" | "",
         "dictRebuildAttestation": last attestation summary or None,
         "bOverleafBound": bool,
         "bArxivConfigured": bool,
         "dictAiProvenance": declared block or None,
         "bAiModelsDeclared": bool,
         "bPersonalLayerDeclared": bool,
         "bProjectContextFileExists": bool,
         "bRepoRootAgentsFileDetected": bool,
         "sReplayAxisState": "untracked|declared|recorded|supervised",
         "listAiModelDeclarationIssues": [str],
         "dictPromptRecord": {"bEnabled", "bFirstCaptureReviewed",
             "iSessionCount", "iRedactionTotal", "bGapPresent",
             "bChainIntact", "iSessionsOutsideProject"},
         "dictSupervision": {"bEnabled", "iFlagCount",
             "bFlagChainIntact", "listFlags", "bClean"}}

    The booleans let the Project-block requirement rows render
    AI-declaration, rebuild-attestation, Overleaf-applicability,
    arXiv-tracking, and Replay-axis status from this same payload;
    all are exec-free (the context-file existence check reads the
    already-fetched snapshot).
    """
    from vaibify.reproducibility.repoFiles import (
        ffilesEnsureRepoFiles, fsRepoRootOf,
    )
    from vaibify.reproducibility import (
        determinismGate, levelGates, levelOrdering, publicationScope,
        replayGate, syncBookkeeping, proofReceipt,
    )  # noqa: F401 -- syncBookkeeping answers the cross-instance question
    from vaibify.reproducibility.l3Attestation import (
        fbL3AttestationCurrent,
    )
    filesRepo = ffilesEnsureRepoFiles(filesPoll)
    bHasRepo = bool(fsRepoRootOf(filesRepo))
    dictOrderedEndgame = (
        levelOrdering.fdictDescribeOrderedEndgame(
            dictWorkflow, filesRepo, dictLockSatisfaction,
            dictImageCurrency,
        ) if bHasRepo
        else {"dictNextStep": None, "dictBlockedRows": {}}
    )
    if not bHasRepo and (dictWorkflow or {}).get("sProjectRepoPath"):
        # The workflow HAS a project repo but this poll's snapshot
        # failed to resolve it (docker-exec contention). Shipping an
        # empty envelope here would overwrite good client state with
        # "no binaries / no artifacts" — unknown is not empty. Omit
        # the payload; the client keeps its previous state.
        return None
    return {
        "listBinaries": _flistEnvelopeBinaries(
            dictWorkflow, filesRepo, bHasRepo,
        ),
        "dictArtifacts": (
            _fdictEnvelopeArtifacts(
                dictWorkflow, filesRepo, dictLockSatisfaction,
                dictImageCurrency,
            ) if bHasRepo else {}
        ),
        # WHY the last verification established nothing. It was
        # recorded all along and rendered only on the PROOF tab, so a
        # researcher working in the Project block watched the marker
        # pulse, stop, and say nothing -- twice, before they asked
        # (researcher-reported, 2026-09-15). The Attestation row is
        # where the arrow points and where the button lives, so the
        # explanation belongs beside them.
        "dictLastNoVerdict": dictLastNoVerdict if bHasRepo else None,
        # Whether the pinned image satisfies requirements.lock,
        # from the last time a surface that MAY exec asked. Absent
        # is unknown and renders as it always has.
        "dictLockSatisfaction": (
            dictLockSatisfaction if bHasRepo else None
        ),
        # The one blocked requirement that must be fixed BEFORE the
        # others, or None when order does not matter -- which is the
        # usual answer and is information, not a gap. Computed on this
        # side so the dashboard renders a verdict it never re-derives;
        # a mirrored ordering in JavaScript would be a second
        # authority on a question that has one.
        "dictNextOrderedStep": dictOrderedEndgame["dictNextStep"],
        # Every endgame row that is premature RIGHT NOW, with the
        # edge's reason -- the arrow's superset. The arrow goes
        # silent without a unique root; a row downstream of an
        # unsatisfied prerequisite is premature regardless, and the
        # circle-slash on its buttons must not vanish with the arrow.
        "dictBlockedRows": dictOrderedEndgame["dictBlockedRows"],
        # THREE-state: True (envelope pins the image this container is
        # running), False (it pins a different one -- a rebuild without
        # a snapshot regeneration, so verifications grade an image the
        # researcher is no longer using), None (nothing determined; no
        # surface may warn from it). Computed where the container id
        # lives and threaded keyword-only, like bVerificationRunning.
        "dictImageCurrency": dictImageCurrency or {
            "bPinnedImageIsLive": None,
            "sPinnedImageDigest": "",
            "sLiveImageDigest": "",
        },
        # The environment archive, as a STATE rather than a boolean.
        # Seven of them, because "not deposited", "the deposit covers
        # another platform", "Zenodo could not be reached" and
        # "declined, and the image is gone" are different situations a
        # researcher acts on differently -- and two of them must never
        # render as the same colour as a divergence. Computed here so
        # the row renders the backend's verdict rather than deriving a
        # second one in JavaScript.
        "dictImageArchive": dictImageArchive,
        "dictProofReceipt": proofReceipt.fdictDescribeArchiveReceiptState(
            dictWorkflow, filesRepo) if bHasRepo else None,
        "dictDeterminism":
            (dictWorkflow or {}).get("dictDeterminism") or None,
        # The VERDICT, not the raw block, because the row must not
        # re-derive it. The frontend used to paint green for any
        # non-empty dictDeterminism — and an old form wrote a block that
        # was non-empty and declared NOTHING. So the row went green, the
        # researcher believed the requirement met, and the L3 verify
        # refused them with a readiness error they had no way to connect
        # to it (reported 2026-08-30). One authority.
        "bDeterminismDeclared":
            determinismGate.fbWorkflowDeclaresDeterminism(dictWorkflow),
        "listDeterminismIssues":
            determinismGate.flistAuditWorkflow(dictWorkflow),
        # Per QUESTION, in the gate's own words. One question since
        # 2026-10-17, so one row; the shape stays a list because the
        # row is rendered from whatever the gate asks.
        "listDeterminismQuestions": _flistEnvelopeDeterminismQuestions(
            dictWorkflow,
        ),
        # Evidence for the one question a researcher cannot answer by
        # reading their own code: which maths library is underneath
        # NumPy. Read from the dependency lock the snapshot already
        # has, so this costs the poll no extra container work.
        "dictMathsLibrary": (
            determinismGate.fdictDetectMathsLibrary(filesRepo)
            if bHasRepo else None
        ),
        "dictRemoteSyncs": (
            _fdictEnvelopeRemoteSyncs(filesRepo) if bHasRepo
            else dict.fromkeys(_T_ENVELOPE_SYNC_SERVICES)
        ),
        # The two Level 2 questions each of GitHub and Zenodo answers --
        # can a reader retrieve the copy, and does it match -- in the
        # AUTHORITIES' words, so the rows render a verdict and never
        # rebuild one from the counts above.
        "dictPublicAccessStates": _fdictReaderStates(
            levelGates.fdictDescribePublicAccess, dictWorkflow, filesRepo,
            bHasRepo,
        ),
        "dictPublishedCopyStates": _fdictReaderStates(
            levelGates.fdictDescribePublishedCopy, dictWorkflow, filesRepo,
            bHasRepo,
        ),
        "bAiDeclarationAttested":
            levelGates.fbWorkflowAiDeclarationAttested(
                dictWorkflow, filesRepo),
        # The waiver half of the binary declaration. Without it the
        # Software row could not tell "no binaries declared yet" from
        # "the researcher answered: there are none", so an answered
        # project kept showing an unanswered "?" and the only way to
        # set the waiver was to declare a package and delete it.
        "bNoStandaloneBinaries": bool(
            (dictWorkflow or {}).get("bNoStandaloneBinaries", False)
        ),
        # The Level 3 half of the published-copy question. Its Level 2
        # twin lives in dictRemoteSyncs; this pair is scoped to the
        # reproducibility envelope, which the L2 rows deliberately do
        # not cover (2026-08-26). The Zenodo half is the
        # permanent-archive claim added the same day: an envelope that
        # lives only on a mutable host is not archived.
        "bEnvelopeInGithubMirror": (
            levelGates.fbEnvelopeMatchesGithubMirror(filesRepo)
            if bHasRepo else False
        ),
        # Whether those archives are archives at all. From the
        # CURRENT deposit records -- not from the verify cache beside
        # them, which is best-effort and can still hold the sandbox
        # endpoint the moment after a successful promotion. Driving
        # the button off the cache would offer a promotion the route
        # then refuses. The gate's own verdict travels with the two
        # per-archive ones, because the attestation row must name
        # WHICH archive is a sandbox deposit and must read the
        # positive off a verdict rather than off a gate that also
        # passes on "unknown".
        # The recorded deposit and the declared target on DIFFERENT
        # Zenodo instances. A publish would ask one instance for a new
        # version of the other's record, so the archive flow refuses
        # it -- and each remedy needs a control, labeled with the
        # instance it acts on, not just a sentence naming them.
        "dictZenodoCrossInstance":
            syncBookkeeping.fdictDescribeCrossInstanceParent(
                dictWorkflow,
                (dictWorkflow or {}).get("sZenodoService") or "sandbox",
            ),
        "dictArchivePermanence": (
            levelGates.fdictArchivePermanenceState(
                dictWorkflow, filesRepo,
            ) if bHasRepo else {}
        ),
        "bEnvelopeInZenodoArchive": (
            levelGates.fbEnvelopeMatchesZenodoArchive(filesRepo)
            if bHasRepo else False
        ),
        # Whether the archive carries an attestation covering its own
        # manifest -- TRI-state, and the third state is why it is not
        # the criterion's boolean. ``None`` means no verify has
        # compared it, which must render orange; reddening it would
        # claim a divergence nobody looked for.
        "dictArchivedAttestation": (
            levelGates.fdictArchivedAttestationState(filesRepo)
            if bHasRepo else {}
        ),
        # The envelope paths that actually exist, so the Level 2 rows
        # can leave them out of their file lists and the Level 3 row
        # can show them. Sent rather than mirrored in JavaScript: a
        # second copy of the partition is a second authority on it,
        # and the two would drift on the first envelope addition.
        "listLevel3EnvelopePaths": (
            publicationScope.flistSelectEnvelopePathsPresent(filesRepo)
            if bHasRepo else []
        ),
        "bRebuildAttestationCurrent": (
            fbL3AttestationCurrent(filesRepo, dictWorkflow)
            if bHasRepo else False
        ),
        # Per-remote publication state for the attestation itself,
        # tri-state (see levelGates.fdictAttestationPublicationState).
        # No criterion reads it: the GitHub copy is encouraged, never
        # required, because GitHub is not an archive. Shipped as the
        # VERDICT rather than as divergence lists the row would have
        # to re-derive.
        "dictAttestationPublication": (
            levelGates.fdictAttestationPublicationState(filesRepo)
            if bHasRepo else {}
        ),
        # WHERE it lives, so the row renders an actionable badge
        # rather than an icon. From the module that owns the name; a
        # JS literal would be a second authority on it.
        "sAttestationRepoPath": publicationScope.
        S_ATTESTATION_REPO_PATH,
        # Compared against every remote, required by no criterion in
        # that comparison. The copies rows exclude these from their
        # Level 2 file lists and show them in their own informational
        # block instead -- a red badge under a green Level 2 cell
        # with no explanation reads as vaibify contradicting itself.
        "listComparedNotRequiredPaths": list(
            publicationScope.TUPLE_COMPARED_NOT_REQUIRED_PATHS
        ),
        # Whether a rerun is running RIGHT NOW -- transient hub state,
        # not a verdict, and deliberately a separate key from the one
        # above. The row renders the gate's answer for its colour and
        # this only for its pulse; folding them into one tri-state
        # would make a running verification look like an attestation
        # result, which is the class of error the level-cell and
        # determinism-row bugs both were.
        "bRebuildAttestationRunning": bool(bVerificationRunning),
        # WHICH record that run writes, once it has asked git: the
        # attestation row pulses only for a run that can change it. A
        # reader's run writes a reproduction record; the flag above
        # still says a run is live, for the badge that reports it.
        "sRunningRecordKind": sRunningRecordKind,
        # The last attestation's own words, so the row can tell
        # "never run" from "ran and failed". A boolean could not: the
        # row said "No current rebuild attestation. Run this once
        # every other check passes" over a rerun that HAD run and had
        # reported a failing step, which reads as vaibify having
        # ignored the click (researcher-reported, 2026-09-01).
        "dictRebuildAttestation": (
            _fdictSummarizeAttestation(filesRepo, dictWorkflow)
            if bHasRepo else None
        ),
        "bOverleafBound":
            levelGates.fbWorkflowHasOverleafBinding(dictWorkflow),
        "bArxivConfigured":
            levelGates.fbWorkflowHasArxivConnection(dictWorkflow),
        "dictAiProvenance":
            (dictWorkflow or {}).get("dictAiProvenance") or None,
        "bAiModelsDeclared":
            replayGate.fbWorkflowDeclaresAiModels(dictWorkflow),
        "listAiModelDeclarationIssues":
            _flistDescribeAiModelDeclarationIssues(dictWorkflow),
        "bPersonalLayerDeclared":
            replayGate.fbWorkflowDeclaresPersonalLayer(dictWorkflow),
        "bProjectContextFileExists": (
            filesRepo.fbIsFile(".vaibify/AGENTS.md") if bHasRepo
            else False
        ),
        "bRepoRootAgentsFileDetected": (
            _fbRootContextCandidateDetected(filesRepo) if bHasRepo
            else False
        ),
        # In-flight promotions, so the dashboard can surface one on
        # LOAD. The browser that started a promotion may be gone, and
        # a minted DOI nobody wrote down cannot be recovered by
        # guessing -- the record must not depend on a researcher
        # having kept a failed request's toast. Read off the merged
        # workflow dict, which the sidecar contract keeps in step with
        # syncStatus.json: the sidecar is the one writer and this is
        # its mirror, refreshed from it on load and after every
        # promotion update.
        "listPendingPromotions": [
            dictRecord for dictRecord
            in (dictWorkflow or {}).get("listPendingPromotions") or []
            if isinstance(dictRecord, dict)
        ],
        "sReplayAxisState": replayGate.fsReplayAxisState(dictWorkflow),
        "dictPromptRecord": _fdictEnvelopePromptRecord(
            dictWorkflow, filesRepo if bHasRepo else None,
        ),
        "dictSupervision": _fdictEnvelopeSupervision(
            dictWorkflow, filesRepo if bHasRepo else None,
        ),
    }


def _flistEnvelopeDeterminismQuestions(dictWorkflow):
    """Return one wire entry per determinism question.

    Carries the researcher-facing label and question text from the
    gate module rather than letting the frontend hold its own copy:
    the words describe what the gate is asking, and two copies of that
    is how the row and the gate came to disagree in the first place.
    """
    from vaibify.reproducibility import determinismGate
    dictDeterminism = (dictWorkflow or {}).get("dictDeterminism") or {}
    setUnanswered = set(
        determinismGate.flistUnansweredDeterminismQuestions(dictWorkflow),
    )
    return [
        {
            "sKey": dictQuestion["sKey"],
            "sLabel": dictQuestion["sLabel"],
            "sQuestion": dictQuestion["sPlainQuestion"],
            "listChoices": [dict(dictChoice) for dictChoice in
                            dictQuestion.get("listChoices", ())],
            "sWhy": dictQuestion.get("sWhy", ""),
            "sConsequence": dictQuestion.get("sConsequence", ""),
            "bAnswered": dictQuestion["sKey"] not in setUnanswered,
            "sAnswer": dictDeterminism.get(
                dictQuestion["sAnswerKey"],
            ) or "",
            "sAnswerKey": dictQuestion["sAnswerKey"],
            "sValueKey": dictQuestion["sValueKey"],
            "sValue": _fsStringifyDeterminismValue(
                dictDeterminism, dictQuestion["sValueKey"],
            ),
        }
        for dictQuestion in determinismGate.LIST_DETERMINISM_QUESTIONS
    ]


def _fsStringifyDeterminismValue(dictDeterminism, sValueKey):
    """Return the pinned value as display text, or ""."""
    if not sValueKey:
        return ""
    jsonValue = dictDeterminism.get(sValueKey)
    if jsonValue is None:
        return ""
    if isinstance(jsonValue, float) and jsonValue.is_integer():
        return str(int(jsonValue))
    return str(jsonValue)


def _fdictEnvelopeSupervision(dictWorkflow, filesRepo):
    """Summarize Supervised mode from the snapshot's evidence files.

    Exec-free, and recomputed from the append-only files every tick —
    never read back from the persisted count, which the in-container
    agent can edit. ``bFlagChainIntact`` false means a permanent flag
    was edited or removed; ``bEventChainIntact`` false means the
    recorded-cause log was; ``bPersistedFlagCountMatches`` false means
    the two disagree, which a prefix-valid hash chain cannot see on
    its own. All four render as loudly as the flags themselves.
    ``bClean`` is the gate's own verdict (``fbSupervisionClean``) over
    this same evidence, so the Project block row renders it instead of
    reassembling one from the fields above.
    """
    from vaibify.gui import attributionLog
    dictConfig = (
        ((dictWorkflow or {}).get("dictAiProvenance") or {})
        .get("dictSupervision") or {}
    )
    dictSummary = {
        "bEnabled": dictConfig.get("bEnabled") is True,
        "iFlagCount": 0,
        "bFlagChainIntact": True,
        "bEventChainIntact": True,
        "bPersistedFlagCountMatches": True,
        "bClockSkewSuspected": dictConfig.get(
            "bClockSkewSuspected",
        ) is True,
        "listFlags": [],
    }
    from ...reproducibility import replayGate
    if filesRepo is None:
        dictSummary["bClean"] = replayGate.fbSupervisionClean(dictWorkflow)
        return dictSummary
    dictEvidence = attributionLog.fdictSummarizeSupervisionEvidence(
        filesRepo, dictWorkflow,
    )
    dictSummary.update(dictEvidence)
    dictSummary["listFlags"] = dictEvidence["listFlags"][-5:]
    dictSummary["bClean"] = replayGate.fbSupervisionClean(
        dictWorkflow, dictEvidence,
    )
    return dictSummary


def _fdictEnvelopePromptRecord(dictWorkflow, filesRepo):
    """Summarize the Prompt Record from the snapshot's index.json.

    Exec-free: the index rides the poll snapshot's fixed content set.
    ``bGapPresent`` means the coverage intervals do not form one
    continuous span — unmonitored time exists and the UI must show it.
    ``bChainIntact`` verifies the capture records' hash chain from the
    index alone; whether each session FILE still matches its record
    needs the files themselves, so that check stays in the viewer.
    """
    import json as jsonModule
    dictConfig = (
        ((dictWorkflow or {}).get("dictAiProvenance") or {})
        .get("dictPromptRecord") or {}
    )
    dictSummary = {
        "bEnabled": dictConfig.get("bEnabled") is True,
        "bFirstCaptureReviewed":
            dictConfig.get("bFirstCaptureReviewed") is True,
        "iSessionCount": 0,
        "iRedactionTotal": 0,
        "bGapPresent": False,
        "bChainIntact": True,
        "iSessionsOutsideProject": 0,
    }
    if filesRepo is None or not filesRepo.fbIsFile(
        ".vaibify/promptRecord/index.json",
    ):
        return dictSummary
    try:
        dictIndex = jsonModule.loads(
            filesRepo.fsReadText(".vaibify/promptRecord/index.json"),
        )
    except (OSError, ValueError):
        return dictSummary
    from ..promptRecordManager import (
        fbVerifyCaptureChain, flistSummarizeSessions,
    )
    listSessions = flistSummarizeSessions(dictIndex)
    dictSummary["iSessionCount"] = len(listSessions)
    dictSummary["iRedactionTotal"] = sum(
        dictSession["iRedactionCount"] for dictSession in listSessions
    )
    dictSummary["bGapPresent"] = len(
        dictIndex.get("listCoverageIntervals") or [],
    ) > 1
    dictSummary["bChainIntact"] = fbVerifyCaptureChain(dictIndex)
    dictSummary["iSessionsOutsideProject"] = int(
        dictIndex.get("iSessionsOutsideProject") or 0,
    )
    return dictSummary


_DICT_MODEL_FIELD_LABELS = {
    "sVendor": "vendor",
    "sModelId": "model ID",
    "sUseStartDate": "first-use date",
    "sUseEndDate": "last-use date",
    "sWeightsSource": "weights source",
    "sWeightsRevisionHash": "weights revision hash",
}


def _flistDescribeAiModelDeclarationIssues(dictWorkflow):
    """Return what keeps the AI-model criterion from passing, in words.

    The row renders these rather than re-deriving the gate: they come
    from the same per-model gap check ``fbWorkflowDeclaresAiModels``
    applies, so the sentences and the verdict cannot disagree.
    """
    from ...reproducibility import replayGate
    listModels = (
        ((dictWorkflow or {}).get("dictAiProvenance") or {})
        .get("listDeclaredModels")
    )
    if not isinstance(listModels, list) or not listModels:
        return ["No AI model is declared."]
    listIssues = []
    for dictModel in listModels:
        listGaps = replayGate.flistDescribeModelDeclarationGaps(dictModel)
        if listGaps:
            listIssues.append(
                _fsNameDeclaredModel(dictModel) + " is missing its "
                + ", ".join(
                    _DICT_MODEL_FIELD_LABELS.get(sGap, sGap)
                    for sGap in listGaps
                ) + ".",
            )
    return listIssues


def _fsNameDeclaredModel(dictModel):
    """Return 'vendor / model id' for a declaration, tolerating gaps."""
    if not isinstance(dictModel, dict):
        return "A declaration"
    return (
        str(dictModel.get("sVendor") or "?") + " / "
        + str(dictModel.get("sModelId") or "?")
    )


def _fbRootContextCandidateDetected(filesRepo):
    """True when a repo-root context file could be adopted.

    The adopt affordance only makes sense while the canonical
    ``.vaibify/AGENTS.md`` does not exist and a root ``CLAUDE.md`` or
    ``AGENTS.md`` does — after adoption the root name is a symlink to
    the canonical file, so this reads False again.
    """
    if filesRepo.fbIsFile(".vaibify/AGENTS.md"):
        return False
    return filesRepo.fbIsFile("CLAUDE.md") or filesRepo.fbIsFile(
        "AGENTS.md",
    )


def _flistEnvelopeBinaries(dictWorkflow, filesRepo, bHasRepo):
    """Project declared binaries against the environment.json captures."""
    dictCapturesByPath = _fdictIndexCapturedBinariesByPath(
        filesRepo, bHasRepo,
    )
    listResult = []
    for dictDeclared in (
        (dictWorkflow or {}).get("listDeclaredBinaries") or []
    ):
        if isinstance(dictDeclared, dict):
            listResult.append(_fdictEnvelopeBinaryEntry(
                dictDeclared,
                dictCapturesByPath.get(dictDeclared.get("sBinaryPath")),
            ))
    return listResult


def _fdictIndexCapturedBinariesByPath(filesRepo, bHasRepo):
    """Index the environment.json binary captures by binary path."""
    from vaibify.reproducibility.environmentSnapshot import (
        _flistResolveCapturedBinaries,
        fdictReadEnvironmentJson,
    )
    dictEnvironment = {}
    if bHasRepo:
        dictEnvironment = fdictReadEnvironmentJson(filesRepo) or {}
    dictResult = {}
    for dictCapture in _flistResolveCapturedBinaries(dictEnvironment):
        if isinstance(dictCapture, dict):
            dictResult[dictCapture.get("sBinaryPath")] = dictCapture
    return dictResult


def _fdictEnvelopeBinaryEntry(dictDeclared, dictCapture):
    """Build one wire entry for a declared binary; nulls stay null.

    ``bVersionMatch`` is True/False only when both the expected and
    captured versions are known, ``None`` otherwise — an unknowable
    comparison must not render as a pass or a fail. ``bHashCurrent``
    requires a capture with a non-null sha256.
    """
    sExpected = dictDeclared.get("sExpectedVersion") or None
    sCapturedVersion = (dictCapture or {}).get("sVersion") or None
    sCapturedSha256 = (dictCapture or {}).get("sSha256") or None
    bVersionMatch = None
    if sExpected and sCapturedVersion:
        bVersionMatch = sExpected == sCapturedVersion
    return {
        "sBinaryPath": dictDeclared.get("sBinaryPath") or "",
        "sPurpose": dictDeclared.get("sPurpose") or "",
        "sExpectedVersion": sExpected,
        "sCapturedVersion": sCapturedVersion,
        "sCapturedSha256": sCapturedSha256,
        "bVersionMatch": bVersionMatch,
        "bHashCurrent": bool(sCapturedSha256),
    }


def _fdictEnvelopeArtifacts(
    dictWorkflow, filesRepo, dictLockSatisfaction=None,
    dictImageCurrency=None,
):
    """Return each artifact's presence, L3 verdict and server note."""
    from vaibify.reproducibility import levelGates
    dictPresence = _fdictEnvelopeArtifactPresence(filesRepo)
    dictSatisfaction = _fdictEnvelopeArtifactSatisfaction(
        dictWorkflow, filesRepo, dictLockSatisfaction, dictImageCurrency,
    )
    sScriptNote = levelGates.fsDescribeAcceptedReproductionFiles(
        filesRepo, dictWorkflow)
    return {
        sName: {
            "bPresent": bool(dictPresence[sName]),
            "bSatisfied": bool(dictSatisfaction[sName]),
            "sNote": sScriptNote if sName == "reproduceScript" else "",
        }
        for sName in dictPresence
    }


def _fdictEnvelopeArtifactPresence(filesRepo):
    """Return on-disk presence for the five envelope artifacts."""
    from vaibify.reproducibility.dependencyPinning import _S_LOCK_FILENAME
    from vaibify.reproducibility.dockerfileLint import fbDockerfilePresent
    from vaibify.reproducibility.environmentSnapshot import (
        fdictReadEnvironmentJson,
    )
    from vaibify.reproducibility.reproduceScriptGenerator import (
        S_REPRODUCE_SCRIPT_FILENAME,
    )
    from ..hashStaleness import fbManifestExists
    return {
        "manifest": fbManifestExists(filesRepo),
        "dependencyLock": filesRepo.fbIsFile(_S_LOCK_FILENAME),
        "environmentSnapshot":
            fdictReadEnvironmentJson(filesRepo) is not None,
        "dockerfile": fbDockerfilePresent(filesRepo),
        "reproduceScript":
            filesRepo.fbIsFile(S_REPRODUCE_SCRIPT_FILENAME),
    }


def _fdictEnvelopeArtifactSatisfaction(
    dictWorkflow, filesRepo, dictLockSatisfaction=None,
    dictImageCurrency=None,
):
    """Return the L3 readiness verdict for the five envelope artifacts.

    A row is satisfied only when EVERY Level 3 criterion naming its
    file passes -- which is why the reproduce script needs two. A
    criterion added about an existing artifact and not added here
    paints a green mark on a file the ladder is blocking on; that
    shipped once, for ``reproduce-script-stale``.

    Lock satisfaction is one of those criteria (researcher-ruled
    2026-09-15, REVERSING the same day's earlier ruling that the row
    should keep its state and warn only in an amber note). Seen on a
    live project, that combination read as nonsense: every applicable
    level showing a check, an arrow pointing at the row saying "do
    this next", and a note underneath explaining that a rerun would
    refuse. A row nothing can be done about is not green.

    It resolves to ORANGE rather than red, and the existing artifact
    vocabulary does that without a new state: the file is PRESENT and
    it is hashed, so ``_fsArtifactStateFromDetail`` renders
    present-but-unsatisfied as partial. Red would say the envelope is
    broken, and it is not -- what disagrees is the image.

    The conjunct is the POLICY, never the raw measurement: unknown
    keeps the row green (nobody asked), and so does a mismatch
    measured against a container nobody has shown to be the pinned
    image. One truth table, shared with the arrow and with the
    verification route, so all three now agree and the row has no
    exception left to document.
    """
    from vaibify.reproducibility import lockSatisfaction
    from vaibify.reproducibility import levelGates
    return {
        "manifest": (
            levelGates.fbVerifyManifestComplete(filesRepo, dictWorkflow)
            and levelGates.fbVerifyManifestMatchesTheFiles(filesRepo)
        ),
        "dependencyLock": (
            levelGates.fbVerifyDependencyLock(filesRepo)
            and not lockSatisfaction.fbLockBlocksVerification(
                dictLockSatisfaction, dictImageCurrency,
            )
        ),
        "environmentSnapshot": levelGates.fbVerifyEnvironmentSnapshot(
            filesRepo,
        ),
        "dockerfile": levelGates.fbVerifyDockerfilePinned(filesRepo),
        "reproduceScript": (
            levelGates.fbVerifyReproduceScript(filesRepo, dictWorkflow)
            and levelGates.fbVerifyReproduceScriptCurrent(
                filesRepo, dictWorkflow,
            )
        ),
    }


def _fdictReaderStates(fdictDescribe, dictWorkflow, filesRepo, bHasRepo):
    """Return one authority's ``{sService: {sState, sReason}}`` for the poll."""
    from vaibify.reproducibility import levelGates
    if not bHasRepo:
        return dict.fromkeys(levelGates.T_READER_ACCESS_SERVICES)
    return {
        sService: fdictDescribe(dictWorkflow, filesRepo, sService)
        for sService in levelGates.T_READER_ACCESS_SERVICES
    }


def _fdictEnvelopeRemoteSyncs(filesRepo):
    """Return the cached verify summary per remote service, or None.

    Reads only the already-snapshotted ``syncStatus.json`` — a service
    with no cached verify maps to ``None``, never a fabricated
    summary.
    """
    from vaibify.reproducibility import scheduledReverify
    dictResult = {}
    for sService in _T_ENVELOPE_SYNC_SERVICES:
        dictStatus = scheduledReverify.fdictReadCachedSyncStatus(
            filesRepo, sService,
        )
        dictResult[sService] = _fdictProjectSyncSummary(dictStatus)
    return dictResult


def _fdictProjectSyncSummary(dictStatus):
    """Project one cached verify status onto the wire summary, or None.

    The counts are the LEVEL 2 counts. These summaries feed the
    Published-copies rows, which are Level 2 rows, and one verify
    writes one set of aggregate counts spanning both levels — so
    reporting the aggregate here told a researcher with a drifted
    ``reproduce.sh`` that their data was unpublished, while the gate
    beside it correctly said otherwise. The envelope's own agreement
    is reported by the Level 3 row.
    """
    from vaibify.reproducibility.levelGates import (
        F_MAX_STALE_HOURS,
        _fbCachedSyncStatusFresh,
    )
    from vaibify.reproducibility import publicationScope
    if not dictStatus or not dictStatus.get("sLastVerified"):
        return None
    dictSummary = dict(publicationScope.fdictCountAtLevel2(dictStatus))
    dictSummary["sLastVerified"] = dictStatus.get("sLastVerified")
    dictSummary["bStale"] = not _fbCachedSyncStatusFresh(
        dictStatus, F_MAX_STALE_HOURS,
    )
    # Ages out the same way `bStale` does, but for a different reason:
    # not "this evidence is old" but "this evidence answers an older
    # question". The row must not read green off counts that were
    # complete under a scope that no longer applies.
    dictSummary["bScopeStale"] = (
        not publicationScope.fbCachedScopeIsCurrent(dictStatus)
    )
    # WHAT the verify actually compared against, so the row can show
    # the DOI beside the counts it produced. A pure projection of the
    # cache, deliberately: threading the workflow in here would let a
    # record the verify never saw be displayed as the one it checked.
    dictSummary["sZenodoDoiVerified"] = str(
        dictStatus.get("sZenodoDoi") or ""
    )
    dictSummary["sEndpointVerified"] = str(
        dictStatus.get("sEndpointVerified") or ""
    )
    # A withheld comparison compared nothing, so its zero counts are not
    # "0 of 0 matching"; the row says why instead.
    dictSummary["bComparisonWithheld"] = bool(
        dictStatus.get("bComparisonWithheld"))
    return dictSummary


def _fiCountUniqueBlockingSteps(listBlockers):
    """Return the count of distinct step indices appearing in blockers.

    Workflow-scope entries carry ``iStepIndex=-1`` and intentionally
    count as one slot in this total, so a header like "3 steps
    blocking L2" reflects two real steps plus one workflow-scope
    issue when present. Stage 6 consumes this directly.
    """
    setSteps = set()
    for dictEntry in listBlockers or []:
        iIndex = dictEntry.get("iStepIndex")
        if isinstance(iIndex, int):
            setSteps.add(iIndex)
    return len(setSteps)


def _fdictBuildReloadedWorkflowShape(dictReload):
    """Return the wire-shaped workflow dict to send back on reload, or None."""
    if not dictReload["bReplaced"]:
        return None
    from ..pipelineUtils import fdictWorkflowWithLabels
    return fdictWorkflowWithLabels(dictReload["dictWorkflow"])


async def _fdictFetchTestStatus(
    dictCtx, sContainerId, dictWorkflow,
    dictOutputMtimesByStep=None, dictRunVerdictsByStep=None,
    dictMatchedPathsByStep=None,
):
    """Fetch test markers, refresh conftest, migrate flat markers, build status."""
    listStepDirs = _flistExtractStepDirectories(dictWorkflow)
    sProjectRepoPath = dictWorkflow.get("sProjectRepoPath", "")
    sWorkflowPath = _fsWorkflowPathOfPoll(dictCtx, sContainerId, dictWorkflow)
    sWorkflowSlug = fsWorkflowSlugFromPath(sWorkflowPath)
    await _fnRefreshConftestsAndMigrateMarkers(
        dictCtx["docker"], sContainerId, listStepDirs,
        sProjectRepoPath, sWorkflowSlug,
    )
    dictTestInfo = await asyncio.to_thread(
        _fdictFetchTestMarkers,
        dictCtx["docker"], sContainerId, listStepDirs,
        sProjectRepoPath, sWorkflowSlug,
    )
    dictTestMarkers = _fdictBuildTestMarkerStatus(
        dictWorkflow, dictTestInfo,
        dictOutputMtimesByStep=dictOutputMtimesByStep,
        dictRunVerdictsByStep=dictRunVerdictsByStep,
        dictMatchedPathsByStep=dictMatchedPathsByStep,
    )
    bChanged = _fbApplyExternalTestResults(
        dictWorkflow, dictTestMarkers,
    )
    bChanged = fbRefreshAggregateTestStates(dictWorkflow) or bChanged
    if bChanged:
        _fnSaveFromThePoll(dictCtx, sContainerId, dictWorkflow)
    # None, never {}, for a listing that did not finish: the page takes
    # its first answer as the baseline that later test files are new to.
    return {
        "dictTestMarkers": dictTestMarkers,
        "dictTestFileChanges": _fdictBuildTestFileChanges(
            dictWorkflow, dictTestInfo,
        ) if dictTestInfo.get("bTestFilesListed") else None,
    }


def _flistExtractStepDirectories(dictWorkflow):
    """Return a list of step directories from the workflow."""
    listDirs = []
    for dictStep in dictWorkflow.get("listSteps", []):
        sDir = dictStep.get("sDirectory", "")
        if sDir:
            listDirs.append(sDir)
    return listDirs


def _fdictFetchTestMarkers(
    connectionDocker, sContainerId, listStepDirs,
    sProjectRepoPath, sWorkflowSlug,
):
    """Run the batched test-marker check command."""
    from .. import syncDispatcher as _syncDispatcher
    sCommand = _syncDispatcher.fsBuildTestMarkerCheckCommand(
        listStepDirs, sProjectRepoPath, sWorkflowSlug,
    )
    try:
        iExit, sOutput = connectionDocker.ftResultExecuteCommand(
            sContainerId, sCommand, sLane=S_EXEC_LANE_INTEGRITY_READ,
        )
    except Exception as error:
        if not fbErrorMeansContainerUnreachable(error):
            raise
        return {
            "markers": {},
            "testFiles": {},
            "missingConftest": [],
        }
    if iExit != 0:
        return {
            "markers": {},
            "testFiles": {},
            "missingConftest": [],
        }
    return _syncDispatcher.fdictParseTestMarkerOutput(sOutput)


async def _fnRefreshConftestsAndMigrateMarkers(
    connectionDocker, sContainerId, listStepDirs,
    sProjectRepoPath, sWorkflowSlug,
):
    """Refresh outdated conftest.py copies and migrate flat-layout markers.

    Replaces the older missing-only backfill: when the template's
    version stamp bumps, every previously-written conftest gets
    rewritten on the next poll so test-framework behaviour
    can't drift between fresh and old workspaces. The flat-marker
    migration moves markers from the legacy
    ``.vaibify/test_markers/<step>.json`` layout into the per-slug
    subdir so older workspaces don't strand results. Both run off the
    event loop and short-circuit when there is nothing to do.
    """
    if not listStepDirs:
        return
    from ..conftestManager import (
        fnEnsureConftestsCurrent, fnMigrateFlatMarkers,
    )
    await asyncio.to_thread(
        fnEnsureConftestsCurrent,
        connectionDocker, sContainerId,
        listStepDirs, sProjectRepoPath,
    )
    await asyncio.to_thread(
        fnMigrateFlatMarkers,
        connectionDocker, sContainerId,
        sProjectRepoPath, sWorkflowSlug,
    )


# In-container script that scrubs legacy markers (missing sRunAtUtc).
# Receives a JSON list of marker paths on stdin; prints one line per
# removal so the host can log what was scrubbed.
_S_LEGACY_MARKER_DELETE_SCRIPT = (
    "import json, os, sys\n"
    "for sPath in json.loads(sys.stdin.read()):\n"
    "    if not os.path.isfile(sPath):\n"
    "        continue\n"
    "    try:\n"
    "        dictMarker = json.load(open(sPath))\n"
    "    except Exception:\n"
    "        continue\n"
    "    if 'sRunAtUtc' in dictMarker:\n"
    "        continue\n"
    "    try:\n"
    "        os.remove(sPath)\n"
    "        print(sPath)\n"
    "    except OSError:\n"
    "        pass\n"
)


def _flistMarkerPathsForSteps(listStepDirs, sProjectRepoPath):
    """Return the absolute marker file path for each step directory."""
    return [
        posixpath.join(
            sProjectRepoPath, ".vaibify", "test_markers",
            fsMarkerNameFromStepDirectory(sDir),
        )
        for sDir in listStepDirs
    ]


def _fnDeleteLegacyMarkers(
    connectionDocker, sContainerId, listStepDirs, sProjectRepoPath,
):
    """Delete markers written by the pre-2026-04 conftest format.

    The legacy conftest produced markers without ``sRunAtUtc`` /
    ``dictOutputHashes``. Once a step's stale conftest has been
    overwritten, any leftover legacy marker at the new path no longer
    reflects reality but the polling reconciliation would still apply
    its (stale) results — flashing "passed" on the badge before the
    user runs tests for real. Removing those markers makes the badge
    show "untested" until a fresh pytest run with the new conftest
    writes a trustworthy marker.
    """
    if not sProjectRepoPath or not listStepDirs:
        return
    listMarkerPaths = _flistMarkerPathsForSteps(
        listStepDirs, sProjectRepoPath,
    )
    sCmd = (
        S_HUB_PYTHON_COMMAND + " -c "
        + fsShellQuote(_S_LEGACY_MARKER_DELETE_SCRIPT)
        + " <<< " + fsShellQuote(json.dumps(listMarkerPaths))
    )
    iExit, sOutput = connectionDocker.ftResultExecuteCommand(
        sContainerId, sCmd,
    )
    listDeleted = [s for s in (sOutput or "").splitlines() if s.strip()]
    if listDeleted:
        logger.info(
            "Deleted %d legacy markers: %s",
            len(listDeleted), listDeleted,
        )


def _fnEnsureConftestTemplate(
    connectionDocker, sContainerId, sContent,
):
    """Ship conftest template to /usr/share/vaibify/."""
    sTemplatePath = "/usr/share/vaibify/conftest_marker.py"
    iExit, _ = connectionDocker.ftResultExecuteCommand(
        sContainerId,
        "test -f " + sTemplatePath,
    )
    if iExit == 0:
        return
    connectionDocker.ftResultExecuteCommand(
        sContainerId,
        "mkdir -p /usr/share/vaibify",
    )
    connectionDocker.fnWriteFile(
        sContainerId, sTemplatePath,
        sContent.encode("utf-8"),
    )


def _fdictBuildTestMarkerStatus(
    dictWorkflow, dictTestInfo, dictOutputMtimesByStep=None,
    dictRunVerdictsByStep=None, dictMatchedPathsByStep=None,
):
    """Read each step's marker into category states for the wire.

    ``dictOutputMtimesByStep`` (``{iStepIndex: {sRepoRelPath: fMtime}}``)
    and ``dictMatchedPathsByStep`` (``{iStepIndex: {sRunId: [paths]}}``,
    the digests each run recorded that this poll measured unchanged)
    let a result be recognised as out of date when a step output is
    newer than its run and its content cannot vouch for it, and
    ``dictRunVerdictsByStep`` (``{iStepIndex: {sRunId: verdict}}``,
    computed from this same poll's snapshot) lets a result be
    recognised as about data that no longer exists. Each entry carries
    the category states ``testMarkerContract`` derived, the newest
    run's summary, and ``bStale`` (the newest run no longer applies),
    which the page uses to stay quiet about a result that no longer
    stands.
    """
    from .. import testMarkerContract
    dictMarkers = dictTestInfo.get("markers", {})
    dictTestFiles = dictTestInfo.get("testFiles", {})
    dictMtimesByStep = dictOutputMtimesByStep or {}
    dictVerdicts = dictRunVerdictsByStep or {}
    dictMatched = dictMatchedPathsByStep or {}
    dictResult = {}
    for iIndex, dictStep in enumerate(dictWorkflow.get("listSteps", [])):
        sDir = dictStep.get("sDirectory", "")
        sMarkerName = fsMarkerNameFromStepDirectory(sDir) if sDir else ""
        dictMarker = testMarkerContract.fdictNormalizeMarker(
            dictMarkers.get(sMarkerName))
        if dictMarker is None:
            continue
        dictFileInfo = dictTestFiles.get(sDir, {})
        dictOutputMtimes = dictMtimesByStep.get(iIndex, {})
        dictMatchedPathsByRun = dictMatched.get(iIndex, {})
        dictResult[str(iIndex)] = {
            "dictMarker": _fdictLatestRunSummary(dictMarker),
            "dictCategoryStates":
                testMarkerContract.fdictCategoryStatesFromMarker(
                    dictMarker, dictFileInfo.get("listFiles", []),
                    dictFileInfo.get("dictMtimes", {}),
                    dictVerdicts.get(iIndex, {}), dictOutputMtimes,
                    dictMatchedPathsByRun),
            "bStale": _fbMarkerStale(
                dictMarker, dictFileInfo, dictOutputMtimes=dictOutputMtimes,
                dictMatchedPathsByRun=dictMatchedPathsByRun,
                dictRunVerdicts=dictVerdicts.get(iIndex, {})),
        }
    return dictResult


def _fdictLatestRunSummary(dictMarker):
    """Return the newest run's identity, which is all the page needs of it."""
    from .. import testMarkerContract
    sRunId, dictRun = testMarkerContract.ftLatestRun(dictMarker)
    return {
        "sRunId": sRunId, "fTimestamp": dictRun.get("fTimestamp", 0),
        "sRunAtUtc": dictRun.get("sRunAtUtc", ""),
        "iExitStatus": dictRun.get("iExitStatus", 0),
    }


def _fbMarkerStale(
    dictMarker, dictTestFileInfo, dictOutputMtimes=None,
    dictMatchedPathsByRun=None, dictRunVerdicts=None,
):
    """Return True if the marker's newest run no longer reflects the state.

    The newest run is stale when any of:

    1. It lacks ``sRunAtUtc`` (legacy pre-2026-04 conftest format --
       cannot be trusted to map to any specific data state).
    2. Any test file is newer than it.
    3. This poll's hash verdict for it says its recorded data no longer
       describes the files (``drift`` and the other not-current words).
    4. Any output file is newer than it, unless the run recorded that
       output's digest and this poll measured the same bytes -- the
       rule the category states apply
       (``testMarkerContract.flistOutputsOutrunningRun``), so the two
       never disagree.

    A marker with no run at all is stale. This is the page's cue to
    stay quiet about a result that no longer stands; what each
    category's state IS lives in ``testMarkerContract``.
    """
    from .. import testMarkerContract
    sRunId, dictRun = testMarkerContract.ftLatestRun(dictMarker)
    if not dictRun or "sRunAtUtc" not in dictRun or not dictRun["sRunAtUtc"]:
        return True
    fMarkerTime = dictRun.get("fTimestamp", 0)
    dictMtimes = dictTestFileInfo.get("dictMtimes", {})
    if any(fMtime > fMarkerTime for fMtime in dictMtimes.values()):
        return True
    if (dictRunVerdicts or {}).get(sRunId) in (
        testMarkerContract.T_NOT_CURRENT_VERDICTS
    ):
        return True
    return bool(testMarkerContract.flistOutputsOutrunningRun(
        sRunId, dictRun, dictOutputMtimes, dictMatchedPathsByRun))


_LIST_MARKER_CATEGORY_KEYS = [
    ("integrity", "sIntegrity"),
    ("qualitative", "sQualitative"),
    ("quantitative", "sQuantitative"),
]


def _fbApplyCategoryState(dictVerify, sVerifyKey, sNewValue):
    """Write one derived category state; return True if it changed.

    A workflow with no commands for a category declares it
    ``unnecessary`` and that is never silently re-locked: a derived
    pass or fail is refused with a warning so the discrepancy stays
    observable, and a derived ``untested`` is simply not applied.
    """
    sCurrent = dictVerify.get(sVerifyKey)
    if sCurrent == sNewValue:
        return False
    if sCurrent == "unnecessary":
        if sNewValue != "untested":
            logger.warning(
                "Marker reports %s for %s but the workflow declares this "
                "category as empty (\"unnecessary\"); ignoring marker so "
                "the derived state stays observable.",
                sNewValue, sVerifyKey,
            )
        return False
    dictVerify[sVerifyKey] = sNewValue
    return True


def _fbApplyCategoryStates(dictVerify, dictCategoryStates, sStepLabel=""):
    """Apply every category state the marker speaks for; True if any changed.

    The value written is the one ``truthDerivation`` names for the
    state, so no truth claim is minted in the route layer. Every axis
    the poll changes is logged with the reason the marker contract
    gave, so a badge that moves after a run says why in the hub log.
    """
    from .. import truthDerivation
    bChanged = False
    for sCategory, sVerifyKey in _LIST_MARKER_CATEGORY_KEYS:
        dictState = (dictCategoryStates or {}).get(sCategory) or {}
        if not dictState.get("bHasMarkerInfo"):
            continue
        sBefore = dictVerify.get(sVerifyKey)
        if _fbApplyCategoryState(
            dictVerify, sVerifyKey,
            truthDerivation.fsResolveCategoryAxisFromState(dictState),
        ):
            logger.info(
                "POLL marker set step %s %s: %s -> %s (reason: %s)",
                sStepLabel, sVerifyKey, sBefore, dictVerify.get(sVerifyKey),
                dictState.get("sNotCurrentBecause") or "none",
            )
            bChanged = True
    return bChanged


def _fbApplyExternalTestResults(dictWorkflow, dictTestMarkers):
    """Update workflow dictVerification from the categories' derived states.

    Returns True when any verification field was modified, so the
    caller can persist the workflow.
    """
    listSteps = dictWorkflow.get("listSteps", [])
    bChanged = False
    for sIndex, dictEntry in dictTestMarkers.items():
        iIndex = int(sIndex)
        if iIndex >= len(listSteps):
            continue
        dictVerify = listSteps[iIndex].setdefault("dictVerification", {})
        if _fbApplyCategoryStates(
            dictVerify, dictEntry.get("dictCategoryStates"),
            sStepLabel=fsLabelFromStepIndex(dictWorkflow, iIndex),
        ):
            bChanged = True
    return bChanged


def _fsetExtractRegisteredTestFiles(dictStep):
    """Return the test file names in the commands the step's tests run."""
    from ..workflowManager import flistResolveTestCommands
    setRegistered = set()
    for sCmd in flistResolveTestCommands(dictStep):
        for sPart in sCmd.split():
            if (sPart.startswith("test_")
                    and sPart.endswith(".py")):
                setRegistered.add(sPart)
            elif sPart.startswith("tests/test_"):
                setRegistered.add(
                    sPart.replace("tests/", ""))
    return setRegistered


def _fdictExpectedTemplateHashes():
    """Return the per-category template hash baseline used to detect edits."""
    from ..testGenerator import (
        fsQuantitativeTemplateHash,
        fsIntegrityTemplateHash,
        fsQualitativeTemplateHash,
    )
    return {
        "test_quantitative.py": fsQuantitativeTemplateHash(),
        "test_integrity.py": fsIntegrityTemplateHash(),
        "test_qualitative.py": fsQualitativeTemplateHash(),
    }


def _fdictBuildStepTestChangeEntry(
    dictStep, dictDirInfo, dictExpectedHashes,
):
    """Return the per-step change entry, or ``{}`` if nothing differs."""
    listDiscovered = dictDirInfo.get("listFiles", [])
    setRegistered = _fsetExtractRegisteredTestFiles(dictStep)
    listNew = [f for f in listDiscovered if f not in setRegistered]
    listMissing = [f for f in setRegistered if f not in listDiscovered]
    listCustom = _flistFindCustomTestFiles(
        dictDirInfo.get("dictHashes", {}), dictExpectedHashes,
    )
    dictEntry = {}
    if listNew or listMissing:
        dictEntry["listNew"] = listNew
        dictEntry["listMissing"] = listMissing
    if listCustom:
        dictEntry["listCustom"] = listCustom
    return dictEntry


def _fdictBuildTestFileChanges(dictWorkflow, dictTestInfo):
    """Compare discovered test files against registered commands."""
    dictExpectedHashes = _fdictExpectedTemplateHashes()
    dictTestFiles = dictTestInfo.get("testFiles", {})
    dictResult = {}
    for iIndex, dictStep in enumerate(
        dictWorkflow.get("listSteps", [])
    ):
        sDir = dictStep.get("sDirectory", "")
        if sDir not in dictTestFiles:
            continue
        dictEntry = _fdictBuildStepTestChangeEntry(
            dictStep, dictTestFiles[sDir], dictExpectedHashes,
        )
        if dictEntry:
            dictResult[str(iIndex)] = dictEntry
    return dictResult


def _flistFindCustomTestFiles(
    dictFileHashes, dictExpectedHashes,
):
    """Return filenames whose hash names no vaibify version of their template.

    Matched by category PREFIX, not exact name: generated tests are
    step-suffixed (``test_qualitative_<step>.py``) since 2026-08-27,
    and the exact-name lookup this replaced would have silently
    stopped detecting edits the day the names gained suffixes — the
    legacy fixed names still match via the exact branch.
    """
    listCustom = []
    for sFilename, sActual in sorted(dictFileHashes.items()):
        sExpected = _fsExpectedHashForTestFilename(
            sFilename, dictExpectedHashes,
        )
        if sExpected is not None and not fbIsVaibifyTemplateHash(
            sActual, sExpected,
        ):
            listCustom.append(sFilename)
    return listCustom


def _fsExpectedHashForTestFilename(sFilename, dictExpectedHashes):
    """Return the template hash a filename's category pins, or None."""
    if sFilename in dictExpectedHashes:
        return dictExpectedHashes[sFilename]
    for sTemplateName, sExpected in dictExpectedHashes.items():
        sStem = sTemplateName[: -len(".py")]
        if sFilename.startswith(sStem + "_") and sFilename.endswith(
            ".py",
        ):
            return sExpected
    return None


def _fnRegisterManifestVerify(app, dictCtx):
    """Register POST /api/workflow/{id}/manifest/verify endpoint."""
    from vaibify.reproducibility import manifestWriter

    @ffnAgentAction("verify-manifest")
    @app.post("/api/workflow/{sContainerId}/manifest/verify")
    @ffnDeclareCarrierMode(S_CARRIER_MODE_B_LOCK_HELD)
    async def fdictVerifyManifest(
        sContainerId: str, requestHttp: Request,
    ):
        dictCtx["require"](sContainerId)
        dictWorkflow = fdictRequireWorkflow(
            dictCtx["workflows"], sContainerId)
        return await _fdictVerifyManifestUnderTheDrain(
            manifestWriter, dictWorkflow,
            ffilesForWorkflow(dictCtx, sContainerId, dictWorkflow),
            sContainerId, requestHttp,
        )


async def _fdictVerifyManifestUnderTheDrain(
    manifestWriter, dictWorkflow, filesRepo, sContainerId, requestHttp,
):
    """Verify the manifest and count its entries under one drain.

    This route reads like a read and is not one at the boundary that
    decides: ``flistVerifyManifest`` re-hashes every pinned file by
    running a script through the GENERAL exec primitive, which the gate
    must treat as mutating because command text cannot be told apart
    from a delete. So ``typed-read`` would be false here even though
    nothing is written -- the same judgement the Overleaf diff already
    records.

    One carrier across the verify, the gap query and the entry count,
    because they are three readings of ONE manifest and a report that
    mixed two versions of it would be worse than a slower one: the
    dashboard shows ``iMatching = iTotal - len(listMismatches)``, an
    arithmetic that is only meaningful when both come from the same
    file.

    Every refusal here is decided before anything is written -- a
    missing manifest (409), a malformed one (422) -- so all are carried
    back rather than raised into a quarantine.
    """
    def fdictVerifyTheManifest(supervisor=None):
        del supervisor
        return fdictCarryARefusalBackInsteadOfRaising(
            lambda: _fdictVerifyManifestBlocking(
                manifestWriter, dictWorkflow, filesRepo,
            ),
        )

    return await fgenericRunWorkerUnderTheDrain(
        sContainerId, fdictVerifyTheManifest, "manifest-verify",
        requestHttp,
    )


def _fdictVerifyManifestBlocking(manifestWriter, dictWorkflow, filesRepo):
    """Run the verify and compose its result on one thread.

    Synchronous because a mode-(b) worker runs in a thread and cannot
    await the two ``to_thread`` hops this chain used to make.
    """
    listMismatches, listIncomplete = _ftRunManifestVerify(
        manifestWriter, dictWorkflow, filesRepo,
    )
    return _fdictBuildManifestVerifyResult(
        filesRepo, listMismatches, listIncomplete, dictWorkflow,
    )


def _ftRunManifestVerify(manifestWriter, dictWorkflow, filesRepo):
    """Run the verify+gap queries and translate failures.

    Raises ``HTTPException`` 409 on missing manifest, 422 on a
    malformed manifest. Returns ``(listMismatches, listIncomplete)``
    on success.
    """
    try:
        listMismatches = manifestWriter.flistVerifyManifest(filesRepo)
        listIncomplete = (
            manifestWriter.flistDeclaredButMissingFromManifest(
                filesRepo, dictWorkflow,
            )
        )
    except FileNotFoundError as errorMissing:
        raise HTTPException(
            status_code=409,
            detail=(
                "MANIFEST.sha256 is missing. Run the workflow to "
                "regenerate the manifest before verifying."
            ),
        ) from errorMissing
    except ValueError as errorMalformed:
        raise HTTPException(
            status_code=422,
            detail=(
                "MANIFEST.sha256 is malformed and cannot be parsed. "
                "Regenerate the manifest before verifying."
            ),
        ) from errorMalformed
    return listMismatches, listIncomplete


def _fdictBuildManifestVerifyResult(
    filesRepo, listMismatches, listIncomplete, dictWorkflow,
):
    """Compose the manifest-verify response payload.

    ``iTotal`` reflects the number of entries actually recorded in
    ``MANIFEST.sha256`` rather than the workflow's declared outputs;
    the manifest is the authoritative source of truth for the verify
    operation. When the manifest is absent, ``iTotal`` falls back to 0.

    ``saIncomplete`` lists repo-relative paths the workflow currently
    declares but the manifest does not pin. The dashboard surfaces this
    so the user is not lulled by an "all clean" status when their
    legacy manifest was written before scripts and standards joined the
    envelope. An empty list means full coverage; a non-empty list is
    advisory, not a failure.
    """
    from vaibify.reproducibility import gitEvidence, manifestWriter
    try:
        iTotal = manifestWriter.fiCountManifestEntries(filesRepo)
    except FileNotFoundError:
        iTotal = 0
    # WHICH manifest was checked, beside the count. A check that
    # passes against a manifest this machine rewrote is a comparison
    # of the outputs with themselves; the dashboard says so rather
    # than reporting "all match" (researcher-reported, 2026-09-13).
    dictProvenance = gitEvidence.fdictManifestProvenanceForRepoFiles(
        filesRepo,
    )
    return {
        "iTotal": iTotal,
        "iMatching": iTotal - len(listMismatches),
        "listMismatches": listMismatches,
        "saIncomplete": list(listIncomplete),
        "sManifestOwnership": dictProvenance["sManifestOwnership"],
        "bManifestDiffersFromHead": dictProvenance["bManifestDiffersFromHead"],
        # Context differences (design F5) and every file's own record.
        "dictContextExplanation": (
            outputProvenance.fdictExplainManifestMismatches(
                filesRepo, listMismatches, iTotal)),
        "dictMismatchReport": outputProvenance.fdictReportManifestMismatches(
            filesRepo, listMismatches, dictWorkflow),
    }


_I_MANIFEST_TEXT_DEFAULT_MAX_BYTES = 5 * 1024 * 1024
_I_MANIFEST_TEXT_HARD_MAX_BYTES = 50 * 1024 * 1024


def _fnRegisterManifestText(app, dictCtx):
    """Register GET /api/workflow/{id}/manifest/text endpoint.

    Returns the raw ``MANIFEST.sha256`` body on explicit demand (e.g.
    the manifest viewer modal). The poll-time snapshot deliberately
    excludes the body to keep per-poll cost low for large sweeps;
    this endpoint is the single canonical fetch path.
    """

    @app.get("/api/workflow/{sContainerId}/manifest/text")
    async def fdictGetManifestText(
        sContainerId: str, iMaxBytes: int = _I_MANIFEST_TEXT_DEFAULT_MAX_BYTES,
    ):
        dictCtx["require"](sContainerId)
        dictWorkflow = fdictRequireWorkflow(
            dictCtx["workflows"], sContainerId,
        )
        iCapBytes = _fiClampManifestMaxBytes(iMaxBytes)
        sRepoRoot = dictWorkflow.get("sProjectRepoPath", "")
        if not sRepoRoot:
            raise HTTPException(
                status_code=409,
                detail="No repository configured for this project.",
            )
        return await asyncio.to_thread(
            _fdictReadManifestTextBounded,
            dictCtx, sContainerId, sRepoRoot, iCapBytes,
        )


def _fiClampManifestMaxBytes(iMaxBytes):
    """Clamp the caller's iMaxBytes into the [1, hard-cap] range."""
    try:
        iValue = int(iMaxBytes)
    except (TypeError, ValueError):
        iValue = _I_MANIFEST_TEXT_DEFAULT_MAX_BYTES
    if iValue <= 0:
        iValue = _I_MANIFEST_TEXT_DEFAULT_MAX_BYTES
    return min(iValue, _I_MANIFEST_TEXT_HARD_MAX_BYTES)


def _fdictReadManifestTextBounded(
    dictCtx, sContainerId, sRepoRoot, iCapBytes,
):
    """Return ``{sText, bTruncated, iBytes}`` for the manifest body.

    Truncation is byte-exact at ``iCapBytes`` so the caller can
    surface "showing first N bytes of M" honestly. A missing manifest
    is reported as an empty body so the viewer can render the empty
    state without an HTTP error masking the routine "not yet built"
    case.
    """
    sText = routeContext.fsFetchManifestTextFromContainer(
        dictCtx, sContainerId, sRepoRoot,
    )
    if sText is None:
        return {"sText": "", "bTruncated": False, "iBytes": 0}
    baBody = sText.encode("utf-8")
    iTotalBytes = len(baBody)
    if iTotalBytes <= iCapBytes:
        return {
            "sText": sText, "bTruncated": False, "iBytes": iTotalBytes,
        }
    return {
        "sText": baBody[:iCapBytes].decode("utf-8", errors="replace"),
        "bTruncated": True,
        "iBytes": iTotalBytes,
    }


def fnRegisterAll(app, dictCtx):
    """Register all pipeline control routes."""
    _fnRegisterPipelineState(app, dictCtx)
    _fnRegisterHostLogTail(app, dictCtx)
    _fnRegisterPipelineKill(app, dictCtx)
    _fnRegisterPipelineClean(app, dictCtx)
    _fnRegisterPipelineWs(app, dictCtx)
    _fnRegisterAcknowledgeStep(app, dictCtx)
    _fnRegisterManifestText(app, dictCtx)
    _fnRegisterFileStatus(app, dictCtx)
    _fnRegisterWorkflowDiscovery(app, dictCtx)
    _fnRegisterManifestVerify(app, dictCtx)
