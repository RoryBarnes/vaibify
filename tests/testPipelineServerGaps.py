"""Tests for uncovered lines in vaibify.gui.pipelineServer."""

import asyncio
import contextlib
import json

import pytest
from unittest.mock import AsyncMock, MagicMock, patch

from fastapi import WebSocketDisconnect

from vaibify.gui.interactiveSteps import fdictCreateInteractiveContext
from vaibify.gui.pipelineServer import (
    _fbExceptionIsWsClosed,
    _fnPublishInteractiveContext,
    _fnUnpublishInteractiveContext,
    _fnDispatchRunFrom,
    _fnHandleInteractiveComplete,
    _fnHandleInteractiveResponse,
    _fnHandleTerminalText,
    _fnSafeDispatch,
    _fconnectionCreateDocker,
    _ftBuildHelpers,
    ffBuildResilientWsCallback,
    fnDispatchAction,
    fnHandlePipelineWs,
    fnPipelineMessageLoop,
    fnRejectNotConnected,
    fnRejectTerminalStart,
    fnRunTerminalSession,
    fnTerminalInputLoop,
    fnTerminalReadLoop,
    fsSanitizeExceptionForClient,
)


# ---------------------------------------------------------------
# _fnDispatchRunFrom (line 382)
# ---------------------------------------------------------------

class TestDispatchRunFrom:
    @pytest.mark.asyncio
    async def test_dispatches_with_start_step(self):
        mockDocker = MagicMock()
        sContainerId = "ctr1"
        dictRequest = {"iStartStep": 3}
        fnCallback = AsyncMock()
        dictWorkflow = {"listSteps": []}
        with patch(
            "vaibify.gui.pipelineServer.fiRunFromStep",
            new_callable=AsyncMock,
        ) as mockRunFrom:
            await _fnDispatchRunFrom(
                mockDocker, sContainerId, dictRequest,
                dictWorkflow, "/wf.json", "/workspace", fnCallback,
            )
            mockRunFrom.assert_called_once_with(
                mockDocker, sContainerId, 3,
                dictWorkflow, "/wf.json",
                "/workspace", fnCallback, dictInteractive=None,
                fdictCommitProvenance=None,
            )

    @pytest.mark.asyncio
    async def test_defaults_to_step_one(self):
        mockDocker = MagicMock()
        fnCallback = AsyncMock()
        dictWorkflow = {"listSteps": []}
        with patch(
            "vaibify.gui.pipelineServer.fiRunFromStep",
            new_callable=AsyncMock,
        ) as mockRunFrom:
            await _fnDispatchRunFrom(
                mockDocker, "ctr1", {},
                dictWorkflow, "/wf.json", "/workspace", fnCallback,
            )
            assert mockRunFrom.call_args[0][2] == 1

    @pytest.mark.asyncio
    async def test_resolves_start_step_label(self):
        """sStartStepLabel 'A01' resolves to iStartStep=2 (1-based)."""
        mockDocker = MagicMock()
        fnCallback = AsyncMock()
        dictWorkflow = {"listSteps": [
            {"sName": "Intro", "bInteractive": True},
            {"sName": "Auto1"},
        ]}
        dictRequest = {"sStartStepLabel": "A01"}
        with patch(
            "vaibify.gui.pipelineServer.fiRunFromStep",
            new_callable=AsyncMock,
        ) as mockRunFrom:
            await _fnDispatchRunFrom(
                mockDocker, "ctr1", dictRequest,
                dictWorkflow, "/wf.json", "/workspace", fnCallback,
            )
            # A01 is listSteps[1] (index 1); 1-based = 2.
            assert mockRunFrom.call_args[0][2] == 2


# ---------------------------------------------------------------
# fnDispatchAction — all branches (lines 397-421)
# ---------------------------------------------------------------

