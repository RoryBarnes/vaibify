"""Read all of a container command's output, or say that some is missing.

To run a command, docker-py asks the daemon to turn the HTTP connection
into a raw stream, then reads that stream from the socket. Two gaps let
a command look as though it had printed less than it did:

- The reply's headers were read through a buffer, which takes whatever
  the socket already holds. A quick command's output is often in there
  too, and docker-py never looks in the buffer. A one-byte buffer takes
  the headers and nothing after them; large reads bypass a buffer that
  small, so file transfers are not slowed.
- The output arrives in frames, each announcing its length. docker-py
  takes a connection that closes inside a frame for the normal end. Here
  that is an error, because the rest of the output is lost.
"""

import http.client
import struct
from collections.abc import Mapping

from urllib3 import HTTPConnectionPool, HTTPSConnectionPool
from urllib3.connection import HTTPConnection, HTTPSConnection

__all__ = [
    "ContainerOutputLostError",
    "ExactHeaderResponse",
    "fdockerReadOutputCompletely",
    "fiterReadStreamToItsEnd",
    "fiterReadWholeFrames",
]

I_FRAME_HEADER_BYTES = 8


class ContainerOutputLostError(OSError):
    """The connection ended before all of a command's output arrived.

    ``iExitCode`` is what the command itself reported, or None when
    nobody asked. An exit code of 0 does not make the output complete.
    """

    def __init__(self, iExitCode=None):
        self.iExitCode = iExitCode
        sMessage = (
            "Docker's connection closed before all of the command's output "
            "arrived, so its result is incomplete. Run it again; if this "
            "repeats, restart Docker.")
        if iExitCode is not None:
            sMessage += f" The command itself ended with exit code {iExitCode}."
        super().__init__(sMessage)


class ExactHeaderResponse(http.client.HTTPResponse):
    """An HTTP response that leaves everything after its headers unread."""

    def __init__(self, socketConnection, *args, **kwargs):
        super().__init__(socketConnection, *args, **kwargs)
        fileReadAhead = self.fp
        self.fp = socketConnection.makefile("rb", buffering=1)
        fileReadAhead.close()


_DICT_READ_HEADERS_EXACTLY = {"response_class": ExactHeaderResponse}

_DICT_POOLS_BY_SCHEME = {
    "http": type("ExactHeaderPool", (HTTPConnectionPool,), {
        "ConnectionCls": type(
            "ExactHeaderConnection", (HTTPConnection,),
            _DICT_READ_HEADERS_EXACTLY),
    }),
    "https": type("ExactHeaderTlsPool", (HTTPSConnectionPool,), {
        "ConnectionCls": type(
            "ExactHeaderTlsConnection", (HTTPSConnection,),
            _DICT_READ_HEADERS_EXACTLY),
    }),
}


def fdockerReadOutputCompletely(dockerClient):
    """Close both gaps in a docker-py client; return the client.

    Covers a local socket, TCP and TLS. A client that connects over SSH
    speaks through a different library, so only its frames are checked.
    docker-py has no setting for either, so its own frame reader is
    replaced: every way it reads a command's output goes through it.
    """
    dictAdapters = getattr(
        getattr(dockerClient, "api", None), "adapters", None)
    if not isinstance(dictAdapters, Mapping):
        return dockerClient
    import docker.utils.socket
    from docker.transport.unixconn import UnixHTTPConnection
    docker.utils.socket.frames_iter_no_tty = fiterReadWholeFrames
    UnixHTTPConnection.response_class = ExactHeaderResponse
    for sPrefix in dictAdapters:
        if hasattr(dictAdapters[sPrefix], "poolmanager"):
            dictAdapters[sPrefix].poolmanager.pool_classes_by_scheme = (
                _DICT_POOLS_BY_SCHEME)
            dictAdapters[sPrefix].poolmanager.clear()
    return dockerClient


def fiterReadWholeFrames(socketExec):
    """Yield ``(iStream, baChunk)``; raise if the stream ends in a frame.

    A connection error between two frames is passed on as it is, because
    only the caller knows whether the command had more to say.
    """
    while True:
        baHeader = b""
        while len(baHeader) < I_FRAME_HEADER_BYTES:
            baRead = _fbaReadFromFrame(
                socketExec, I_FRAME_HEADER_BYTES - len(baHeader),
                bInsideFrame=bool(baHeader))
            if baRead == b"":
                return
            baHeader += baRead or b""
        iStream, iRemaining = struct.unpack(">BxxxL", baHeader)
        while iRemaining > 0:
            baChunk = _fbaReadFromFrame(
                socketExec, iRemaining, bInsideFrame=True) or b""
            iRemaining -= len(baChunk)
            if baChunk:
                yield iStream, baChunk


def _fbaReadFromFrame(socketExec, iBytes, bInsideFrame):
    """Read more of a frame; None is nothing yet, any end inside is a loss."""
    from docker.utils.socket import read
    try:
        baRead = read(socketExec, iBytes)
    except OSError as error:
        if not bInsideFrame:
            raise
        raise ContainerOutputLostError() from error
    if baRead == b"" and bInsideFrame:
        raise ContainerOutputLostError()
    return baRead


def fiterReadStreamToItsEnd(iterStream):
    """Yield what a docker-py stream yields; raise if it was cut short.

    docker-py wraps a stream so that any connection error looks like its
    normal end, so the stream inside the wrapper is read instead.
    """
    try:
        yield from getattr(iterStream, "_stream", iterStream)
    except OSError as error:
        raise ContainerOutputLostError() from error
