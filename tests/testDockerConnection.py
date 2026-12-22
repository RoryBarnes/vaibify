"""Tests for vaibify.docker.dockerConnection with mocked docker-py."""

import io
import os
import sys
import tarfile

import pytest
from unittest.mock import MagicMock, patch, PropertyMock

from vaibify.docker import dockerConnection as dockerConnectionModule
from vaibify.docker.dockerConnection import DockerConnection
from tests.execRunFake import fnRouteExecsThroughExecRun


# -----------------------------------------------------------------------
# Helper: mock docker module
# -----------------------------------------------------------------------


def _fMockDockerModule():
    """Build a mock docker module with from_env returning a client."""
    mockDocker = MagicMock()
    mockClient = MagicMock()
    mockDocker.from_env.return_value = mockClient
    return mockDocker, mockClient


def _fMockContainer():
    """Build a mock container with exec_run and get_archive."""
    mockContainer = MagicMock()
    mockContainer.id = "abc123"
    mockContainer.short_id = "abc12"
    mockContainer.name = "test-container"
    mockImage = MagicMock()
    mockImage.tags = ["vaibify:latest"]
    mockImage.id = "sha256:deadbeef"
    mockContainer.image = mockImage
    return fnRouteExecsThroughExecRun(mockContainer)


# -----------------------------------------------------------------------
# Constructor
# -----------------------------------------------------------------------


@patch("vaibify.docker.dockerConnection._fmoduleGetDocker")
def test_constructor_calls_from_env(mockGetDocker):
    mockDocker, mockClient = _fMockDockerModule()
    mockGetDocker.return_value = mockDocker
    conn = DockerConnection()
    mockDocker.from_env.assert_called_once()


# -----------------------------------------------------------------------
# flistGetRunningContainers
# -----------------------------------------------------------------------


@patch("vaibify.docker.dockerConnection._fmoduleGetDocker")
def test_flistGetRunningContainers_returns_info(
    mockGetDocker
):
    mockDocker, mockClient = _fMockDockerModule()
    mockGetDocker.return_value = mockDocker
    mockContainer = _fMockContainer()
    mockClient.containers.list.return_value = [mockContainer]
    conn = DockerConnection()
    listResult = conn.flistGetRunningContainers()
    assert len(listResult) == 1
    assert listResult[0]["sName"] == "test-container"
    assert listResult[0]["sContainerId"] == "abc123"
    assert listResult[0]["sImage"] == "vaibify:latest"


@patch("vaibify.docker.dockerConnection._fmoduleGetDocker")
def test_flistGetRunningContainers_empty(mockGetDocker):
    mockDocker, mockClient = _fMockDockerModule()
    mockGetDocker.return_value = mockDocker
    mockClient.containers.list.return_value = []
    conn = DockerConnection()
    listResult = conn.flistGetRunningContainers()
    assert listResult == []


@patch("vaibify.docker.dockerConnection._fmoduleGetDocker")
def test_flistGetRunningContainers_no_image_tags(
    mockGetDocker
):
    mockDocker, mockClient = _fMockDockerModule()
    mockGetDocker.return_value = mockDocker
    mockContainer = _fMockContainer()
    mockContainer.image.tags = []
    mockContainer.image.id = "sha256:deadbeefcafe"
    mockClient.containers.list.return_value = [mockContainer]
    conn = DockerConnection()
    listResult = conn.flistGetRunningContainers()
    assert listResult[0]["sImage"] == "sha256:deadb"


# -----------------------------------------------------------------------
# ftResultExecuteCommand
# -----------------------------------------------------------------------


@patch("vaibify.docker.dockerConnection._fmoduleGetDocker")
def test_ftResultExecuteCommand_returns_tuple(
    mockGetDocker
):
    mockDocker, mockClient = _fMockDockerModule()
    mockGetDocker.return_value = mockDocker
    mockContainer = _fMockContainer()
    mockContainer.exec_run.return_value = (
        0, b"hello world\n"
    )
    mockClient.containers.get.return_value = mockContainer
    conn = DockerConnection()
    iExit, sOutput = conn.ftResultExecuteCommand(
        "abc123", "echo hello")
    assert iExit == 0
    assert "hello world" in sOutput


@patch("vaibify.docker.dockerConnection._fmoduleGetDocker")
def test_ftResultExecuteCommand_with_workdir(
    mockGetDocker
):
    mockDocker, mockClient = _fMockDockerModule()
    mockGetDocker.return_value = mockDocker
    mockContainer = _fMockContainer()
    mockContainer.exec_run.return_value = (0, b"ok")
    mockClient.containers.get.return_value = mockContainer
    conn = DockerConnection()
    conn.ftResultExecuteCommand(
        "abc123", "pwd", sWorkdir="/workspace")
    dictKwargs = mockContainer.exec_run.call_args[1]
    assert dictKwargs["workdir"] == "/workspace"


# -----------------------------------------------------------------------
# fbaFetchFile
# -----------------------------------------------------------------------


@patch("vaibify.docker.dockerConnection._fmoduleGetDocker")
def test_fbaFetchFile_returns_bytes(mockGetDocker):
    import base64
    mockDocker, mockClient = _fMockDockerModule()
    mockGetDocker.return_value = mockDocker
    mockContainer = _fMockContainer()
    baContent = b"file content here"
    sEncoded = base64.b64encode(baContent).decode("ascii")
    mockContainer.exec_run.return_value = (
        0, sEncoded.encode("ascii"))
    mockClient.containers.get.return_value = mockContainer
    conn = DockerConnection()
    baResult = conn.fbaFetchFile("abc123", "/tmp/test.txt")
    assert baResult == baContent


# -----------------------------------------------------------------------
# fnWriteFile
# -----------------------------------------------------------------------


def _fconnectionWithRecordingDaemon():
    """A DockerConnection whose daemon records the programs it is asked to run.

    Returns ``(connection, daemon)``; the daemon answers the stdin exec
    without executing anything, so these tests inspect the REQUEST the
    write composes. ``tests/testConfinedContainerWrite.py`` runs the
    program for real.
    """
    from tests.confinedWriteHarness import ExecProgramDaemon
    mockDocker, mockClient = _fMockDockerModule()
    mockContainer = _fMockContainer()
    mockClient.containers.get.return_value = mockContainer
    daemon = ExecProgramDaemon(bExecute=False)
    mockClient.api = daemon
    with patch(
        "vaibify.docker.dockerConnection._fmoduleGetDocker",
        return_value=mockDocker,
    ):
        return DockerConnection(), daemon, mockContainer


