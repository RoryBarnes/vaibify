"""Tests for vaibify.gui.interactiveSteps module."""

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from vaibify.gui.interactiveSteps import (
    F_INTERACTIVE_WAIT_HOURS,
    I_ABANDONED_EXIT_CODE,
    S_ABANDONED_SENTINEL,
    fdictCreateInteractiveContext,
    fnSetInteractiveResponse,
    fsBuildAbandonedReason,
    _fiHandleInteractiveStep,
    _fiRunInteractiveAndRecord,
    _fsAwaitInteractiveDecision,
    _fnMarkAwaiting,
    _ftAwaitInteractiveComplete,
)


@pytest.mark.asyncio
async def test_fdictCreateInteractiveContext_returns_event_and_response():
    dictContext = fdictCreateInteractiveContext()
    assert isinstance(dictContext["eventResume"], asyncio.Event)
    assert dictContext["sResponse"] == ""


def _fdictWaitingFor(sEventType):
    """Return the context of a run waiting behind an event of this type."""
    dictContext = fdictCreateInteractiveContext()
    _fnMarkAwaiting(dictContext, {"sType": sEventType})
    return dictContext


def _fnReply(dictContext, sReply):
    """Answer the wait the run is in now, as an up-to-date client does."""
    fnSetInteractiveResponse(
        dictContext, sReply, dictContext["iPauseSequence"])


@pytest.mark.asyncio
async def test_fnSetInteractiveResponse_sets_and_triggers():
    dictContext = _fdictWaitingFor("interactivePause")
    _fnReply(dictContext, "skip")
    assert dictContext["sResponse"] == "skip"
    assert dictContext["eventResume"].is_set()


# -- _fiHandleInteractiveStep tests --


@pytest.mark.asyncio
async def test_fiHandleInteractiveStep_returns_zero_when_no_interactive():
    iResult = await _fiHandleInteractiveStep(
        None, "cid", {"sName": "step1"}, 1, AsyncMock(), None,
    )
    assert iResult == 0


@pytest.mark.asyncio
async def test_fiHandleInteractiveStep_emits_pause_and_skips():
    dictInteractive = fdictCreateInteractiveContext()
    fnCallback = AsyncMock()

    async def _fnFakeDecision(dictCtx):
        return "skip"

    with patch(
        "vaibify.gui.interactiveSteps._fsAwaitInteractiveDecision",
        side_effect=_fnFakeDecision,
    ):
        iResult = await _fiHandleInteractiveStep(
            None, "cid", {"sName": "MyStep"}, 3, fnCallback, dictInteractive,
        )

    assert iResult == 0
    dictEmitted = fnCallback.call_args[0][0]
    assert dictEmitted["sType"] == "interactivePause"
    assert dictEmitted["iStepIndex"] == 2
    assert dictEmitted["iStepNumber"] == 3
    assert dictEmitted["sStepName"] == "MyStep"


@pytest.mark.asyncio
async def test_fiHandleInteractiveStep_uses_default_step_name():
    dictInteractive = fdictCreateInteractiveContext()
    fnCallback = AsyncMock()

    async def _fnFakeDecision(dictCtx):
        return "skip"

    with patch(
        "vaibify.gui.interactiveSteps._fsAwaitInteractiveDecision",
        side_effect=_fnFakeDecision,
    ):
        iResult = await _fiHandleInteractiveStep(
            None, "cid", {}, 5, fnCallback, dictInteractive,
        )

    assert iResult == 0
    dictEmitted = fnCallback.call_args[0][0]
    assert dictEmitted["sStepName"] == "Step 5"


@pytest.mark.asyncio
async def test_fiHandleInteractiveStep_runs_when_not_skip():
    dictInteractive = fdictCreateInteractiveContext()
    fnCallback = AsyncMock()

    async def _fnFakeDecision(dictCtx):
        return "continue"

    async def _fnFakeRun(*args, **kwargs):
        return 42

    with patch(
        "vaibify.gui.interactiveSteps._fsAwaitInteractiveDecision",
        side_effect=_fnFakeDecision,
    ), patch(
        "vaibify.gui.interactiveSteps._fiRunInteractiveAndRecord",
        side_effect=_fnFakeRun,
    ):
        iResult = await _fiHandleInteractiveStep(
            None, "cid", {"sName": "RunMe"}, 2, fnCallback, dictInteractive,
        )

    assert iResult == 42


