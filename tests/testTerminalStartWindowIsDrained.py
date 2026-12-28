"""A terminal whose socket closes while it is starting is still drained.

The session was registered, ``connected`` and the banner were sent, and
the read task was created, all BEFORE the ``try`` whose ``finally``
drains the containment record. A socket that closed in that window
raised out of ``send_json`` with the record registered and the exec
running, and nothing ended it: that is one way a shell outlives the
tab that opened it. The route had the same gap between ``fnStart``
and the hand-off. Both windows now sit inside the drain's reach, and
these tests close each one with a real runner, a real drain-and-close,
and only the containment prover replaced.
"""

import asyncio
from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi import WebSocketDisconnect

from vaibify.gui import interactiveSteps, pipelineServer, terminalContainment
from vaibify.gui.routes import terminalRoutes

pytestmark = pytest.mark.asyncio


class _SessionFake:
    """A started session that records whether it was drained and closed."""

    sSessionId = "term-start-window"

    def __init__(self):
        self.bClosed = False

    def fnStart(self):
        return None

    def fnClose(self):
        self.bClosed = True


@pytest.fixture
def listDrained(monkeypatch):
    listRecorded = []
    monkeypatch.setattr(
        terminalContainment, "fdictDrainSessionRecord",
        lambda session: listRecorded.append(session.sSessionId) or {})
    return listRecorded


async def test_a_socket_that_closes_before_connected_lands_is_still_drained(
    listDrained,
):
    session = _SessionFake()
    websocketFake = AsyncMock()
    websocketFake.send_json.side_effect = WebSocketDisconnect()
    dictSessions = {}
    await pipelineServer.fnRunTerminalSession(session, websocketFake, dictSessions)
    assert listDrained == [session.sSessionId], "the record was never drained"
    assert session.bClosed
    assert dictSessions == {}


async def test_a_socket_that_dies_during_the_banner_is_drained_and_the_error_kept(
    listDrained,
):
    session = _SessionFake()
    websocketFake = AsyncMock()
    websocketFake.send_bytes.side_effect = RuntimeError("socket already closed")
    dictSessions = {}
    with pytest.raises(RuntimeError):
        await pipelineServer.fnRunTerminalSession(
            session, websocketFake, dictSessions, sIntroductionBanner="hello")
    assert listDrained == [session.sSessionId]
    assert session.bClosed
    assert dictSessions == {}


async def test_a_failure_between_start_and_hand_off_drains_the_started_session(
    monkeypatch, listDrained,
):
    """The route's window: the exec is running, the runner never got it."""
    session = _SessionFake()
    monkeypatch.setattr(
        terminalRoutes, "TerminalSession",
        lambda *tArgs, **dictKeywords: session)
    monkeypatch.setattr(
        terminalRoutes, "_fsBannerForThisShell",
        lambda *tArgs: (_ for _ in ()).throw(RuntimeError("banner lookup broke")))
    dictCtx = {
        "docker": object(), "containerUsers": {}, "terminals": {},
        "dictContainerOwners": {},
    }
    websocketFake = AsyncMock(headers={}, query_params={})
    with pytest.raises(RuntimeError, match="banner lookup broke"):
        await terminalRoutes._fnStartAndRunTerminal(
            MagicMock(), websocketFake, dictCtx, "c" * 64, "project")
    assert listDrained == [session.sSessionId]
    assert session.bClosed
    assert dictCtx["terminals"] == {}


async def test_a_start_that_fails_is_refused_and_never_drained(
    monkeypatch, listDrained,
):
    """Nothing started, so there is nothing to drain; the refusal stands."""
    class _SessionRefusing(_SessionFake):
        def fnStart(self):
            raise RuntimeError("exec create refused")

    monkeypatch.setattr(
        terminalRoutes, "TerminalSession",
        lambda *tArgs, **dictKeywords: _SessionRefusing())
    listRefused = []

    async def fnRecordRefusal(websocket, error):
        listRefused.append(str(error))

    monkeypatch.setattr(terminalRoutes, "fnRejectTerminalStart", fnRecordRefusal)
    dictCtx = {"docker": object(), "containerUsers": {}, "terminals": {},
               "dictContainerOwners": {}}
    await terminalRoutes._fnStartAndRunTerminal(
        MagicMock(), AsyncMock(query_params={}), dictCtx, "c" * 64, "project")
    assert listRefused == ["exec create refused"]
    assert listDrained == []


