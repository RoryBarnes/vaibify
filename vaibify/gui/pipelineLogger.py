"""Logging infrastructure for pipeline execution."""

__all__ = [
    "I_MAX_LOG_LINES",
    "I_LOG_BYTE_BUDGET",
    "I_LOG_LINE_BYTE_CAP",
    "I_LOG_RETENTION_COUNT",
    "fsGenerateLogFilename",
    "ffBuildLoggingCallback",
    "fnWriteLogToContainer",
    "fnPruneOldLogs",
]

import asyncio
import logging
import posixpath
import re
from datetime import datetime, timezone

from vaibify.docker.execArgumentBudget import I_EXEC_ARGUMENT_BUDGET_BYTES

from . import pipelineState
from . import workflowManager
from .pipelineUtils import fsShellQuote


I_MAX_LOG_LINES = 10000
# Cap each appended log line at 8 KB to keep one runaway scientific
# print (e.g. a multi-megabyte numpy array repr) from blowing past the
# in-memory budget or the append-mode exec line-length safety margin.
I_LOG_LINE_BYTE_CAP = 8 * 1024
# Cap the in-memory ring buffer at ~4 MB so a long-running pipeline
# does not exhaust the runner heap; eviction keeps the most recent
# lines so the final log file is contiguous from the tail.
I_LOG_BYTE_BUDGET = 4 * 1024 * 1024
# Keep this many historical log files in ``.vaibify/logs/`` and prune
# the rest on each fresh run. Older logs are interesting only for
# postmortem; they should never compete with the active run for disk.
I_LOG_RETENTION_COUNT = 20
# One append is one exec argument (the base64 of its text rides inside a
# shell command), and Linux caps a single argument at 128 KB. Base64
# makes four bytes of every three, so the raw text of one append is held
# to three quarters of the shared exec budget less room for the command.
I_LOG_APPEND_CHUNK_BYTES = I_EXEC_ARGUMENT_BUDGET_BYTES * 3 // 4 - 1024


def fsGenerateLogFilename(sWorkflowName):
    """Return a log filename with workflow name and UTC timestamp."""
    sTimestamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    sCleanName = re.sub(r"[^a-zA-Z0-9_-]", "_", sWorkflowName)
    return f"{sCleanName}_{sTimestamp}.log"


# The prefix the page gives a pre-run warning in the pipeline output.
S_LOG_WARNING_PREFIX = "WARNING: "


class _DropNotice(str):
    """The line that stands where output was dropped, and how much was."""

    # Each notice sets its own; declared here so that readers and checkers see it.
    iDropped = 0

    def __new__(cls, iDropped):
        sNotice = super().__new__(cls, (
            f"{S_LOG_WARNING_PREFIX}{iDropped} line(s) of output are "
            "missing here. The log could not be written in time to keep "
            "them."))
        sNotice.iDropped = iDropped
        return sNotice


def ffBuildLoggingCallback(fnOriginalCallback, listLogLines):
    """Return a callback that logs output lines and forwards events."""
    dictByteAccum = {
        "iBytes": _fiBytesInLines(listLogLines),
        "iLines": len(listLogLines),
    }

    async def fnLoggingCallback(dictEvent):
        await fnOriginalCallback(dictEvent)
        listLines = _flistExtractLogLines(dictEvent)
        for sLine in listLines:
            sLineCapped = _fsCapLineBytes(sLine, I_LOG_LINE_BYTE_CAP)
            _fnAppendLogLineWithBudget(
                listLogLines, sLineCapped, dictByteAccum,
            )
    return fnLoggingCallback


def _fiBytesInLines(listLogLines):
    """Return the total UTF-8 byte size of the in-memory log buffer."""
    return sum(_fiLineByteSize(s) for s in listLogLines)


def _fiLineByteSize(sLine):
    """Return the UTF-8 byte size of a line, coercing non-strings via str()."""
    if not isinstance(sLine, str):
        sLine = str(sLine)
    return len(sLine.encode("utf-8", errors="replace"))