# -- _fiRunInteractiveAndRecord tests --


@pytest.mark.asyncio
async def test_fiRunInteractiveAndRecord_records_and_emits():
    dictStep = {"sName": "InterStep", "dictRunStats": {"sDuration": "1s"}}
    fnCallback = AsyncMock()
    dictInteractive = fdictCreateInteractiveContext()

    async def _fnFakeComplete(dictCtx):
        return 0, False

    with patch(
        "vaibify.gui.interactiveSteps._ftAwaitInteractiveComplete",
        side_effect=_fnFakeComplete,
    ), patch(
        "vaibify.gui.pipelineUtils._fnRecordRunStats",
    ) as mockRecordStats, patch(
        "vaibify.gui.pipelineUtils._fnEmitStepResult",
        new_callable=AsyncMock,
    ) as mockEmitResult:
        iResult = await _fiRunInteractiveAndRecord(
            "dockerConn", "cid123", dictStep, 4, fnCallback, dictInteractive,
        )

    assert iResult == 0
    mockRecordStats.assert_called_once()
    mockEmitResult.assert_awaited_once_with(fnCallback, 4, 0)

    listCalls = fnCallback.call_args_list
    assert listCalls[0][0][0]["sType"] == "interactiveTerminalStart"
    assert listCalls[0][0][0]["iStepNumber"] == 4
    assert listCalls[1][0][0]["sType"] == "stepStats"
    assert listCalls[1][0][0]["iStepNumber"] == 4


@pytest.mark.asyncio
async def test_fiRunInteractiveAndRecord_nonzero_exit():
    dictStep = {"sName": "Fail"}
    fnCallback = AsyncMock()
    dictInteractive = fdictCreateInteractiveContext()

    async def _fnFakeComplete(dictCtx):
        return 7, False

    with patch(
        "vaibify.gui.interactiveSteps._ftAwaitInteractiveComplete",
        side_effect=_fnFakeComplete,
    ), patch(
        "vaibify.gui.pipelineUtils._fnRecordRunStats",
    ), patch(
        "vaibify.gui.pipelineUtils._fnEmitStepResult",
        new_callable=AsyncMock,
    ) as mockEmitResult:
        iResult = await _fiRunInteractiveAndRecord(
            "dc", "cid", dictStep, 1, fnCallback, dictInteractive,
        )

    assert iResult == 7
    mockEmitResult.assert_awaited_once_with(fnCallback, 1, 7)


# -- waiting for a reply --


@pytest.mark.asyncio
async def test_fsAwaitInteractiveDecision_returns_response():
    dictInteractive = _fdictWaitingFor("interactivePause")

    async def _fnSetAfterDelay():
        await asyncio.sleep(0.01)
        _fnReply(dictInteractive, "skip")

    asyncio.ensure_future(_fnSetAfterDelay())
    sResult = await _fsAwaitInteractiveDecision(dictInteractive)
    assert sResult == "skip"


@pytest.mark.asyncio
async def test_a_new_wait_starts_without_the_last_reply():
    dictInteractive = _fdictWaitingFor("interactivePause")
    _fnReply(dictInteractive, "resume")
    _fnMarkAwaiting(dictInteractive, {"sType": "interactiveTerminalStart"})
    assert dictInteractive["sResponse"] == ""
    assert not dictInteractive["eventResume"].is_set()


@pytest.mark.asyncio
@pytest.mark.parametrize("iExitCode", [0, 42])
async def test_the_end_of_the_command_carries_its_exit_code(iExitCode):
    dictInteractive = _fdictWaitingFor("interactiveTerminalStart")
    _fnReply(dictInteractive, f"complete:{iExitCode}")
    assert await _ftAwaitInteractiveComplete(dictInteractive) == (
        iExitCode, False)


async def _ftRunAnswering(dictRepliesByEvent, fHours=24.0):
    """Run one interactive step, replying while each notice is being sent.

    Returns the exit code, the recorded run stats and the event types.
    """
    dictInteractive = fdictCreateInteractiveContext()
    dictStep = {"sName": "Inspect"}
    listTypes = []

    async def fnCallback(dictEvent):
        listTypes.append(dictEvent["sType"])
        for sReply in dictRepliesByEvent.get(dictEvent["sType"], []):
            _fnReply(dictInteractive, sReply)

    with patch(
        "vaibify.gui.interactiveSteps.F_INTERACTIVE_WAIT_HOURS", fHours,
    ):
        iExitCode = await _fiHandleInteractiveStep(
            None, "cid", dictStep, 1, fnCallback, dictInteractive)
    return iExitCode, dictStep.get("dictRunStats"), listTypes