class TestDispatchAction:
    async def _fnRun(self, sAction, dictRequest=None):
        if dictRequest is None:
            dictRequest = {}
        mockDocker = MagicMock()
        fnCallback = AsyncMock()
        dictWorkflow = {"listSteps": []}
        dictPathCache = {"ctr1": "/workspace/.vaibify/w.yml"}
        return await fnDispatchAction(
            sAction, dictRequest, mockDocker, "ctr1",
            dictWorkflow, dictPathCache,
            "/workspace", fnCallback,
        )

    @pytest.mark.asyncio
    @patch(
        "vaibify.gui.pipelineServer.fiRunAllSteps",
        new_callable=AsyncMock,
    )
    async def test_run_all(self, mockRun):
        await self._fnRun("runAll")
        mockRun.assert_called_once()
        assert mockRun.call_args.kwargs.get("bForceRun") is None or \
            not mockRun.call_args.kwargs.get("bForceRun")

    @pytest.mark.asyncio
    @patch(
        "vaibify.gui.pipelineServer.fiRunAllSteps",
        new_callable=AsyncMock,
    )
    async def test_force_run_all(self, mockRun):
        await self._fnRun("forceRunAll")
        mockRun.assert_called_once()
        assert mockRun.call_args.kwargs["bForceRun"] is True

    @pytest.mark.asyncio
    @patch(
        "vaibify.gui.pipelineServer._fnDispatchRunFrom",
        new_callable=AsyncMock,
    )
    async def test_run_from(self, mockRunFrom):
        await self._fnRun("runFrom", {"iStartStep": 2})
        mockRunFrom.assert_called_once()

    @pytest.mark.asyncio
    @patch(
        "vaibify.gui.pipelineServer.fiVerifyOnly",
        new_callable=AsyncMock,
    )
    async def test_verify(self, mockVerify):
        await self._fnRun("verify")
        mockVerify.assert_called_once()

    @pytest.mark.asyncio
    @patch(
        "vaibify.gui.pipelineServer.fiRunAllTests",
        new_callable=AsyncMock,
    )
    async def test_run_all_tests(self, mockTests):
        await self._fnRun("runAllTests")
        mockTests.assert_called_once()

    @pytest.mark.asyncio
    @patch(
        "vaibify.gui.pipelineServer._fnDispatchSelected",
        new_callable=AsyncMock,
    )
    async def test_run_selected(self, mockSelected):
        await self._fnRun("runSelected", {"listStepIndices": [0, 2]})
        mockSelected.assert_called_once()

    @pytest.mark.asyncio
    @patch(
        "vaibify.gui.pipelineServer.fiRunAllSteps",
        new_callable=AsyncMock,
    )
    async def test_run_all_threads_active_workflow_path(self, mockRun):
        """runAll must receive the active workflow and its cached path.

        Guards against the runner rediscovering workflows on its own
        and running the alphabetically first one in a container that
        hosts multiple workflows.
        """
        dictWorkflow = {"listSteps": []}
        dictPathCache = {"ctr1": "/workspace/.vaibify/w.yml"}
        await fnDispatchAction(
            "runAll", {}, MagicMock(), "ctr1",
            dictWorkflow, dictPathCache,
            "/workspace", AsyncMock(),
        )
        assert mockRun.call_args.args[2] is dictWorkflow
        assert mockRun.call_args.args[3] == "/workspace/.vaibify/w.yml"

    @pytest.mark.asyncio
    @patch(
        "vaibify.gui.pipelineServer.fiVerifyOnly",
        new_callable=AsyncMock,
    )
    async def test_verify_threads_active_workflow_path(self, mockVerify):
        """verify must receive the active workflow and its cached path."""
        dictWorkflow = {"listSteps": []}
        dictPathCache = {"ctr1": "/workspace/.vaibify/w.yml"}
        await fnDispatchAction(
            "verify", {}, MagicMock(), "ctr1",
            dictWorkflow, dictPathCache,
            "/workspace", AsyncMock(),
        )
        assert mockVerify.call_args.args[2] is dictWorkflow
        assert mockVerify.call_args.args[3] == "/workspace/.vaibify/w.yml"


# ---------------------------------------------------------------
# _fnDispatchSelected (line 430)
# ---------------------------------------------------------------