def _fsCapLineBytes(sLine, iMaxBytes):
    """Return ``sLine`` truncated to ``iMaxBytes`` UTF-8 bytes."""
    baLine = sLine.encode("utf-8", errors="replace")
    if len(baLine) <= iMaxBytes:
        return sLine
    return baLine[:iMaxBytes].decode("utf-8", errors="replace") + " ...[truncated]"


def _fnAppendLogLineWithBudget(listLogLines, sLine, dictByteAccum):
    """Append ``sLine`` and evict the head until both caps are respected.

    A flush takes lines out of the buffer, so the byte count is taken
    afresh whenever the buffer is not as the last append left it.
    """
    if len(listLogLines) != dictByteAccum["iLines"]:
        dictByteAccum["iBytes"] = _fiBytesInLines(listLogLines)
    listLogLines.append(sLine)
    dictByteAccum["iBytes"] += _fiLineByteSize(sLine)
    if (
        len(listLogLines) > I_MAX_LOG_LINES
        or dictByteAccum["iBytes"] > I_LOG_BYTE_BUDGET
    ):
        _fnDropOldestLines(listLogLines, dictByteAccum)
    dictByteAccum["iLines"] = len(listLogLines)


def _fnDropOldestLines(listLogLines, dictByteAccum):
    """Evict the head to fit both caps, leaving one line that says so.

    A failed flush can put lines back in front of an earlier notice, so
    an evicted notice counts for the lines it stood for, wherever it was.
    """
    sNotice = _DropNotice(0)
    while listLogLines and (
        len(listLogLines) >= I_MAX_LOG_LINES
        or dictByteAccum["iBytes"] + _fiLineByteSize(sNotice)
        > I_LOG_BYTE_BUDGET
    ):
        sEvicted = listLogLines.pop(0)
        dictByteAccum["iBytes"] -= _fiLineByteSize(sEvicted)
        sNotice = _DropNotice(
            sNotice.iDropped + getattr(sEvicted, "iDropped", 1))
    listLogLines.insert(0, sNotice)
    dictByteAccum["iBytes"] += _fiLineByteSize(sNotice)


def _fsExtractLogLine(dictEvent):
    """Return the log line from a pipeline event, or None.

    Single-line shim kept for legacy callers that expect one line per
    event; new ``outputBatch`` events carry many lines and must go
    through :func:`_flistExtractLogLines`.
    """
    if dictEvent.get("sType") == "output":
        return dictEvent.get("sLine", "")
    if dictEvent.get("sType") == "commandFailed":
        sExplanation = dictEvent.get("sExitExplanation") or ""
        return (f"FAILED: {dictEvent.get('sCommand', '')} "
                f"(exit {dictEvent.get('iExitCode', '?')})"
                + (f"\n  {sExplanation}" if sExplanation else ""))
    if dictEvent.get("sType") == "preflightWarning":
        # The toast says "see the run log", so the log carries the
        # warning in the words the page shows (researcher-reported
        # 2026-11-05: the file never had it).
        return S_LOG_WARNING_PREFIX + dictEvent.get("sMessage", "")
    if dictEvent.get("sType") == "started":
        # The header exists so the log FILE exists. Flushing an empty
        # buffer writes nothing, so without a line to carry there is
        # no file until a step finishes -- and a run cancelled before
        # one does left `sLogPath` naming a path that never existed.
        return f"=== {dictEvent.get('sCommand', 'run')} started ==="
    return None


def _flistExtractLogLines(dictEvent):
    """Return zero or more log lines from a pipeline event."""
    sType = dictEvent.get("sType")
    if sType == "outputBatch":
        return list(dictEvent.get("listLines") or [])
    sLine = _fsExtractLogLine(dictEvent)
    if sLine is None:
        return []
    return [sLine]