F_SHORT_HOURS = 0.2 / 3600


@pytest.mark.falsification
@pytest.mark.asyncio
@pytest.mark.parametrize("dictReplies, iExpected", [
    ({"interactivePause": ["skip"]}, 0),
    ({"interactivePause": ["resume"],
      "interactiveTerminalStart": ["complete:17"]}, 17),
])
async def test_a_reply_sent_during_the_notice_is_kept(dictReplies, iExpected):
    """A quick reply can arrive before the notice has finished sending.

    Kills: getting ready for the reply only after the notice is sent
    """
    iExitCode, _, listTypes = await _ftRunAnswering(
        dictReplies, F_SHORT_HOURS)
    assert iExitCode == iExpected
    assert "interactiveAbandoned" not in listTypes


@pytest.mark.falsification
@pytest.mark.asyncio
@pytest.mark.parametrize("sStray", ["resume", "skip"])
async def test_a_stray_reply_never_ends_the_terminal_command(sStray):
    """Only the command's own end says how it ended.

    Kills: taking any reply as the end of the command
    """
    iExitCode, dictStats, _ = await _ftRunAnswering({
        "interactivePause": ["resume"],
        "interactiveTerminalStart": [sStray, "complete:17"]})
    assert iExitCode == 17
    assert dictStats["iExitCode"] == 17


@pytest.mark.falsification
@pytest.mark.asyncio
async def test_the_first_reply_to_a_wait_stands():
    """A late Skip cannot undo the Resume the run is already acting on.

    Kills: letting a later reply replace the first
    """
    iExitCode, _, listTypes = await _ftRunAnswering({
        "interactivePause": ["resume", "skip"],
        "interactiveTerminalStart": ["complete:17", "complete:0"]})
    assert "interactiveTerminalStart" in listTypes
    assert iExitCode == 17


@pytest.mark.falsification
@pytest.mark.asyncio
@pytest.mark.parametrize("sEventType, sReply", [
    ("interactivePause", "skip"),
    ("interactiveTerminalStart", "complete:130"),
])
async def test_a_reply_to_an_earlier_step_never_answers_a_later_one(
    sEventType, sReply,
):
    """An old dialog, or an old terminal, belongs to the step it opened for.

    Kills: accepting any reply of the right kind, whichever wait it names
    """
    dictContext = fdictCreateInteractiveContext()
    dictEarlier, dictLater = {"sType": sEventType}, {"sType": sEventType}
    _fnMarkAwaiting(dictContext, dictEarlier)
    _fnMarkAwaiting(dictContext, dictLater)
    for iNamed in (dictEarlier["iPauseSequence"], None):
        fnSetInteractiveResponse(dictContext, sReply, iNamed)
        assert not dictContext["eventResume"].is_set()
    fnSetInteractiveResponse(dictContext, sReply, dictLater["iPauseSequence"])
    assert dictContext["sResponse"] == sReply


@pytest.mark.falsification
@pytest.mark.asyncio
@pytest.mark.parametrize("genericNamed", [True, 1.0, "1", None])
async def test_only_a_whole_number_names_a_wait(genericNamed):
    """JSON true and 1.0 both equal 1 in Python, and name no wait.

    Kills: comparing the number without its type
    """
    dictContext = _fdictWaitingFor("interactivePause")
    dictContext["iPauseSequence"] = 1
    fnSetInteractiveResponse(dictContext, "skip", genericNamed)
    assert dictContext["sResponse"] == ""
    assert not dictContext["eventResume"].is_set()
    fnSetInteractiveResponse(dictContext, "skip", 1)
    assert dictContext["sResponse"] == "skip"


@pytest.mark.falsification
@pytest.mark.asyncio
async def test_a_command_that_exits_124_was_not_abandoned():
    """124 is also what the ``timeout`` program returns.

    Kills: reading the exit code as the sign of an abandoned step
    """
    iExitCode, dictStats, listTypes = await _ftRunAnswering({
        "interactivePause": ["resume"],
        "interactiveTerminalStart": [f"complete:{I_ABANDONED_EXIT_CODE}"]})
    assert iExitCode == dictStats["iExitCode"] == I_ABANDONED_EXIT_CODE
    assert "interactiveAbandoned" not in listTypes