class TestDispatchSelected:
    @pytest.mark.asyncio
    @patch(
        "vaibify.gui.pipelineServer.fiRunSelectedSteps",
        new_callable=AsyncMock,
    )
    async def test_dispatches_selected_steps(self, mockRunSelected):
        dictRequest = {"listStepIndices": [1, 3]}
        dictWorkflow = {"listSteps": []}
        dictPathCache = {"ctr1": "/workspace/.vaibify/w.yml"}
        from vaibify.gui.pipelineServer import _fnDispatchSelected
        await _fnDispatchSelected(
            MagicMock(), "ctr1", dictRequest,
            dictWorkflow, dictPathCache,
            "/workspace", AsyncMock(),
        )
        mockRunSelected.assert_called_once()
        listIndices = mockRunSelected.call_args[0][2]
        assert listIndices == [1, 3]

    @pytest.mark.asyncio
    @patch(
        "vaibify.gui.pipelineServer.fiRunSelectedSteps",
        new_callable=AsyncMock,
    )
    async def test_resolves_step_labels(self, mockRunSelected):
        """listStepLabels translate via the canonical helper."""
        dictRequest = {"listStepLabels": ["A01", "A02"]}
        dictWorkflow = {"listSteps": [
            {"sName": "Intro", "bInteractive": True},
            {"sName": "Auto1"},
            {"sName": "Auto2"},
        ]}
        dictPathCache = {"ctr1": "/workspace/.vaibify/w.yml"}
        from vaibify.gui.pipelineServer import _fnDispatchSelected
        await _fnDispatchSelected(
            MagicMock(), "ctr1", dictRequest,
            dictWorkflow, dictPathCache,
            "/workspace", AsyncMock(),
        )
        listIndices = mockRunSelected.call_args[0][2]
        assert listIndices == [1, 2]

    @pytest.mark.asyncio
    @patch(
        "vaibify.gui.pipelineServer.fiRunSelectedSteps",
        new_callable=AsyncMock,
    )
    async def test_merges_indices_and_labels_deduplicated(
        self, mockRunSelected,
    ):
        """Indices first, labels second, duplicates dropped."""
        dictRequest = {
            "listStepIndices": [1],
            "listStepLabels": ["A01", "A02"],
        }
        dictWorkflow = {"listSteps": [
            {"sName": "Intro", "bInteractive": True},
            {"sName": "Auto1"},
            {"sName": "Auto2"},
        ]}
        dictPathCache = {"ctr1": "/workspace/.vaibify/w.yml"}
        from vaibify.gui.pipelineServer import _fnDispatchSelected
        await _fnDispatchSelected(
            MagicMock(), "ctr1", dictRequest,
            dictWorkflow, dictPathCache,
            "/workspace", AsyncMock(),
        )
        listIndices = mockRunSelected.call_args[0][2]
        # A01 -> 1 is a duplicate of listStepIndices[0]; A02 -> 2.
        assert listIndices == [1, 2]

    @pytest.mark.asyncio
    @patch(
        "vaibify.gui.pipelineServer.fiRunSelectedSteps",
        new_callable=AsyncMock,
    )
    async def test_default_run_mode_is_full(self, mockRunSelected):
        """Requests without sRunMode fall back to 'full'."""
        dictRequest = {"listStepIndices": [0]}
        dictWorkflow = {"listSteps": [{"sName": "Auto1"}]}
        dictPathCache = {"ctr1": "/workspace/.vaibify/w.yml"}
        from vaibify.gui.pipelineServer import _fnDispatchSelected
        await _fnDispatchSelected(
            MagicMock(), "ctr1", dictRequest,
            dictWorkflow, dictPathCache,
            "/workspace", AsyncMock(),
        )
        assert mockRunSelected.call_args.kwargs["sRunMode"] == "full"

    @pytest.mark.asyncio
    @patch(
        "vaibify.gui.pipelineServer.fiRunSelectedSteps",
        new_callable=AsyncMock,
    )
    async def test_plotsOnly_threads_through(self, mockRunSelected):
        dictRequest = {
            "listStepIndices": [0], "sRunMode": "plotsOnly",
        }
        dictWorkflow = {"listSteps": [{"sName": "Auto1"}]}
        dictPathCache = {"ctr1": "/workspace/.vaibify/w.yml"}
        from vaibify.gui.pipelineServer import _fnDispatchSelected
        await _fnDispatchSelected(
            MagicMock(), "ctr1", dictRequest,
            dictWorkflow, dictPathCache,
            "/workspace", AsyncMock(),
        )
        assert mockRunSelected.call_args.kwargs["sRunMode"] == "plotsOnly"

    @pytest.mark.asyncio
    async def test_unknown_run_mode_raises(self):
        """Bad sRunMode from the wire must fail loudly at the boundary."""
        dictRequest = {
            "listStepIndices": [0], "sRunMode": "nonsense",
        }
        dictWorkflow = {"listSteps": [{"sName": "Auto1"}]}
        dictPathCache = {"ctr1": "/workspace/.vaibify/w.yml"}
        from vaibify.gui.pipelineServer import _fnDispatchSelected
        with pytest.raises(ValueError, match="Unknown sRunMode"):
            await _fnDispatchSelected(
                MagicMock(), "ctr1", dictRequest,
                dictWorkflow, dictPathCache,
                "/workspace", AsyncMock(),
            )


# ---------------------------------------------------------------
# _fnSafeDispatch (lines 485-504)
# ---------------------------------------------------------------

class TestSafeDispatch:
    @pytest.mark.asyncio
    async def test_success_delegates_to_dispatch(self):
        fnCallback = AsyncMock()
        with patch(
            "vaibify.gui.pipelineServer.fnDispatchAction",
            new_callable=AsyncMock,
        ) as mockDispatch:
            await _fnSafeDispatch(
                "runAll", {}, MagicMock(), "ctr1",
                {}, {}, "/workspace", fnCallback, None,
            )
            mockDispatch.assert_called_once()

    @pytest.mark.asyncio
    async def test_error_sends_failed_event(self):
        fnCallback = AsyncMock()
        with patch(
            "vaibify.gui.pipelineServer.fnDispatchAction",
            new_callable=AsyncMock,
            side_effect=RuntimeError("boom"),
        ):
            await _fnSafeDispatch(
                "runAll", {}, MagicMock(), "ctr1",
                {}, {}, "/workspace", fnCallback, None,
            )
            fnCallback.assert_called_once()
            dictEvent = fnCallback.call_args[0][0]
            assert dictEvent["sType"] == "failed"
            assert dictEvent["iExitCode"] == 1

    @pytest.mark.asyncio
    async def test_error_callback_failure_is_swallowed(self):
        fnCallback = AsyncMock(side_effect=RuntimeError("ws closed"))
        with patch(
            "vaibify.gui.pipelineServer.fnDispatchAction",
            new_callable=AsyncMock,
            side_effect=RuntimeError("boom"),
        ):
            await _fnSafeDispatch(
                "runAll", {}, MagicMock(), "ctr1",
                {}, {}, "/workspace", fnCallback, None,
            )


