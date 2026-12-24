"""Tests for the GUI readiness probe in vaibify/gui/routes/systemRoutes.py.

The readiness route is the user's only ground-truth signal that the
container's entrypoint finished. It must distinguish four cases that
cause four very different UI states:

1. No marker → entrypoint still booting.
2. Empty (legacy `touch`) marker → ok with no warnings.
3. Structured JSON with sStatus="ok" → ready.
4. Structured JSON with sStatus="failed" → ready-with-failure (so the GUI
   can render an actionable error, not an infinite spinner).
5. saWarnings non-empty → ready-with-warnings.
6. docker exec hangs past the configured timeout → "stalled" status.
"""

import json
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor, wait

import pytest

from vaibify.gui.routes import systemRoutes


class _MockDockerConnection:
    """Fake DockerConnection that returns canned exec results."""

    def __init__(self, tResult, fSleepSeconds=0.0):
        self._tResult = tResult
        self._fSleepSeconds = fSleepSeconds

    def ftResultExecuteCommand(self, sContainerId, sCommand):
        if self._fSleepSeconds:
            time.sleep(self._fSleepSeconds)
        return self._tResult


def _fsMarkerPayload(sJsonBody):
    """Wrap a marker JSON body in the new MARKER_PRESENT wire format."""
    return "MARKER_PRESENT\n" + sJsonBody


def _fsDirOnlyPayload(iAgeSeconds):
    """Wrap a stale-image probe response in the new DIR_ONLY format."""
    return f"DIR_ONLY {iAgeSeconds}\n"


def test_probe_missing_marker_reports_booting():
    """A NOTHING probe response (no marker, no .vaibify dir) is booting."""
    connectionDocker = _MockDockerConnection((0, "NOTHING\n"))
    dictResult = systemRoutes._fdictProbeContainerReadiness(
        connectionDocker, "abc",
    )
    assert dictResult["bReady"] is False
    assert dictResult["sStatus"] == "booting"


def test_probe_exec_failure_reports_booting():
    """An exec failure (exit non-zero) is treated as still booting."""
    connectionDocker = _MockDockerConnection((1, ""))
    dictResult = systemRoutes._fdictProbeContainerReadiness(
        connectionDocker, "abc",
    )
    assert dictResult["bReady"] is False
    assert dictResult["sStatus"] == "booting"


def test_probe_empty_marker_treated_as_ok():
    """A zero-byte legacy marker (touched, not JSON) is treated as ok."""
    connectionDocker = _MockDockerConnection((0, ""))
    dictResult = systemRoutes._fdictProbeContainerReadiness(
        connectionDocker, "abc",
    )
    assert dictResult["bReady"] is True
    assert dictResult["sStatus"] == "ok"
    assert dictResult["saWarnings"] == []


def test_probe_ok_marker_with_no_warnings():
    """A structured ok marker yields ready=True and no warnings."""
    sJson = json.dumps(
        {
            "sStatus": "ok", "sReason": "",
            "saWarnings": [], "sEntrypointVersion": "2",
        }
    )
    connectionDocker = _MockDockerConnection(
        (0, _fsMarkerPayload(sJson)),
    )
    dictResult = systemRoutes._fdictProbeContainerReadiness(
        connectionDocker, "abc",
    )
    assert dictResult["bReady"] is True
    assert dictResult["sStatus"] == "ok"
    assert dictResult["iWarningCount"] == 0


def test_probe_failed_marker_surfaces_reason():
    """A structured failed marker is ready=True with a populated sReason."""
    sJson = json.dumps(
        {
            "sStatus": "failed",
            "sReason": "binary build crashed",
            "saWarnings": [],
            "sEntrypointVersion": "2",
        }
    )
    connectionDocker = _MockDockerConnection(
        (0, _fsMarkerPayload(sJson)),
    )
    dictResult = systemRoutes._fdictProbeContainerReadiness(
        connectionDocker, "abc",
    )
    # bReady=True so the GUI exits its 'spinner' state and shows the error.
    assert dictResult["bReady"] is True
    assert dictResult["sStatus"] == "failed"
    assert dictResult["sReason"] == "binary build crashed"


def test_probe_warnings_count_and_payload():
    """saWarnings flow through to the response with their count."""
    sJson = json.dumps(
        {
            "sStatus": "ok",
            "sReason": "",
            "saWarnings": [
                "vplanet: pip-install: wheel missing",
                "vplot: c-build: make opt failed",
            ],
            "sEntrypointVersion": "2",
        }
    )
    connectionDocker = _MockDockerConnection(
        (0, _fsMarkerPayload(sJson)),
    )
    dictResult = systemRoutes._fdictProbeContainerReadiness(
        connectionDocker, "abc",
    )
    assert dictResult["bReady"] is True
    assert dictResult["iWarningCount"] == 2
    assert "vplanet: pip-install: wheel missing" in dictResult["saWarnings"]


def test_probe_garbage_marker_falls_back_to_ok():
    """Unparseable marker contents must not crash the probe."""
    connectionDocker = _MockDockerConnection((0, "not-json-at-all"))
    dictResult = systemRoutes._fdictProbeContainerReadiness(
        connectionDocker, "abc",
    )
    assert dictResult["bReady"] is True
    assert dictResult["sStatus"] == "ok"


