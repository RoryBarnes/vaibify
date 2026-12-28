"""Execute workflow steps by running commands directly in containers."""

import asyncio
import contextlib
import contextvars
import logging
import os
import posixpath
import secrets
import threading
import time

from vaibify.docker.completeOutputRead import ContainerOutputLostError
from vaibify.docker.execLane import (
    S_EXEC_LANE_INTEGRITY_READ, S_EXEC_LANE_RESEARCHER_COMMAND,
)

from vaibify.config.registryManager import fbIsHostProject
from . import outputProvenance
from . import pipelineState
from . import stateManager
from . import upstreamConsumption
from . import workflowManager

__all__ = [
    "fdictMapOutputTokenStems",
    "fsShellQuote",
    "fiRunAllSteps",
    "fiRunFromStep",
    "fiRunSelectedSteps",
    "fiVerifyOnly",
    "fiRunAllTests",
    "fsGenerateLogFilename",
    "fdictCreateInteractiveContext",
    "fnSetInteractiveResponse",
    "fsLabelFromStepIndex",
    "fnClearOutputModifiedFlags",
    "ffBuildLoggingCallback",
    "fnWriteLogToContainer",
    "SET_VALID_RUN_MODES",
    "S_RUN_MODE_RERUN",
    "S_RUN_ID_VARIABLE",
    "VAR_RUN_ID",
    "fsRunMarkerPrefix",
]

SET_VALID_RUN_MODES = {"full", "dataOnly", "plotsOnly"}

# The L3 attestation rerun's mode. It is a ``full`` run that also runs
# the data commands of a ``bPlotOnly`` step: that flag is a convenience
# for ordinary dashboard runs, and a rerun that skipped data commands
# would grade outputs it never regenerated. Deliberately NOT in
# SET_VALID_RUN_MODES, which is what a browser or an agent may request.
S_RUN_MODE_RERUN = "rerun"

# ---------------------------------------------------------------------------
# Re-exports from pipelineUtils (true leaf — breaks circular imports).
# ---------------------------------------------------------------------------

from .fileStatusManager import S_CONSUMED_UPSTREAM_DIGESTS_KEY
from .workflowMigrations import S_DIGEST_TIMESTAMP_KEY
from .rerunEvidence import (  # noqa: F401
    S_RERUN_EVIDENCE_KEY,
    fsBuildScopedInvocationId,
    fsJunitExportFor,
)
from .pipelineUtils import (  # noqa: F401
    fsExplainExitCode,
    fdictMapOutputTokenStems,
    fsShellQuote, OutputAnalysisError, UnreadableModelReplyError,
    MissingStepOutputsError,
    fsBuildUniqueTemporaryPath,
    fbStepIsInteractive, fbStepHasUnseededRandomnessWarning,
    fsLabelFromStepIndex,
    fiStepIndexFromLabel,
    flistStepsWithLabels,
    fdictWorkflowWithLabels,
    fdictStepWithLabel,
    fnAttachStepLabels,
    fsSlugFromStepName,
    fsValidateStepName,
    fnRequireUniqueStepSlug,
    fbStepDirectoryConforms,
    fsDescribeRemoteDataPathConflict,
    fsDescribeStepIdConflict,
    T_EXECUTED_COMMAND_KEYS,
    T_RUN_CLEARED_VERIFICATION_FLAGS,
    _fnRecordRunStats,
    _fdictBuildWorkflowVars,
    fnClearOutputModifiedFlags,
    _fnEmitCommandHeader,
    _fnEmitStepResult,
    _fnEmitCompletion,
    _fnEmitBanner,
)

# ---------------------------------------------------------------------------
# Re-exports from extracted modules so existing imports keep working.
# ---------------------------------------------------------------------------

from .pipelineValidator import (  # noqa: F401
    fbStepExecutesAnything,
    _fnValidateStepDirectory,
    _fnValidateStepCommands,
    _fnValidateSingleCommand,
    _fsExtractScriptPath,
    _fiReportPreflightFailure,
)

from .pipelineLogger import (  # noqa: F401
    ffBuildLoggingCallback,
    _fsExtractLogLine,
    fnWriteLogToContainer,
    _fsEnsureLogsDirectory,
    fsGenerateLogFilename,
    fnPruneOldLogs,
    I_MAX_LOG_LINES,
    I_LOG_BYTE_BUDGET,
    I_LOG_LINE_BYTE_CAP,
    I_LOG_RETENTION_COUNT,
    _ffBuildFlushingCallback,
    _fnUpdatePipelineState,
    _fnFinalizeRun,
)

from .pipelineTestRunner import (  # noqa: F401
    _fiRunTestCommands,
    _fiAggregateTestExitCode,
    _flistCollectCategoryLogs,
    _fnWriteTestLog,
    _flistResolveTestCommands,
    fiRunAllTests,
    fsDescribeUnrecordableTestRun,
)

from .interactiveSteps import (  # noqa: F401
    fdictCreateInteractiveContext,
    fnSetInteractiveResponse,
)

from .determinismEnvironment import (  # noqa: F401
    S_ENV_PREFIX_KEY,
    S_ENV_OVERLAY_KEY,
    S_DETERMINISM_APPLIED_KEY,
    S_MATPLOTLIB_CONFIG_ROOT,
    S_EXECUTION_PROFILE_ERROR_KEY,
    _fiQueryHeadCommitEpoch,
    fsBuildMatplotlibSaltShell,
    _fsBuildDeterminismEnvPrefix,
    _fnInjectDeterminismEnvPrefix,
    _fnAnnounceDegradedDeterminism,
    _fnAnnounceDeterminismEpochSource,
    _fnAnnounceExecutionSettings,
    fdictDescribeRunContext,
    flistDescribeExecutionWarnings,
)

# ---------------------------------------------------------------------------
# Preflight validation (kept here for mockability via module namespace).
# ---------------------------------------------------------------------------

async def _flistPreflightValidate(
    connectionDocker, sContainerId, dictWorkflow, dictVariables,
    iStartStep=1, setRunStepIndices=None,
):
    """Return preflight errors (hard-blocks). Soft warnings flow separately.

    Every check is a container exec (two per command, one per step
    directory), so the whole walk runs on a worker thread: on the
    event loop it froze every other route for the length of the walk.
    """
    return await asyncio.to_thread(
        _flistValidateStepsBlocking, connectionDocker, sContainerId,
        dictWorkflow, dictVariables, iStartStep, setRunStepIndices,
    )


def _flistValidateStepsBlocking(
    connectionDocker, sContainerId, dictWorkflow, dictVariables,
    iStartStep, setRunStepIndices,
):
    """Return the preflight errors; blocks on container I/O."""
    listErrors = []
    sIdConflict = fsDescribeStepIdConflict(
        dictWorkflow, bRequirePresent=True,
    )
    if sIdConflict:
        # Refused BEFORE any step runs: sStepId is the identity the
        # completion merge attaches results to, and running with a
        # duplicate would attribute one step's results to another.
        return [sIdConflict]
    if dictVariables.get(S_EXECUTION_PROFILE_ERROR_KEY):
        return [dictVariables[S_EXECUTION_PROFILE_ERROR_KEY]]
    for iIndex, dictStep in enumerate(dictWorkflow["listSteps"]):
        iStepNumber = iIndex + 1
        if (not _fbStepIncludedInRun(dictStep, iIndex, setRunStepIndices)
                or iStepNumber < iStartStep
                or not fbStepExecutesAnything(dictStep)):
            continue
        sStepDir = workflowManager.fsResolveStepWorkdir(
            dictStep.get("sDirectory", ""), dictVariables,
        )
        iBeforeDirectory = len(listErrors)
        _fnValidateStepDirectory(
            connectionDocker, sContainerId, sStepDir,
            iStepNumber, dictStep["sName"], listErrors,
        )
        if len(listErrors) > iBeforeDirectory:
            # The command check runs "cd <dir> && test -f <script>", so
            # a missing directory makes EVERY command in the step
            # report "command not found" -- consequences of the one
            # fault above, printed as though they were separate
            # problems. One researcher met twelve lines describing two
            # broken directories (2026-09-01). Report the cause; the
            # cascade tells them nothing they can act on.
            continue
        _fnValidateStepCommands(
            connectionDocker, sContainerId, dictStep,
            sStepDir, dictVariables, iStepNumber, listErrors,
        )
    return listErrors


def _flistCollectPreflightWarnings(
    connectionDocker, sContainerId, dictWorkflow, sRunRepoRoot="",
):
    """Return soft preflight warnings — never blocks the run.

    Low disk space surfaces here so the run still starts. The runner
    emits each warning as a ``preflightWarning`` status event before
    executing steps. A negative probe (df unavailable) returns ``[]``.
    ``sRunRepoRoot`` is the root the run's steps resolve against.
    """
    from . import diskSpace
    listWarnings = []
    iEstimatedBytes = int(dictWorkflow.get("iEstimatedOutputBytes", 0) or 0)
    dictWarning = diskSpace.fdictAssertSpaceForOutputs(
        connectionDocker, sContainerId, iEstimatedBytes,
    )
    if dictWarning is not None:
        listWarnings.append(dictWarning["sMessage"])
    listWarnings.extend(
        _flistRefreshConftestsBeforeRun(
            connectionDocker, sContainerId, dictWorkflow, sRunRepoRoot,
        )
    )
    return listWarnings


