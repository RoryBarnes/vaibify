"""Coverage tests for vaibify.cli.commandStart.fnLaunchGui."""

import contextlib
import sys
import types

import pytest
from unittest.mock import MagicMock, patch

from tests.dockerRuntimeStub import ffnStubInteractiveStartProbe


def _fConfigStub():
    """Build a minimal resolved project config."""
    return MagicMock(
        sProjectName="demo", sWorkspaceRoot="/workspace",
    )


@pytest.fixture(autouse=True)
def fixtureNoReachQuestion(monkeypatch):
    """The config here is a MagicMock; the reach question has its own tests."""
    monkeypatch.setattr(
        "vaibify.cli.commandStart.fnConfirmReachOrExit", lambda config, bApprove: None)


@pytest.fixture(autouse=True)
def fnNoRealSockets():
    """The launcher binds real sockets before uvicorn sees them.

    These tests replace the uvicorn MODULE, so the server never runs,
    but the bind happens first and on a real port; stub it so no test
    here contends for a port the researcher's own hub may hold.
    """
    with patch(
        "vaibify.cli.serverLaunch.flistBindServerSockets", return_value=[],
    ):
        yield


def _fmockRunOf(mockUvicorn):
    """The launcher builds a Server from the config and calls its run."""
    return mockUvicorn.Server.return_value.run


@contextlib.contextmanager
def _fcontextPatchLauncherModules(mockCreate, mockUvicorn):
    """Replace the app factory and the launcher's uvicorn, so no server runs.

    The launcher imports uvicorn at module load and derives its logging
    server class from uvicorn's own there, so swapping the module in
    ``sys.modules`` alone would leave the real class bound; the
    launcher's own two names are replaced beside it. (Nothing here
    binds a port: the autouse fixture above stubs the socket binder.)
    """
    with patch.dict(
        sys.modules, _fdictPatchSysModules(mockCreate, mockUvicorn),
    ), patch(
        "vaibify.cli.serverLaunch.uvicorn", mockUvicorn,
    ), patch(
        "vaibify.cli.serverLaunch.ServerLoggingExitSignals",
        mockUvicorn.Server,
    ):
        yield


def _fdictPatchSysModules(mockCreate, mockUvicorn):
    """Build the sys.modules patch dict used across tests."""
    mockPipelineServer = types.ModuleType(
        "vaibify.gui.pipelineServer",
    )
    mockPipelineServer.fappCreateApplication = mockCreate
    return {
        "vaibify.gui.pipelineServer": mockPipelineServer,
        "uvicorn": mockUvicorn,
    }


def _fnPatchLockAndPort(iResolvedPort=8050):
    """Return patch context managers for lock, session, and port helpers."""
    mockLockHandle = MagicMock()
    patchAcquire = patch(
        "vaibify.config.containerLock.ffileAcquireContainerLock",
        return_value=mockLockHandle,
    )
    patchRelease = patch(
        "vaibify.config.containerLock.fnReleaseContainerLock",
    )
    patchResolvePort = patch(
        "vaibify.cli.commandStart.fiResolveProjectPort",
        return_value=iResolvedPort,
    )
    patchAcquireSession = patch(
        "vaibify.config.sessionRegistry.ffileAcquireSessionSlot",
        return_value=MagicMock(),
    )
    patchReleaseSession = patch(
        "vaibify.config.sessionRegistry.fnReleaseSessionSlot",
    )
    return (
        patchAcquire, patchRelease, patchResolvePort,
        patchAcquireSession, patchReleaseSession,
    )