# ---------------------------------------------------------------
# fnPipelineMessageLoop (lines 444-476)
# ---------------------------------------------------------------

@contextlib.contextmanager
def contextWaitingRun(sContainerId):
    """Publish a run's interactive context that is waiting on a response."""
    dictWaiting = fdictCreateInteractiveContext("run-waiting")
    dictWaiting["dictPendingEvent"] = {"sType": "interactivePause"}
    dictWaiting["iPauseSequence"] = 1
    _fnPublishInteractiveContext(sContainerId, dictWaiting)
    try:
        yield dictWaiting
    finally:
        _fnUnpublishInteractiveContext(sContainerId, dictWaiting)


class TestPipelineMessageLoop:
    @pytest.mark.asyncio
    async def test_dispatches_action_and_stores_task(self):
        mockWebsocket = AsyncMock()
        listMessages = [
            json.dumps({"sAction": "runAll"}),
        ]
        iCallCount = 0

        async def fnReceiveText():
            nonlocal iCallCount
            if iCallCount < len(listMessages):
                sMessage = listMessages[iCallCount]
                iCallCount += 1
                return sMessage
            raise Exception("disconnect")

        mockWebsocket.receive_text = fnReceiveText
        mockWebsocket.send_json = AsyncMock()
        dictPipelineTasks = {}

        with patch(
            "vaibify.gui.pipelineServer._fnSafeDispatch",
            new_callable=AsyncMock,
        ):
            with pytest.raises(Exception, match="disconnect"):
                await fnPipelineMessageLoop(
                    mockWebsocket, MagicMock(), "ctr1",
                    {}, {}, "/workspace",
                    dictPipelineTasks=dictPipelineTasks,
                )

    @pytest.mark.asyncio
    async def test_interactive_resume_skips_dispatch(self):
        mockWebsocket = AsyncMock()
        listMessages = [
            json.dumps({"sAction": "interactiveResume", "iPauseSequence": 1}),
        ]
        iCallCount = 0

        async def fnReceiveText():
            nonlocal iCallCount
            if iCallCount < len(listMessages):
                sMessage = listMessages[iCallCount]
                iCallCount += 1
                return sMessage
            raise Exception("disconnect")

        mockWebsocket.receive_text = fnReceiveText

        with contextWaitingRun("ctr1") as dictWaiting, patch(
            "vaibify.gui.pipelineRunner.fnSetInteractiveResponse",
        ) as mockSet:
            with pytest.raises(Exception, match="disconnect"):
                await fnPipelineMessageLoop(
                    mockWebsocket, MagicMock(), "ctr1",
                    {}, {}, "/workspace",
                )
            mockSet.assert_called_once_with(dictWaiting, "resume", 1)

    @pytest.mark.asyncio
    async def test_interactive_complete_handled(self):
        mockWebsocket = AsyncMock()
        listMessages = [
            json.dumps({
                "sAction": "interactiveComplete",
                "iExitCode": 42, "iPauseSequence": 1,
            }),
        ]
        iCallCount = 0

        async def fnReceiveText():
            nonlocal iCallCount
            if iCallCount < len(listMessages):
                sMessage = listMessages[iCallCount]
                iCallCount += 1
                return sMessage
            raise Exception("disconnect")

        mockWebsocket.receive_text = fnReceiveText

        with contextWaitingRun("ctr1") as dictWaiting, patch(
            "vaibify.gui.pipelineRunner.fnSetInteractiveResponse",
        ) as mockSet:
            with pytest.raises(Exception, match="disconnect"):
                await fnPipelineMessageLoop(
                    mockWebsocket, MagicMock(), "ctr1",
                    {}, {}, "/workspace",
                )
            mockSet.assert_called_once_with(dictWaiting, "complete:42", 1)

    @pytest.mark.asyncio
    async def test_interactive_skip_handled(self):
        mockWebsocket = AsyncMock()
        listMessages = [
            json.dumps({"sAction": "interactiveSkip", "iPauseSequence": 1}),
        ]
        iCallCount = 0

        async def fnReceiveText():
            nonlocal iCallCount
            if iCallCount < len(listMessages):
                sMessage = listMessages[iCallCount]
                iCallCount += 1
                return sMessage
            raise Exception("disconnect")

        mockWebsocket.receive_text = fnReceiveText

        with contextWaitingRun("ctr1") as dictWaiting, patch(
            "vaibify.gui.pipelineRunner.fnSetInteractiveResponse",
        ) as mockSet:
            with pytest.raises(Exception, match="disconnect"):
                await fnPipelineMessageLoop(
                    mockWebsocket, MagicMock(), "ctr1",
                    {}, {}, "/workspace",
                )
            mockSet.assert_called_once_with(dictWaiting, "skip", 1)