async def fnWriteLogToContainer(
    connectionDocker, sContainerId, sLogPath, listLogLines,
):
    """Append accumulated log lines to a file in the container.

    Uses an append rather than ``put_archive`` so a transient disk-full
    or tar-encoding error does not truncate the file — the previous
    bytes survive even when the next append fails. The lines go in
    chunks that each fit one exec argument, because a run can buffer far
    more than one argument holds between flushes. Only lines that were
    written leave the buffer: a failed append keeps them for the next
    flush, and a line buffered while this one ran is never discarded.
    The lines are taken out before the append and the unwritten ones put
    back in front, because an eviction during the append moves the head.
    """
    if not listLogLines:
        return
    listTaken = list(listLogLines)
    del listLogLines[:]
    iWrittenLines = 0
    try:
        iWrittenLines = await asyncio.to_thread(
            _fiAppendLogLines,
            connectionDocker, sContainerId, sLogPath, listTaken,
        )
    finally:
        listLogLines[:0] = listTaken[iWrittenLines:]


def _flistChunkLogLines(listLines):
    """Split lines into chunks whose joined text fits one exec argument."""
    listChunks = []
    listCurrent = []
    iCurrentBytes = 0
    for sLine in listLines:
        iLineBytes = len(sLine.encode("utf-8", errors="replace")) + 1
        if listCurrent and iCurrentBytes + iLineBytes > (
            I_LOG_APPEND_CHUNK_BYTES
        ):
            listChunks.append(listCurrent)
            listCurrent = []
            iCurrentBytes = 0
        listCurrent.append(sLine)
        iCurrentBytes += iLineBytes
    if listCurrent:
        listChunks.append(listCurrent)
    return listChunks


def _fiAppendLogLines(connectionDocker, sContainerId, sLogPath, listLines):
    """Append the lines chunk by chunk; return how many were written."""
    iWrittenLines = 0
    for listChunk in _flistChunkLogLines(listLines):
        sContent = "\n".join(listChunk) + "\n"
        if not _fbAppendLogContent(
            connectionDocker, sContainerId, sLogPath, sContent,
        ):
            break
        iWrittenLines += len(listChunk)
    return iWrittenLines


def _fbAppendLogContent(
    connectionDocker, sContainerId, sLogPath, sContent,
):
    """Append ``sContent`` to ``sLogPath``; return whether it was written.

    Encodes the payload as base64 and decodes it inside the container,
    so a scientific stdout line containing any shell metacharacter — or
    a literal heredoc sentinel — cannot escape into command execution.
    The previous ``cat <<'EOF'`` form was vulnerable: a line equal to
    the sentinel terminated the heredoc and the remainder of the buffer
    ran as shell (CLAUDE.md command-injection threat).
    """
    import base64
    sQuotedPath = fsShellQuote(sLogPath)
    sEncoded = base64.b64encode(
        sContent.encode("utf-8", errors="replace"),
    ).decode("ascii")
    sCommand = (
        f"printf '%s' {fsShellQuote(sEncoded)} | "
        f"base64 -d >> {sQuotedPath}"
    )
    try:
        iExitCode, sOutput = connectionDocker.ftResultExecuteCommand(
            sContainerId, sCommand,
        )
    except OSError as error:
        logging.getLogger("vaibify").warning(
            "log append failed: %s", error,
        )
        return False
    if iExitCode != 0:
        logging.getLogger("vaibify").warning(
            "log append failed (exit %s): %s", iExitCode, sOutput[:200],
        )
    return iExitCode == 0


# Files modified inside this window are presumed to belong to an
# active run that is still appending; prune leaves them alone so
# concurrent workflow runs on the same container cannot truncate
# each other's logs (R2 review).
I_LOG_PRUNE_AGE_MINUTES = 10


