"""A container command's output arrives whole, or its loss is an error.

The daemon is a real socket server here, because the losses happened
between the HTTP library's buffer, docker-py's frame reader and the
socket: a stub of any of them cannot show it.
"""

import asyncio
import json
import os
import shutil
import socket
import socketserver
import struct
import tempfile
import threading
import time

import docker
import pytest
from docker.types import CancellableStream

from vaibify.docker import disposableContainer, disposableSpecification
from vaibify.docker import dockerConnection
from vaibify.docker.completeOutputRead import (
    ContainerOutputLostError, fiterReadStreamToItsEnd,
)
from vaibify.gui import agentCouncilDockerGateway, agentCouncilRunner
from vaibify.gui import pipelineRunner

pytestmark = pytest.mark.falsification

BA_UPGRADED = (
    b"HTTP/1.1 101 UPGRADED\r\nConnection: Upgrade\r\nUpgrade: tcp\r\n\r\n")
BA_NEXT_HEADER = struct.pack(">BxxxL", 1, 4)
BA_WHOLE = BA_NEXT_HEADER + b"one\n"
DICT_STREAMS = {
    "whole": BA_WHOLE,
    "headerCutShort": BA_WHOLE + BA_NEXT_HEADER[:5],
    "payloadMissing": BA_WHOLE + BA_NEXT_HEADER,
    "payloadCutShort": BA_WHOLE + BA_NEXT_HEADER + b"tw",
}
LIST_CUT_SHORT = [sName for sName in DICT_STREAMS if sName != "whole"]


class _DaemonHandler(socketserver.StreamRequestHandler):
    """Answer the requests one container command makes."""

    def handle(self):
        while True:
            sRequest = self.rfile.readline().decode("ascii")
            if not sRequest:
                return
            iLength = 0
            for baLine in iter(self.rfile.readline, b"\r\n"):
                if baLine.lower().startswith(b"content-length:"):
                    iLength = int(baLine.split(b":")[1])
            self.rfile.read(iLength)
            if "/start " in sRequest:
                self.connection.sendall(
                    BA_UPGRADED + DICT_STREAMS[self.server.sStreamName])
                self.connection.shutdown(socket.SHUT_WR)
                self.rfile.read()
                return
            self._fnSendJson(sRequest)

    def _fnSendJson(self, sRequest):
        if "/exec/" in sRequest:
            dictReply = dict(self.server.dictInspect, sPadding="x" * 5000)
        elif "/exec " in sRequest:
            dictReply = {"Id": "e"}
        else:
            dictReply = {"Id": "box", "Config": {"User": "researcher"}}
        baBody = json.dumps(dictReply).encode("utf-8")
        self.connection.sendall(
            b"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n"
            b"Content-Length: " + str(len(baBody)).encode("ascii")
            + b"\r\n\r\n" + baBody)


class _TcpDaemon(socketserver.ThreadingTCPServer):
    daemon_threads = True


class _UnixDaemon(socketserver.ThreadingUnixStreamServer):
    daemon_threads = True


@pytest.fixture(params=["unix", "tcp"])
def fixtureDaemon(request, monkeypatch):
    """Serve on a local socket or on loopback, to every kind of client."""
    sDirectory = tempfile.mkdtemp(prefix="vaibifyDaemon", dir="/tmp")
    sSocketPath = os.path.join(sDirectory, "d.sock")
    if request.param == "unix":
        serverDaemon = _UnixDaemon(sSocketPath, _DaemonHandler)
        sAddress = "unix://" + sSocketPath
    else:
        serverDaemon = _TcpDaemon(("127.0.0.1", 0), _DaemonHandler)
        sAddress = "tcp://127.0.0.1:" + str(serverDaemon.server_address[1])
    serverDaemon.sStreamName = "whole"
    serverDaemon.dictInspect = {"Running": False, "ExitCode": 0}
    for moduleClient in (
        dockerConnection, disposableContainer, agentCouncilDockerGateway,
    ):
        monkeypatch.setattr(moduleClient, "_fnEnsureDockerHost", lambda: None)
        monkeypatch.setattr(
            moduleClient, "_fmoduleGetDocker", lambda: _DockerLibrary(sAddress))
    threading.Thread(target=serverDaemon.serve_forever, daemon=True).start()
    yield serverDaemon
    serverDaemon.shutdown()
    serverDaemon.server_close()
    shutil.rmtree(sDirectory)


class _DockerLibrary:
    """docker-py, connected to the test's daemon instead of the host's."""

    def __init__(self, sAddress):
        self.sAddress = sAddress

    def from_env(self, timeout):
        return docker.DockerClient(
            base_url=self.sAddress, version="1.41", timeout=timeout)