def _flistRefreshConftestsBeforeRun(
    connectionDocker, sContainerId, dictWorkflow, sRunRepoRoot="",
):
    """Bring each step's conftest and the marker plugin current, or warn.

    The connect-time sweep caches its result for the hub's whole
    process, so it cannot see a conftest that a ``git pull`` or a
    checkout replaced afterwards. A run is when the file's content
    starts to matter, so the probe is repeated here unconditionally.
    Any failure becomes a warning: a bookkeeping file must never
    block a scientific run, and this path already runs inside a
    warnings collector that cannot raise.

    The refresh targets the root the steps RUN under when the caller
    knows it. On the Level 3 shadow lane the workflow's
    ``sProjectRepoPath`` still names the live repository while every
    step runs in the shadow's copy, and the git-ignored plugin must be
    where those tests run.
    """
    from . import conftestManager
    sProjectRepoPath = sRunRepoRoot or dictWorkflow.get("sProjectRepoPath", "")
    listStepDirs = [
        dictStep.get("sDirectory", "")
        for dictStep in dictWorkflow.get("listSteps", [])
        if dictStep.get("sDirectory", "")
    ]
    try:
        return conftestManager.flistRefreshConftestsForRun(
            connectionDocker, sContainerId,
            listStepDirs, sProjectRepoPath,
        )
    except Exception as error:
        return [f"Could not check the test-support files: {error}"]


# ---------------------------------------------------------------------------
# Variable resolution
# ---------------------------------------------------------------------------

def _fdictBuildVariables(dictWorkflow, sWorkdir):
    """Build merged global + step variable dict for resolution."""
    dictGlobalVars = workflowManager.fdictBuildGlobalVariables(
        dictWorkflow, sWorkdir
    )
    dictStepVars = workflowManager.fdictBuildStepVariables(
        dictWorkflow, dictGlobalVars
    )
    dictMerged = dict(dictGlobalVars)
    dictMerged.update(dictStepVars)
    return dictMerged


# ---------------------------------------------------------------------------
# Core command execution
# ---------------------------------------------------------------------------

# The dispatched run a task belongs to. Every container command the run
# starts exports it, and child processes inherit it, so a Stop can find
# THAT run's processes -- and only them -- when several projects run in
# one container. Matching by command name could not: two projects may
# both run "python plot.py".
S_RUN_ID_VARIABLE = "VAIBIFY_RUN_ID"
VAR_RUN_ID = contextvars.ContextVar("sVaibifyRunId", default="")


def fsRunMarkerPrefix(sContainerId):
    """Return the shell prefix exporting this run's id, or ``""``.

    Host projects are stopped through their journaled process groups,
    so only the container lane carries the marker.
    """
    sRunId = VAR_RUN_ID.get()
    if not sRunId or fbIsHostProject(sContainerId):
        return ""
    return f"export {S_RUN_ID_VARIABLE}={sRunId} && "


async def _ftRunCommandList(
    connectionDocker, sContainerId, listCommands,
    sWorkdir, dictVariables, fnStatusCallback, sInvocationScope="",
):
    """Execute commands, return ``(iExitCode, fTotalCpuSeconds)``.

    Each lane measures CPU its own way — the container via the GNU
    ``/usr/bin/time`` wrapper's in-band marker line, the host via the
    ``os.wait4`` reap in ``HostConnection``. Either way the total is
    honest: one command whose reading is ABSENT (``None``) makes the
    total absent, because a partial sum wearing the total's name is a
    measurement nobody took (see ``_ffTotalCpuTime``).

    ``sInvocationScope`` (``"<step label>.<section>"``) names the
    commands for the attestation rerun's evidence: when the rerun lane
    put its evidence context in ``dictVariables``, every non-empty
    command gets its identity, a test command exports its own JUnit
    path, and every exit status is appended to the ledger.
    """
    fTotalCpu = 0.0
    sEnvPrefix = ""
    dictEnvironmentOverlay = None
    dictRerunEvidence = None
    if dictVariables:
        sEnvPrefix = dictVariables.get(S_ENV_PREFIX_KEY, "")
        dictEnvironmentOverlay = dictVariables.get(S_ENV_OVERLAY_KEY)
        dictRerunEvidence = dictVariables.get(S_RERUN_EVIDENCE_KEY)
    iPosition = 0
    for sCommand in listCommands:
        sResolved = workflowManager.fsResolveCommand(
            sCommand, dictVariables
        )
        sInvocationId = ""
        if (dictRerunEvidence is not None and sInvocationScope
                and (sCommand or "").strip()):
            iPosition += 1
            sInvocationId = fsBuildScopedInvocationId(
                sInvocationScope, iPosition)
        iExitCode, fCpu = await _ftRunSingleCommand(
            connectionDocker, sContainerId,
            sCommand, sResolved, sWorkdir, fnStatusCallback,
            sEnvPrefix=sEnvPrefix + fsJunitExportFor(
                dictRerunEvidence, sInvocationId),
            dictEnvironmentOverlay=dictEnvironmentOverlay,
        )
        if sInvocationId:
            dictRerunEvidence["listLedger"].append(
                (sInvocationId, iExitCode))
        fTotalCpu = _ffTotalCpuTime(fTotalCpu, fCpu)
        if iExitCode != 0:
            return (iExitCode, fTotalCpu)
    return (0, fTotalCpu)


async def _ftRunSingleCommand(
    connectionDocker, sContainerId,
    sOriginal, sResolved, sWorkdir, fnStatusCallback,
    sEnvPrefix="", dictEnvironmentOverlay=None,
):
    """Execute one command, return (iExitCode, fCpuSeconds).

    Output is streamed line-by-line via the docker-py low-level exec
    API; ``fnStatusCallback`` receives ``{"sType":"outputBatch",...}``
    events (with per-line fallbacks for non-line traffic) as the
    command produces them, so the in-container ``vaibify-do`` WebSocket
    sees traffic throughout the run without paying per-line frame
    overhead on chatty runs.

    ``sEnvPrefix`` goes OUTSIDE the ``/usr/bin/time`` wrapper, so its
    exports are inherited by the shell the wrapper starts. ``time`` is
    in the default system packages, so the wrapper runs in every
    default image.
    """
    await _fnEmitCommandHeader(
        fnStatusCallback, sOriginal, sResolved
    )
    # No time wrapper on the host. ``/usr/bin/time`` exists on macOS
    # and is the BSD one, which has no ``-f``: the wrapper would exit
    # non-zero before the researcher's command ever ran, so every host
    # step would fail. The container branch keeps it, guarded by its
    # own ``-x`` test for the same reason in reverse. Host CPU comes
    # from the ``os.wait4`` reap instead (ExecResult.fCpuSeconds).
    bHostProject = fbIsHostProject(sContainerId)
    sCpuMarker = f"{_S_CPU_MARKER_STEM}{secrets.token_hex(16)} "
    sTimedCmd = fsRunMarkerPrefix(sContainerId) + sEnvPrefix + (
        sResolved if bHostProject else _fsWrapWithTime(sResolved, sCpuMarker)
    )
    loopMain = asyncio.get_running_loop()
    dictAccum = {"fCpu": 0.0, "sCpuMarker": sCpuMarker}
    fnEmitChunk, fnDrainPending = _ftBuildBatchingEmitter(
        fnStatusCallback, loopMain, dictAccum, bHostProject=bHostProject,
    )
    # The overlay kwarg travels only when an overlay exists (host lane
    # with determinism data); the container call stays byte-identical,
    # and connection doubles modelling the container signature never
    # see an argument the Docker leg does not take.
    dictExecKeywords = {"sWorkdir": sWorkdir}
    if dictEnvironmentOverlay:
        dictExecKeywords["dictEnvironmentOverlay"] = dictEnvironmentOverlay
    errorLost = None
    async with _fcontextWebSocketHeartbeat(fnStatusCallback):
        try:
            tExecResult = await asyncio.to_thread(
                connectionDocker.ftRunInContainerStreamedWithChunks,
                sContainerId, sTimedCmd, fnEmitChunk,
                sLane=S_EXEC_LANE_RESEARCHER_COMMAND,
                **dictExecKeywords,
            )
        except ContainerOutputLostError as error:
            errorLost = error
        finally:
            await fnDrainPending()
    if errorLost is not None:
        await fnStatusCallback({
            "sType": "commandFailed",
            "sCommand": sResolved,
            "sDirectory": sWorkdir,
            "iExitCode": errorLost.iExitCode,
            "sExitExplanation": str(errorLost),
        })
        return (errorLost.iExitCode or 1, None)
    if tExecResult.iExitCode != 0:
        await fnStatusCallback({
            "sType": "commandFailed",
            "sCommand": sResolved,
            "sDirectory": sWorkdir,
            "iExitCode": tExecResult.iExitCode,
            # Stamped here rather than rendered by each surface: the
            # dashboard, the run log and the CLI all report this
            # failure, and a diagnosis written three times is three
            # diagnoses. Empty for codes carrying no standard
            # meaning, where the program's own output is the answer.
            "sExitExplanation": fsExplainExitCode(
                tExecResult.iExitCode, sResolved, bHostProject,
            ),
        })
    if bHostProject:
        return (tExecResult.iExitCode, tExecResult.fCpuSeconds)
    return (tExecResult.iExitCode, dictAccum["fCpu"])


# Coalescing thresholds for the streaming chunk emitter. A subprocess
# emitting at ~100 lines/sec previously produced ~360k WS frames per
# hour; batching collapses that into ~36k while still keeping the
# 100 ms upper bound on perceived latency.
I_BATCH_MAX_LINES = 50
F_BACKGROUND_THREAD_JOIN_SECONDS = 120.0
F_BATCH_MAX_INTERVAL_SECONDS = 0.1