async def fnPruneOldLogs(
    connectionDocker, sContainerId, sLogsDir,
    iRetentionCount=I_LOG_RETENTION_COUNT,
):
    """Delete all but the ``iRetentionCount`` most recent log files.

    Files modified in the last ``I_LOG_PRUNE_AGE_MINUTES`` minutes are
    excluded so concurrent runs in the same container cannot unlink
    each other's still-active logs.
    """
    sQuoted = fsShellQuote(sLogsDir)
    iKeepPlusOne = iRetentionCount + 1
    sCommand = (
        f"find {sQuoted} -maxdepth 1 -type f -name '*.log' "
        f"-mmin +{I_LOG_PRUNE_AGE_MINUTES} -printf '%T@ %p\\n' "
        f"2>/dev/null | sort -rn | "
        f"tail -n +{iKeepPlusOne} | "
        f"cut -d' ' -f2- | xargs -r rm -f"
    )
    await asyncio.to_thread(
        connectionDocker.ftResultExecuteCommand,
        sContainerId, sCommand,
    )


async def _fsEnsureLogsDirectory(
    connectionDocker, sContainerId, sProjectRepoPath,
):
    """Create the project's .vaibify/logs/ directory if it does not exist.

    Rooted at the RESOURCE's directory rather than at the container
    constant. A host project's logs belong beside its project, and
    writing them to ``/workspace`` there is not merely untidy: the host
    path guard refuses the write, the run's final log flush fails, and
    the pipeline reports exit 1 for a step whose command had already
    succeeded.
    """
    sLogsDir = workflowManager.fsLogsDirectoryFor(
        sContainerId, sProjectRepoPath,
    )
    await asyncio.to_thread(
        connectionDocker.ftResultExecuteCommand,
        sContainerId, f"mkdir -p {fsShellQuote(sLogsDir)}",
    )
    return sLogsDir


def _ffBuildFlushingCallback(
    fnLogging, connectionDocker, sContainerId,
    dictState, sLogPath, listLogLines, lockState=None,
    stateWriter=None,
):
    """Return a callback that logs events and flushes on step results.

    ``stateWriter`` is the per-run ``pipelineState.StateWriter`` that
    owns persistence; producers enqueue updates rather than calling
    ``fnUpdateState`` directly so the heartbeat thread never sits
    behind a docker exec. Legacy callers (older tests) may pass only
    ``lockState`` for the in-line write path; in that case docker I/O
    still happens inline as before.
    """
    async def fnLoggingWithFlush(dictEvent):
        await fnLogging(dictEvent)
        _fnUpdatePipelineState(
            connectionDocker, sContainerId, dictState, dictEvent,
            lockState, stateWriter=stateWriter,
        )
        sEventType = dictEvent.get("sType", "")
        if sEventType in _T_FLUSHING_EVENTS:
            await fnWriteLogToContainer(
                connectionDocker, sContainerId, sLogPath,
                listLogLines,
            )
    return fnLoggingWithFlush


# The run's state records `sLogPath` before the first step starts, so
# a run that is stopped before any step FINISHES used to leave that
# path naming a file nothing had created -- and the Logs tab answered
# "Could not load logs" for that run forever after. Flushing at the
# start makes the recorded path true from the moment it is recorded;
# flushing at each step start bounds how much of a stopped run's
# output is lost with the buffer.
#
# What is deliberately NOT here is a flush from the cancelled task's
# teardown, which is the only thing that would save the output of the
# step being cancelled. That write would run inside a carrier worker
# that is already unwinding, where an error poisons the run's journal
# record and quarantines the container -- a heavy price for the tail
# of a log the researcher chose to stop.
_T_FLUSHING_EVENTS = ("started", "stepStarted", "stepPass", "stepFail")


_DICT_STEP_RESULT_STATUS = {
    "stepPass": "passed",
    "stepFail": "failed",
    "stepSkipped": "skipped",
}