def test_probe_stale_image_when_dir_old_and_no_marker():
    """The .vaibify dir aging past the threshold flags a stale image."""
    iAge = systemRoutes._I_STALE_IMAGE_THRESHOLD_SECONDS + 5
    connectionDocker = _MockDockerConnection(
        (0, _fsDirOnlyPayload(iAge)),
    )
    dictResult = systemRoutes._fdictProbeContainerReadiness(
        connectionDocker, "abc",
    )
    assert dictResult["bReady"] is True
    assert dictResult["sStatus"] == "stale-image"
    assert "Rebuild" in dictResult["sReason"]


@pytest.mark.falsification
def testAMissingDirectoryTimestampKeepsTheReadinessProbePolling(tmp_path, monkeypatch):
    """Kills: treating a failed stat as a modification time at the Unix epoch."""
    (tmp_path / ".vaibify").mkdir()
    monkeypatch.setattr(systemRoutes, "_S_VAIBIFY_DIR_PATH", ".vaibify")
    monkeypatch.setattr(systemRoutes, "_S_READY_MARKER_PATH", ".vaibify/.entrypoint_ready")
    sProbe = systemRoutes._fsBuildReadinessProbeCommand()
    for sShell in ("/bin/sh", "/bin/bash"):
        for sStat, iAge, sExpected in (
            ("return 1", 0, "missing"),
            ("echo 900; return 1", 0, "missing"),
            ("return 0", 0, "missing"),
            ("echo 1001", -1, "missing"),
            ("echo 971", 29, "missing"),
            ("echo 970", 30, "stale-image"),
        ):
            sClock = "date() { echo 1000; }\n"
            sReadTime = "stat() { " + sStat + "; }\n"
            sOutput = subprocess.check_output(
                [sShell, "-c", sClock + sReadTime + sProbe],
                cwd=tmp_path, text=True, timeout=5,
            )
            assert sOutput == f"DIR_ONLY {iAge}\n", (sShell, sStat)
            assert systemRoutes._ftParseProbeOutput(sOutput) == (sExpected, "")


def test_probe_dir_only_below_threshold_reports_booting():
    """A young .vaibify dir (entrypoint mid-flight) stays in booting."""
    connectionDocker = _MockDockerConnection(
        (0, _fsDirOnlyPayload(2)),
    )
    dictResult = systemRoutes._fdictProbeContainerReadiness(
        connectionDocker, "abc",
    )
    assert dictResult["sStatus"] == "booting"


def test_probe_stale_version_when_marker_version_differs():
    """A marker whose sEntrypointVersion differs flags stale-version."""
    sJson = json.dumps(
        {
            "sStatus": "ok",
            "sReason": "",
            "saWarnings": [],
            "sEntrypointVersion": "0",
        }
    )
    connectionDocker = _MockDockerConnection(
        (0, _fsMarkerPayload(sJson)),
    )
    dictResult = systemRoutes._fdictProbeContainerReadiness(
        connectionDocker, "abc",
    )
    assert dictResult["bReady"] is True
    assert dictResult["sStatus"] == "stale-version"
    assert "Rebuild" in dictResult["sReason"]


def test_probe_legacy_marker_without_version_is_not_flagged():
    """A marker missing sEntrypointVersion stays at the marker's sStatus."""
    sJson = json.dumps(
        {"sStatus": "ok", "sReason": "", "saWarnings": []}
    )
    connectionDocker = _MockDockerConnection(
        (0, _fsMarkerPayload(sJson)),
    )
    dictResult = systemRoutes._fdictProbeContainerReadiness(
        connectionDocker, "abc",
    )
    assert dictResult["sStatus"] == "ok"


def test_probe_matching_version_passes_through():
    """A marker version equal to the host's expected version is silent."""
    sJson = json.dumps(
        {
            "sStatus": "ok", "sReason": "",
            "saWarnings": [],
            "sEntrypointVersion":
                systemRoutes._S_EXPECTED_ENTRYPOINT_VERSION,
        }
    )
    connectionDocker = _MockDockerConnection(
        (0, _fsMarkerPayload(sJson)),
    )
    dictResult = systemRoutes._fdictProbeContainerReadiness(
        connectionDocker, "abc",
    )
    assert dictResult["sStatus"] == "ok"


def test_probe_booting_marker_with_matching_version_is_not_flagged():
    """A booting marker that carries the current host-expected
    version must surface as ``sStatus == "booting"`` (bReady False),
    never as ``stale-version``. The entrypoint writes such a marker
    at the start of the workspace phase to overwrite any stale
    marker from a previous container session — without this case
    being silent, the dashboard would show a misleading version
    mismatch for the entire workspace-setup window."""
    sJson = json.dumps(
        {
            "sStatus": "booting",
            "sReason": "container initializing",
            "saWarnings": [],
            "sEntrypointVersion":
                systemRoutes._S_EXPECTED_ENTRYPOINT_VERSION,
        }
    )
    connectionDocker = _MockDockerConnection(
        (0, _fsMarkerPayload(sJson)),
    )
    dictResult = systemRoutes._fdictProbeContainerReadiness(
        connectionDocker, "abc",
    )
    assert dictResult["sStatus"] == "booting"
    assert dictResult["bReady"] is False
    assert "Rebuild" not in dictResult.get("sReason", "")