def _ftBuildBatchingEmitter(fnStatusCallback, loopMain, dictAccum, bHostProject=False):
    """Build a ``(fnEmitChunk, fnDrainPending)`` pair that coalesces lines.

    Lines arriving on the worker thread are accumulated into a buffer
    and flushed as a single ``{"sType": "outputBatch", "listLines":
    [...]}`` event when EITHER the buffer reaches ``I_BATCH_MAX_LINES``
    OR a ``loop.call_later`` timer fires ``F_BATCH_MAX_INTERVAL_SECONDS``
    after the first un-flushed line. The timer guarantees a flush even
    when the producer goes idle after one line — without it the buffer
    sat until the next line arrived or the per-command teardown drain
    fired, which on a sporadic chatty step delayed dashboard output by
    seconds.

    ``fnDrainPending`` is an async coroutine that empties the buffer on
    per-command teardown so no lines are stuck after the docker exec
    returns; it must be ``await``-ed from the event-loop thread (the
    same thread that runs the docker ``asyncio.to_thread`` await).
    Errors forwarding a batch (WS closed, MemoryError on a huge
    scientific line, asyncio cancellation) are logged exactly once;
    subsequent chunks become no-ops so the producer worker finishes
    the docker exec instead of tearing the whole run down.
    """
    dictBatch = {
        "listLines": [], "fFirstLineAt": 0.0, "bDisabled": False,
        "handleTimer": None,
    }
    lockBuffer = threading.Lock()

    def fnEmitChunk(sStream, sLine):
        if not bHostProject:
            sLine = _fsAbsorbCpuMarker(sLine, dictAccum)
        if sLine is None or dictBatch["bDisabled"]:
            return
        listToSend, bFirstLine = _ftAppendAndMaybeDrainBatch(
            dictBatch, lockBuffer, sLine,
        )
        if listToSend:
            _fnFlushBatchFromWorker(
                dictBatch, fnStatusCallback, loopMain, listToSend,
            )
        elif bFirstLine:
            _fnScheduleTimerFlush(
                dictBatch, lockBuffer, fnStatusCallback, loopMain,
            )

    async def fnDrainPending():
        _fnCancelTimerFlush(dictBatch)
        with lockBuffer:
            listToSend = dictBatch["listLines"]
            dictBatch["listLines"] = []
            dictBatch["fFirstLineAt"] = 0.0
        if not listToSend or dictBatch["bDisabled"]:
            return
        await _fnFlushBatchFromLoop(
            dictBatch, fnStatusCallback, listToSend,
        )

    return fnEmitChunk, fnDrainPending


def _fnScheduleTimerFlush(
    dictBatch, lockBuffer, fnStatusCallback, loopMain,
):
    """Arm a ``call_later`` on the loop to drain the buffer after the window.

    Runs in the worker thread; uses ``call_soon_threadsafe`` to hand
    the scheduling itself to the event loop thread so ``call_later``
    sees a consistent loop state.
    """
    def fnArm():
        if dictBatch["handleTimer"] is not None:
            return
        dictBatch["handleTimer"] = loopMain.call_later(
            F_BATCH_MAX_INTERVAL_SECONDS,
            lambda: loopMain.create_task(_fnTimerFlush(
                dictBatch, lockBuffer, fnStatusCallback,
            )),
        )
    loopMain.call_soon_threadsafe(fnArm)


def _fnCancelTimerFlush(dictBatch):
    """Cancel any pending timer so a manual flush isn't followed by a stale one."""
    handleTimer = dictBatch.get("handleTimer")
    if handleTimer is not None:
        try:
            handleTimer.cancel()
        except Exception:
            pass
        dictBatch["handleTimer"] = None


async def _fnTimerFlush(dictBatch, lockBuffer, fnStatusCallback):
    """Loop-side timer callback: drain whatever has accumulated."""
    dictBatch["handleTimer"] = None
    with lockBuffer:
        listToSend = dictBatch["listLines"]
        dictBatch["listLines"] = []
        dictBatch["fFirstLineAt"] = 0.0
    if not listToSend or dictBatch["bDisabled"]:
        return
    await _fnFlushBatchFromLoop(
        dictBatch, fnStatusCallback, listToSend,
    )


def _ftAppendAndMaybeDrainBatch(dictBatch, lockBuffer, sLine):
    """Append ``sLine``; return ``(drained_lines, bFirstLine)``.

    ``bFirstLine`` is True when this call started a fresh batch — the
    caller arms the timer-driven flush only on that transition. Any
    size- or stale-time-triggered drain returns a non-empty list and
    the caller cancels the timer separately.
    """
    with lockBuffer:
        bFirstLine = not dictBatch["listLines"]
        if bFirstLine:
            dictBatch["fFirstLineAt"] = time.monotonic()
        dictBatch["listLines"].append(sLine)
        fElapsed = time.monotonic() - dictBatch["fFirstLineAt"]
        bSizeReached = (
            len(dictBatch["listLines"]) >= I_BATCH_MAX_LINES
        )
        bTimeReached = fElapsed >= F_BATCH_MAX_INTERVAL_SECONDS
        if not (bSizeReached or bTimeReached):
            return [], bFirstLine
        listDrained = dictBatch["listLines"]
        dictBatch["listLines"] = []
        dictBatch["fFirstLineAt"] = 0.0
        return listDrained, bFirstLine


def _fnFlushBatchFromWorker(
    dictBatch, fnStatusCallback, loopMain, listLines,
):
    """Ship one batch via ``run_coroutine_threadsafe``; disable on error.

    Called from the docker-py streaming worker thread, NOT the event
    loop thread; ``future.result()`` is therefore safe (it blocks the
    worker while the loop services the coroutine).
    """
    try:
        future = asyncio.run_coroutine_threadsafe(
            fnStatusCallback(
                {"sType": "outputBatch", "listLines": listLines}
            ),
            loopMain,
        )
        future.result()
    except BaseException as error:
        dictBatch["bDisabled"] = True
        logging.getLogger("vaibify").warning(
            "streaming chunk emitter disabled after error: %s",
            error,
        )


async def _fnFlushBatchFromLoop(
    dictBatch, fnStatusCallback, listLines,
):
    """Await one batch directly on the event-loop thread.

    The teardown path runs on the same loop that the docker
    ``asyncio.to_thread`` was awaited on, so we must NOT use
    ``run_coroutine_threadsafe`` + ``.result()`` (which would
    deadlock the loop). Awaiting the coroutine in place is the safe
    equivalent.
    """
    try:
        await fnStatusCallback(
            {"sType": "outputBatch", "listLines": listLines}
        )
    except BaseException as error:
        dictBatch["bDisabled"] = True
        logging.getLogger("vaibify").warning(
            "streaming chunk emitter disabled after error: %s",
            error,
        )


def _ffBuildStreamingChunkEmitter(fnStatusCallback, loopMain, dictAccum):
    """Backwards-compatible shim that flushes after every line.

    Production callers should use :func:`_ftBuildBatchingEmitter` to
    benefit from the per-100ms / 50-line coalescing and the matching
    ``fnDrainPending`` async teardown. This shim exists for callers
    that imported the symbol directly and treat the emitter as a
    one-line-at-a-time forwarder; each emit triggers an immediate
    batch-of-one flush so the dispatched event shape matches the
    production contract (``outputBatch`` with ``listLines``). The
    shim assumes ``loopMain`` is running on a different thread than
    the caller, which is always true for the docker streaming worker
    callbacks and for the legacy emitter tests.
    """
    dictBatch = {"bDisabled": False}

    def fnEmitOne(sStream, sLine):
        sLine = _fsAbsorbCpuMarker(sLine, dictAccum)
        if sLine is None or dictBatch["bDisabled"]:
            return
        _fnFlushBatchFromWorker(
            dictBatch, fnStatusCallback, loopMain, [sLine],
        )

    return fnEmitOne


# Interval in seconds between server-emitted ``wsHeartbeat`` frames
# during a single command. Tuned for the default 60 s F_READ_TIMEOUT on
# the vaibify-do client; tests monkeypatch this constant to drive the
# loop in a fraction of a second.
F_WS_HEARTBEAT_INTERVAL = 15.0


@contextlib.asynccontextmanager
async def _fcontextWebSocketHeartbeat(fnStatusCallback):
    """Emit ``wsHeartbeat`` events on the WS while a command runs.

    Keeps the in-container ``vaibify-do`` socket's per-recv inactivity
    timer reset across multi-minute blocking commands without coupling
    to the underlying docker exec call.
    """
    taskBeat = asyncio.create_task(
        _fnEmitHeartbeatLoop(fnStatusCallback)
    )
    try:
        yield
    finally:
        taskBeat.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await taskBeat


async def _fnEmitHeartbeatLoop(fnStatusCallback):
    """Loop emitting ``wsHeartbeat`` events until cancelled.

    A failed send (closed socket, transient back-pressure exception)
    is logged once and the loop continues. The previous behaviour was
    to ``return`` on first exception, which permanently disabled
    keep-alives for the rest of the command and let the
    ``vaibify-do`` client's per-recv timer fire on long blocking
    docker execs.
    """
    while True:
        await asyncio.sleep(F_WS_HEARTBEAT_INTERVAL)
        try:
            await fnStatusCallback(
                {"sType": "wsHeartbeat", "fEpoch": time.time()}
            )
        except asyncio.CancelledError:
            raise
        except Exception as error:
            logging.getLogger("vaibify").warning(
                "ws heartbeat emit failed (continuing): %s", error,
            )


_S_CPU_MARKER_STEM = "__VAIBIFY_CPU__"
S_CPU_MARKER = f"{_S_CPU_MARKER_STEM} "


def _fsWrapWithTime(sCommand, sCpuMarker=S_CPU_MARKER):
    """Wrap a command with /usr/bin/time to capture CPU usage.

    GNU time executes its arguments directly, with no shell, so the
    researcher's ``cd d && cmd`` became a program called ``cd`` (exit
    127) and ``a && b`` timed only ``a``. The command goes to the exec's
    own shell, quoted as ONE argument; its exit status comes through.
    """
    sShellInvocation = f"/bin/bash -c {fsShellQuote(sCommand)}"
    return (
        f"{{ if [ -x /usr/bin/time ]; then "
        f"/usr/bin/time -f '{sCpuMarker}%U %S' "
        f"{sShellInvocation}; else {sCommand}; fi; }} 2>&1"
    )


def _fsAbsorbCpuMarker(sLine, dictAccum):
    """Record a CPU marker in ``sLine``; return the text to forward.

    GNU time writes its marker straight after the command's last output,
    so an unterminated final line arrives glued to it. The marker is
    split off and the text kept; ``None`` means only the marker was there.
    ``dictAccum`` names the command's own marker, new for each command,
    so a program that prints one like it keeps its line and its timing.
    """
    sCpuMarker = dictAccum.get("sCpuMarker", S_CPU_MARKER)
    iMarker = sLine.find(sCpuMarker)
    if iMarker < 0:
        return sLine
    dictAccum["fCpu"] = _ffParseCpuTime(sLine[iMarker:], sCpuMarker)
    return sLine[:iMarker] or None