def test_fnWriteFile_uses_exec():
    conn, daemon, mockContainer = _fconnectionWithRecordingDaemon()
    conn.fnWriteFile("abc123", "/tmp/output.txt", b"data")
    assert len(daemon.listExecCreateKeywords) == 1
    assert daemon.listExecCreateKeywords[0]["cmd"][:3] == ["python3", "-I", "-c"]
    assert repr("/tmp/output.txt") in daemon.listExecCreateKeywords[0]["cmd"][3]
    assert daemon.listReceivedStdin == [b"data"]
    mockContainer.put_archive.assert_not_called()


# -----------------------------------------------------------------------
# Default unprivileged user (security: docker exec must not default to root)
# -----------------------------------------------------------------------


def _fMockContainerWithUser(sUser):
    """Mock container whose image USER directive is ``sUser``.

    The resolver reads ``container.image.attrs["Config"]["User"]``,
    which is the immutable USER directive baked into the image at
    build time — not ``container.attrs["Config"]["User"]``, which is
    the runtime user (overridable by ``docker run --user``).
    """
    mockContainer = _fMockContainer()
    mockContainer.image.attrs = {"Config": {"User": sUser}}
    return mockContainer


@patch("vaibify.docker.dockerConnection._fmoduleGetDocker")
def test_ftRunInContainerStreamed_defaults_to_image_user(mockGetDocker):
    """``docker exec`` defaults to the image's unprivileged user."""
    from vaibify.docker.dockerConnection import _CACHED_CONTAINER_USER
    _CACHED_CONTAINER_USER.clear()
    mockDocker, mockClient = _fMockDockerModule()
    mockGetDocker.return_value = mockDocker
    mockContainer = _fMockContainerWithUser("researcher")
    mockContainer.exec_run.return_value = (0, (b"ok", b""))
    mockClient.containers.get.return_value = mockContainer
    conn = DockerConnection()
    conn.ftRunInContainerStreamed("abc123", "id")
    dictKwargs = mockContainer.exec_run.call_args[1]
    assert dictKwargs["user"] == "researcher"


@patch("vaibify.docker.dockerConnection._fmoduleGetDocker")
def test_ftRunInContainerStreamed_explicit_root_overrides(mockGetDocker):
    """Callers that genuinely need root can opt in via ``sUser="root"``."""
    from vaibify.docker.dockerConnection import _CACHED_CONTAINER_USER
    _CACHED_CONTAINER_USER.clear()
    mockDocker, mockClient = _fMockDockerModule()
    mockGetDocker.return_value = mockDocker
    mockContainer = _fMockContainerWithUser("researcher")
    mockContainer.exec_run.return_value = (0, (b"ok", b""))
    mockClient.containers.get.return_value = mockContainer
    conn = DockerConnection()
    conn.ftRunInContainerStreamed("abc123", "id", sUser="root")
    dictKwargs = mockContainer.exec_run.call_args[1]
    assert dictKwargs["user"] == "root"


@patch("vaibify.docker.dockerConnection._fmoduleGetDocker")
def test_fsExecCreate_defaults_to_image_user(mockGetDocker):
    """Interactive terminals open as the unprivileged image user."""
    from vaibify.docker.dockerConnection import _CACHED_CONTAINER_USER
    _CACHED_CONTAINER_USER.clear()
    mockDocker, mockClient = _fMockDockerModule()
    mockGetDocker.return_value = mockDocker
    mockContainer = _fMockContainerWithUser("scientist")
    mockClient.containers.get.return_value = mockContainer
    mockClient.api.exec_create.return_value = {"Id": "exec_id"}
    conn = DockerConnection()
    conn.fsExecCreate("abc123")
    dictKwargs = mockClient.api.exec_create.call_args[1]
    assert dictKwargs["user"] == "scientist"


@pytest.mark.falsification
@patch("vaibify.docker.dockerConnection._fmoduleGetDocker")
def test_fsExecCreate_forwards_an_exec_environment(mockGetDocker):
    """Variables handed to one exec reach the daemon; none means none.

    The terminal's shell carries the classic-renderer switch on its
    own exec so a container created before the switch still gets it;
    the confined read and write programs pass nothing and must not
    gain an environment they never asked for.

    Since the exec lane landed, a hub-internal exec also carries the
    fixed PATH beside whatever it asked for -- the read and write
    programs gain exactly that and nothing else (``tests/testExecLane.py``
    holds the lane itself).

    Kills: dropping the ``environment`` keyword from ``fsExecCreate``.
    """
    from vaibify.docker.dockerConnection import _CACHED_CONTAINER_USER
    from vaibify.docker.execLane import LIST_FIXED_SYSTEM_PATH
    _CACHED_CONTAINER_USER.clear()
    sFixedPath = ":".join(LIST_FIXED_SYSTEM_PATH)
    mockDocker, mockClient = _fMockDockerModule()
    mockGetDocker.return_value = mockDocker
    mockClient.containers.get.return_value = _fMockContainerWithUser(
        "scientist")
    mockClient.api.exec_create.return_value = {"Id": "exec_id"}
    conn = DockerConnection()
    conn.fsExecCreate(
        "abc123", dictEnvironment={"SWITCH_UNDER_TEST": "1"})
    dictKwargs = mockClient.api.exec_create.call_args[1]
    assert dictKwargs["environment"] == {
        "SWITCH_UNDER_TEST": "1", "PATH": sFixedPath,
    }
    conn.fsExecCreate("abc123", listCommand=["true"], bTty=False)
    assert mockClient.api.exec_create.call_args[1]["environment"] == {
        "PATH": sFixedPath,
    }


@patch("vaibify.docker.dockerConnection._fmoduleGetDocker")
def test_resolve_user_falls_back_to_researcher_when_attrs_missing(
    mockGetDocker,
):
    """Older images without USER pinned still get an unprivileged default."""
    from vaibify.docker.dockerConnection import _CACHED_CONTAINER_USER
    _CACHED_CONTAINER_USER.clear()
    mockDocker, mockClient = _fMockDockerModule()
    mockGetDocker.return_value = mockDocker
    mockContainer = _fMockContainerWithUser("")
    mockContainer.exec_run.return_value = (0, (b"ok", b""))
    mockClient.containers.get.return_value = mockContainer
    conn = DockerConnection()
    conn.ftRunInContainerStreamed("abc123", "id")
    dictKwargs = mockContainer.exec_run.call_args[1]
    assert dictKwargs["user"] == "researcher"