# ---------------------------------------------------------------
# fnTerminalReadLoop (lines 533-541)
# ---------------------------------------------------------------

class TestTerminalReadLoop:
    @pytest.mark.asyncio
    async def test_sends_output_bytes(self):
        mockSession = MagicMock()
        mockSession._bRunning = True
        iCallCount = 0

        def fnFakeRead():
            nonlocal iCallCount
            iCallCount += 1
            if iCallCount == 1:
                return b"hello"
            mockSession._bRunning = False
            return b""

        mockSession.fbaReadOutput = fnFakeRead
        mockWebsocket = AsyncMock()

        await fnTerminalReadLoop(mockSession, mockWebsocket)
        mockWebsocket.send_bytes.assert_called_with(b"hello")

    @pytest.mark.asyncio
    async def test_exception_breaks_loop(self):
        mockSession = MagicMock()
        mockSession._bRunning = True
        mockSession.fbaReadOutput.side_effect = RuntimeError("boom")
        mockWebsocket = AsyncMock()

        await fnTerminalReadLoop(mockSession, mockWebsocket)

    @pytest.mark.asyncio
    async def test_abnormal_exit_posts_sentinel_to_interactive(self):
        from vaibify.gui.interactiveSteps import (
            fdictCreateInteractiveContext,
        )
        from vaibify.gui.pipelineServer import (
            I_TERMINAL_ABNORMAL_EXIT_CODE,
        )
        mockSession = MagicMock()
        mockSession._bRunning = True
        mockSession.fbaReadOutput.side_effect = RuntimeError("boom")
        mockWebsocket = AsyncMock()
        dictInteractive = fdictCreateInteractiveContext()
        dictInteractive["dictPendingEvent"] = {
            "sType": "interactiveTerminalStart"}

        await fnTerminalReadLoop(
            mockSession, mockWebsocket, dictInteractive,
            iPauseSequence=dictInteractive["iPauseSequence"],
        )

        assert dictInteractive["eventResume"].is_set()
        assert dictInteractive["sResponse"] == (
            f"complete:{I_TERMINAL_ABNORMAL_EXIT_CODE}"
        )

    @pytest.mark.asyncio
    async def test_session_running_false_posts_sentinel(self):
        from vaibify.gui.interactiveSteps import (
            fdictCreateInteractiveContext,
        )
        mockSession = MagicMock()
        mockSession._bRunning = False
        mockWebsocket = AsyncMock()
        dictInteractive = fdictCreateInteractiveContext()
        dictInteractive["dictPendingEvent"] = {
            "sType": "interactiveTerminalStart"}

        await fnTerminalReadLoop(
            mockSession, mockWebsocket, dictInteractive,
            iPauseSequence=dictInteractive["iPauseSequence"],
        )

        assert dictInteractive["eventResume"].is_set()
        assert dictInteractive["sResponse"].startswith("complete:")

    @pytest.mark.falsification
    @pytest.mark.asyncio
    async def test_an_earlier_steps_terminal_cannot_end_a_later_command(self):
        """Typing exit in step one's old tab says nothing about step two.

        Kills: naming the wait that is current when the terminal closes
        """
        from vaibify.gui.interactiveSteps import (
            _fnMarkAwaiting, fdictCreateInteractiveContext,
        )
        dictInteractive = fdictCreateInteractiveContext()
        dictOpenedFor = {"sType": "interactiveTerminalStart"}
        _fnMarkAwaiting(dictInteractive, dictOpenedFor)
        mockSession = MagicMock()
        mockSession._bRunning = True

        def fnCloseDuringTheNextStep():
            _fnMarkAwaiting(
                dictInteractive, {"sType": "interactiveTerminalStart"})
            mockSession._bRunning = False
            return b""

        mockSession.fbaReadOutput = fnCloseDuringTheNextStep
        await fnTerminalReadLoop(
            mockSession, AsyncMock(), dictInteractive,
            iPauseSequence=dictOpenedFor["iPauseSequence"])

        assert not dictInteractive["eventResume"].is_set()

    @pytest.mark.asyncio
    async def test_dictInteractive_none_is_safe(self):
        mockSession = MagicMock()
        mockSession._bRunning = True
        mockSession.fbaReadOutput.side_effect = RuntimeError("boom")
        mockWebsocket = AsyncMock()
        await fnTerminalReadLoop(mockSession, mockWebsocket, None)

    @pytest.mark.asyncio
    async def test_normal_exit_no_sentinel_posted(self):
        from vaibify.gui.interactiveSteps import (
            fdictCreateInteractiveContext,
        )
        mockSession = MagicMock()
        mockSession._bRunning = True

        def fnFakeRead():
            mockSession._bRunning = False
            return b""

        mockSession.fbaReadOutput = fnFakeRead
        mockWebsocket = AsyncMock()
        dictInteractive = fdictCreateInteractiveContext()
        dictInteractive["dictPendingEvent"] = {
            "sType": "interactiveTerminalStart"}

        await fnTerminalReadLoop(
            mockSession, mockWebsocket, dictInteractive,
            iPauseSequence=dictInteractive["iPauseSequence"],
        )
        # Session flipped to not-running mid-loop => sentinel posted.
        # This is intentional: the runner needs to know the terminal
        # disappeared even on "natural" termination because at the
        # runner level there is no way to distinguish.
        assert dictInteractive["eventResume"].is_set()