def _fnApplyStepResultEvent(
    connectionDocker, sContainerId, dictState, dictEvent, lockState,
):
    """Persist a stepPass/stepFail/stepSkipped event under the state lock."""
    sEventType = dictEvent.get("sType", "")
    with lockState:
        pipelineState.fnRecordStepResult(
            connectionDocker, sContainerId, dictState,
            pipelineState.fdictBuildStepResult(
                dictEvent["iStepNumber"],
                _DICT_STEP_RESULT_STATUS[sEventType],
                dictEvent.get("iExitCode", 0),
                bDownstreamOfDegradedProvenance=dictEvent.get(
                    "bDownstreamOfDegradedProvenance", False)))


def _fnUpdatePipelineState(
    connectionDocker, sContainerId, dictState, dictEvent, lockState=None,
    stateWriter=None,
):
    """Update pipeline state based on a step event.

    With ``stateWriter`` (preferred): producer holds the writer's
    in-memory lock briefly, then a dedicated thread does the docker
    I/O — no producer ever waits on docker. With only ``lockState``
    (legacy): the legacy in-line write path is used, where the lock
    guards both the memory update and the two docker calls inside
    ``fnUpdateState``.
    """
    if stateWriter is not None:
        _fnDispatchEventToWriter(stateWriter, dictEvent)
        return
    import threading as _threading
    if lockState is None:
        lockState = _threading.Lock()
    _fnDispatchEventInline(
        connectionDocker, sContainerId, dictState, dictEvent, lockState,
    )


# Any of these means the run's remote-data provenance is no longer
# fully accounted for; the flag rides pipeline_state.json so the
# terminal report can say "degraded" even after a reconnect (R3), and
# taint needs no side channel (R7 — the terminal verdict covers every
# later step, because degradation never un-happens within a run).
_T_PROVENANCE_DEGRADATION_EVENTS = (
    "stepMarkerRefused", "remoteDataMarkerRetained",
    "provenanceDegraded",
)


def _fnDispatchEventToWriter(stateWriter, dictEvent):
    """Route a callback event through the single-writer queue."""
    sEventType = dictEvent.get("sType", "")
    if sEventType in _T_PROVENANCE_DEGRADATION_EVENTS:
        stateWriter.fnEnqueueUpdate({"bProvenanceDegraded": True})
        return
    if sEventType == "output":
        stateWriter.fnEnqueueOutputLine(dictEvent.get("sLine", ""))
    elif sEventType == "outputBatch":
        for sLine in (dictEvent.get("listLines") or []):
            stateWriter.fnEnqueueOutputLine(sLine)
    elif sEventType == "stepStarted":
        stateWriter.fnEnqueueUpdate(
            pipelineState.fdictBuildStepStarted(
                dictEvent["iStepNumber"],
                dictEvent.get("fWallClockBudgetSeconds", 0.0),
            )
        )
    elif sEventType == "stepStats":
        # The durable record of which steps this run EXECUTED and what
        # they measured; completion reads it back as the merge delta.
        stateWriter.fnEnqueueStepStats(
            dictEvent["iStepNumber"], dictEvent.get("dictRunStats", {}),
        )
    elif sEventType in _DICT_STEP_RESULT_STATUS:
        stateWriter.fnEnqueueStepResult(
            pipelineState.fdictBuildStepResult(
                dictEvent["iStepNumber"],
                _DICT_STEP_RESULT_STATUS[sEventType],
                dictEvent.get("iExitCode", 0),
                bDownstreamOfDegradedProvenance=dictEvent.get(
                    "bDownstreamOfDegradedProvenance", False),
            )
        )