def test_fnLaunchGui_calls_uvicorn_with_app(capsys):
    """fnLaunchGui creates the app and starts uvicorn on port 8050."""
    from vaibify.cli.commandStart import fnLaunchGui
    config = _fConfigStub()
    mockApp = MagicMock(name="FastAPIApp")
    mockCreate = MagicMock(return_value=mockApp)
    mockUvicorn = MagicMock()
    (patchAcquire, patchRelease, patchResolvePort,
     patchAcquireSlot, patchReleaseSlot) = _fnPatchLockAndPort()
    with _fcontextPatchLauncherModules(mockCreate, mockUvicorn), patchAcquire, patchRelease, patchResolvePort, \
            patchAcquireSlot, patchReleaseSlot:
        fnLaunchGui(config, None)
    mockCreate.assert_called_once_with(
        sWorkspaceRoot="/workspace", iExpectedPort=8050,
    )
    _fmockRunOf(mockUvicorn).assert_called_once()
    tArgs, dictKwargs = mockUvicorn.Config.call_args
    assert tArgs[0] is mockApp
    assert dictKwargs["host"] == "127.0.0.1"
    assert dictKwargs["port"] == 8050
    sOut = capsys.readouterr().out
    assert "workflow viewer" in sOut.lower()


def test_fnLaunchGui_uvicorn_failure_propagates():
    """When the server run raises, fnLaunchGui does not swallow it."""
    from vaibify.cli.commandStart import fnLaunchGui
    config = _fConfigStub()
    mockUvicorn = MagicMock()
    _fmockRunOf(mockUvicorn).side_effect = OSError("port in use")
    mockCreate = MagicMock(return_value=MagicMock())
    (patchAcquire, patchRelease, patchResolvePort,
     patchAcquireSlot, patchReleaseSlot) = _fnPatchLockAndPort()
    with _fcontextPatchLauncherModules(mockCreate, mockUvicorn), patchAcquire, patchRelease, patchResolvePort, \
            patchAcquireSlot, patchReleaseSlot:
        with pytest.raises(OSError, match="port in use"):
            fnLaunchGui(config, None)


def test_fnLaunchGui_uses_workspace_root_from_config():
    """The workspace root passed to the app factory comes from config."""
    from vaibify.cli.commandStart import fnLaunchGui
    config = _fConfigStub()
    config.sWorkspaceRoot = "/custom/workspace"
    mockApp = MagicMock()
    mockCreate = MagicMock(return_value=mockApp)
    mockUvicorn = MagicMock()
    (patchAcquire, patchRelease, patchResolvePort,
     patchAcquireSlot, patchReleaseSlot) = _fnPatchLockAndPort()
    with _fcontextPatchLauncherModules(mockCreate, mockUvicorn), patchAcquire, patchRelease, patchResolvePort, \
            patchAcquireSlot, patchReleaseSlot:
        fnLaunchGui(config, None)
    mockCreate.assert_called_once_with(
        sWorkspaceRoot="/custom/workspace", iExpectedPort=8050,
    )


def test_fnLaunchGui_passes_explicit_port_to_uvicorn():
    """Explicit --port values thread through to the uvicorn config."""
    from vaibify.cli.commandStart import fnLaunchGui
    config = _fConfigStub()
    mockCreate = MagicMock(return_value=MagicMock())
    mockUvicorn = MagicMock()
    (patchAcquire, patchRelease, patchResolvePort,
     patchAcquireSlot, patchReleaseSlot) = _fnPatchLockAndPort(
         iResolvedPort=8062,
     )
    with _fcontextPatchLauncherModules(mockCreate, mockUvicorn), patchAcquire, patchRelease, patchResolvePort, \
            patchAcquireSlot, patchReleaseSlot:
        fnLaunchGui(config, 8062)
    mockCreate.assert_called_once_with(
        sWorkspaceRoot="/workspace", iExpectedPort=8062,
    )
    _, dictKwargs = mockUvicorn.Config.call_args
    assert dictKwargs["port"] == 8062


