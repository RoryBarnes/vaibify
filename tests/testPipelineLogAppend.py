"""A run's log reaches the container whatever its size, and loses nothing.

The log was appended as one ``bash -c`` argument: past roughly 96 KB
between flushes it exceeded Linux's per-argument limit, the append
failed, and the whole buffer was cleared anyway. On a host project the
failure surfaced as an ``OSError`` that ended the run after its step had
passed. These tests run the real append against a fake container that
decodes exactly what the command would write.
"""

import asyncio
import base64
import re

import pytest

from vaibify.docker.execArgumentBudget import I_EXEC_ARGUMENT_BUDGET_BYTES
from vaibify.gui import pipelineLogger

S_LOG_PATH = "/workspace/project/.vaibify/logs/run.log"
RE_ENCODED = re.compile(r"printf '%s' '([A-Za-z0-9+/=]*)' \| base64 -d")


class FakeContainerLog:
    """Decodes each append command the way the container's shell would."""

    def __init__(self, listOutcomes=None):
        self.listCommandLengths = []
        self.sWritten = ""
        self.listOutcomes = list(listOutcomes or [])

    def ftResultExecuteCommand(self, sContainerId, sCommand):
        self.listCommandLengths.append(len(sCommand))
        sOutcome = self.listOutcomes.pop(0) if self.listOutcomes else "ok"
        if sOutcome == "oserror":
            raise OSError("the host refused the write")
        if sOutcome == "argument-too-long":
            return (126, "bash: Argument list too long")
        self.sWritten += base64.b64decode(
            RE_ENCODED.search(sCommand).group(1)).decode("utf-8")
        return (0, "")


def _flistLines(iCount, iLineBytes=200):
    return [f"{iIndex:06d} " + "x" * iLineBytes for iIndex in range(iCount)]


def _fnFlush(connection, listLines):
    asyncio.run(pipelineLogger.fnWriteLogToContainer(
        connection, "cid", S_LOG_PATH, listLines))


@pytest.mark.falsification
def testALogLargerThanOneExecArgumentIsWrittenInChunksThatEachFit():
    """Kills: sending the whole buffer as one command argument."""
    connection = FakeContainerLog()
    listLines = _flistLines(2000)
    sExpected = "\n".join(listLines) + "\n"
    assert len(sExpected) > 3 * I_EXEC_ARGUMENT_BUDGET_BYTES
    _fnFlush(connection, listLines)
    assert connection.sWritten == sExpected
    assert len(connection.listCommandLengths) > 3
    assert max(connection.listCommandLengths) < I_EXEC_ARGUMENT_BUDGET_BYTES
    assert listLines == []


@pytest.mark.falsification
def testAFailedAppendKeepsTheUnwrittenLinesForTheNextFlush():
    """Kills: clearing the buffer whether or not the append happened."""
    connection = FakeContainerLog(listOutcomes=["ok", "argument-too-long"])
    listLines = _flistLines(1000)
    _fnFlush(connection, listLines)
    iWritten = connection.sWritten.count("\n")
    assert 0 < iWritten < 1000
    assert listLines == _flistLines(1000)[iWritten:]
    connection.listOutcomes = []
    _fnFlush(connection, listLines)
    assert connection.sWritten == "\n".join(_flistLines(1000)) + "\n"
    assert listLines == []


@pytest.mark.falsification
def testAHostLegFailureDoesNotEndTheRunAndKeepsTheLines():
    """Kills: letting a host-side OSError propagate out of the flush."""
    connection = FakeContainerLog(listOutcomes=["oserror"])
    listLines = _flistLines(5)
    _fnFlush(connection, listLines)
    assert listLines == _flistLines(5)
    assert connection.sWritten == ""


def testALineBufferedWhileTheAppendRunsIsNotDiscarded():
    """The buffer is not cleared wholesale after the write returns."""
    listLines = _flistLines(3)

    class AppendingContainer(FakeContainerLog):
        def ftResultExecuteCommand(self, sContainerId, sCommand):
            listLines.append("arrived during the append")
            return super().ftResultExecuteCommand(sContainerId, sCommand)

    connection = AppendingContainer()
    _fnFlush(connection, listLines)
    assert listLines == ["arrived during the append"]
    _fnFlush(connection, listLines)
    assert connection.sWritten.endswith("arrived during the append\n")


def testChunksNeverSplitALineAndStayWithinTheirBudget():
    listLines = _flistLines(800, iLineBytes=500)
    listChunks = pipelineLogger._flistChunkLogLines(listLines)
    assert [sLine for listChunk in listChunks for sLine in listChunk] == (
        listLines)
    for listChunk in listChunks:
        iBytes = len(("\n".join(listChunk) + "\n").encode("utf-8"))
        assert iBytes <= pipelineLogger.I_LOG_APPEND_CHUNK_BYTES