@patch("vaibify.docker.dockerConnection._fmoduleGetDocker")
def test_resolve_user_ignores_run_user_zero_override(mockGetDocker):
    """``docker run --user 0`` must not propagate into dispatched exec.

    Regression for the L1-gate bug: vaibify starts containers with
    ``--user 0`` so the entrypoint's root phase can chown the
    workspace, then ``gosu``-drops to the unprivileged user for PID 1.
    The resolver must follow the image's install identity (USER
    directive), not the runtime override.
    """
    from vaibify.docker.dockerConnection import _CACHED_CONTAINER_USER
    _CACHED_CONTAINER_USER.clear()
    mockDocker, mockClient = _fMockDockerModule()
    mockGetDocker.return_value = mockDocker
    mockContainer = _fMockContainerWithUser("researcher")
    mockContainer.attrs = {"Config": {"User": "0"}}
    mockContainer.exec_run.return_value = (0, (b"ok", b""))
    mockClient.containers.get.return_value = mockContainer
    conn = DockerConnection()
    conn.ftRunInContainerStreamed("abc123", "id")
    dictKwargs = mockContainer.exec_run.call_args[1]
    assert dictKwargs["user"] == "researcher"


# -----------------------------------------------------------------------
# Secret-bearing writes: private from the first byte, owned by the user
# -----------------------------------------------------------------------


def test_fnWriteFileViaTar_requests_the_secret_mode():
    """A secret-bearing write names its mode in the program it runs.

    The program creates the file private, writes it, and only then
    applies the requested mode, so there is no readable window.
    """
    conn, daemon, _ = _fconnectionWithRecordingDaemon()
    conn.fnWriteFileViaTar(
        "abc123", "/tmp/secret.env", b"token=abc",
        iMode=0o600, iUid=1000, iGid=1000,
    )
    sProgram = daemon.listExecCreateKeywords[0]["cmd"][3]
    assert "iMode = " + repr(0o600) in sProgram
    assert "0o600, dir_fd" in sProgram


def test_fnWriteFile_default_ownership_is_container_user():
    """Backend writes are made BY the unprivileged container user.

    Regression guard for the systemic root-ownership bug: a file the
    daemon extracts from a tarball lands root-owned unless the entry is
    stamped, and the in-container agent (no sudo by design) cannot edit
    it. The write now execs as the container user, so ownership is that
    user's by construction; this pins that the exec never names root.
    """
    conn, daemon, _ = _fconnectionWithRecordingDaemon()
    conn.fnWriteFile(
        "abc123",
        "/workspace/Repo/.vaibify/workflows/example.json",
        b'{"sName": "example"}',
    )
    sUser = daemon.listExecCreateKeywords[0]["user"]
    assert sUser == "researcher"
    assert sUser not in ("root", "0")


def test_fnWriteFile_forwards_mode_and_ignores_the_ownership_stamps():
    """``fnWriteFile`` forwards the mode; uid/gid cannot be chosen."""
    conn, daemon, _ = _fconnectionWithRecordingDaemon()
    conn.fnWriteFile(
        "abc123", "/tmp/x", b"data",
        iMode=0o600, iUid=0, iGid=0,
    )
    sProgram = daemon.listExecCreateKeywords[0]["cmd"][3]
    assert "iMode = " + repr(0o600) in sProgram
    assert daemon.listExecCreateKeywords[0]["user"] == "researcher"


def test_fnWriteFileViaTar_gives_the_file_a_current_mtime(tmp_path):
    """A written file carries the time it was written, not epoch zero.

    tarfile's ``TarInfo`` defaulted ``mtime`` to 0 and corrupted
    test-source-mtime lineage checks; a file created by the container
    user is stamped by the kernel when it is written. Driven for real
    through the program, since a mock cannot have an mtime.
    """
    import os
    import time
    from tests.confinedWriteHarness import ExecProgramDaemon
    mockDocker, mockClient = _fMockDockerModule()
    mockClient.containers.get.return_value = _fMockContainer()
    mockClient.api = ExecProgramDaemon()
    with patch(
        "vaibify.docker.dockerConnection._fmoduleGetDocker",
        return_value=mockDocker,
    ):
        conn = DockerConnection()
    sTarget = os.path.join(os.path.realpath(str(tmp_path)), "output.txt")
    iBefore = int(time.time())
    conn.fnWriteFileViaTar("abc123", sTarget, b"contents")
    iAfter = int(time.time())
    assert iBefore <= int(os.stat(sTarget).st_mtime) <= iAfter + 1


# -----------------------------------------------------------------------
# ftRunInContainerStreamedWithChunks
# -----------------------------------------------------------------------


def _fMockExecForStream(mockClient, listChunks, iExitCode=0):
    """Wire up the low-level docker-py exec mocks for streaming.

    ``listChunks`` is the sequence yielded by ``exec_start(stream=True,
    demux=True)``; each element is a ``(stdout_bytes, stderr_bytes)``
    tuple. ``iExitCode`` is what ``exec_inspect`` reports afterwards.
    """
    mockClient.api.exec_create.return_value = {"Id": "exec-1"}
    mockClient.api.exec_start.return_value = iter(listChunks)
    mockClient.api.exec_inspect.return_value = {"ExitCode": iExitCode}


@patch("vaibify.docker.dockerConnection._fmoduleGetDocker")
def test_streamed_with_chunks_emits_per_line(mockGetDocker):
    """Each complete line in the demuxed stream becomes one emit call."""
    mockDocker, mockClient = _fMockDockerModule()
    mockGetDocker.return_value = mockDocker
    mockContainer = _fMockContainerWithUser("researcher")
    mockClient.containers.get.return_value = mockContainer
    _fMockExecForStream(mockClient, [
        (b"first\nsecond\n", None),
        (b"third\n", b"oops\n"),
    ])
    listEmits = []
    conn = DockerConnection()
    resultExec = conn.ftRunInContainerStreamedWithChunks(
        "abc123", "do-it",
        lambda sStream, sLine: listEmits.append((sStream, sLine)),
    )
    assert resultExec.iExitCode == 0
    assert listEmits == [
        ("stdout", "first"),
        ("stdout", "second"),
        ("stdout", "third"),
        ("stderr", "oops"),
    ]