def _fnAssertOutputIsKept(dockerClient):
    """Every way of starting a command, then an ordinary reply."""
    assert dockerClient.api.exec_start("e", demux=True) == (b"one\n", None)
    assert list(dockerClient.api.exec_start("e", stream=True)) == [b"one\n"]
    socketExec = dockerClient.api.exec_start("e", socket=True)
    try:
        assert socketExec.read(8) == BA_NEXT_HEADER
        assert socketExec.read(4) == b"one\n"
    finally:
        socketExec.close()
    assert dockerClient.api.exec_inspect("e")["ExitCode"] == 0


def test_the_project_connection_keeps_early_output(fixtureDaemon):
    """Steps, tests and file reads all go through this client.

    Kills: building the client without closing its gaps
    """
    _fnAssertOutputIsKept(dockerConnection.DockerConnection()._clientDocker)


def test_the_disposable_client_keeps_early_output(fixtureDaemon):
    """Level 3 reruns read their output through this client.

    Kills: reading the headers through a buffer that takes the output too
    """
    _fnAssertOutputIsKept(disposableContainer.fdockerCreateDisposableClient())


def test_the_council_client_keeps_early_output(fixtureDaemon):
    """A council turn's first words arrive through this client.

    Kills: returning the council's client as docker-py made it
    """
    _fnAssertOutputIsKept(
        agentCouncilDockerGateway.fdockerCreateCouncilClient())


@pytest.mark.parametrize("sStreamName", LIST_CUT_SHORT)
def test_docker_py_reports_output_that_was_cut_short(
    fixtureDaemon, sStreamName,
):
    """docker-py's own collecting calls refuse it too.

    Kills: leaving docker-py's frame reader in place
    """
    fixtureDaemon.sStreamName = sStreamName
    dockerClient = dockerConnection.DockerConnection()._clientDocker
    with pytest.raises(ContainerOutputLostError):
        dockerClient.api.exec_start("e", demux=True)


def _ftRunStep():
    """Run one step command; return its exit code and the events sent."""
    listEvents = []

    async def fnRecordEvent(dictEvent):
        listEvents.append(dictEvent)

    iExitCode, _ = asyncio.run(pipelineRunner._ftRunSingleCommand(
        dockerConnection.DockerConnection(), "box", "make", "make", "/work",
        fnRecordEvent))
    return iExitCode, listEvents


@pytest.mark.parametrize("sStreamName", LIST_CUT_SHORT)
def test_a_step_whose_output_was_cut_short_does_not_pass(
    fixtureDaemon, sStreamName,
):
    """The command's own 0 is reported beside the loss, not as a pass.

    Kills: passing on the command's exit code when its output was lost
    """
    fixtureDaemon.sStreamName = sStreamName
    iExitCode, listEvents = _ftRunStep()
    assert iExitCode == 1
    assert "one" in json.dumps(listEvents)
    dictFailure = listEvents[-1]
    assert dictFailure["sType"] == "commandFailed"
    assert dictFailure["iExitCode"] == 0
    assert "incomplete" in dictFailure["sExitExplanation"]


def test_a_cut_short_step_that_failed_keeps_its_exit_code(fixtureDaemon):
    """The number a researcher looks up is the command's own.

    Kills: reporting the loss without the command's exit code
    """
    fixtureDaemon.sStreamName = "payloadMissing"
    fixtureDaemon.dictInspect = {"Running": False, "ExitCode": 3}
    iExitCode, listEvents = _ftRunStep()
    assert iExitCode == 3
    assert listEvents[-1]["iExitCode"] == 3
    assert "exit code 3" in listEvents[-1]["sExitExplanation"]


def test_a_connection_reset_between_frames_is_lost_output():
    """docker-py ends its stream quietly on any connection error.

    Kills: reading the stream through docker-py's wrapper
    """
    def fiterResetAfterOneLine():
        yield b"one\n", None
        raise ConnectionResetError("reset by peer")

    iterOutput = fiterReadStreamToItsEnd(
        CancellableStream(fiterResetAfterOneLine(), None))
    assert next(iterOutput) == (b"one\n", None)
    with pytest.raises(ContainerOutputLostError):
        next(iterOutput)


def test_a_step_docker_still_calls_running_does_not_pass(
    fixtureDaemon, monkeypatch,
):
    """A connection can also close between two frames, mid-command.

    Kills: reading a missing exit code as 0
    """
    monkeypatch.setattr(dockerConnection, "_I_EXEC_SETTLE_ATTEMPTS", 2)
    monkeypatch.setattr(
        dockerConnection, "_F_EXEC_SETTLE_INTERVAL_SECONDS", 0.0)
    fixtureDaemon.dictInspect = {"Running": True, "ExitCode": None}
    with pytest.raises(OSError, match="did not report how"):
        _ftRunStep()