def test_probe_timeout_returns_stalled(monkeypatch):
    """When docker exec hangs past the timeout, status is 'stalled'."""
    monkeypatch.setattr(
        systemRoutes, "_F_READY_PROBE_TIMEOUT_SECONDS", 0.1,
    )
    # Sleep longer than the timeout to trip TimeoutError.
    connectionDocker = _MockDockerConnection((0, ""), fSleepSeconds=1.0)
    dictResult = systemRoutes._fdictProbeContainerReadiness(
        connectionDocker, "abc",
    )
    assert dictResult["bReady"] is False
    assert dictResult["sStatus"] == "stalled"
    assert "vaibify stop" in dictResult["sReason"]


class _HeldMarkerConnection:
    def __init__(self, bRaise):
        self.bRaise = bRaise
        self.eventStarted = threading.Event()
        self.eventRelease = threading.Event()
        self.eventFinished = threading.Event()

    def ftResultExecuteCommand(self, sContainerId, sCommand):
        self.eventStarted.set()
        try:
            assert self.eventRelease.wait(10)
            if self.bRaise:
                raise RuntimeError("late marker failure")
            return 0, _fsMarkerPayload('{"sStatus":"failed"}')
        finally:
            self.eventFinished.set()


@pytest.mark.falsification
def testTheMarkerDeadlineReturnsWhileTheLateReadIsStillHeld(monkeypatch):
    """Kills: joining the readiness worker after the marker deadline."""
    assert systemRoutes._F_READY_PROBE_TIMEOUT_SECONDS == 5.0
    monkeypatch.setattr(systemRoutes, "_F_READY_PROBE_TIMEOUT_SECONDS", 0.1)
    for bRaise in (False, True):
        connectionHeld = _HeldMarkerConnection(bRaise)
        with ThreadPoolExecutor(max_workers=1) as executorCaller:
            fStarted = time.monotonic()
            futureCaller = executorCaller.submit(
                systemRoutes._fdictProbeContainerReadiness, connectionHeld, "fixture",
            )
            try:
                assert connectionHeld.eventStarted.wait(3)
                dictReply = futureCaller.result(timeout=3)
                assert 0.09 <= time.monotonic() - fStarted < 6
                assert dictReply["sStatus"] == "stalled"
                assert not dictReply["bReady"]
                assert not connectionHeld.eventFinished.is_set()
            finally:
                connectionHeld.eventRelease.set()
                assert connectionHeld.eventFinished.wait(3)
        connectionReady = _MockDockerConnection((0, _fsMarkerPayload('{"sStatus":"ok"}')))
        dictNext = systemRoutes._fdictProbeContainerReadiness(connectionReady, "fixture")
        assert dictNext["bReady"] and dictNext["sStatus"] == "ok"
        assert dictReply["sStatus"] == "stalled"


@pytest.mark.falsification
def testReadinessUsesCompletionTimeWhenTheCallerResumesLate(monkeypatch):
    """Kills: accepting an overdue marker when the caller resumes late."""
    fNow = 0.0

    class _DelayedCaller(ThreadPoolExecutor):
        def submit(self, *args, **kwargs):
            nonlocal fNow
            futureRead = super().submit(*args, **kwargs)
            wait([futureRead], timeout=3)
            assert futureRead.done()
            fNow = 8.0
            return futureRead

    class _Marker:
        def ftResultExecuteCommand(self, sContainerId, sCommand):
            nonlocal fNow
            fNow = fFinished
            if bRaise:
                raise RuntimeError("marker failure")
            return 0, _fsMarkerPayload('{"sStatus":"ok"}')

    monkeypatch.setattr(systemRoutes, "monotonic", lambda: fNow)
    monkeypatch.setattr(
        systemRoutes.concurrent.futures, "ThreadPoolExecutor", _DelayedCaller,
    )
    for fFinished, bRaise, sExpected in (
        (4.0, False, "ok"), (4.0, True, "error"),
        (6.0, False, "stalled"), (6.0, True, "stalled"),
    ):
        fNow = 0.0
        dictReport = systemRoutes._fdictProbeContainerReadiness(_Marker(), "fixture")
        assert dictReport["sStatus"] == sExpected


def test_probe_docker_exception_returns_error():
    """A docker exec failure surfaces as an error status, not a hang."""

    class _BoomConnection:
        def ftResultExecuteCommand(self, sContainerId, sCommand):
            raise RuntimeError("daemon unreachable")

    dictResult = systemRoutes._fdictProbeContainerReadiness(
        _BoomConnection(), "abc",
    )
    assert dictResult["bReady"] is False
    assert dictResult["sStatus"] == "error"
    assert "daemon unreachable" in dictResult["sReason"]