@patch("vaibify.docker.dockerConnection._fmoduleGetDocker")
def test_streamed_with_chunks_buffers_partial_lines(mockGetDocker):
    """A line split across chunks is reassembled before emitting."""
    mockDocker, mockClient = _fMockDockerModule()
    mockGetDocker.return_value = mockDocker
    mockContainer = _fMockContainerWithUser("researcher")
    mockClient.containers.get.return_value = mockContainer
    _fMockExecForStream(mockClient, [
        (b"part-", None),
        (b"ial\n", None),
    ])
    listEmits = []
    conn = DockerConnection()
    conn.ftRunInContainerStreamedWithChunks(
        "abc123", "cmd",
        lambda sStream, sLine: listEmits.append((sStream, sLine)),
    )
    assert listEmits == [("stdout", "part-ial")]


@patch("vaibify.docker.dockerConnection._fmoduleGetDocker")
def test_streamed_with_chunks_flushes_trailing_partial(mockGetDocker):
    """A trailing chunk without a newline is still emitted on exit."""
    mockDocker, mockClient = _fMockDockerModule()
    mockGetDocker.return_value = mockDocker
    mockContainer = _fMockContainerWithUser("researcher")
    mockClient.containers.get.return_value = mockContainer
    _fMockExecForStream(mockClient, [
        (b"no-newline-here", None),
    ])
    listEmits = []
    conn = DockerConnection()
    conn.ftRunInContainerStreamedWithChunks(
        "abc123", "cmd",
        lambda sStream, sLine: listEmits.append((sStream, sLine)),
    )
    assert listEmits == [("stdout", "no-newline-here")]


@patch("vaibify.docker.dockerConnection._fmoduleGetDocker")
def test_streamed_with_chunks_propagates_exit_code(mockGetDocker):
    """exec_inspect's ExitCode is the iExitCode on the returned ExecResult."""
    mockDocker, mockClient = _fMockDockerModule()
    mockGetDocker.return_value = mockDocker
    mockContainer = _fMockContainerWithUser("researcher")
    mockClient.containers.get.return_value = mockContainer
    _fMockExecForStream(mockClient, [(b"hi\n", None)], iExitCode=7)
    conn = DockerConnection()
    resultExec = conn.ftRunInContainerStreamedWithChunks(
        "abc123", "cmd", lambda sStream, sLine: None,
    )
    assert resultExec.iExitCode == 7


@patch("vaibify.docker.dockerConnection._fmoduleGetDocker")
def test_streamed_with_chunks_passes_workdir_and_user(mockGetDocker):
    """sWorkdir and sUser thread through to exec_create."""
    mockDocker, mockClient = _fMockDockerModule()
    mockGetDocker.return_value = mockDocker
    mockContainer = _fMockContainerWithUser("researcher")
    mockClient.containers.get.return_value = mockContainer
    _fMockExecForStream(mockClient, [])
    conn = DockerConnection()
    conn.ftRunInContainerStreamedWithChunks(
        "abc123", "pwd", lambda sStream, sLine: None,
        sWorkdir="/workspace", sUser="root",
    )
    dictKwargs = mockClient.api.exec_create.call_args[1]
    assert dictKwargs["workdir"] == "/workspace"
    assert dictKwargs["user"] == "root"


# -----------------------------------------------------------------------
# Audit R1 — pool sizing, cache eviction, streaming RAM discipline
# -----------------------------------------------------------------------


@patch("vaibify.docker.dockerConnection._fmoduleGetDocker")
def test_constructor_mounts_oversized_pool_adapters(mockGetDocker):
    """Pool ceiling is raised from docker-py default 10 to 32.

    The vanilla TCP HTTPAdapter exposes the pool size on
    ``_pool_maxsize``. docker-py's UnixHTTPAdapter exposes it on the
    constructor-time ``max_pool_size`` attribute (its internal
    PoolManager keeps the urllib3 default in ``_pool_maxsize``);
    check whichever attribute is present.
    """
    from vaibify.docker.dockerConnection import I_DOCKER_POOL_MAX_SIZE
    mockDocker, mockClient = _fMockDockerModule()
    mockGetDocker.return_value = mockDocker
    DockerConnection()
    listMountCalls = mockClient.api.mount.call_args_list
    setPrefixes = {tCall[0][0] for tCall in listMountCalls}
    assert "http+docker://" in setPrefixes
    assert "http://" in setPrefixes
    assert "https://" in setPrefixes
    for tCall in listMountCalls:
        adapterHttp = tCall[0][1]
        iMaxPool = getattr(
            adapterHttp, "max_pool_size",
            getattr(adapterHttp, "_pool_maxsize", None),
        )
        assert iMaxPool == I_DOCKER_POOL_MAX_SIZE


@patch("vaibify.docker.dockerConnection._fmoduleGetDocker")
def test_flistGetRunningContainers_evicts_absent_ids(mockGetDocker):
    """Running-list refresh evicts cached entries that vanished."""
    from vaibify.docker.dockerConnection import _CACHED_CONTAINER_USER
    mockDocker, mockClient = _fMockDockerModule()
    mockGetDocker.return_value = mockDocker
    mockClient.containers.list.return_value = []
    conn = DockerConnection()
    conn._dictContainers["gone"] = MagicMock()
    _CACHED_CONTAINER_USER["gone"] = "vplanet"
    conn.flistGetRunningContainers()
    assert "gone" not in conn._dictContainers
    assert "gone" not in _CACHED_CONTAINER_USER


@patch("vaibify.docker.dockerConnection._fmoduleGetDocker")
def test_streaming_path_does_not_accumulate_lines(mockGetDocker):
    """A non-None fnEmitChunk opts out of in-memory accumulation."""
    mockDocker, mockClient = _fMockDockerModule()
    mockGetDocker.return_value = mockDocker
    mockContainer = _fMockContainerWithUser("researcher")
    mockClient.containers.get.return_value = mockContainer
    _fMockExecForStream(mockClient, [
        (b"alpha\n", None),
        (b"beta\n", b"gamma\n"),
    ])
    listEmits = []
    conn = DockerConnection()
    resultExec = conn.ftRunInContainerStreamedWithChunks(
        "abc123", "spew",
        lambda sStream, sLine: listEmits.append((sStream, sLine)),
    )
    assert len(listEmits) == 3
    assert resultExec.sStdout == ""
    assert resultExec.sStderr == ""


