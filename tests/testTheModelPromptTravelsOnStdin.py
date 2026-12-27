"""The language-model fallback hands Claude its prompt on standard input.

Researcher-reported: test generation for a step with large outputs
failed with "Argument list too long" before Claude ever ran. The whole
prompt, data previews included, was quoted into the ``sh -c`` command
line, and Linux caps one command-line argument at 128 KiB
(``MAX_ARG_STRLEN``). The prompt now travels on the exec's standard
input, which has no such cap, and the command line stays the same few
words whatever the prompt holds.

The connection is a recording double: what is asserted is what the hub
asks the daemon to run, which is where the cap applies.
"""

from unittest.mock import MagicMock

import pytest

from vaibify.docker.dockerConnection import ExecResult
from vaibify.docker.execLane import S_EXEC_LANE_RESEARCHER_COMMAND
from vaibify.gui import llmInvoker


I_KERNEL_ARGUMENT_CAP_BYTES = 128 * 1024


def _fmockRecordingConnection():
    mockConnection = MagicMock(spec=[
        "ftRunProgramWithStdin", "ftResultExecuteCommand"])
    mockConnection.ftRunProgramWithStdin.return_value = ExecResult(
        iExitCode=0, sStdout="def test_ok():\n    pass\n", sStderr="")
    return mockConnection


@pytest.mark.falsification
def testALargePromptTravelsOnStdinAndTheCommandLineStaysSmall():
    """Kills: putting the prompt back on the command line."""
    sPrompt = "Data file previews:\n" + ("0.123456789 " * 30000)
    assert len(sPrompt.encode("utf-8")) > 2 * I_KERNEL_ARGUMENT_CAP_BYTES
    mockConnection = _fmockRecordingConnection()
    iExitCode, sOutput = llmInvoker.ftResultGenerateViaClaude(
        mockConnection, "cid", sPrompt, sUser="researcher")
    assert iExitCode == 0 and "def test_ok" in sOutput
    mockConnection.ftResultExecuteCommand.assert_not_called()
    tArguments, dictKeywords = mockConnection.ftRunProgramWithStdin.call_args
    _sContainerId, listCommand, baStdin = tArguments
    assert baStdin == sPrompt.encode("utf-8")
    assert all(len(sWord.encode("utf-8")) < 1024 for sWord in listCommand)
    assert "claude --print" in listCommand[-1]
    assert dictKeywords == {"sLane": S_EXEC_LANE_RESEARCHER_COMMAND}


def testTheOutputIsBothStreamsAsBefore():
    mockConnection = _fmockRecordingConnection()
    mockConnection.ftRunProgramWithStdin.return_value = ExecResult(
        iExitCode=1, sStdout="partial", sStderr=" not logged in")
    assert llmInvoker.ftResultGenerateViaClaude(
        mockConnection, "cid", "prompt") == (1, "partial not logged in")