def _fnDispatchEventInline(
    connectionDocker, sContainerId, dictState, dictEvent, lockState,
):
    """Legacy in-line write path used when no StateWriter is supplied."""
    sEventType = dictEvent.get("sType", "")
    if sEventType in _T_PROVENANCE_DEGRADATION_EVENTS:
        with lockState:
            pipelineState.fnUpdateState(
                connectionDocker, sContainerId, dictState,
                {"bProvenanceDegraded": True},
            )
        return
    if sEventType == "output":
        with lockState:
            pipelineState.fnAppendOutput(
                dictState, dictEvent.get("sLine", ""))
    elif sEventType == "outputBatch":
        listLines = dictEvent.get("listLines") or []
        if listLines:
            with lockState:
                for sLine in listLines:
                    pipelineState.fnAppendOutput(dictState, sLine)
    elif sEventType == "stepStarted":
        with lockState:
            pipelineState.fnUpdateState(
                connectionDocker, sContainerId, dictState,
                pipelineState.fdictBuildStepStarted(
                    dictEvent["iStepNumber"],
                    dictEvent.get("fWallClockBudgetSeconds", 0.0)))
    elif sEventType == "stepStats":
        with lockState:
            dictState.setdefault("dictStepStats", {})[
                str(dictEvent["iStepNumber"])
            ] = dictEvent.get("dictRunStats", {})
    elif sEventType in _DICT_STEP_RESULT_STATUS:
        _fnApplyStepResultEvent(
            connectionDocker, sContainerId, dictState, dictEvent,
            lockState,
        )


def _fdictPersistRunResultsToState(
    connectionDocker, sContainerId, dictState, dictWorkflow,
    sWorkflowPath,
):
    """Merge the run's executed-step results into ``.vaibify/state.json``.

    Completion is STATE-ONLY (spec D2): it must not write
    ``project.json`` at all. The run's in-memory workflow is a snapshot
    from dispatch time, and the previous writer — ``json.dumps`` of
    that whole snapshot over ``project.json`` — destroyed any edit the
    reload detector had correctly accepted mid-run, while also writing
    stateful fields into the declarative file.

    The delta is what the run's own event stream recorded
    (``dictStepStats``, keyed by step number in the run's frame),
    translated to stable step ids through the run's OWN workflow
    snapshot — the id names *which step* in the fresh document, where
    a list index would name whatever now happens to sit at that
    position. Returns the merge outcome for the terminal event; it
    never raises, because it runs inside a carrier worker where an
    expected failure would poison the run's journal record.
    """
    from . import stateManager
    from .pipelineUtils import fsDescribeStepIdConflict
    try:
        sIdConflict = fsDescribeStepIdConflict(
            dictWorkflow, bRequirePresent=True,
        )
        if sIdConflict:
            return {
                "bPersisted": False,
                "sDetail": f"run results not recorded: {sIdConflict}",
            }
        sRepoPath = workflowManager.fsDeriveProjectRepoPathFromWorkflow(
            sWorkflowPath,
        )
        dictDelta, dictIdToDirectory = _ftBuildRunResultDelta(
            dictState, dictWorkflow,
        )
        if not dictDelta:
            return {"bPersisted": True, "sDetail": ""}
        return stateManager.fdictMergeRunResultsIntoState(
            connectionDocker, sContainerId,
            stateManager.fsStatePathFromRepo(sRepoPath),
            stateManager.fsWorkflowKeyFromPath(sWorkflowPath, sRepoPath),
            dictDelta, dictIdToDirectory,
            sRunDefinitionFingerprint=(
                workflowManager.fsComputeSemanticWorkflowFingerprint(
                    dictWorkflow,
                )
            ),
        )
    except Exception as error:
        logging.getLogger("vaibify").error(
            "Failed to record run results: %s", error,
        )
        return {"bPersisted": False, "sDetail": str(error)}


def _ftBuildRunResultDelta(dictState, dictWorkflow):
    """Return ``({sStepId: dictRunStats}, {sStepId: sDirectory})``.

    Step numbers in ``dictStepStats`` are 1-based positions in the
    RUN's workflow snapshot — the frame the events were emitted in —
    so translating them through that same snapshot is exact. The
    directory map lets the merge migrate an entry persisted under the
    pre-id directory key.
    """
    listSteps = dictWorkflow.get("listSteps", []) or []
    dictDelta = {}
    dictIdToDirectory = {}
    for sNumber, dictRunStats in (
        dictState.get("dictStepStats") or {}
    ).items():
        iIndex = int(sNumber) - 1
        if not 0 <= iIndex < len(listSteps):
            continue
        sStepId = listSteps[iIndex].get("sStepId", "")
        if not sStepId:
            continue
        dictDelta[sStepId] = dictRunStats
        dictIdToDirectory[sStepId] = listSteps[iIndex].get(
            "sDirectory", "",
        )
    return dictDelta, dictIdToDirectory