@patch("vaibify.docker.dockerConnection._fmoduleGetDocker")
def test_non_streaming_callers_still_accumulate(mockGetDocker):
    """fnEmitChunk=None preserves the legacy return-string contract."""
    mockDocker, mockClient = _fMockDockerModule()
    mockGetDocker.return_value = mockDocker
    conn = DockerConnection()
    _fMockExecForStream(mockClient, [
        (b"keep\nme\n", b"and\nme\n"),
    ])
    sStdout, sStderr = conn._ftStreamExecLines("exec-1", None)
    assert sStdout == "keep\nme"
    assert sStderr == "and\nme"


# -----------------------------------------------------------------------
# Streaming fetch via get_archive — large-file slice (perf)
# -----------------------------------------------------------------------


def _fnBuildTarStream(sFilename, baContent, iChunkSizeBytes=512):
    """Return a generator that yields the tar bytes for ``baContent``.

    Mirrors the shape of ``container.get_archive``'s first return
    value: an iterable producing arbitrary-sized chunks of raw tar
    bytes for a tar holding a single file ``sFilename`` with payload
    ``baContent``.
    """
    bufferTar = io.BytesIO()
    with tarfile.open(fileobj=bufferTar, mode="w") as tar:
        infoTar = tarfile.TarInfo(name=sFilename)
        infoTar.size = len(baContent)
        tar.addfile(infoTar, io.BytesIO(baContent))
    baAll = bufferTar.getvalue()
    return (
        baAll[iOffset:iOffset + iChunkSizeBytes]
        for iOffset in range(0, len(baAll), iChunkSizeBytes)
    )


@patch("vaibify.docker.dockerConnection._fmoduleGetDocker")
def test_fiterStreamFile_yields_identical_bytes(mockGetDocker):
    """Streaming fetch reconstructs the same bytes the small path returns."""
    mockDocker, mockClient = _fMockDockerModule()
    mockGetDocker.return_value = mockDocker
    mockContainer = _fMockContainer()
    baExpected = b"x" * (3 * 1024 + 17)
    mockContainer.get_archive.return_value = (
        _fnBuildTarStream("payload.bin", baExpected), {"size": len(baExpected)},
    )
    mockClient.containers.get.return_value = mockContainer
    conn = DockerConnection()
    baReceived = b"".join(
        conn.fiterStreamFile(
            "abc123", "/workspace/payload.bin", iChunkSizeBytes=1024,
        )
    )
    assert baReceived == baExpected


@patch("vaibify.docker.dockerConnection._fmoduleGetDocker")
def test_fiterStreamFile_emits_bounded_chunks(mockGetDocker):
    """No yielded chunk exceeds the caller's requested chunk size."""
    mockDocker, mockClient = _fMockDockerModule()
    mockGetDocker.return_value = mockDocker
    mockContainer = _fMockContainer()
    baExpected = b"y" * 10000
    mockContainer.get_archive.return_value = (
        _fnBuildTarStream("payload.bin", baExpected, iChunkSizeBytes=4096),
        {"size": len(baExpected)},
    )
    mockClient.containers.get.return_value = mockContainer
    conn = DockerConnection()
    listChunks = list(
        conn.fiterStreamFile(
            "abc123", "/workspace/payload.bin", iChunkSizeBytes=1024,
        )
    )
    assert all(len(b) <= 1024 for b in listChunks)
    assert b"".join(listChunks) == baExpected


@patch("vaibify.docker.dockerConnection._fmoduleGetDocker")
def test_fiterStreamFile_raises_filenotfound_on_missing(mockGetDocker):
    """A missing path surfaces as FileNotFoundError, not a docker exception."""
    mockDocker, mockClient = _fMockDockerModule()
    mockGetDocker.return_value = mockDocker
    mockContainer = _fMockContainer()
    mockContainer.get_archive.side_effect = RuntimeError("no such file")
    mockClient.containers.get.return_value = mockContainer
    conn = DockerConnection()
    with pytest.raises(FileNotFoundError):
        next(conn.fiterStreamFile("abc123", "/nope"))


# -----------------------------------------------------------------------
# Small-file cap on fbaFetchFile
# -----------------------------------------------------------------------


@patch("vaibify.docker.dockerConnection._fmoduleGetDocker")
def test_fbaFetchFile_caps_oversize_payloads(mockGetDocker):
    """Files larger than ``iMaxBytes`` raise ValueError instead of returning."""
    import base64
    mockDocker, mockClient = _fMockDockerModule()
    mockGetDocker.return_value = mockDocker
    mockContainer = _fMockContainer()
    baOversize = b"q" * 200
    sEncoded = base64.b64encode(baOversize).decode("ascii")
    mockContainer.exec_run.return_value = (0, sEncoded.encode("ascii"))
    mockClient.containers.get.return_value = mockContainer
    conn = DockerConnection()
    with pytest.raises(ValueError, match="exceeds fbaFetchFile cap"):
        conn.fbaFetchFile("abc123", "/tmp/big.bin", iMaxBytes=100)


@patch("vaibify.docker.dockerConnection._fmoduleGetDocker")
def test_fbaFetchFile_under_cap_returns_bytes(mockGetDocker):
    """Below-cap payloads are returned unchanged by the small-file path."""
    import base64
    mockDocker, mockClient = _fMockDockerModule()
    mockGetDocker.return_value = mockDocker
    mockContainer = _fMockContainer()
    baSmall = b"under-cap"
    sEncoded = base64.b64encode(baSmall).decode("ascii")
    mockContainer.exec_run.return_value = (0, sEncoded.encode("ascii"))
    mockClient.containers.get.return_value = mockContainer
    conn = DockerConnection()
    baResult = conn.fbaFetchFile(
        "abc123", "/tmp/small.bin", iMaxBytes=100,
    )
    assert baResult == baSmall