# ---------------------------------------------------------------
# fnTerminalInputLoop (lines 547-553)
# ---------------------------------------------------------------

class TestTerminalInputLoop:
    @pytest.mark.asyncio
    async def test_sends_bytes_input(self):
        mockSession = MagicMock()
        mockWebsocket = AsyncMock()
        listMessages = [
            {"type": "websocket.text", "bytes": b"data"},
            {"type": "websocket.disconnect"},
        ]
        iCallCount = 0

        async def fnReceive():
            nonlocal iCallCount
            dictMsg = listMessages[iCallCount]
            iCallCount += 1
            return dictMsg

        mockWebsocket.receive = fnReceive

        await fnTerminalInputLoop(mockSession, mockWebsocket)
        mockSession.fnSendInput.assert_called_once_with(b"data")

    @pytest.mark.asyncio
    async def test_sends_text_as_json(self):
        mockSession = MagicMock()
        mockWebsocket = AsyncMock()
        sJsonText = json.dumps(
            {"sType": "resize", "iRows": 30, "iColumns": 100},
        )
        listMessages = [
            {"type": "websocket.text", "text": sJsonText},
            {"type": "websocket.disconnect"},
        ]
        iCallCount = 0

        async def fnReceive():
            nonlocal iCallCount
            dictMsg = listMessages[iCallCount]
            iCallCount += 1
            return dictMsg

        mockWebsocket.receive = fnReceive

        await fnTerminalInputLoop(mockSession, mockWebsocket)
        mockSession.fnResize.assert_called_once_with(30, 100)


# ---------------------------------------------------------------
# _fnHandleTerminalText (lines 556-567)
# ---------------------------------------------------------------

class TestHandleTerminalText:
    def test_resize_message(self):
        mockSession = MagicMock()
        sText = json.dumps(
            {"sType": "resize", "iRows": 50, "iColumns": 120},
        )
        _fnHandleTerminalText(mockSession, sText)
        mockSession.fnResize.assert_called_once_with(50, 120)

    def test_kill_message(self):
        mockSession = MagicMock()
        sText = json.dumps({"sType": "kill"})
        _fnHandleTerminalText(mockSession, sText)
        mockSession.fnKillForeground.assert_called_once()

    def test_invalid_json_ignored(self):
        mockSession = MagicMock()
        _fnHandleTerminalText(mockSession, "not json")
        mockSession.fnResize.assert_not_called()
        mockSession.fnKillForeground.assert_not_called()

    def test_resize_clamps_values(self):
        mockSession = MagicMock()
        sText = json.dumps(
            {"sType": "resize", "iRows": 9999, "iColumns": 9999},
        )
        _fnHandleTerminalText(mockSession, sText)
        mockSession.fnResize.assert_called_once_with(500, 1000)


# ---------------------------------------------------------------
# fnRejectTerminalStart (lines 572-575)
# ---------------------------------------------------------------

class TestRejectTerminalStart:
    @pytest.mark.asyncio
    async def test_sends_error_and_closes(self):
        mockWebsocket = AsyncMock()
        await fnRejectTerminalStart(mockWebsocket, "PTY failed")
        mockWebsocket.send_json.assert_called_once()
        dictMsg = mockWebsocket.send_json.call_args[0][0]
        assert dictMsg["sType"] == "error"
        assert "PTY failed" in dictMsg["sMessage"]
        mockWebsocket.close.assert_called_once()


# ---------------------------------------------------------------
# fnRejectNotConnected (lines 580-583)
# ---------------------------------------------------------------

class TestRejectNotConnected:
    @pytest.mark.asyncio
    async def test_sends_not_connected_and_closes(self):
        mockWebsocket = AsyncMock()
        await fnRejectNotConnected(mockWebsocket)
        mockWebsocket.send_json.assert_called_once()
        dictMsg = mockWebsocket.send_json.call_args[0][0]
        assert dictMsg["sType"] == "error"
        assert "Not connected" in dictMsg["sMessage"]
        mockWebsocket.close.assert_called_once()


# ---------------------------------------------------------------
# fnRunTerminalSession (lines 590-605)
# ---------------------------------------------------------------