def test_fnLaunchGui_exits_when_container_locked():
    """fnLaunchGui exits nonzero when the container lock is held."""
    from vaibify.cli.commandStart import fnLaunchGui
    from vaibify.config.containerLock import ContainerLockedError
    config = _fConfigStub()
    mockCreate = MagicMock(return_value=MagicMock())
    mockUvicorn = MagicMock()
    patchAcquire = patch(
        "vaibify.config.containerLock.ffileAcquireContainerLock",
        side_effect=ContainerLockedError("demo", 4242, 8050),
    )
    patchResolvePort = patch(
        "vaibify.cli.commandStart.fiResolveProjectPort",
        return_value=8050,
    )
    patchAcquireSlot = patch(
        "vaibify.config.sessionRegistry.ffileAcquireSessionSlot",
        return_value=MagicMock(),
    )
    patchReleaseSlot = patch(
        "vaibify.config.sessionRegistry.fnReleaseSessionSlot",
    )
    with _fcontextPatchLauncherModules(mockCreate, mockUvicorn), patchAcquire, patchResolvePort, \
            patchAcquireSlot, patchReleaseSlot:
        with pytest.raises(SystemExit) as exitInfo:
            fnLaunchGui(config, None)
    assert exitInfo.value.code == 1
    _fmockRunOf(mockUvicorn).assert_not_called()


def test_fnLaunchGui_releases_lock_on_uvicorn_exit():
    """The lock is released whether uvicorn returns or raises."""
    from vaibify.cli.commandStart import fnLaunchGui
    config = _fConfigStub()
    mockCreate = MagicMock(return_value=MagicMock())
    mockUvicorn = MagicMock()
    mockLockHandle = MagicMock()
    mockRelease = MagicMock()
    patchAcquire = patch(
        "vaibify.config.containerLock.ffileAcquireContainerLock",
        return_value=mockLockHandle,
    )
    patchRelease = patch(
        "vaibify.config.containerLock.fnReleaseContainerLock",
        mockRelease,
    )
    patchResolvePort = patch(
        "vaibify.cli.commandStart.fiResolveProjectPort",
        return_value=8050,
    )
    patchAcquireSlot = patch(
        "vaibify.config.sessionRegistry.ffileAcquireSessionSlot",
        return_value=MagicMock(),
    )
    patchReleaseSlot = patch(
        "vaibify.config.sessionRegistry.fnReleaseSessionSlot",
    )
    with _fcontextPatchLauncherModules(mockCreate, mockUvicorn), patchAcquire, patchRelease, patchResolvePort, \
            patchAcquireSlot, patchReleaseSlot:
        fnLaunchGui(config, None)
    mockRelease.assert_called_once_with(mockLockHandle)


def test_fnLaunchGui_exits_when_port_held_by_foreign_process():
    """A PortInUseError from the allocator must exit before uvicorn runs."""
    from vaibify.cli.commandStart import fnLaunchGui
    from vaibify.cli.portAllocator import PortInUseError
    config = _fConfigStub()
    mockCreate = MagicMock(return_value=MagicMock())
    mockUvicorn = MagicMock()
    patchResolve = patch(
        "vaibify.cli.commandStart.fiResolveProjectPort",
        side_effect=PortInUseError(
            8050, "demo", {"iPid": 9999, "sProjectName": "other"},
        ),
    )
    with _fcontextPatchLauncherModules(mockCreate, mockUvicorn), patchResolve:
        with pytest.raises(SystemExit) as exitInfo:
            fnLaunchGui(config, None, "/tmp/vaibify.yml")
    assert exitInfo.value.code == 1
    _fmockRunOf(mockUvicorn).assert_not_called()


def test_fnLaunchGui_sets_graceful_shutdown_timeout():
    """uvicorn must run with timeout_graceful_shutdown so Ctrl-C is fast."""
    from vaibify.cli.commandStart import fnLaunchGui
    config = _fConfigStub()
    mockCreate = MagicMock(return_value=MagicMock())
    mockUvicorn = MagicMock()
    (patchAcquire, patchRelease, patchResolvePort,
     patchAcquireSlot, patchReleaseSlot) = _fnPatchLockAndPort()
    with _fcontextPatchLauncherModules(mockCreate, mockUvicorn), patchAcquire, patchRelease, patchResolvePort, \
            patchAcquireSlot, patchReleaseSlot:
        fnLaunchGui(config, None, "/tmp/vaibify.yml")
    _, dictKwargs = mockUvicorn.Config.call_args
    assert dictKwargs["timeout_graceful_shutdown"] == 3