@pytest.mark.asyncio
async def test_a_command_nobody_ends_is_abandoned():
    iExitCode, _, listTypes = await _ftRunAnswering(
        {"interactivePause": ["resume"]}, F_SHORT_HOURS)
    assert iExitCode == I_ABANDONED_EXIT_CODE
    assert "interactiveAbandoned" in listTypes


@pytest.mark.asyncio
async def test_a_reply_to_a_run_that_is_not_waiting_is_ignored():
    dictContext = fdictCreateInteractiveContext()
    _fnReply(dictContext, "resume")
    assert not dictContext["eventResume"].is_set()


# -- timeout / abandonment tests --


def test_module_constants_for_abandonment():
    assert F_INTERACTIVE_WAIT_HOURS == 24.0
    assert I_ABANDONED_EXIT_CODE == 124
    assert S_ABANDONED_SENTINEL == "abandoned:124"


def test_fsBuildAbandonedReason_mentions_hours():
    sReason = fsBuildAbandonedReason(24.0)
    assert "24" in sReason
    assert "abandoned" in sReason
    assert "h" in sReason


@pytest.mark.asyncio
async def test_fsAwaitInteractiveDecision_returns_sentinel_on_timeout():
    dictInteractive = fdictCreateInteractiveContext()
    with patch(
        "vaibify.gui.interactiveSteps.F_INTERACTIVE_WAIT_HOURS",
        1e-6,
    ):
        sResult = await _fsAwaitInteractiveDecision(dictInteractive)
    assert sResult == S_ABANDONED_SENTINEL


@pytest.mark.asyncio
async def test_ftAwaitInteractiveComplete_says_it_was_abandoned():
    dictInteractive = fdictCreateInteractiveContext()
    with patch(
        "vaibify.gui.interactiveSteps.F_INTERACTIVE_WAIT_HOURS",
        1e-6,
    ):
        tResult = await _ftAwaitInteractiveComplete(dictInteractive)
    assert tResult == (I_ABANDONED_EXIT_CODE, True)


@pytest.mark.asyncio
async def test_fiHandleInteractiveStep_emits_failure_on_abandonment():
    dictInteractive = fdictCreateInteractiveContext()
    fnCallback = AsyncMock()

    async def _fnFakeDecision(dictCtx):
        return S_ABANDONED_SENTINEL

    with patch(
        "vaibify.gui.interactiveSteps._fsAwaitInteractiveDecision",
        side_effect=_fnFakeDecision,
    ):
        iResult = await _fiHandleInteractiveStep(
            None, "cid", {"sName": "S"}, 4, fnCallback, dictInteractive,
        )

    assert iResult == I_ABANDONED_EXIT_CODE
    listTypes = [c[0][0]["sType"] for c in fnCallback.call_args_list]
    assert "interactivePause" in listTypes
    assert "interactiveAbandoned" in listTypes
    assert "stepFail" in listTypes
    dictAbandoned = next(
        c[0][0] for c in fnCallback.call_args_list
        if c[0][0]["sType"] == "interactiveAbandoned"
    )
    assert dictAbandoned["sFailureReason"].startswith(
        "interactive step abandoned"
    )
    assert dictAbandoned["iExitCode"] == I_ABANDONED_EXIT_CODE


@pytest.mark.asyncio
async def test_fiRunInteractiveAndRecord_handles_abandonment():
    dictStep = {"sName": "T"}
    fnCallback = AsyncMock()
    dictInteractive = fdictCreateInteractiveContext()

    async def _fnFakeComplete(dictCtx):
        return I_ABANDONED_EXIT_CODE, True

    with patch(
        "vaibify.gui.interactiveSteps._ftAwaitInteractiveComplete",
        side_effect=_fnFakeComplete,
    ), patch(
        "vaibify.gui.pipelineUtils._fnRecordRunStats",
    ), patch(
        "vaibify.gui.pipelineUtils._fnEmitStepResult",
        new_callable=AsyncMock,
    ):
        iResult = await _fiRunInteractiveAndRecord(
            "dc", "cid", dictStep, 2, fnCallback, dictInteractive,
        )

    assert iResult == I_ABANDONED_EXIT_CODE
    listTypes = [c[0][0]["sType"] for c in fnCallback.call_args_list]
    assert "interactiveAbandoned" in listTypes