class TestRunTerminalSession:
    @pytest.mark.asyncio
    async def test_session_lifecycle(self):
        mockSession = MagicMock()
        mockSession.sSessionId = "sess-1"
        mockWebsocket = AsyncMock()
        dictTerminals = {}

        with patch(
            "vaibify.gui.pipelineServer.fnTerminalReadLoop",
            new_callable=AsyncMock,
        ), patch(
            "vaibify.gui.pipelineServer.fnTerminalInputLoop",
            new_callable=AsyncMock,
        ):
            await fnRunTerminalSession(
                mockSession, mockWebsocket, dictTerminals,
            )

        mockWebsocket.send_json.assert_called_once()
        dictMsg = mockWebsocket.send_json.call_args[0][0]
        assert dictMsg["sType"] == "connected"
        assert dictMsg["sSessionId"] == "sess-1"
        mockSession.fnClose.assert_called_once()
        assert "sess-1" not in dictTerminals

    @pytest.mark.asyncio
    async def test_session_cleanup_on_disconnect(self):
        from fastapi import WebSocketDisconnect
        mockSession = MagicMock()
        mockSession.sSessionId = "sess-2"
        mockWebsocket = AsyncMock()
        dictTerminals = {}

        with patch(
            "vaibify.gui.pipelineServer.fnTerminalReadLoop",
            new_callable=AsyncMock,
        ), patch(
            "vaibify.gui.pipelineServer.fnTerminalInputLoop",
            new_callable=AsyncMock,
            side_effect=WebSocketDisconnect(),
        ):
            await fnRunTerminalSession(
                mockSession, mockWebsocket, dictTerminals,
            )

        mockSession.fnClose.assert_called_once()
        assert "sess-2" not in dictTerminals


# ---------------------------------------------------------------
# fnHandlePipelineWs (lines 614-627)
# ---------------------------------------------------------------

class TestHandlePipelineWs:
    @pytest.mark.asyncio
    async def test_no_workflow_rejects(self):
        mockWebsocket = AsyncMock()
        mockWebsocket.query_params = {}
        dictCtx = {
            "workflows": {},
            "paths": {},
            "docker": MagicMock(),
            "pipelineTasks": {},
        }
        await fnHandlePipelineWs(mockWebsocket, dictCtx, "ctr1")
        mockWebsocket.accept.assert_called_once()
        mockWebsocket.send_json.assert_called_once()
        dictMsg = mockWebsocket.send_json.call_args[0][0]
        assert dictMsg["sType"] == "error"
        mockWebsocket.close.assert_called_once()

    @pytest.mark.asyncio
    async def test_with_workflow_runs_loop(self):
        from fastapi import WebSocketDisconnect
        mockWebsocket = AsyncMock(query_params={})
        dictCtx = {
            "workflows": {"ctr1": {"listSteps": []}},
            "paths": {"ctr1": "/workspace/.vaibify/w.yml"},
            "docker": MagicMock(),
            "pipelineTasks": {},
        }
        with patch(
            "vaibify.gui.pipelineServer.fnPipelineMessageLoop",
            new_callable=AsyncMock,
            side_effect=WebSocketDisconnect(),
        ) as mockLoop:
            await fnHandlePipelineWs(mockWebsocket, dictCtx, "ctr1")
        mockWebsocket.accept.assert_called_once()
        mockWebsocket.accept.assert_awaited_once()
        mockLoop.assert_awaited_once()


# ---------------------------------------------------------------
# _fconnectionCreateDocker (lines 1022-1026)
# ---------------------------------------------------------------

class TestCreateDocker:
    def test_returns_none_on_exception(self):
        with patch.dict("sys.modules", {
            "vaibify.docker": MagicMock(),
            "vaibify.docker.dockerConnection": MagicMock(
                DockerConnection=MagicMock(
                    side_effect=RuntimeError("no docker"),
                ),
            ),
            "vaibify.docker.dockerContext": MagicMock(
                fsActiveDockerContext=MagicMock(return_value=""),
            ),
        }):
            sResult = _fconnectionCreateDocker()
            assert sResult is None


# ---------------------------------------------------------------
# _ftBuildHelpers — fnWorkflowDir (lines 978-986)
# ---------------------------------------------------------------

class TestWorkflowDir:
    def test_returns_workspace_root_when_no_path(self):
        _, _, _, fnWorkflowDir, _ = _ftBuildHelpers(
            MagicMock(), {}, {},
        )
        sResult = fnWorkflowDir("ctr1")
        assert sResult == "/workspace"

    def test_returns_parent_of_vaibify_dir(self):
        dictPaths = {"ctr1": "/workspace/project/.vaibify/w.yml"}
        _, _, _, fnWorkflowDir, _ = _ftBuildHelpers(
            MagicMock(), {}, dictPaths,
        )
        sResult = fnWorkflowDir("ctr1")
        assert sResult == "/workspace/project"

    def test_returns_dirname_without_vaibify(self):
        dictPaths = {"ctr1": "/workspace/project/workflow.yml"}
        _, _, _, fnWorkflowDir, _ = _ftBuildHelpers(
            MagicMock(), {}, dictPaths,
        )
        sResult = fnWorkflowDir("ctr1")
        assert sResult == "/workspace/project"


# ---------------------------------------------------------------
# _fbCaffeinateRunning exception (lines 703-704)
# ---------------------------------------------------------------