def test_fnLaunchGui_exits_when_session_limit_reached():
    """fnLaunchGui exits nonzero when the 99-session cap is hit."""
    from vaibify.cli.commandStart import fnLaunchGui
    from vaibify.config.sessionRegistry import SessionLimitExceededError
    config = _fConfigStub()
    mockCreate = MagicMock(return_value=MagicMock())
    mockUvicorn = MagicMock()
    patchResolvePort = patch(
        "vaibify.cli.commandStart.fiResolveProjectPort",
        return_value=8050,
    )
    patchAcquireSlot = patch(
        "vaibify.config.sessionRegistry.ffileAcquireSessionSlot",
        side_effect=SessionLimitExceededError(99, 99),
    )
    with _fcontextPatchLauncherModules(mockCreate, mockUvicorn), patchResolvePort, patchAcquireSlot:
        with pytest.raises(SystemExit) as exitInfo:
            fnLaunchGui(config, None)
    assert exitInfo.value.code == 1
    _fmockRunOf(mockUvicorn).assert_not_called()


@ffnStubInteractiveStartProbe
def test_start_command_without_gui_starts_container_only():
    """`vaibify start` without --gui starts the container, skips the GUI."""
    from click.testing import CliRunner
    from vaibify.cli.commandStart import fnStartCommand
    mockConfig = _fConfigStub()
    mockStart = MagicMock()
    mockLaunch = MagicMock()
    with patch(
        "vaibify.cli.commandStart.fconfigResolveProject",
        return_value=mockConfig,
    ), patch(
        "vaibify.cli.commandStart.fsResolveProjectConfigPath",
        return_value="/tmp/vaibify.yml",
    ), patch(
        "vaibify.cli.commandStart.fsDockerDir", return_value="/tmp/docker",
    ), patch(
        "vaibify.cli.commandStart.flistRunStartPreflight",
        return_value=[],
    ), patch(
        "vaibify.cli.commandStart._fnStartContainer", mockStart,
    ), patch(
        "vaibify.cli.commandStart.fnLaunchGui", mockLaunch,
    ):
        result = CliRunner().invoke(fnStartCommand, [])
    assert result.exit_code == 0
    mockStart.assert_called_once()
    mockLaunch.assert_not_called()


@ffnStubInteractiveStartProbe
def test_start_command_with_gui_and_port_launches_gui():
    """`vaibify start --gui --port 8062` forwards the explicit port + config path."""
    from click.testing import CliRunner
    from vaibify.cli.commandStart import fnStartCommand
    mockConfig = _fConfigStub()
    mockLaunch = MagicMock()
    with patch(
        "vaibify.cli.commandStart.fconfigResolveProject",
        return_value=mockConfig,
    ), patch(
        "vaibify.cli.commandStart.fsResolveProjectConfigPath",
        return_value="/tmp/vaibify.yml",
    ), patch(
        "vaibify.cli.commandStart.fsDockerDir", return_value="/tmp/docker",
    ), patch(
        "vaibify.cli.commandStart.flistRunStartPreflight",
        return_value=[],
    ), patch(
        "vaibify.cli.commandStart._fnStartContainer",
    ), patch(
        "vaibify.cli.commandStart.fnLaunchGui", mockLaunch,
    ):
        result = CliRunner().invoke(fnStartCommand, ["--gui", "--port", "8062"])
    assert result.exit_code == 0
    mockLaunch.assert_called_once_with(
        mockConfig, 8062, "/tmp/vaibify.yml",
    )