def _ffParseCpuTime(sOutput, sCpuMarker=S_CPU_MARKER):
    """Extract user+system CPU seconds from time output."""
    for sLine in sOutput.splitlines():
        if sLine.startswith(sCpuMarker):
            listParts = sLine.split()
            try:
                fUser = float(listParts[1])
                fSystem = float(listParts[2])
                return fUser + fSystem
            except (IndexError, ValueError):
                pass
    return 0.0


# ---------------------------------------------------------------------------
# Step running helpers
# ---------------------------------------------------------------------------

async def ftRunStepCommands(
    connectionDocker, sContainerId, dictStep,
    sWorkdir, dictVariables, fnStatusCallback,
    iStepNumber=0, sRunMode="full", sStepLabel="",
):
    """Run a single step's commands sequentially in its directory.

    ``sRunMode`` gates which sections execute, always in this order:

    * ``full`` (the default) and the attestation rerun: data, then
      plots, then tests. A ``bPlotOnly`` step skips its data, except
      in the rerun.
    * ``dataOnly``: data, then tests.
    * ``plotsOnly``: plots only.

    Tests run last so they judge the plots the step has just drawn: a
    plot drawn after the tests' run is newer than that run, and the
    poll then reads the run as out of date. A section runs only when
    the one before it succeeded: a data failure ends the step, and a
    plot failure leaves the tests unrun, with no new result recorded.
    The step's exit code is the plot section's, or the data section's
    when that fails or no plot section runs; failing tests never fail
    the step.
    """
    from .pipelineTestRunner import _fiRunTestCommands

    sStepDirectory = workflowManager.fsResolveStepWorkdir(
        dictStep.get("sDirectory", sWorkdir), dictVariables,
    )
    sPlotDirectory = dictVariables.get("sPlotDirectory", "Plot")
    await asyncio.to_thread(
        connectionDocker.ftResultExecuteCommand,
        sContainerId,
        f"mkdir -p {fsShellQuote(sPlotDirectory)}",
    )
    iExitCode, fCpuTime = 0, 0.0
    if sRunMode != "plotsOnly":
        iExitCode, fCpuTime = await _ftRunSetupIfNeeded(
            connectionDocker, sContainerId, dictStep,
            sStepDirectory, dictVariables, fnStatusCallback,
            bIgnorePlotOnly=(sRunMode == S_RUN_MODE_RERUN),
            sInvocationScope=f"{sStepLabel}.data" if sStepLabel else "",
        )
        if iExitCode != 0:
            return (iExitCode, fCpuTime)
        if not dictStep.get("bPlotOnly") or sRunMode == S_RUN_MODE_RERUN:
            await outputProvenance.fnRecordSectionProvenance(
                connectionDocker, sContainerId, dictStep, dictVariables,
                "data")
    if sRunMode != "dataOnly":
        iExitCode, fPlotCpu = await _ftRunCommandList(
            connectionDocker, sContainerId,
            dictStep.get("saPlotCommands", []),
            sStepDirectory, dictVariables, fnStatusCallback,
            sInvocationScope=f"{sStepLabel}.plot" if sStepLabel else "",
        )
        fCpuTime = _ffTotalCpuTime(fCpuTime, fPlotCpu)
        if iExitCode == 0:
            await outputProvenance.fnRecordSectionProvenance(
                connectionDocker, sContainerId, dictStep, dictVariables,
                "plot")
    if sRunMode == "plotsOnly":
        return (iExitCode, fCpuTime)
    if iExitCode != 0:
        if _flistResolveTestCommands(dictStep):
            await fnStatusCallback({
                "sType": "output",
                "sLine": "Tests not run: the plot commands failed.",
            })
        return (iExitCode, fCpuTime)
    await _fiRunTestCommands(
        connectionDocker, sContainerId, dictStep,
        sStepDirectory, dictVariables, fnStatusCallback,
        iStepNumber, sStepLabel=sStepLabel,
    )
    return (iExitCode, fCpuTime)


def _ffTotalCpuTime(fFirst, fSecond):
    """Add two CPU readings, either of which may be ABSENT (None).

    A reading can be absent: host runs measured nothing at all before
    the ``os.wait4`` reap existed (``/usr/bin/time -f`` is a GNU
    spelling that BSD ``time`` rejects), and still record ``None``
    when a step is killed or the reap is lost. Adding two readings
    blindly therefore raised ``TypeError: unsupported operand type(s)
    for +: 'NoneType' and 'NoneType'`` on every host step that reached
    the plot phase — which aborted the run AFTER the step's command had
    already succeeded, so the researcher saw "Pipeline Failed" for work
    that had completed, and the log was never written because the
    finalizer never ran.

    An absent part makes the TOTAL absent, never a partial sum
    presented as a whole: reporting the plot phase's CPU as the step's
    CPU would be a smaller number wearing a bigger number's name.
    """
    if fFirst is None or fSecond is None:
        return None
    return fFirst + fSecond


async def _ftRunSetupIfNeeded(
    connectionDocker, sContainerId, dictStep,
    sStepDirectory, dictVariables, fnStatusCallback,
    bIgnorePlotOnly=False, sInvocationScope="",
):
    """Run data analysis commands unless bPlotOnly is True.

    ``bIgnorePlotOnly`` is set only by the attestation rerun.
    """
    if dictStep.get("bPlotOnly", False) and not bIgnorePlotOnly:
        return (0, 0.0)
    return await _ftRunCommandList(
        connectionDocker, sContainerId,
        dictStep.get("saDataCommands", []),
        sStepDirectory, dictVariables, fnStatusCallback,
        sInvocationScope=sInvocationScope,
    )


# ---------------------------------------------------------------------------
# Output discovery and verification
# ---------------------------------------------------------------------------

_I_DISCOVERY_DEFAULT_MAX_DEPTH = 1
_I_DISCOVERY_MAX_FILES = 5


def _fiDiscoveryMaxDepthForStep(dictStep):
    """Return the snapshot recursion depth for a step (override or default)."""
    iDepth = dictStep.get("iDiscoveryMaxDepth")
    if isinstance(iDepth, int) and iDepth > 0:
        return iDepth
    return _I_DISCOVERY_DEFAULT_MAX_DEPTH


async def _fsetSnapshotDirectory(
    connectionDocker, sContainerId, sDirectory, iMaxDepth,
):
    """Return a set of file paths up to ``iMaxDepth`` levels deep."""
    iExit, sOutput = await asyncio.to_thread(
        connectionDocker.ftResultExecuteCommand,
        sContainerId,
        f"find {fsShellQuote(sDirectory)} -maxdepth {iMaxDepth} "
        f"-type f 2>/dev/null",
    )
    if iExit != 0 or not sOutput.strip():
        return set()
    return set(sOutput.strip().splitlines())


def _flistFilterUnexpectedFiles(setNewFiles, sDirectory, dictStep):
    """Return list of unexpected output file dicts from new files."""
    setExpected = set()
    for sKey in ("saOutputDataFiles", "saPlotFiles"):
        for sFile in dictStep.get(sKey, []):
            setExpected.add(sFile)
    listUnexpected = []
    for sFile in sorted(setNewFiles):
        sRelative = sFile
        if sFile.startswith(sDirectory + "/"):
            sRelative = sFile[len(sDirectory) + 1:]
        bExpected = sRelative in setExpected or sFile in setExpected
        if not bExpected:
            listUnexpected.append({
                "sFilePath": sRelative,
                "bExpected": False,
            })
    return listUnexpected


def _ftCapDiscoveredFiles(listUnexpected):
    """Return ``(listCapped, iTotal)`` slicing to ``_I_DISCOVERY_MAX_FILES``."""
    iTotal = len(listUnexpected)
    return listUnexpected[:_I_DISCOVERY_MAX_FILES], iTotal


async def _fnEmitDiscoveredOutputs(
    connectionDocker, sContainerId, sDirectory,
    setFilesBefore, dictStep, iStepNumber, fnStatusCallback,
):
    """Diff directory and emit discovered output files (capped for UI)."""
    iMaxDepth = _fiDiscoveryMaxDepthForStep(dictStep)
    setFilesAfter = await _fsetSnapshotDirectory(
        connectionDocker, sContainerId, sDirectory, iMaxDepth,
    )
    setNewFiles = setFilesAfter - setFilesBefore
    if not setNewFiles:
        return
    listUnexpected = _flistFilterUnexpectedFiles(
        setNewFiles, sDirectory, dictStep)
    if not listUnexpected:
        return
    listCapped, iTotal = _ftCapDiscoveredFiles(listUnexpected)
    await fnStatusCallback({
        "sType": "discoveredOutputs",
        "iStepNumber": iStepNumber,
        "listDiscovered": listCapped,
        "iTotalDiscovered": iTotal,
    })


# A per-step output-existence check is one cheap typed read; 30s is
# generous. The bound exists so a stalled container read surfaces as a
# loud unverified result instead of an invisible, unbounded hang.
_F_VERIFY_STEP_EXEC_TIMEOUT_SECONDS = 30.0