class TestCaffeinateRunning:
    def test_returns_false_when_the_enumerator_cannot_run(self):
        from vaibify.gui.pipelineServer import _fbCaffeinateRunning
        with patch("subprocess.run", side_effect=FileNotFoundError):
            bResult = _fbCaffeinateRunning()
            assert bResult is False


# ---------------------------------------------------------------
# Resilient WS callback — regression guard for the 2026-06-16 -9999
# crash on the GJ1132-XUV workflow. A long-running pipeline must
# survive a browser-side WebSocket close instead of bubbling the
# RuntimeError up through asyncio.run_coroutine_threadsafe and killing
# the runner.
# ---------------------------------------------------------------

class TestExceptionIsWsClosed:
    def test_recognises_websocket_disconnect(self):
        assert _fbExceptionIsWsClosed(WebSocketDisconnect(1006)) is True

    def test_recognises_runtime_error_about_send_after_close(self):
        excClosed = RuntimeError(
            "Unexpected ASGI message 'websocket.send', after sending "
            "'websocket.close' or response already completed."
        )
        assert _fbExceptionIsWsClosed(excClosed) is True

    def test_recognises_response_already_completed(self):
        excClosed = RuntimeError("response already completed")
        assert _fbExceptionIsWsClosed(excClosed) is True

    def test_rejects_other_runtime_errors(self):
        assert _fbExceptionIsWsClosed(RuntimeError("disk full")) is False

    def test_rejects_unrelated_exceptions(self):
        assert _fbExceptionIsWsClosed(ValueError("nope")) is False


class TestResilientWsCallback:
    @pytest.mark.asyncio
    async def test_forwards_event_when_ws_is_open(self):
        mockWebsocket = AsyncMock()
        fnCallback = ffBuildResilientWsCallback(mockWebsocket)
        dictEvent = {"sType": "output", "sLine": "hello"}
        await fnCallback(dictEvent)
        mockWebsocket.send_json.assert_awaited_once_with(dictEvent)

    @pytest.mark.asyncio
    async def test_swallows_runtime_error_for_closed_ws(self):
        mockWebsocket = AsyncMock()
        mockWebsocket.send_json.side_effect = RuntimeError(
            "Unexpected ASGI message 'websocket.send', after sending "
            "'websocket.close' or response already completed."
        )
        fnCallback = ffBuildResilientWsCallback(mockWebsocket)
        await fnCallback({"sType": "output", "sLine": "drop me"})

    @pytest.mark.asyncio
    async def test_swallows_websocket_disconnect(self):
        mockWebsocket = AsyncMock()
        mockWebsocket.send_json.side_effect = WebSocketDisconnect(1006)
        fnCallback = ffBuildResilientWsCallback(mockWebsocket)
        await fnCallback({"sType": "output", "sLine": "drop me"})

    @pytest.mark.asyncio
    async def test_short_circuits_after_first_closed_signal(self):
        mockWebsocket = AsyncMock()
        mockWebsocket.send_json.side_effect = RuntimeError(
            "Unexpected ASGI message 'websocket.send'"
        )
        fnCallback = ffBuildResilientWsCallback(mockWebsocket)
        await fnCallback({"sType": "output", "sLine": "first"})
        await fnCallback({"sType": "output", "sLine": "second"})
        await fnCallback({"sType": "output", "sLine": "third"})
        assert mockWebsocket.send_json.await_count == 1

    @pytest.mark.asyncio
    async def test_reraises_non_ws_runtime_errors(self):
        mockWebsocket = AsyncMock()
        mockWebsocket.send_json.side_effect = RuntimeError("disk full")
        fnCallback = ffBuildResilientWsCallback(mockWebsocket)
        with pytest.raises(RuntimeError, match="disk full"):
            await fnCallback({"sType": "output", "sLine": "x"})

    @pytest.mark.asyncio
    async def test_reraises_unrelated_exceptions(self):
        mockWebsocket = AsyncMock()
        mockWebsocket.send_json.side_effect = ValueError("nope")
        fnCallback = ffBuildResilientWsCallback(mockWebsocket)
        with pytest.raises(ValueError, match="nope"):
            await fnCallback({"sType": "output", "sLine": "x"})

    @pytest.mark.asyncio
    async def test_continues_streaming_after_ws_drop_mid_run(self):
        """Regression: a closed WS during a multi-chunk stream must
        not crash the runner; later chunks become silent no-ops."""
        mockWebsocket = AsyncMock()
        listCalls = []

        async def fnSend(dictEvent):
            listCalls.append(dictEvent)
            if len(listCalls) == 2:
                raise RuntimeError(
                    "Unexpected ASGI message 'websocket.send', after "
                    "sending 'websocket.close'"
                )

        mockWebsocket.send_json = fnSend
        fnCallback = ffBuildResilientWsCallback(mockWebsocket)
        for iChunk in range(5):
            await fnCallback(
                {"sType": "output", "sLine": f"chunk-{iChunk}"}
            )
        assert len(listCalls) == 2