def _fdictPublishWaitingRuns(monkeypatch):
    """Return two published runs, each waiting for its own command."""
    monkeypatch.setattr(
        pipelineServer, "DICT_INTERACTIVE_CONTEXTS_BY_CONTAINER", {})
    dictRuns = {}
    for sRunId in ("run-1", "run-2"):
        dictRuns[sRunId] = interactiveSteps.fdictCreateInteractiveContext(sRunId)
        interactiveSteps._fnMarkAwaiting(
            dictRuns[sRunId], {"sType": "interactiveTerminalStart"})
        pipelineServer._fnPublishInteractiveContext("c" * 64, dictRuns[sRunId])
    return dictRuns


class _SessionThatEnds(_SessionFake):
    """A shell that has already exited when its output is first read."""

    _bRunning = False


async def _fnOpenTerminal(monkeypatch, dictQuery, fnOnConnected=None):
    """Drive the terminal route for a shell that ends at once."""
    monkeypatch.setattr(
        terminalRoutes, "TerminalSession",
        lambda *tArgs, **dictKeywords: _SessionThatEnds())
    monkeypatch.setattr(
        terminalRoutes, "_fsBannerForThisShell", lambda *tArgs: "")

    async def fnWaitForTheReader(*tArgs, **dictKeywords):
        await asyncio.sleep(0.05)

    monkeypatch.setattr(
        pipelineServer, "fnTerminalInputLoop", fnWaitForTheReader)
    websocketFake = AsyncMock(headers={}, query_params=dictQuery)
    websocketFake.send_json.side_effect = fnOnConnected
    await terminalRoutes._fnStartAndRunTerminal(
        MagicMock(), websocketFake,
        {"docker": object(), "containerUsers": {}, "terminals": {},
         "dictContainerOwners": {}}, "c" * 64, "project")


@pytest.mark.falsification
async def test_a_terminal_ends_only_the_wait_it_was_opened_for(
    monkeypatch, listDrained,
):
    """The other run waited more recently, and did not open this tab.

    Kills: giving a terminal the run that has been waiting most recently
    """
    dictWaitingRuns = _fdictPublishWaitingRuns(monkeypatch)
    await _fnOpenTerminal(monkeypatch, {
        "sRunId": "run-1", "iPauseSequence":
        str(dictWaitingRuns["run-1"]["iPauseSequence"])})
    assert dictWaitingRuns["run-1"]["sResponse"] == "complete:130"
    assert not dictWaitingRuns["run-2"]["eventResume"].is_set()


@pytest.mark.falsification
@pytest.mark.parametrize("dictQuery", [
    {}, {"iPauseSequence": "{}"}, {"sRunId": "run-1"},
    {"sRunId": "run-gone", "iPauseSequence": "{}"},
    {"sRunId": "run-1", "iPauseSequence": "-{}"},
    {"sRunId": "run-1", "iPauseSequence": "{}.0"},
    {"sRunId": "run-1", "iPauseSequence": "9" * 5000},
])
async def test_a_terminal_that_names_no_wait_answers_none(
    monkeypatch, listDrained, dictQuery,
):
    """Kills: letting a tab nobody's step opened end a step's command"""
    dictWaitingRuns = _fdictPublishWaitingRuns(monkeypatch)
    sSequence = str(dictWaitingRuns["run-1"]["iPauseSequence"])
    await _fnOpenTerminal(monkeypatch, {
        sKey: sValue.replace("{}", sSequence)
        for sKey, sValue in dictQuery.items()})
    for dictInteractive in dictWaitingRuns.values():
        assert not dictInteractive["eventResume"].is_set()


@pytest.mark.falsification
async def test_a_step_that_starts_while_the_terminal_connects_is_not_ended(
    monkeypatch, listDrained,
):
    """Kills: reading the current wait once the terminal is connected"""
    dictRun = _fdictPublishWaitingRuns(monkeypatch)["run-1"]
    await _fnOpenTerminal(
        monkeypatch,
        {"sRunId": "run-1", "iPauseSequence": str(dictRun["iPauseSequence"])},
        lambda dictMessage: interactiveSteps._fnMarkAwaiting(
            dictRun, {"sType": "interactiveTerminalStart"}))
    assert not dictRun["eventResume"].is_set()