def test_module_init_filters_deprecation_warning():
    """A subprocess import shows the heartbeat-flood fnFilterCommand installed.

    pytest's per-test ``catch_warnings`` context saves and restores the
    fnFilterCommand list, so the fnFilterCommand installed at module-import is invisible
    inside an active pytest session. Verifying via subprocess sidesteps
    that without weakening the assertion.
    """
    import subprocess
    import sys
    sScript = (
        "import warnings, vaibify.docker.dockerConnection as m\n"
        "print(any("
        "t[0] == 'ignore' "
        "and t[2] is DeprecationWarning "
        "and t[1] is not None "
        "and 'ftResultExecuteCommand' in t[1].pattern "
        "for t in warnings.filters))\n"
    )
    resultProcess = subprocess.run(
        [sys.executable, "-c", sScript],
        capture_output=True, text=True, timeout=15,
    )
    assert resultProcess.stdout.strip() == "True", (
        resultProcess.stdout, resultProcess.stderr,
    )


def test_fbErrorMeansContainerUnreachable_matches_the_api_error_family():
    """The Docker leg of the substrate predicate is exactly APIError.

    ``fbErrorMeansContainerUnreachable`` replaced GUI modules' own
    ``except (APIError, NotFound)`` clauses, so its Docker-leg answer
    must be exactly that historical catch set: the ``APIError`` family
    (``NotFound`` is an ``APIError`` subclass) and nothing else. A
    plain ``OSError`` — the shape a host-mode connection raises — is
    NOT the Docker substrate and classifies False here; the host leg
    teaches the predicate its own shapes when it lands.
    """
    import docker.errors
    from vaibify.docker.dockerConnection import (
        fbErrorMeansContainerUnreachable,
    )

    assert fbErrorMeansContainerUnreachable(
        docker.errors.APIError("500 daemon contention"),
    ) is True
    assert fbErrorMeansContainerUnreachable(
        docker.errors.NotFound("container gone"),
    ) is True
    for errorForeign in (
        OSError("host subprocess failed"),
        ValueError("a coding bug"),
        RuntimeError("a coding bug"),
    ):
        assert fbErrorMeansContainerUnreachable(errorForeign) is False


# ---------------------------------------------------------------------
# The poll's two typed-read programs, EXECUTED.
#
# These run the same fixed source text the container runs, against a
# real temp directory, through the same interpreter flag. Nothing else
# in the suite executes a typed-read program at all: every other test
# of this layer asserts which NAME an adapter chose, which cannot
# notice that the program behind the name has a syntax error or emits
# a shape the caller cannot parse. The stat batch is on a five-second
# timer, so "it does not run" would surface as a dashboard that has
# quietly stopped reporting.
# ---------------------------------------------------------------------

def _fdictRunTypedReadProgramLocally(sOperation, objPaths):
    """Run one typed-read program on this machine; return its parsed output.

    Built through the module's own slot substitution rather than a
    hand-written copy, so a change to the program text is exercised
    here rather than shadowed by a duplicate that drifts.
    """
    import json
    import subprocess
    from vaibify.docker import dockerConnection

    sProgram = dockerConnection._DICT_TYPED_READ_PROGRAMS[
        sOperation
    ].replace(
        dockerConnection._S_TYPED_READ_PATH_SLOT,
        dockerConnection._fsTypedReadPathLiteral(objPaths),
    )
    processResult = subprocess.run(
        [sys.executable, "-c", sProgram],
        capture_output=True, text=True,
    )
    assert processResult.returncode == 0, processResult.stderr
    return processResult.stdout


@pytest.mark.falsification
def test_the_mtime_program_answers_json_and_skips_absent_paths(tmp_path):
    """The stat batch's shape, run rather than assumed.

    A path with EMBEDDED SPACES is in the corpus deliberately. It used
    to be a parsing guarantee -- the old `stat -c \'%n %Y\'` output was
    line oriented, so a directory named "Plot Output" lost its mtime
    unless the parser split on the last space. A JSON object keyed by
    the path has no split to get wrong, and this is where that
    guarantee now lives.

    Kills: emitting line-oriented output from the mtime program, i.e.
    reverting to the format whose parsing this replaced.
    """
    import json

    pathSpaced = tmp_path / "Plot Output"
    pathSpaced.mkdir()
    pathPresent = pathSpaced / "present.dat"
    pathPresent.write_text("x")
    pathAbsent = tmp_path / "absent.dat"

    sOutput = _fdictRunTypedReadProgramLocally(
        dockerConnectionModule.S_TYPED_READ_PATH_MTIMES,
        [str(pathPresent), str(pathAbsent)],
    )
    dictMtimes = json.loads(sOutput)

    assert list(dictMtimes) == [str(pathPresent)], (
        "an absent path must be omitted, not reported with a null or "
        f"zero mtime: {dictMtimes}"
    )
    assert dictMtimes[str(pathPresent)] == str(
        int(pathPresent.stat().st_mtime),
    ), (
        "the mtime must be integer seconds as a STRING, byte-identical "
        "to what `stat -c %Y` returned: every cached mtime in every "
        f"workflow compares against this. Got {dictMtimes}"
    )


def test_the_sha256_program_matches_hashlib_and_empties_on_absent(tmp_path):
    import hashlib

    pathPresent = tmp_path / "workflow.json"
    pathPresent.write_bytes(b'{"listSteps": []}')

    sDigest = _fdictRunTypedReadProgramLocally(
        dockerConnectionModule.S_TYPED_READ_FILE_SHA256,
        str(pathPresent),
    )
    assert sDigest == hashlib.sha256(
        pathPresent.read_bytes(),
    ).hexdigest()

    sAbsentDigest = _fdictRunTypedReadProgramLocally(
        dockerConnectionModule.S_TYPED_READ_FILE_SHA256,
        str(tmp_path / "never-written.json"),
    )
    assert sAbsentDigest == "", (
        "an unreadable file must answer the empty string, which the "
        "reload detector reads as 'cannot compare'; anything else is a "
        f"fingerprint it would trust: {sAbsentDigest!r}"
    )


# -----------------------------------------------------------------------
# fnSignalProcessGroupMembers — the CAP_KILL reality
# -----------------------------------------------------------------------
#
# Vaibify's containers run with every capability dropped except a named
# few, and CAP_KILL is not among them: in-container root gets EPERM
# signalling the unprivileged terminal user's shell, silently, so the
# group survived every TERM/KILL and the record quarantined. The signal
# walk must therefore also run as the container user, whose same-uid
# signals need no capability. The probe stays root: /proc walks need no
# capability and root sees every process.


