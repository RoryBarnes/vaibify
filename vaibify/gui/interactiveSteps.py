"""Interactive step handling for pipeline execution."""

__all__ = [
    "fdictCreateInteractiveContext",
    "fnSetInteractiveResponse",
]

import asyncio
import itertools
import logging


logger = logging.getLogger("vaibify")

_COUNTER_PAUSE_SEQUENCE = itertools.count(1)

F_INTERACTIVE_WAIT_HOURS = 24.0
I_ABANDONED_EXIT_CODE = 124
S_ABANDONED_SENTINEL = f"abandoned:{I_ABANDONED_EXIT_CODE}"


def fdictCreateInteractiveContext(sRunId=""):
    """Return a context dict for pause/resume at interactive steps.

    One context belongs to one RUN, not to the socket that started it:
    the run outlives its socket, so a response arriving on a later
    socket must reach the context the run is waiting on.
    ``dictPendingEvent`` is the event the run is waiting behind (its
    pause, or its terminal start) while it waits, else ``None``, so a
    reconnecting client can be told what the run is waiting for.
    """
    return {
        "eventResume": asyncio.Event(),
        "sResponse": "",
        "sRunId": sRunId,
        "dictPendingEvent": None,
        "iPauseSequence": 0,
    }


def _fnMarkAwaiting(dictInteractive, dictEvent):
    """Record the event the run now waits behind, ready for its reply.

    Called before anyone is told of the event: a reply can arrive while
    the notice is still being sent, and clearing afterwards would lose it.
    The event carries ``iPauseSequence``, the number of this wait, and a
    reply repeats it: one left over from an earlier wait answers nothing.
    """
    if dictInteractive is None:
        return
    if dictInteractive["sRunId"]:
        dictEvent["sRunId"] = dictInteractive["sRunId"]
    dictInteractive["sResponse"] = ""
    dictInteractive["eventResume"].clear()
    dictInteractive["iPauseSequence"] = next(_COUNTER_PAUSE_SEQUENCE)
    dictEvent["iPauseSequence"] = dictInteractive["iPauseSequence"]
    dictInteractive["dictPendingEvent"] = dictEvent


def _fnClearAwaiting(dictInteractive):
    """Record that the run is no longer waiting."""
    if dictInteractive is not None:
        dictInteractive["dictPendingEvent"] = None


def _fbReplyAnswersTheWait(dictContext, sResponse, iPauseSequence):
    """Return True when the reply names this wait and is one it can take."""
    if type(iPauseSequence) is not int or (
            iPauseSequence != dictContext["iPauseSequence"]):
        return False
    sAwaited = (dictContext["dictPendingEvent"] or {}).get("sType")
    if sAwaited == "interactivePause":
        return sResponse in ("resume", "skip")
    return sAwaited == "interactiveTerminalStart" and (
        sResponse.startswith("complete:"))


def fnSetInteractiveResponse(dictContext, sResponse, iPauseSequence):
    """Hand the waiting run its reply: the first one that answers the wait.

    ``iPauseSequence`` is the number of the wait being answered. A second
    Resume must not stand in for the end of the terminal command, nor an
    old dialog's Skip for a later step's: either would record a result
    nobody saw.
    """
    if dictContext["eventResume"].is_set() or not _fbReplyAnswersTheWait(
            dictContext, sResponse, iPauseSequence):
        logger.info(
            "Interactive reply %r ignored: the run is not waiting for it",
            sResponse)
        return
    dictContext["sResponse"] = sResponse
    dictContext["eventResume"].set()


def fsBuildAbandonedReason(fHours):
    """Build the human-readable failure reason for an abandoned step."""
    return (
        f"interactive step abandoned: no user response for "
        f"{fHours:g}h"
    )


async def _fbWaitWithTimeout(dictInteractive, fHours):
    """Wait for resume up to fHours; return True if resumed, False if timeout."""
    fSeconds = fHours * 3600.0
    try:
        await asyncio.wait_for(
            dictInteractive["eventResume"].wait(), timeout=fSeconds,
        )
        return True
    except asyncio.TimeoutError:
        return False


async def _fnEmitInteractivePause(
    fnStatusCallback, iStepNumber, dictStep, dictInteractive=None,
):
    """Emit the pause event for an interactive step and remember it."""
    sStepName = dictStep.get("sName", f"Step {iStepNumber}")
    dictEvent = {
        "sType": "interactivePause",
        "iStepIndex": iStepNumber - 1,
        "iStepNumber": iStepNumber,
        "sStepName": sStepName,
    }
    _fnMarkAwaiting(dictInteractive, dictEvent)
    await fnStatusCallback(dictEvent)