def test_a_program_fed_on_stdin_reports_lost_output(fixtureDaemon):
    """The reader is a thread, whose error nobody sees unless it is passed on.

    Kills: returning what arrived without passing the reader's error on
    """
    fixtureDaemon.sStreamName = "payloadCutShort"
    socketExec = dockerConnection.DockerConnection().fsocketExecStart(
        "e", bTty=False)
    try:
        with pytest.raises(ContainerOutputLostError):
            dockerConnection._ftExchangeWithExecSocket(socketExec, b"payload")
    finally:
        socketExec.close()


def _fsocketHolding(baStream):
    """Return a socket that delivers these bytes and then closes."""
    socketReader, socketWriter = socket.socketpair()
    socketWriter.sendall(baStream)
    socketWriter.close()
    return socketReader


@pytest.mark.parametrize("sStreamName", LIST_CUT_SHORT)
def test_the_disposable_reader_reports_lost_output(sStreamName):
    """A volume copy or a rerun must not be judged on part of its report.

    Kills: ending quietly with part of a frame unread
    """
    with _fsocketHolding(DICT_STREAMS[sStreamName]) as socketRaw:
        with pytest.raises(ContainerOutputLostError):
            disposableSpecification.fdictPumpBoundedExecStream(
                socketRaw, 1024, time.monotonic() + 30.0)


@pytest.mark.parametrize("sStreamName", LIST_CUT_SHORT)
def test_the_council_reader_reports_lost_output(sStreamName):
    """Half an answer must not be taken for the participant's answer.

    Kills: ending quietly with part of a frame unread
    """
    with _fsocketHolding(DICT_STREAMS[sStreamName]) as socketRaw:
        with pytest.raises(ContainerOutputLostError):
            agentCouncilRunner.fdictPumpBoundedExecStream(
                socketRaw, 1024, time.monotonic() + 30.0)


class _SocketThatResets:
    """Deliver these bytes, then fail as a connection that was reset does."""

    def __init__(self, baStream):
        self._sock, self.socketPeer = socket.socketpair()
        self.socketPeer.sendall(b"readable")
        self.baStream = baStream

    def fileno(self):
        return self._sock.fileno()

    def recv(self, iBytes):
        if not self.baStream:
            raise ConnectionResetError("reset by peer")
        baPart = self.baStream[:iBytes]
        self.baStream = self.baStream[iBytes:]
        return baPart

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self._sock.close()
        self.socketPeer.close()


def test_a_reset_with_nothing_sent_is_lost_output():
    """No input was left unread, so the reset cannot be the program's doing.

    Kills: excusing every reset between two frames
    """
    with _SocketThatResets(BA_WHOLE) as socketExec:
        with pytest.raises(ContainerOutputLostError):
            dockerConnection._ftExchangeWithExecSocket(socketExec, b"")


def test_a_program_that_stops_reading_early_is_judged_by_its_exit_code():
    """A full disk stops the reader of an archive before its last byte.

    Kills: reporting lost output whenever the connection is reset
    """
    with _SocketThatResets(BA_WHOLE) as socketExec:
        assert dockerConnection._ftExchangeWithExecSocket(
            socketExec, b"payload") == (b"one\n", b"")


@pytest.mark.parametrize("sStreamName", LIST_CUT_SHORT)
def test_a_reset_inside_a_frame_is_lost_output(sStreamName):
    """Part of a frame is missing whatever was sent.

    Kills: passing a reset inside a frame on as if it came between two
    """
    with _SocketThatResets(DICT_STREAMS[sStreamName]) as socketExec:
        with pytest.raises(ContainerOutputLostError):
            dockerConnection._ftExchangeWithExecSocket(
                socketExec, b"payload")


def test_the_disposable_reader_reports_a_reset():
    """Whole frames can still be only the first part of the output.

    Kills: taking a reset for the end of the output
    """
    with _SocketThatResets(BA_WHOLE) as socketRaw:
        with pytest.raises(ContainerOutputLostError):
            disposableSpecification.fdictPumpBoundedExecStream(
                socketRaw, 1024, time.monotonic() + 30.0)


def test_the_council_reader_reports_a_reset():
    """Whole frames can still be only the first part of the answer.

    Kills: taking a reset for the end of the answer
    """
    with _SocketThatResets(BA_WHOLE) as socketRaw:
        with pytest.raises(ContainerOutputLostError):
            agentCouncilRunner.fdictPumpBoundedExecStream(
                socketRaw, 1024, time.monotonic() + 30.0)