@patch("vaibify.docker.dockerConnection._fmoduleGetDocker")
def test_signal_walk_runs_as_root_and_as_container_user(mockGetDocker):
    mockDocker, mockClient = _fMockDockerModule()
    mockGetDocker.return_value = mockDocker
    mockContainer = _fMockContainer()
    mockContainer.exec_run.return_value = (0, b"")
    mockClient.containers.get.return_value = mockContainer
    conn = DockerConnection()
    conn.fnSignalProcessGroupMembers("abc123", 4242, "KILL")
    listUsers = [
        dictCall.kwargs["user"]
        for dictCall in mockContainer.exec_run.call_args_list
    ]
    assert listUsers == ["root", "1000"], (
        "the signal walk must run once as root and once as the "
        f"container user; it ran as {listUsers}"
    )
    for dictCall in mockContainer.exec_run.call_args_list:
        sScript = dictCall.args[0][2]
        assert "kill -KILL" in sScript


@patch("vaibify.docker.dockerConnection._fmoduleGetDocker")
def test_signal_walk_swallows_each_pass_independently(mockGetDocker):
    """A root pass that raises must not cost the container-user pass.

    The unprivileged pass is the only one that can reach the terminal
    shell, so an exception on the root leg (daemon hiccup, race with a
    stopping container) must not short-circuit it. The verdict rides
    on the probe either way.
    """
    mockDocker, mockClient = _fMockDockerModule()
    mockGetDocker.return_value = mockDocker
    mockContainer = _fMockContainer()
    mockContainer.exec_run.side_effect = [RuntimeError("boom"), (0, b"")]
    mockClient.containers.get.return_value = mockContainer
    conn = DockerConnection()
    conn.fnSignalProcessGroupMembers("abc123", 4242, "TERM")
    assert mockContainer.exec_run.call_count == 2


@patch("vaibify.docker.dockerConnection._fmoduleGetDocker")
def test_group_probes_still_run_as_root(mockGetDocker):
    """The READ probes keep root: /proc walks see every process."""
    mockDocker, mockClient = _fMockDockerModule()
    mockGetDocker.return_value = mockDocker
    mockContainer = _fMockContainer()
    mockContainer.exec_run.return_value = (0, b"0\n")
    mockClient.containers.get.return_value = mockContainer
    conn = DockerConnection()
    conn.fdictProbeProcessGroupMembers("abc123", 4242)
    listUsers = [
        dictCall.kwargs["user"]
        for dictCall in mockContainer.exec_run.call_args_list
    ]
    assert listUsers == ["root"]


# -----------------------------------------------------------------------
# The process-group walk — zombies are not members
# -----------------------------------------------------------------------
#
# A zombie is an exit record awaiting a parent that may never collect
# it, not a process: it cannot execute, write, or hold a socket, so
# the quiescence claim is true in its presence. Counting zombies made
# a quarantine unclearable short of a container restart whenever PID 1
# does not reap (a defunct agent under a sleep-infinity init refused
# reconcile forever, 2026-08-14). These tests run the REAL walk script
# in a real shell against a real group — Linux only, since the walk
# reads /proc.


def _fsRunGroupWalkScript(iProcessGroup):
    """Run the built walk with a count-only action; return its stdout."""
    import subprocess
    from vaibify.docker.dockerConnection import (
        _fsBuildProcessGroupScript,
    )
    tCompleted = subprocess.run(
        ["/bin/sh", "-c", _fsBuildProcessGroupScript(iProcessGroup, ":")],
        capture_output=True, text=True, timeout=30,
    )
    return tCompleted.stdout


def _fnAwaitZombieInGroup(iProcessGroup):
    """Poll /proc until the group holds a Z-state entry, or fail."""
    import time
    for _ in range(100):
        if "Z" in _fsetGroupStates(iProcessGroup):
            return
        time.sleep(0.05)
    raise AssertionError(
        f"no zombie appeared in process group {iProcessGroup}"
    )


def _fsetGroupStates(iProcessGroup):
    """Return the /proc stat states of every process in the group."""
    import os
    setStates = set()
    for sPid in os.listdir("/proc"):
        if not sPid.isdigit():
            continue
        try:
            with open(f"/proc/{sPid}/stat") as fileStat:
                sTail = fileStat.read().rsplit(") ", 1)[-1]
        except OSError:
            continue
        listFields = sTail.split()
        if len(listFields) >= 4 and listFields[2] == str(iProcessGroup):
            setStates.add(listFields[0])
    return setStates


@pytest.mark.skipif(
    sys.platform != "linux", reason="the walk reads /proc; Linux only",
)
def test_group_walk_counts_live_members_but_not_zombies():
    import os
    import subprocess
    processGroupLeader = subprocess.Popen(
        ["/bin/sh", "-c", "true & exec sleep 30"],
        preexec_fn=os.setpgrp,
    )
    try:
        iProcessGroup = processGroupLeader.pid
        _fnAwaitZombieInGroup(iProcessGroup)
        sOutput = _fsRunGroupWalkScript(iProcessGroup)
        assert "iMembers=1" in sOutput, (
            "expected exactly the live sleep counted (the true-zombie "
            f"skipped); walk printed {sOutput!r}, group states "
            f"{_fsetGroupStates(iProcessGroup)}"
        )
    finally:
        processGroupLeader.kill()
        processGroupLeader.wait()


@pytest.mark.skipif(
    sys.platform != "linux", reason="the walk reads /proc; Linux only",
)
def test_group_walk_reports_zero_for_an_emptied_group():
    import os
    import subprocess
    processGroupLeader = subprocess.Popen(
        ["/bin/sh", "-c", "exec sleep 30"], preexec_fn=os.setpgrp,
    )
    iProcessGroup = processGroupLeader.pid
    processGroupLeader.kill()
    processGroupLeader.wait()
    assert "iMembers=0" in _fsRunGroupWalkScript(iProcessGroup)