def _ftBuildLogger():
    """Return ``(fnLog, listLogLines)`` over the real logging callback."""
    listLogLines = []

    async def fnForward(dictEvent):
        del dictEvent

    fnLogging = pipelineLogger.ffBuildLoggingCallback(fnForward, listLogLines)

    def fnLog(listLines):
        asyncio.run(fnLogging({"sType": "outputBatch", "listLines": listLines}))
    return fnLog, listLogLines


@pytest.mark.falsification
def testOutputAfterManyFlushesStillReachesTheLog(monkeypatch):
    """Kills: never lowering the byte count when a flush takes lines."""
    monkeypatch.setattr(pipelineLogger, "I_LOG_BYTE_BUDGET", 5000)
    connection = FakeContainerLog()
    fnLog, listLogLines = _ftBuildLogger()
    listExpected = []
    for iRound in range(8):
        listRound = [f"{iRound}-{iLine} " + "x" * 90 for iLine in range(10)]
        fnLog(listRound)
        _fnFlush(connection, listLogLines)
        listExpected.extend(listRound)
    assert connection.sWritten.splitlines() == listExpected


@pytest.mark.falsification
def testAnEvictionDuringTheAppendDiscardsNoUnwrittenLine(monkeypatch):
    """Kills: deleting by count from a buffer whose head has moved."""
    monkeypatch.setattr(pipelineLogger, "I_MAX_LOG_LINES", 10)
    fnLog, listLogLines = _ftBuildLogger()
    listArriving = ["late"]

    class LoggingContainer(FakeContainerLog):
        def ftResultExecuteCommand(self, sContainerId, sCommand):
            if listArriving:
                fnLog([listArriving.pop()])
            return super().ftResultExecuteCommand(sContainerId, sCommand)

    connection = LoggingContainer()
    listFirst = [f"line {iLine}" for iLine in range(10)]
    fnLog(listFirst)
    _fnFlush(connection, listLogLines)
    _fnFlush(connection, listLogLines)
    assert connection.sWritten.splitlines() == listFirst + ["late"]


@pytest.mark.falsification
def testDroppedLinesAreCountedWhereTheyAreMissing(monkeypatch):
    """Kills: dropping output without a word in the log."""
    monkeypatch.setattr(pipelineLogger, "I_MAX_LOG_LINES", 10)
    connection = FakeContainerLog(listOutcomes=["oserror"])
    fnLog, listLogLines = _ftBuildLogger()
    listLines = [f"line {iLine}" for iLine in range(14)]
    fnLog(listLines[:12])
    _fnFlush(connection, listLogLines)
    fnLog(listLines[12:])
    assert len(listLogLines) == 10
    _fnFlush(connection, listLogLines)
    listWritten = connection.sWritten.splitlines()
    assert listWritten[0].startswith("WARNING: 5 line(s) of output are missing")
    assert listWritten[1:] == listLines[5:]
    fnLog([f"more {iLine}" for iLine in range(11)])
    assert listLogLines[0].startswith("WARNING: 2 line(s)")


@pytest.mark.falsification
def testLinesDroppedAroundAFailedFlushAreAllCounted(monkeypatch):
    """A failed flush puts its lines back in front of an earlier notice.

    Ten lines are taken, twelve arrive during the append (three of them
    dropped), the append fails, and one more arrives: 23 lines, of which
    the buffer keeps nine beside the notice.

    Kills: counting an evicted notice as one dropped line
    """
    monkeypatch.setattr(pipelineLogger, "I_MAX_LOG_LINES", 10)
    fnLog, listLogLines = _ftBuildLogger()
    listLines = [f"line {iLine}" for iLine in range(23)]

    class FailingContainer(FakeContainerLog):
        def ftResultExecuteCommand(self, sContainerId, sCommand):
            fnLog(listLines[10:22])
            raise OSError("connection lost")

    fnLog(listLines[:10])
    _fnFlush(FailingContainer(), listLogLines)
    fnLog(listLines[22:])
    assert listLogLines[0].startswith("WARNING: 14 line(s)")
    assert listLogLines[1:] == listLines[14:]


@pytest.mark.falsification
def testTheDropNoticeFitsTheByteBudgetToo(monkeypatch):
    """Kills: adding the notice after the budget was met"""
    monkeypatch.setattr(pipelineLogger, "I_LOG_BYTE_BUDGET", 1000)
    fnLog, listLogLines = _ftBuildLogger()
    fnLog(["x" * 99 for _ in range(30)])
    assert listLogLines[0].startswith("WARNING: ")
    assert pipelineLogger._fiBytesInLines(listLogLines) <= 1000
    assert len(listLogLines) > 5


def testAnEmptyBufferRunsNoCommand():
    connection = FakeContainerLog()
    _fnFlush(connection, [])
    assert connection.listCommandLengths == []