async def _fbVerifyStepOutputs(
    connectionDocker, sContainerId,
    dictStep, dictVars, sWorkdir, fnStatusCallback,
):
    """Return True if every output file for a step exists; one exec total.

    Writes the absolute paths into a temp file in the container, then
    runs a single ``xargs`` invocation that prints each path that
    exists. The set difference identifies missing files. Replaces the
    prior pattern of one ``test -f`` exec per file (3000+ execs for a
    1000-step × 3-output workflow).
    """
    sStepDirectory = workflowManager.fsResolveStepWorkdir(
        dictStep.get("sDirectory", sWorkdir), dictVars,
    )
    listAbsolutePaths = _flistBuildStepOutputAbsPaths(
        dictStep, dictVars, sStepDirectory,
    )
    if not listAbsolutePaths:
        return True
    try:
        setMissing = await asyncio.wait_for(
            asyncio.to_thread(
                _fsetMissingPathsBatched,
                connectionDocker, sContainerId, listAbsolutePaths,
            ),
            timeout=_F_VERIFY_STEP_EXEC_TIMEOUT_SECONDS,
        )
    except asyncio.TimeoutError:
        # A stalled container exec must NEVER hang the whole verify
        # forever (the reported 2h33m no-completion incident). Report
        # the step as unverifiable and let verify finish and emit its
        # completion, exactly as the OSError degradation does. This is
        # an abnormal condition, so it rides a distinct event type the
        # dashboard raises as a warning toast rather than burying in
        # the log.
        await fnStatusCallback({
            "sType": "verifyTimeout",
            "sLine": (
                "Verification timed out checking outputs for step "
                + repr(dictStep.get("sName", "?"))
                + " after "
                + str(int(_F_VERIFY_STEP_EXEC_TIMEOUT_SECONDS))
                + "s — reporting it unverified rather than hanging."
            ),
        })
        return False
    if setMissing:
        sFirstMissing = next(
            sPath for sPath in listAbsolutePaths if sPath in setMissing
        )
        await fnStatusCallback(
            {"sType": "output", "sLine": f"Missing: {sFirstMissing}"}
        )
        return False
    return True


def _flistBuildStepOutputAbsPaths(dictStep, dictVars, sStepDirectory):
    """Resolve a step's output files into absolute container paths."""
    listOutputFiles = (
        dictStep.get("saPlotFiles", [])
        + dictStep.get("saOutputDataFiles", [])
    )
    listAbsolute = []
    for sOutputFile in listOutputFiles:
        sResolved = workflowManager.fsResolveVariables(
            sOutputFile, dictVars,
        )
        listAbsolute.append(_fsAbsoluteWithinStepDir(
            sResolved, sStepDirectory,
        ))
    return listAbsolute


def _fsAbsoluteWithinStepDir(sPath, sStepDirectory):
    """Return sPath rooted at sStepDirectory when it is repo-relative."""
    if sPath.startswith("/"):
        return sPath
    if not sStepDirectory:
        return sPath
    return posixpath.normpath(posixpath.join(sStepDirectory, sPath))


def _fsetMissingPathsBatched(
    connectionDocker, sContainerId, listAbsolutePaths,
):
    """Return the set of absolute paths absent from the container.

    ONE TYPED READ, and it used to be a write plus two execs: the path
    list went into a per-call ``/tmp/vaibifyVerify.<uuid>.list`` via
    tar, an ``xargs`` printed the paths that existed, and an ``rm -f``
    cleaned up. That is a container mutation on the core RUN path,
    performed to answer a question about existence -- and the batched
    existence probe already answers exactly that question, from a
    program the adapter builds, on both the container and the host leg.
    The uuid-per-call pathfile existed because two interleaved verifies
    truncated each other's file; with no file there is nothing to
    interleave.

    A failed read degrades to "all missing" so a broken container fails
    loud rather than silently passing verification.
    """
    try:
        listPresent = connectionDocker.flistContainerPathsExist(
            sContainerId, list(listAbsolutePaths),
        )
    except OSError:
        return set(listAbsolutePaths)
    return {
        sPath for sPath, bExists
        in zip(listAbsolutePaths, listPresent) if not bExists
    }


async def _fbVerifyStepList(
    connectionDocker, sContainerId, dictWorkflow,
    sWorkdir, fnStatusCallback,
):
    """Verify outputs for every step, returning True if all present.

    The variables are the RUN's, not a lighter set of its own: a
    templated plot path must be looked for where the run wrote it (the
    plot directory under the repo root, the figure type lowercased).
    """
    dictVars = _fdictBuildVariables(dictWorkflow, sWorkdir)
    bAllPresent = True
    for iIndex, dictStep in enumerate(dictWorkflow["listSteps"]):
        bStepOk = await _fbVerifyStepOutputs(
            connectionDocker, sContainerId,
            dictStep, dictVars, sWorkdir, fnStatusCallback,
        )
        await _fnEmitStepResult(
            fnStatusCallback, iIndex + 1, 0 if bStepOk else 1
        )
        if not bStepOk:
            bAllPresent = False
    return bAllPresent


# ---------------------------------------------------------------------------
# Dependency and skip checks
# ---------------------------------------------------------------------------

def _fbShouldRunStep(
    dictStep, iStepNumber, iStartStep, setRunStepIndices=None,
):
    """Return True if this step should be executed.

    When ``setRunStepIndices`` is supplied (non-None), only those
    0-based indices run; ``bRunEnabled`` is ignored for that run.
    Otherwise the step's persisted ``bRunEnabled`` flag controls
    inclusion.
    """
    if iStepNumber < iStartStep:
        return False
    return _fbStepIncludedInRun(
        dictStep, iStepNumber - 1, setRunStepIndices,
    )


def _fbStepIncludedInRun(dictStep, iIndex, setRunStepIndices):
    """Return True when this step is in scope for the current run."""
    if setRunStepIndices is not None:
        return iIndex in setRunStepIndices
    return dictStep.get("bRunEnabled", True)


async def _fsMissingDependencyFile(
    connectionDocker, sContainerId, dictStep, dictVariables,
):
    """Return the first missing dependency path, or empty string."""
    import re
    listAllCommands = (
        dictStep.get("saDataCommands", [])
        + dictStep.get("saPlotCommands", [])
        + dictStep.get("saSetupCommands", [])
        + dictStep.get("saCommands", [])
    )
    setChecked = set()
    for sCommand in listAllCommands:
        for sMatch in re.findall(
            r"\{(Step\d+\.\w+|step:[^.}\s]+\.\w+)\}", sCommand,
        ):
            if sMatch in setChecked:
                continue
            setChecked.add(sMatch)
            sPath = dictVariables.get(sMatch, "")
            if not sPath:
                continue
            sQuoted = fsShellQuote(sPath)
            iExitCode, _ = await asyncio.to_thread(
                connectionDocker.ftResultExecuteCommand,
                sContainerId, f"test -f {sQuoted}"
            )
            if iExitCode != 0:
                return sPath
    return ""


# ---------------------------------------------------------------------------
# Dependency check with banner
# ---------------------------------------------------------------------------

async def _fiCheckDependencies(
    connectionDocker, sContainerId, dictStep,
    dictVariables, iStepNumber, fnStatusCallback,
    sStepLabel=None,
):
    """Return 1 if dependencies are missing, 0 otherwise."""
    sStepMissing = await _fsMissingDependencyFile(
        connectionDocker, sContainerId, dictStep, dictVariables
    )
    if not sStepMissing:
        return 0
    if sStepLabel is None:
        sStepLabel = f"{iStepNumber:02d}"
    sStepName = dictStep.get("sName", f"Step {iStepNumber}")
    await fnStatusCallback({
        "sType": "output",
        "sLine": f"SKIPPED: Step {sStepLabel} - "
                 f"{sStepName} (dependency not found: "
                 f"{sStepMissing})",
    })
    await fnStatusCallback({
        "sType": "stepFail", "iStepNumber": iStepNumber,
        "iExitCode": 1,
    })
    return 1


# ---------------------------------------------------------------------------
# Single-step execution
# ---------------------------------------------------------------------------

async def _fiRunOneStep(
    connectionDocker, sContainerId, dictStep,
    iStepNumber, sWorkdir, dictVariables, fnStatusCallback,
    sStepLabel=None, sRunMode="full", fWallClockBudgetSeconds=0.0,
    fdictCommitProvenance=None, dictMarkerContext=None,
    dictTaintState=None,
):
    """Run a single automatic step with timing and result.

    ``fWallClockBudgetSeconds`` is the resolved per-step budget (0 = no
    budget). It rides the ``stepStarted`` event so the state writer can
    stamp it next to the step start time; the poll then flags an
    over-budget step live without re-reading the workflow.
    """
    iDepResult = await _fiCheckDependencies(
        connectionDocker, sContainerId, dictStep,
        dictVariables, iStepNumber, fnStatusCallback,
        sStepLabel=sStepLabel,
    )
    if iDepResult != 0:
        return iDepResult
    sStepName = dictStep.get("sName", f"Step {iStepNumber}")
    await _fnEmitBanner(
        fnStatusCallback, iStepNumber, sStepName, sStepLabel,
    )
    await fnStatusCallback({
        "sType": "stepStarted", "iStepNumber": iStepNumber,
        "fWallClockBudgetSeconds": fWallClockBudgetSeconds,
    })
    return await _fiExecuteAndRecord(
        connectionDocker, sContainerId, dictStep,
        iStepNumber, sWorkdir, dictVariables, fnStatusCallback,
        sRunMode=sRunMode,
        fdictCommitProvenance=fdictCommitProvenance,
        dictMarkerContext=dictMarkerContext,
        dictTaintState=dictTaintState,
        sStepLabel=sStepLabel,
    )