async def _fnFinalizeRun(
    connectionDocker, sContainerId, dictState, iResult,
    sLogPath, listLogLines, dictWorkflow, sWorkflowPath,
    fnStatusCallback, lockState=None, stateWriter=None,
):
    """Commit run results, persist terminal state, emit the event.

    The order is the contract (spec §4.3): enter *finalizing* → flush
    the log → attempt the state commit and record its outcome →
    persist the terminal state carrying that outcome through an
    ACKNOWLEDGED flush → emit the terminal event. A failed terminal
    flush leaves the durable state running/finalizing, so the
    stale-heartbeat reconciliation reports the failure instead of the
    dashboard trusting a completion that never became durable.

    The finalizing and terminal writes are inline rather than
    extracted: each branch pair threads this function's own state
    through one write path, and a helper would be a single-call
    pass-through.
    """
    import threading as _threading
    if stateWriter is None and lockState is None:
        lockState = _threading.Lock()
    if stateWriter is not None:
        stateWriter.fnEnqueueUpdate(
            pipelineState.fdictBuildFinalizingState(),
        )
    else:
        with lockState:
            pipelineState.fnUpdateState(
                connectionDocker, sContainerId, dictState,
                pipelineState.fdictBuildFinalizingState(),
            )
    await fnWriteLogToContainer(
        connectionDocker, sContainerId, sLogPath, listLogLines
    )
    if sWorkflowPath:
        dictOutcome = await asyncio.to_thread(
            _fdictPersistRunResultsToState,
            connectionDocker, sContainerId, dictState, dictWorkflow,
            sWorkflowPath,
        )
    else:
        dictOutcome = {
            "bPersisted": False,
            "sDetail": "no workflow path; run results not recorded",
        }
    dictCompleted = pipelineState.fdictBuildCompletedState(iResult)
    from . import runOutputBaseline
    dictCompleted[runOutputBaseline.S_RUN_OUTPUT_MODTIMES_KEY] = (
        await asyncio.to_thread(
            runOutputBaseline.fdictMeasureRunOutputModTimes,
            connectionDocker, sContainerId, dictState, dictWorkflow,
            sWorkflowPath,
        )
    )
    dictCompleted["bRunMetadataPersisted"] = dictOutcome["bPersisted"]
    dictCompleted["sRunMetadataDetail"] = dictOutcome["sDetail"]
    if stateWriter is not None:
        bTerminalFlushed = await asyncio.to_thread(
            stateWriter.fbFlushTerminalStateAcknowledged, dictCompleted,
        )
    else:
        with lockState:
            dictState.update(dictCompleted)
            bTerminalFlushed = pipelineState.fbWriteStateAcknowledged(
                connectionDocker, sContainerId, dictState,
            )
    dictEvent = {
        "sType": "completed" if iResult == 0 else "failed",
        "iExitCode": iResult, "sLogPath": sLogPath,
        "bRunMetadataPersisted": (
            dictOutcome["bPersisted"] and bTerminalFlushed
        ),
        # §4.6: a run whose pull records did not all commit reports
        # "completed with degraded provenance", never plain
        # "completed" — the flag is read from the durable state the
        # degradation events already wrote.
        "bProvenanceDegraded": bool(
            dictState.get("bProvenanceDegraded"),
        ),
    }
    if not dictEvent["bRunMetadataPersisted"]:
        dictEvent["sRunMetadataDetail"] = (
            dictOutcome["sDetail"]
            or "the run's final state could not be written"
        )
    await fnStatusCallback(dictEvent)