async def _fiDispatchInteractiveResponse(
    sResponse, connectionDocker, sContainerId,
    dictStep, iStepNumber, fnStatusCallback, dictInteractive,
):
    """Route the user's response to the appropriate handler."""
    if sResponse == S_ABANDONED_SENTINEL:
        return await _fiEmitAbandonment(fnStatusCallback, iStepNumber)
    if sResponse == "skip":
        return 0
    return await _fiRunInteractiveAndRecord(
        connectionDocker, sContainerId, dictStep,
        iStepNumber, fnStatusCallback, dictInteractive,
    )


async def _fiHandleInteractiveStep(
    connectionDocker, sContainerId, dictStep,
    iStepNumber, fnStatusCallback, dictInteractive,
):
    """Pause the pipeline and wait for user decision."""
    if dictInteractive is None:
        return 0
    await _fnEmitInteractivePause(
        fnStatusCallback, iStepNumber, dictStep, dictInteractive,
    )
    try:
        sResponse = await _fsAwaitInteractiveDecision(dictInteractive)
    finally:
        _fnClearAwaiting(dictInteractive)
    return await _fiDispatchInteractiveResponse(
        sResponse, connectionDocker, sContainerId,
        dictStep, iStepNumber, fnStatusCallback, dictInteractive,
    )


async def _fiEmitAbandonment(fnStatusCallback, iStepNumber):
    """Emit a step-fail event with the abandonment reason and return 124."""
    from .pipelineUtils import _fnEmitStepResult

    sReason = fsBuildAbandonedReason(F_INTERACTIVE_WAIT_HOURS)
    await fnStatusCallback({
        "sType": "interactiveAbandoned",
        "iStepNumber": iStepNumber,
        "sFailureReason": sReason,
        "iExitCode": I_ABANDONED_EXIT_CODE,
    })
    await _fnEmitStepResult(
        fnStatusCallback, iStepNumber, I_ABANDONED_EXIT_CODE,
    )
    return I_ABANDONED_EXIT_CODE


async def _fnEmitAbandonedEvent(fnStatusCallback, iStepNumber):
    """Emit the interactiveAbandoned status event."""
    await fnStatusCallback({
        "sType": "interactiveAbandoned",
        "iStepNumber": iStepNumber,
        "sFailureReason": fsBuildAbandonedReason(
            F_INTERACTIVE_WAIT_HOURS,
        ),
        "iExitCode": I_ABANDONED_EXIT_CODE,
    })


async def _fnEmitTerminalStart(
    fnStatusCallback, iStepNumber, dictStep, dictInteractive=None,
):
    """Emit the interactiveTerminalStart event and remember it."""
    dictEvent = {
        "sType": "interactiveTerminalStart",
        "iStepNumber": iStepNumber,
        "sStepName": dictStep.get("sName", ""),
        "dictStep": dictStep,
    }
    _fnMarkAwaiting(dictInteractive, dictEvent)
    await fnStatusCallback(dictEvent)


async def _fiRunInteractiveAndRecord(
    connectionDocker, sContainerId, dictStep,
    iStepNumber, fnStatusCallback, dictInteractive,
):
    """Run the interactive terminal session and record results."""
    import time
    from .pipelineUtils import _fnEmitStepResult, _fnRecordRunStats
    from .upstreamConsumption import fnKeepLastRecord

    fStartTime = time.time()
    await _fnEmitTerminalStart(
        fnStatusCallback, iStepNumber, dictStep, dictInteractive)
    try:
        iExitCode, bAbandoned = await _ftAwaitInteractiveComplete(
            dictInteractive)
    finally:
        _fnClearAwaiting(dictInteractive)
    if bAbandoned:
        await _fnEmitAbandonedEvent(fnStatusCallback, iStepNumber)
    dictPriorStats = dictStep.get("dictRunStats")
    _fnRecordRunStats(dictStep, fStartTime, 0.0, iExitCode=iExitCode)
    dictRunStats = dictStep.get("dictRunStats", {})
    fnKeepLastRecord(dictStep, dictPriorStats)
    await fnStatusCallback({
        "sType": "stepStats", "iStepNumber": iStepNumber,
        "dictRunStats": dictRunStats,
    })
    await _fnEmitStepResult(fnStatusCallback, iStepNumber, iExitCode)
    return iExitCode


async def _fsAwaitInteractiveDecision(dictInteractive):
    """Wait for the user to resume or skip; return response or abandoned sentinel."""
    bResumed = await _fbWaitWithTimeout(
        dictInteractive, F_INTERACTIVE_WAIT_HOURS,
    )
    if not bResumed:
        return S_ABANDONED_SENTINEL
    return dictInteractive["sResponse"]


async def _ftAwaitInteractiveComplete(dictInteractive):
    """Wait for the terminal command to end; return (iExitCode, bAbandoned).

    A command may itself exit with the code an abandoned step records, so
    the code alone cannot say which happened.
    """
    bCompleted = await _fbWaitWithTimeout(
        dictInteractive, F_INTERACTIVE_WAIT_HOURS,
    )
    if not bCompleted:
        return I_ABANDONED_EXIT_CODE, True
    return int(dictInteractive["sResponse"].split(":")[1]), False