async def _fiExecuteAndRecord(
    connectionDocker, sContainerId, dictStep,
    iStepNumber, sWorkdir, dictVariables, fnStatusCallback,
    sRunMode="full", fdictCommitProvenance=None, dictMarkerContext=None,
    dictTaintState=None, sStepLabel=None,
):
    """Execute step commands, record timing, emit results.

    A step declaring remote data runs inside the marker bracket (spec
    §4.6): publish → execute → provenance commit → clear. The publish
    fails CLOSED — no durable marker, no execution — and the clear
    happens only when the step exited 0, every declared file was
    examined, and the record merge committed without refusals; any
    other ending leaves the marker set on disk for reconciliation.
    ``dictMarkerContext`` is None for direct library callers, the
    same stated remainder as the commit lane.

    ``dictTaintState`` is the run's shared taint record (ruling R6).
    Whether THIS step wears the downstream mark is decided by the
    state at entry — a step's own degradation marks its successors,
    never itself, whose own events already say what happened.
    """
    import time
    bDownstreamOfDegraded = bool(
        dictTaintState and dictTaintState.get("bDegradedUpstream"),
    )
    listRemotePaths = workflowManager.flistStepRemoteDataPaths(dictStep)
    bMarkerLane = bool(listRemotePaths) and dictMarkerContext is not None
    if bMarkerLane:
        dictPublish = await asyncio.to_thread(
            stateManager.fdictPublishRemoteDataMarker,
            connectionDocker, sContainerId,
            dictMarkerContext["sStatePath"],
            dictMarkerContext["sWorkflowKey"],
            dictStep.get("sStepId", ""), listRemotePaths,
        )
        if not dictPublish["bPublished"]:
            await fnStatusCallback({
                "sType": "stepMarkerRefused",
                "iStepNumber": iStepNumber,
                "sDetail": dictPublish["sDetail"],
            })
            _fnMarkProvenanceTaint(dictTaintState)
            await _fnEmitStepResult(
                fnStatusCallback, iStepNumber, 1,
                bDownstreamOfDegradedProvenance=bDownstreamOfDegraded,
            )
            return 1
    fStartTime = time.time()
    sStepDir = workflowManager.fsResolveStepWorkdir(
        dictStep.get("sDirectory", sWorkdir), dictVariables,
    )
    await asyncio.to_thread(
        workflowManager.flistCleanStepScratchDirs,
        connectionDocker, sContainerId, dictStep, dictVariables,
    )
    setFilesBefore = await _fsetSnapshotDirectory(
        connectionDocker, sContainerId, sStepDir,
        _fiDiscoveryMaxDepthForStep(dictStep),
    )
    bRebuilds = upstreamConsumption.fbRunRebuildsEveryOutput(
        dictStep, sRunMode)
    dictUpstreamBefore = (
        await upstreamConsumption.fdictHashUpstreamFiles(
            connectionDocker, sContainerId, dictVariables, iStepNumber)
        if bRebuilds else {})
    iExitCode, fCpuTime = await ftRunStepCommands(
        connectionDocker, sContainerId,
        dictStep, sWorkdir, dictVariables, fnStatusCallback,
        iStepNumber=iStepNumber, sRunMode=sRunMode,
        sStepLabel=sStepLabel or "",
    )
    dictPriorStats = dictStep.get("dictRunStats")
    _fnRecordRunStats(
        dictStep, fStartTime, fCpuTime, iExitCode=iExitCode,
        bDeterminismApplied=dictVariables.get(S_DETERMINISM_APPLIED_KEY),
    )
    dictRunStats = dictStep["dictRunStats"]
    upstreamConsumption.fnKeepLastRecord(dictStep, dictPriorStats)
    if iExitCode == 0 and dictUpstreamBefore:
        dictRunStats[S_CONSUMED_UPSTREAM_DIGESTS_KEY] = (
            upstreamConsumption.fdictConfirmConsumedDigests(
                dictUpstreamBefore,
                await upstreamConsumption.fdictHashUpstreamFiles(
                    connectionDocker, sContainerId, dictVariables,
                    iStepNumber)))
        dictStep["dictRunStats"] = dictRunStats
    await fnStatusCallback({
        "sType": "stepStats", "iStepNumber": iStepNumber,
        "dictRunStats": dictRunStats,
    })
    dictProvenance = await _fdictRecordRemoteDataProvenance(
        connectionDocker, sContainerId, dictStep,
        dictVariables, iStepNumber, fnStatusCallback,
        fdictCommitProvenance=fdictCommitProvenance,
        dictTaintState=dictTaintState,
    )
    if bMarkerLane:
        await _fnSettleRemoteDataMarker(
            connectionDocker, sContainerId, dictMarkerContext,
            dictStep, iStepNumber, iExitCode, dictProvenance,
            fnStatusCallback, dictTaintState=dictTaintState,
        )
    await _fnEmitDiscoveredOutputs(
        connectionDocker, sContainerId, sStepDir,
        setFilesBefore, dictStep, iStepNumber, fnStatusCallback,
    )
    await _fnEmitStepResult(
        fnStatusCallback, iStepNumber, iExitCode,
        bDownstreamOfDegradedProvenance=bDownstreamOfDegraded,
    )
    return iExitCode


async def _fdictRecordRemoteDataProvenance(
    connectionDocker, sContainerId, dictStep, dictVariables,
    iStepNumber, fnStatusCallback, fdictCommitProvenance=None,
    dictTaintState=None,
):
    """Refresh listRemoteData provenance and commit it durably.

    Runs on EVERY exit of a step declaring remote data, not only exit
    0: a step whose download succeeds and whose later command fails
    used to record nothing, which is the "no pull boundary" hole of
    spec §4.5 — the files are on disk either way, and provenance
    describes the files.

    One docker exec hashes every declared remote-pulled file; each
    record's ``sSha256`` updates and ``sDigestBecameCurrentUtc`` is
    stamped when the content changed or was hashed for the first
    time. An unchanged file keeps its existing stamp, a failed or
    missing hash leaves the record untouched — provenance never
    guesses. ``sSourceUrl`` is user-DECLARED metadata throughout:
    vaibify does not observe the download and cannot attest that the
    bytes came from it.

    ``fdictCommitProvenance`` is the server-built record-unit
    committer (``provenanceCommitter``): the refreshed records are
    committed to the CURRENT project.json now, during the run, so a
    later crash cannot leave pulled data with no record of its
    origin. ``None`` — direct library callers and tests with no live
    session cache — refreshes in memory only, as before. Returns the
    outcome for the marker protocol: ``{"dictCommitOutcome",
    "listUnexaminedPaths"}``, or ``None`` when the step declares no
    remote data. The fresh data is NOT auto-committed to git: it
    flows through the normal badges / commit-canonical review.
    """
    listPaths = workflowManager.flistStepRemoteDataPaths(dictStep)
    if not listPaths:
        return None
    sRepoRoot = (dictVariables or {}).get("sRepoRoot", "")
    if not sRepoRoot:
        return None
    dictShaByPath = await asyncio.to_thread(
        _fdictHashRemoteDataFiles,
        connectionDocker, sContainerId, sRepoRoot, listPaths,
    )
    if _fbApplyRemoteDataHashes(dictStep, dictShaByPath):
        await fnStatusCallback({
            "sType": "remoteDataRecorded",
            "iStepNumber": iStepNumber,
            "listRemoteData": dictStep.get("listRemoteData", []),
        })
    dictCommitOutcome = None
    if fdictCommitProvenance is not None:
        dictCommitOutcome = fdictCommitProvenance(
            dictStep.get("sStepId", ""),
            dictStep.get("listRemoteData", []) or [],
        )
        if dictCommitOutcome.get("listRefusals") or (
            not dictCommitOutcome.get("bCommitted")
        ):
            _fnMarkProvenanceTaint(dictTaintState)
            await fnStatusCallback({
                "sType": "provenanceDegraded",
                "iStepNumber": iStepNumber,
                "sDetail": dictCommitOutcome.get("sDetail", ""),
                "listRefusals": dictCommitOutcome.get(
                    "listRefusals", [],
                ),
            })
    return {
        "dictCommitOutcome": dictCommitOutcome,
        "listUnexaminedPaths": [
            sPath for sPath in listPaths if sPath not in dictShaByPath
        ],
    }


async def _fnSettleRemoteDataMarker(
    connectionDocker, sContainerId, dictMarkerContext, dictStep,
    iStepNumber, iExitCode, dictProvenance, fnStatusCallback,
    dictTaintState=None,
):
    """Clear the pull marker only when its guarantee was earned.

    The clear conditions are the spec's, verbatim (§4.5): the step
    exited 0, every declared file was examined (a missing hash is an
    unexamined file), and the record merge committed with no
    refusals. Everything else — command failure, unexamined files, a
    refused or failed commit, a failed clear — leaves the marker set
    ON DISK and says so, because a cleared marker is a claim that the
    pulled data is fully documented.
    """
    dictCommitOutcome = (dictProvenance or {}).get(
        "dictCommitOutcome",
    ) or {}
    listUnexamined = (dictProvenance or {}).get(
        "listUnexaminedPaths",
        workflowManager.flistStepRemoteDataPaths(dictStep),
    )
    sRetainReason = ""
    if iExitCode != 0:
        sRetainReason = (
            f"the step exited {iExitCode}; its pulled files may not "
            "all be the ones examined"
        )
    elif listUnexamined:
        sRetainReason = (
            "declared files were never examined: "
            + ", ".join(listUnexamined)
        )
    elif dictCommitOutcome.get("bCommitted") is not True:
        sRetainReason = dictCommitOutcome.get(
            "sDetail", "",
        ) or "the record merge never committed"
    elif dictCommitOutcome.get("listRefusals"):
        sRetainReason = "records were refused: " + "; ".join(
            dictRefusal.get("sReason", "")
            for dictRefusal in dictCommitOutcome["listRefusals"]
        )
    if not sRetainReason:
        dictClear = await asyncio.to_thread(
            stateManager.fdictClearRemoteDataMarker,
            connectionDocker, sContainerId,
            dictMarkerContext["sStatePath"],
            dictMarkerContext["sWorkflowKey"],
            dictStep.get("sStepId", ""),
        )
        if dictClear["bCleared"]:
            return
        sRetainReason = dictClear["sDetail"]
    _fnMarkProvenanceTaint(dictTaintState)
    await fnStatusCallback({
        "sType": "remoteDataMarkerRetained",
        "iStepNumber": iStepNumber,
        "sReason": sRetainReason,
    })


def _fnMarkProvenanceTaint(dictTaintState):
    """Record a degradation so later executed steps wear the mark.

    Set beside each degradation EVENT emit — the event is the
    authority on what counts as degraded, and this record is only its
    shadow for the steps that run afterwards (ruling R6).
    """
    if dictTaintState is not None:
        dictTaintState["bDegradedUpstream"] = True