@pytest.mark.falsification
def test_the_repo_hash_program_enforces_containment_and_symlinks(
    tmp_path,
):
    """The hash batch's semantics, run rather than assumed.

    This program replaced the repo-files adapter's embedded script —
    which travelled through the GENERAL exec primitive and was refused
    wholesale in enforced lanes (both Published-envelope rows "could
    not check", 2026-09-02). The migration must not weaken what the
    script enforced: a path resolving OUTSIDE the root's realpath
    answers bEscapesRoot instead of a hash, a symlink component is
    named by segment, and content is hashed through O_NOFOLLOW.

    Kills: In the S_TYPED_READ_REPO_HASHES program, neutralize the
    realpath containment check (the sReal != sRootReal branch), so an
    escaping relative path is hashed and answered as an ordinary
    repository file.
    """
    import hashlib
    import json

    pathRepo = tmp_path / "repo"
    pathRepo.mkdir()
    (pathRepo / "inside.txt").write_text("inside\n")
    (tmp_path / "outside.txt").write_text("secret\n")
    (pathRepo / "aLink.txt").symlink_to(pathRepo / "inside.txt")

    sOutput = _fdictRunTypedReadProgramLocally(
        dockerConnectionModule.S_TYPED_READ_REPO_HASHES,
        [str(pathRepo), "inside.txt", "../outside.txt", "aLink.txt"],
    )
    dictEntries = json.loads(sOutput)
    assert dictEntries["inside.txt"]["sSha256"] == hashlib.sha256(
        b"inside\n",
    ).hexdigest()
    assert dictEntries["../outside.txt"]["bEscapesRoot"] is True
    assert dictEntries["../outside.txt"]["sSha256"] is None, (
        "a path outside the repository was hashed and reported as an "
        "ordinary repository file"
    )
    assert dictEntries["aLink.txt"]["sSymlinkSegment"] == "aLink.txt"


@pytest.mark.falsification
def test_the_repo_hash_program_answers_none_for_an_absent_file(
    tmp_path,
):
    """Missing is 'no hash' AND 'absent', never an error or an omitted key.

    ``bMissing`` is what lets a caller tell a deleted file (a change)
    from one it could not read (an unknown); the AI Declaration's
    freshness check needs both answers.
    
    Kills: dockerConnection's typed hash program dropping bMissing.
    """
    import json

    pathRepo = tmp_path / "repo"
    pathRepo.mkdir()
    sOutput = _fdictRunTypedReadProgramLocally(
        dockerConnectionModule.S_TYPED_READ_REPO_HASHES,
        [str(pathRepo), "nowhere.txt"],
    )
    dictEntries = json.loads(sOutput)
    assert dictEntries["nowhere.txt"] == {
        "sSha256": None, "sSymlinkSegment": None, "bEscapesRoot": False,
        "bMissing": True,
    }


@pytest.mark.skipif(
    hasattr(os, "geteuid") and os.geteuid() == 0,
    reason="root reads a mode-000 file, so it cannot be made unreadable",
)
def test_the_repo_hash_program_never_calls_an_unreadable_file_absent(
    tmp_path,
):
    import json

    pathRepo = tmp_path / "repo"
    pathRepo.mkdir()
    pathLocked = pathRepo / "locked.txt"
    pathLocked.write_text("present but private")
    pathLocked.chmod(0)
    try:
        sOutput = _fdictRunTypedReadProgramLocally(
            dockerConnectionModule.S_TYPED_READ_REPO_HASHES,
            [str(pathRepo), "locked.txt"],
        )
    finally:
        pathLocked.chmod(0o600)
    dictEntry = json.loads(sOutput)["locked.txt"]
    assert dictEntry["sSha256"] is None
    assert "bMissing" not in dictEntry


# -----------------------------------------------------------------------
# DOCKER_HOST resolution must be re-readable, and must not clobber
# -----------------------------------------------------------------------


def _fnResolveWithContextEndpoint(monkeypatch, sEndpoint):
    """Run _fnEnsureDockerHost with the context read stubbed.

    Stubs the read at its single authority in ``dockerContext`` rather
    than at ``subprocess.run``, so the test follows the production
    call path instead of asserting against a command spelling.
    """
    monkeypatch.setattr(
        "vaibify.docker.dockerContext.fsReadActiveContextEndpoint",
        lambda: sEndpoint,
    )
    dockerConnectionModule._fnEnsureDockerHost()


@pytest.fixture
def fnForgetResolvedDockerHost(monkeypatch):
    """Isolate the memory of the value vaibify last exported."""
    from vaibify.docker import dockerContext
    monkeypatch.setattr(
        dockerContext, "_sDockerHostExportedByVaibify", None,
    )
    monkeypatch.delenv("DOCKER_HOST", raising=False)


@pytest.mark.falsification
def test_a_context_change_is_picked_up_on_a_later_attempt(
    monkeypatch, fnForgetResolvedDockerHost,
):
    """The Docker banner's Retry must be able to succeed.

    The guard used to be "is DOCKER_HOST set?", and this function is
    what set it -- so the first resolution won for the life of the hub
    process. A researcher whose active context pointed at a stopped
    runtime would fix the context, click Retry, and be handed the same
    failure naming the same dead socket; only restarting vaibify
    helped, and nothing said so.

    Kills: restoring the bare ``if os.environ.get("DOCKER_HOST")``
    guard.
    """
    import os

    _fnResolveWithContextEndpoint(
        monkeypatch, "unix:///home/researcher/.rd/docker.sock",
    )
    assert os.environ["DOCKER_HOST"] == (
        "unix:///home/researcher/.rd/docker.sock"
    )
    _fnResolveWithContextEndpoint(
        monkeypatch, "unix:///var/run/docker.sock",
    )
    assert os.environ["DOCKER_HOST"] == "unix:///var/run/docker.sock", (
        "a context change was invisible to a second attempt, so Retry "
        "can never recover from one"
    )


@pytest.mark.falsification
def test_a_researchers_own_docker_host_is_never_overwritten(
    monkeypatch, fnForgetResolvedDockerHost,
):
    """The other direction: an explicit export outranks the context.

    Re-reading on every call must not become "re-resolve always" --
    that would silently redirect a researcher who deliberately pointed
    vaibify at a remote or non-default daemon, which is the whole
    reason the original guard existed.

    Kills: dropping the guard entirely so the context is re-resolved
    unconditionally, overwriting an explicitly exported DOCKER_HOST.
    """
    import os

    monkeypatch.setenv("DOCKER_HOST", "tcp://build-host.internal:2376")
    _fnResolveWithContextEndpoint(
        monkeypatch, "unix:///var/run/docker.sock",
    )
    assert os.environ["DOCKER_HOST"] == "tcp://build-host.internal:2376"