def _fdictHashRemoteDataFiles(
    connectionDocker, sContainerId, sRepoRoot, listRelPaths,
):
    """Return {repoRelPath: sha256} for the paths that exist; one exec."""
    listQuoted = [
        fsShellQuote(posixpath.join(sRepoRoot, sRelPath))
        for sRelPath in listRelPaths
    ]
    sCommand = (
        "sha256sum -- " + " ".join(listQuoted) + " 2>/dev/null || true"
    )
    _iExit, sOutput = connectionDocker.ftResultExecuteCommand(
        sContainerId, sCommand, sLane=S_EXEC_LANE_INTEGRITY_READ,
    )
    dictResult = {}
    sPrefix = sRepoRoot.rstrip("/") + "/"
    for sLine in (sOutput or "").splitlines():
        listParts = sLine.split(None, 1)
        if len(listParts) != 2:
            continue
        sSha = listParts[0].strip()
        sAbsPath = listParts[1].strip()
        if len(sSha) != 64:
            continue
        if sAbsPath.startswith(sPrefix):
            dictResult[sAbsPath[len(sPrefix):]] = sSha
    return dictResult


def _fbApplyRemoteDataHashes(dictStep, dictShaByPath):
    """Update the digest and its timestamp; True when anything moved.

    The timestamp records when this digest BECAME CURRENT, which is
    the only thing the surrounding code observes. It is not a
    retrieval time — nothing here watches a download, arbitrary
    commands may have run between any fetch and this hash, and the
    file may never have been downloaded at all. It is not a
    last-hashed time either: an unchanged file is re-hashed on every
    run and deliberately keeps its existing stamp, because the digest
    did not become current again.
    """
    from datetime import datetime, timezone
    sNowUtc = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    bChanged = False
    for dictRemote in dictStep.get("listRemoteData", []) or []:
        if not isinstance(dictRemote, dict):
            continue
        sSha = dictShaByPath.get(dictRemote.get("sPath", ""))
        if not sSha:
            continue
        if dictRemote.get("sSha256") != sSha:
            dictRemote["sSha256"] = sSha
            dictRemote[S_DIGEST_TIMESTAMP_KEY] = sNowUtc
            bChanged = True
    return bChanged


# ---------------------------------------------------------------------------
# Main orchestration loop
# ---------------------------------------------------------------------------

async def _fiRunStepList(
    connectionDocker, sContainerId,
    dictWorkflow, sWorkdir, dictVariables, fnStatusCallback,
    iStartStep=1, dictInteractive=None, sRunMode="full",
    setRunStepIndices=None, fdictCommitProvenance=None,
    dictMarkerContext=None,
):
    """Iterate steps, pausing at interactive ones."""
    from .interactiveSteps import _fiHandleInteractiveStep

    iFinalExitCode = 0
    # One taint record for the whole run (ruling R6): the moment any
    # step's remote-data documentation degrades — marker refused,
    # records refused, marker retained — every LATER executed step
    # wears the downstream mark on its result event. The record is
    # mutable and shared so the degradation emitters deep in the step
    # machinery can set it without threading a return value back up.
    dictTaintState = {"bDegradedUpstream": False}
    for iIndex, dictStep in enumerate(dictWorkflow["listSteps"]):
        iStepNumber = iIndex + 1
        if not _fbShouldRunStep(
            dictStep, iStepNumber, iStartStep, setRunStepIndices,
        ):
            continue
        sStepLabel = fsLabelFromStepIndex(dictWorkflow, iIndex)
        if fbStepIsInteractive(dictStep):
            iExitCode = await _fiHandleInteractiveStep(
                connectionDocker, sContainerId, dictStep,
                iStepNumber, fnStatusCallback, dictInteractive,
            )
        else:
            fBudget = workflowManager.ffResolveStepWallClockBudget(
                dictWorkflow, dictStep,
            )
            iExitCode = await _fiRunOneStep(
                connectionDocker, sContainerId, dictStep,
                iStepNumber, sWorkdir, dictVariables,
                fnStatusCallback, sStepLabel=sStepLabel,
                sRunMode=sRunMode, fWallClockBudgetSeconds=fBudget,
                fdictCommitProvenance=fdictCommitProvenance,
                dictMarkerContext=dictMarkerContext,
                dictTaintState=dictTaintState,
            )
        if iExitCode != 0:
            iFinalExitCode = iExitCode
    return iFinalExitCode


def _fdictBuildMarkerContext(sWorkflowPath):
    """Return the pull marker's durable home, or None with no path.

    None means "no marker lane" — the direct-library remainder. A
    real path that resolves to no repo or no key still returns a
    context, whose EMPTY fields make the publish refuse: a production
    run must fail closed, never silently skip the marker.
    """
    if not sWorkflowPath:
        return None
    sRepoPath = workflowManager.fsDeriveProjectRepoPathFromWorkflow(
        sWorkflowPath,
    )
    return {
        "sStatePath": stateManager.fsStatePathFromRepo(sRepoPath),
        "sWorkflowKey": stateManager.fsWorkflowKeyFromPath(
            sWorkflowPath, sRepoPath,
        ),
    }


def _ftInitializeRunState(
    connectionDocker, sContainerId, dictWorkflow,
    sAction, sLogPath, sWorkflowPath="",
):
    """Build initial run state and start the single-writer thread.

    Returns ``(dictState, stateWriter)``. The writer owns the only
    docker I/O for ``pipeline_state.json``; producers (heartbeat,
    flushing callback, finalize) enqueue updates so docker hiccups
    never starve the heartbeat thread.
    """
    iStepCount = len(dictWorkflow.get("listSteps", []))
    dictState = pipelineState.fdictBuildInitialState(
        sAction, sLogPath, iStepCount, iRunnerPid=os.getpid(),
        sWorkflowPath=sWorkflowPath,
        sProjectRepoPath=dictWorkflow.get("sProjectRepoPath", ""),
    )
    stateWriter = pipelineState.StateWriter(
        connectionDocker, sContainerId, dictState,
    )
    stateWriter.fnStart()
    return dictState, stateWriter


async def _fiRunStepsAndLog(
    connectionDocker, sContainerId, dictWorkflow, sWorkdir,
    dictVariables, fnLogging, fnStatusCallback,
    sLogPath, listLogLines, sAction, iStartStep,
    sWorkflowPath="", dictInteractive=None, sRunMode="full",
    setRunStepIndices=None, fdictCommitProvenance=None,
):
    """Execute steps, write log, and emit final status."""
    dictState, stateWriter = _ftInitializeRunState(
        connectionDocker, sContainerId, dictWorkflow,
        sAction, sLogPath, sWorkflowPath=sWorkflowPath,
    )
    eventStopHeartbeat = threading.Event()
    threadHeartbeat = _fthreadStartHeartbeat(
        connectionDocker, sContainerId, dictState,
        stateWriter, eventStopHeartbeat,
    )
    try:
        # The wrapper must exist BEFORE `started` is emitted: the flush
        # set includes `started` precisely so the log file exists from
        # the moment pipeline_state.json records its path, and an event
        # sent through the plain callback is buffered, never flushed. A
        # run cancelled during its first step then leaves `sLogPath`
        # naming a file nothing created — the very defect the flush set
        # was written to close.
        fnLoggingWithFlush = _ffBuildFlushingCallback(
            fnLogging, connectionDocker, sContainerId,
            dictState, sLogPath, listLogLines,
            stateWriter=stateWriter,
        )
        await fnLoggingWithFlush(
            {"sType": "started", "sCommand": sAction},
        )
        iResult = await _fiRunStepList(
            connectionDocker, sContainerId,
            dictWorkflow, sWorkdir, dictVariables, fnLoggingWithFlush,
            iStartStep=iStartStep, dictInteractive=dictInteractive,
            sRunMode=sRunMode, setRunStepIndices=setRunStepIndices,
            fdictCommitProvenance=fdictCommitProvenance,
            dictMarkerContext=_fdictBuildMarkerContext(sWorkflowPath),
        )
        await _fnFinalizeRun(
            connectionDocker, sContainerId, dictState, iResult,
            sLogPath, listLogLines, dictWorkflow, sWorkflowPath,
            fnStatusCallback, stateWriter=stateWriter,
        )
    finally:
        # Ordering: stop heartbeat producer first so it cannot enqueue
        # after the writer is told to drain; then drain + stop writer.
        # The writer drains its queue (container writes) before it
        # exits, so the joins run on a worker thread, and each is
        # bounded so a wedged container cannot hold the run forever.
        eventStopHeartbeat.set()
        await asyncio.to_thread(
            _fnJoinRunBackgroundThreads, threadHeartbeat, stateWriter.fnStop,
        )
    return iResult


def _fnJoinRunBackgroundThreads(threadHeartbeat, fnStopWriter):
    """Stop the heartbeat, then drain and stop the state writer, bounded."""
    threadHeartbeat.join(timeout=F_BACKGROUND_THREAD_JOIN_SECONDS)
    fnStopWriter(fJoinTimeoutSeconds=F_BACKGROUND_THREAD_JOIN_SECONDS)


def _fthreadStartHeartbeat(
    connectionDocker, sContainerId, dictState, lockOrWriter, eventStop,
):
    """Spawn a daemon thread that refreshes ``sLastHeartbeat`` periodically.

    ``lockOrWriter`` may be either a ``pipelineState.StateWriter``
    (preferred — heartbeats enqueue and never wait on docker) or a
    legacy ``threading.Lock`` (older callers that still write inline).
    """
    threadHeartbeat = threading.Thread(
        target=_fnRunHeartbeatLoop,
        args=(connectionDocker, sContainerId, dictState,
              lockOrWriter, eventStop),
        name="vaibify-pipeline-heartbeat",
        daemon=True,
    )
    threadHeartbeat.start()
    return threadHeartbeat


def _fnRunHeartbeatLoop(
    connectionDocker, sContainerId, dictState, lockOrWriter, eventStop,
):
    """Tick ``sLastHeartbeat`` until ``eventStop`` is set.

    ``lockOrWriter`` is a ``pipelineState.StateWriter`` (preferred) or
    a ``threading.Lock`` (legacy). The writer path never holds a lock
    across docker I/O — that is the architectural fix for CRITICAL #2.
    """
    fInterval = pipelineState.I_HEARTBEAT_INTERVAL_SECONDS
    while not eventStop.wait(fInterval):
        try:
            _fnPostHeartbeat(
                connectionDocker, sContainerId, dictState, lockOrWriter,
            )
        except Exception as error:
            logging.getLogger("vaibify").warning(
                "pipeline heartbeat write failed: %s", error)


def _fnPostHeartbeat(
    connectionDocker, sContainerId, dictState, lockOrWriter,
):
    """Dispatch one heartbeat update via writer queue or legacy lock."""
    dictBeat = pipelineState.fdictBuildHeartbeatUpdate()
    if isinstance(lockOrWriter, pipelineState.StateWriter):
        lockOrWriter.fnEnqueueUpdate(dictBeat)
        return
    with lockOrWriter:
        pipelineState.fnUpdateState(
            connectionDocker, sContainerId, dictState, dictBeat,
        )


async def _ftPrepareLogAndVariables(
    connectionDocker, sContainerId, dictWorkflow, sWorkdir,
    fnStatusCallback, iSourceDateEpochOverride=0, dictRerunEvidence=None,
):
    """Set up log path, logging callback, variables, and clear output flags."""
    from .pipelineLogger import fnPruneOldLogs
    sWorkflowName = dictWorkflow.get("sWorkflowName", "pipeline")
    sLogsDir = await _fsEnsureLogsDirectory(
        connectionDocker, sContainerId,
        dictWorkflow.get("sProjectRepoPath", ""),
    )
    await fnPruneOldLogs(connectionDocker, sContainerId, sLogsDir)
    sLogFilename = fsGenerateLogFilename(sWorkflowName)
    sLogPath = posixpath.join(sLogsDir, sLogFilename)
    listLogLines = []
    fnLogging = ffBuildLoggingCallback(fnStatusCallback, listLogLines)
    dictVariables = _fdictBuildVariables(dictWorkflow, sWorkdir)
    if dictRerunEvidence is not None:
        dictVariables[S_RERUN_EVIDENCE_KEY] = dictRerunEvidence
    await _fnInjectDeterminismEnvPrefix(
        connectionDocker, sContainerId, dictWorkflow, dictVariables,
        iSourceDateEpochOverride=iSourceDateEpochOverride,
        dictExecutionProfile=(dictRerunEvidence or {}).get(
            "dictExecutionProfile"),
    )
    upstreamConsumption.fnPrepareUpstreamPaths(dictWorkflow, dictVariables)
    outputProvenance.fnPrepareRunProvenance(
        sContainerId, dictWorkflow, dictVariables)
    if dictRerunEvidence is not None:
        dictRerunEvidence["dictRunContext"] = fdictDescribeRunContext(
            dictVariables)
    await _fnAnnounceDeterminismEpochSource(fnLogging, dictVariables)
    await _fnAnnounceExecutionSettings(fnLogging, dictVariables)
    await _fnAnnounceDegradedDeterminism(fnLogging, dictVariables)
    fnClearOutputModifiedFlags(dictWorkflow)
    return sLogPath, listLogLines, fnLogging, dictVariables


async def _fiRunWithLogging(
    connectionDocker, sContainerId, dictWorkflow,
    sWorkdir, fnStatusCallback, sAction, iStartStep=1,
    sWorkflowPath="", dictInteractive=None, sRunMode="full",
    setRunStepIndices=None, iSourceDateEpochOverride=0,
    fdictCommitProvenance=None, dictRerunEvidence=None,
):
    """Run steps with logging wrapper, writing log file on completion."""
    sLogPath, listLogLines, fnLogging, dictVariables = (
        await _ftPrepareLogAndVariables(
            connectionDocker, sContainerId, dictWorkflow,
            sWorkdir, fnStatusCallback,
            iSourceDateEpochOverride=iSourceDateEpochOverride,
            dictRerunEvidence=dictRerunEvidence,
        )
    )
    listPreflightErrors = await _flistPreflightValidate(
        connectionDocker, sContainerId, dictWorkflow,
        dictVariables, iStartStep,
        setRunStepIndices=setRunStepIndices,
    )
    if listPreflightErrors:
        return await _fiReportPreflightFailure(
            fnLogging, fnStatusCallback, connectionDocker,
            sContainerId, sLogPath, listLogLines,
            listPreflightErrors, sAction,
        )
    listPreflightWarnings = await asyncio.to_thread(
        _flistCollectPreflightWarnings,
        connectionDocker, sContainerId, dictWorkflow,
        dictVariables.get("sRepoRoot", ""),
    ) + flistDescribeExecutionWarnings(dictVariables)
    for sWarning in listPreflightWarnings:
        await fnLogging({
            "sType": "preflightWarning", "sMessage": sWarning,
        })
    return await _fiRunStepsAndLog(
        connectionDocker, sContainerId, dictWorkflow, sWorkdir,
        dictVariables, fnLogging, fnStatusCallback,
        sLogPath, listLogLines, sAction, iStartStep,
        sWorkflowPath=sWorkflowPath,
        dictInteractive=dictInteractive,
        sRunMode=sRunMode,
        setRunStepIndices=setRunStepIndices,
        fdictCommitProvenance=fdictCommitProvenance,
    )


# ---------------------------------------------------------------------------
# Public API: top-level entry points
# ---------------------------------------------------------------------------
# Every entry point requires the caller to pass the active workflow and
# its container path. Runner-side rediscovery was removed after a live
# incident where a container held two workflows and the alphabetical
# first was silently run instead of the dashboard-selected one.

async def fiRunAllSteps(
    connectionDocker, sContainerId, dictWorkflow, sWorkflowPath,
    sWorkdir, fnStatusCallback,
    bForceRun=False, dictInteractive=None, iSourceDateEpochOverride=0,
    fdictCommitProvenance=None, sRunMode="full", dictRerunEvidence=None,
):
    """Run all enabled steps with logging.

    ``sRunMode`` is ``full`` except for the attestation rerun, which
    passes :data:`S_RUN_MODE_RERUN` and ``dictRerunEvidence`` --
    ``{sEvidenceDirectory, listLedger}`` -- so every command it runs is
    named, every test writes its own JUnit report, and every exit
    status is accounted for (see :data:`S_RERUN_EVIDENCE_KEY`).

    ``iSourceDateEpochOverride`` pins ``SOURCE_DATE_EPOCH`` and the
    figure salt to a recorded value instead of the HEAD derivation;
    only the tier 5 rerun lane passes it — see
    :func:`~vaibify.gui.determinismEnvironment._fsBuildDeterminismEnvPrefix`.
    """
    if bForceRun:
        for dictStep in dictWorkflow.get("listSteps", []):
            dictPriorStats = dictStep.get("dictRunStats")
            dictStep["dictRunStats"] = {}
            upstreamConsumption.fnKeepLastRecord(dictStep, dictPriorStats)
    return await _fiRunWithLogging(
        connectionDocker, sContainerId, dictWorkflow,
        sWorkdir, fnStatusCallback,
        "forceRunAll" if bForceRun else "runAll",
        sWorkflowPath=sWorkflowPath,
        dictInteractive=dictInteractive,
        iSourceDateEpochOverride=iSourceDateEpochOverride,
        fdictCommitProvenance=fdictCommitProvenance,
        sRunMode=sRunMode,
        dictRerunEvidence=dictRerunEvidence,
    )


async def fiRunFromStep(
    connectionDocker, sContainerId, iStartStep,
    dictWorkflow, sWorkflowPath,
    sWorkdir, fnStatusCallback, dictInteractive=None,
    fdictCommitProvenance=None,
):
    """Run steps starting from iStartStep (1-based) with logging."""
    return await _fiRunWithLogging(
        connectionDocker, sContainerId, dictWorkflow,
        sWorkdir, fnStatusCallback,
        f"runFrom:{iStartStep}", iStartStep=iStartStep,
        sWorkflowPath=sWorkflowPath,
        dictInteractive=dictInteractive,
        fdictCommitProvenance=fdictCommitProvenance,
    )


async def fiVerifyOnly(
    connectionDocker, sContainerId, dictWorkflow, sWorkflowPath,
    sWorkdir, fnStatusCallback,
):
    """Check that each step's output files exist without running."""
    del sWorkflowPath
    await fnStatusCallback(
        {"sType": "started", "sCommand": "verify"}
    )
    bAllPresent = await _fbVerifyStepList(
        connectionDocker, sContainerId, dictWorkflow,
        sWorkdir, fnStatusCallback,
    )
    iExitCode = 0 if bAllPresent else 1
    await _fnEmitCompletion(fnStatusCallback, iExitCode)
    return iExitCode


# ---------------------------------------------------------------------------
# Selected-steps execution
# ---------------------------------------------------------------------------

async def fiRunSelectedSteps(
    connectionDocker, sContainerId, listStepIndices,
    dictWorkflow, sWorkflowPath, sWorkdir, fnStatusCallback,
    sRunMode="full", fdictCommitProvenance=None,
):
    """Run only the listed step indices for this run.

    The workflow's persistent ``bRunEnabled`` flags are not mutated.
    Run scope is communicated as a parameter set so that an
    interrupted run cannot leave the workflow definition in a
    half-toggled state on disk.
    """
    if sRunMode not in SET_VALID_RUN_MODES:
        raise ValueError(
            f"Unknown sRunMode: {sRunMode!r}. "
            f"Valid values: {sorted(SET_VALID_RUN_MODES)}"
        )
    setRunStepIndices = set(listStepIndices)
    return await _fiRunWithLogging(
        connectionDocker, sContainerId, dictWorkflow,
        sWorkdir, fnStatusCallback, "runSelected",
        sWorkflowPath=sWorkflowPath,
        sRunMode=sRunMode,
        setRunStepIndices=setRunStepIndices,
        fdictCommitProvenance=fdictCommitProvenance,
    )
