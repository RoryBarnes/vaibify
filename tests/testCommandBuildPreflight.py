"""Tests for vaibify build pre-flight checks (F-B-09, F-B-12, F-B-13, F-E-01)."""

import json
import subprocess

import pytest

from types import SimpleNamespace
from unittest.mock import patch

from tests.dockerRuntimeStub import fnPinDockerRuntime
from vaibify.docker.dockerContext import (
    S_RUNTIME_COLIMA, S_RUNTIME_DOCKER_DESKTOP,
    S_RUNTIME_LINUX_ROOTFUL,
)

from click.testing import CliRunner

from vaibify.cli.commandBuild import (
    _fiDockerDfBytes,
    _fiParseHumanSize,
    _fiSumDfSizeBytes,
    _flistArchMismatchResults,
    _fnHandleBuildError,
    _flistPreflightArch,
    _flistPreflightDisk,
    _flistPreflightMemory,
    _fsNormalizeArch,
    flistRunBuildPreflight,
    fsDockerVmArch,
    fsHostArch,
)
from vaibify.cli.preflightChecks import fpreflightDaemon as _fpreflightDaemon


# -------------------------------------------------------------------
# Helpers
# -------------------------------------------------------------------

def _configWithGpu(bGpu):
    """Return a stub config whose features.bGpu equals bGpu."""
    return SimpleNamespace(
        sProjectName="testproj",
        features=SimpleNamespace(bGpu=bGpu),
    )


def _resultProcess(iReturnCode=0, sStdout="", sStderr=""):
    """Build a stub subprocess.run return value."""
    return SimpleNamespace(
        returncode=iReturnCode, stdout=sStdout, stderr=sStderr,
    )


# -------------------------------------------------------------------
# F-E-01 — Colima-aware daemon error message
# -------------------------------------------------------------------

_S_DAEMON_UNREACHABLE_STDERR = (
    "Cannot connect to the Docker daemon at unix:///var/run/docker.sock"
)


@patch(
    "vaibify.cli.preflightChecks._ftDockerInfoProbe",
    return_value=(1, _S_DAEMON_UNREACHABLE_STDERR),
)
def test_fpreflightDaemon_unreachable_colima_says_colima_start(mockProbe):
    """The remediation comes from the RUNTIME, so the test pins one."""
    with fnPinDockerRuntime(S_RUNTIME_COLIMA, "default"):
        resultPreflight = _fpreflightDaemon()
    assert resultPreflight.sLevel == "fail"
    assert resultPreflight.sCommand == "colima start"
    assert "colima" in resultPreflight.sRemediation.lower()


@patch("vaibify.cli.preflightChecks.sys.platform", "darwin")
@patch(
    "vaibify.cli.preflightChecks._ftDockerInfoProbe",
    return_value=(1, _S_DAEMON_UNREACHABLE_STDERR),
)
def test_fpreflightDaemon_unreachable_no_colima_says_docker_desktop(
    mockProbe,
):
    """Non-Colima failure on macOS points the user at Docker Desktop."""
    with fnPinDockerRuntime(S_RUNTIME_DOCKER_DESKTOP):
        resultPreflight = _fpreflightDaemon()
    assert resultPreflight.sLevel == "fail"
    assert "Docker Desktop" in resultPreflight.sRemediation
    assert "colima" not in resultPreflight.sCommand.lower()


@patch("vaibify.cli.preflightChecks.sys.platform", "linux")
@patch(
    "vaibify.cli.preflightChecks._ftDockerInfoProbe",
    return_value=(1, _S_DAEMON_UNREACHABLE_STDERR),
)
def test_fpreflightDaemon_unreachable_linux_says_systemctl(mockProbe):
    """A rootful Linux daemon points the user at the system unit."""
    with fnPinDockerRuntime(S_RUNTIME_LINUX_ROOTFUL):
        resultPreflight = _fpreflightDaemon()
    assert resultPreflight.sLevel == "fail"
    assert resultPreflight.sCommand == "sudo systemctl start docker"


@patch(
    "vaibify.cli.preflightChecks._ftDockerInfoProbe",
    return_value=(0, ""),
)
def test_fpreflightDaemon_reachable_returns_ok(mockProbe):
    resultPreflight = _fpreflightDaemon()
    assert resultPreflight.sLevel == "ok"


# -------------------------------------------------------------------
# F-E-03 — Colima socket permission denied
# -------------------------------------------------------------------

@patch(
    "vaibify.cli.preflightChecks._ftDockerInfoProbe",
    return_value=(
        1,
        "Got permission denied while trying to connect to the "
        "Docker daemon socket at unix:///var/run/docker.sock",
    ),
)
def test_fpreflightDaemon_socket_permission_denied(mockProbe):
    """A permission-denied stderr maps to a socket-permission message."""
    resultPreflight = _fpreflightDaemon()
    assert resultPreflight.sLevel == "fail"
    assert "permission denied" in resultPreflight.sMessage.lower()
    assert "unset DOCKER_HOST" in resultPreflight.sRemediation
    assert "usermod" in resultPreflight.sRemediation


@patch(
    "vaibify.cli.preflightChecks._ftDockerInfoProbe",
    return_value=(1, "Cannot connect to the Docker daemon"),
)
def test_fpreflightDaemon_unreachable_falls_through_when_no_perm(mockProbe):
    """Without a permission stderr, the daemon-unreachable branch wins."""
    with fnPinDockerRuntime(S_RUNTIME_COLIMA, "default"):
        resultPreflight = _fpreflightDaemon()
    assert resultPreflight.sLevel == "fail"
    assert resultPreflight.sCommand == "colima start"


# -------------------------------------------------------------------
# F-B-09 — Apple Silicon arch checks
# -------------------------------------------------------------------

def test_fsNormalizeArch_handles_known_aliases():
    assert _fsNormalizeArch("aarch64") == "arm64"
    assert _fsNormalizeArch("arm64") == "arm64"
    assert _fsNormalizeArch("x86_64") == "amd64"
    assert _fsNormalizeArch("AMD64") == "amd64"
    assert _fsNormalizeArch("") == ""
    assert _fsNormalizeArch("riscv") == ""


@patch("vaibify.cli.commandBuild.fbInterpreterRunsTranslated",
       return_value=False)
@patch("vaibify.cli.commandBuild.platform.machine", return_value="arm64")
def test_fsHostArch_arm64_mac(mockMachine, mockTranslated):
    assert fsHostArch() == "arm64"


@pytest.mark.falsification
@patch("vaibify.cli.commandBuild.fbInterpreterRunsTranslated",
       return_value=True)
@patch("vaibify.cli.commandBuild.platform.machine", return_value="x86_64")
def test_fsHostArch_reads_through_rosetta(mockMachine, mockTranslated):
    """An x86_64 interpreter under Rosetta runs on an arm64 machine.

    platform.machine() names the interpreter's build, and the arch
    preflight compared that against the daemon and stayed silent about
    an emulated build on exactly the machine it exists for.

    Kills: reading platform.machine() alone, which answers x86_64 for
    a translated interpreter and reports the machine as amd64.
    """
    assert fsHostArch() == "arm64"


@patch("vaibify.cli.commandBuild.fbInterpreterRunsTranslated",
       return_value=False)
@patch("vaibify.cli.commandBuild.platform.machine", return_value="x86_64")
def test_fsHostArch_native_intel_stays_amd64(mockMachine, mockTranslated):
    assert fsHostArch() == "amd64"


@patch("subprocess.run")
def test_fsDockerVmArch_returns_normalized(mockRun):
    mockRun.return_value = _resultProcess(
        iReturnCode=0, sStdout="x86_64\n",
    )
    assert fsDockerVmArch() == "amd64"


@patch("subprocess.run", side_effect=FileNotFoundError)
def test_fsDockerVmArch_returns_empty_when_docker_missing(mockRun):
    assert fsDockerVmArch() == ""


@patch("subprocess.run",
       side_effect=subprocess.TimeoutExpired("docker", 10))
def test_fsDockerVmArch_returns_empty_on_timeout(mockRun):
    assert fsDockerVmArch() == ""


@patch("subprocess.run")
def test_fsDockerVmArch_returns_empty_on_nonzero(mockRun):
    mockRun.return_value = _resultProcess(iReturnCode=1)
    assert fsDockerVmArch() == ""


@patch("vaibify.docker.dockerContext.fbColimaActive", return_value=True)
@patch("vaibify.cli.commandBuild.fsDockerVmArch", return_value="amd64")
@patch("vaibify.cli.commandBuild.fsHostArch", return_value="arm64")
def test_flistPreflightArch_warns_on_arm_host_amd_vm(
    mockHost, mockVm, mockColima,
):
    listResults = _flistPreflightArch(_configWithGpu(False))
    assert len(listResults) == 1
    assert listResults[0].sLevel == "warn"
    assert "QEMU emulation" in listResults[0].sMessage


@patch("vaibify.docker.dockerContext.fbColimaActive", return_value=True)
@patch("vaibify.cli.commandBuild.fsDockerVmArch", return_value="amd64")
@patch("vaibify.cli.commandBuild.fsHostArch", return_value="arm64")
def test_flistPreflightArch_fails_when_gpu_on_arm_host(
    mockHost, mockVm, mockColima,
):
    listResults = _flistPreflightArch(_configWithGpu(True))
    assert len(listResults) == 1
    assert listResults[0].sLevel == "fail"
    assert "amd64-only" in listResults[0].sMessage


@patch("vaibify.cli.commandBuild.fsDockerVmArch", return_value="arm64")
@patch("vaibify.cli.commandBuild.fsHostArch", return_value="arm64")
def test_flistPreflightArch_no_result_when_arches_match(mockHost, mockVm):
    assert _flistPreflightArch(_configWithGpu(False)) == []


@patch("vaibify.cli.commandBuild.fsDockerVmArch", return_value="amd64")
@patch("vaibify.cli.commandBuild.fsHostArch", return_value="amd64")
def test_flistPreflightArch_no_result_intel_amd_match(mockHost, mockVm):
    assert _flistPreflightArch(_configWithGpu(False)) == []


@patch("vaibify.cli.commandBuild.fsDockerVmArch", return_value="")
@patch("vaibify.cli.commandBuild.fsHostArch", return_value="arm64")
def test_flistPreflightArch_skipped_when_vm_unknown(mockHost, mockVm):
    assert _flistPreflightArch(_configWithGpu(False)) == []


@patch("vaibify.docker.dockerContext.fbColimaActive", return_value=False)
def test_flistArchMismatchResults_non_colima_remediation(mockColima):
    listResults = _flistArchMismatchResults(
        _configWithGpu(False), "arm64", "amd64",
    )
    assert "aarch64" in listResults[0].sRemediation


# -------------------------------------------------------------------
# F-B-12 — Disk pre-flight
# -------------------------------------------------------------------

def test_fiParseHumanSize_handles_units():
    assert _fiParseHumanSize("0B") == 0
    assert _fiParseHumanSize("100B") == 100
    assert _fiParseHumanSize("1.5GB") == int(1.5 * 1000 ** 3)
    assert _fiParseHumanSize("2GiB") == 2 * 1024 ** 3
    assert _fiParseHumanSize("1024") == 1024
    assert _fiParseHumanSize("") == 0
    assert _fiParseHumanSize("notanumber") == -1


def test_fiSumDfSizeBytes_sums_rows():
    sJson = "\n".join([
        json.dumps({"Type": "Images", "Size": "10GB"}),
        json.dumps({"Type": "Containers", "Size": "5GB"}),
    ])
    iBytes = _fiSumDfSizeBytes(sJson)
    assert iBytes == 15 * 1000 ** 3


def test_fiSumDfSizeBytes_returns_negative_on_bad_json():
    assert _fiSumDfSizeBytes("not-json\n") == -1


def test_fiSumDfSizeBytes_returns_negative_when_empty():
    assert _fiSumDfSizeBytes("") == -1


def test_fiSumDfSizeBytes_returns_negative_on_bad_size():
    sJson = json.dumps({"Type": "Images", "Size": "junk"})
    assert _fiSumDfSizeBytes(sJson) == -1


@patch("subprocess.run")
def test_fiDockerDfBytes_happy_path(mockRun):
    sJson = "\n".join([
        json.dumps({"Type": "Images", "Size": "1GB"}),
        json.dumps({"Type": "Containers", "Size": "500MB"}),
    ])
    mockRun.return_value = _resultProcess(iReturnCode=0, sStdout=sJson)
    iBytes = _fiDockerDfBytes()
    assert iBytes == 1 * 1000 ** 3 + 500 * 1000 ** 2


@patch("subprocess.run", side_effect=FileNotFoundError)
def test_fiDockerDfBytes_returns_negative_when_docker_missing(mockRun):
    assert _fiDockerDfBytes() == -1


@patch("subprocess.run",
       side_effect=subprocess.TimeoutExpired("docker", 10))
def test_fiDockerDfBytes_returns_negative_on_timeout(mockRun):
    assert _fiDockerDfBytes() == -1


@patch("subprocess.run")
def test_fiDockerDfBytes_returns_negative_on_nonzero(mockRun):
    mockRun.return_value = _resultProcess(iReturnCode=2)
    assert _fiDockerDfBytes() == -1


@patch("vaibify.cli.commandBuild._fiDockerDfBytes", return_value=-1)
def test_flistPreflightDisk_reports_not_checked_when_unparseable(mockBytes):
    """An unreadable `docker system df` is UNASSESSED, never ok."""
    listResults = _flistPreflightDisk()
    assert len(listResults) == 1
    assert listResults[0].sLevel == "not-checked"


@patch("vaibify.cli.commandBuild._fiDockerDfBytes",
       return_value=5 * (2 ** 30))
def test_flistPreflightDisk_no_warning_when_below_threshold(mockBytes):
    assert _flistPreflightDisk() == []


@patch("vaibify.cli.commandBuild._fiDockerDfBytes",
       return_value=80 * (2 ** 30))
def test_flistPreflightDisk_warns_when_threshold_exceeded(mockBytes):
    listResults = _flistPreflightDisk()
    assert len(listResults) == 1
    assert listResults[0].sLevel == "warn"
    assert listResults[0].sCommand == "docker builder prune"


@patch("vaibify.cli.commandBuild._fiDockerDfBytes",
       return_value=80 * (2 ** 30))
def test_the_storage_check_never_advises_a_prune_that_deletes_images(
    mockBytes,
):
    """`docker system prune -a` can delete the image an envelope pins.

    On a laptop where the project container is merely stopped, the
    project's only local copy of its image has no running container,
    so `-a` removes exactly the bytes a Level 3 attestation is about.
    """
    listResults = _flistPreflightDisk()
    assert "prune -a" not in listResults[0].sCommand
    assert "Do NOT run `docker system prune -a`" in (
        listResults[0].sRemediation
    )


@patch("vaibify.cli.commandBuild._fiDockerDfBytes",
       return_value=80 * (2 ** 30))
def test_the_storage_check_does_not_claim_to_measure_headroom(mockBytes):
    """`docker system df` reports usage; the message must not overclaim."""
    listResults = _flistPreflightDisk()
    assert "run out of space" not in listResults[0].sMessage
    assert "USING" in listResults[0].sMessage


# -------------------------------------------------------------------
# F-B-13 — Memory pre-flight
# -------------------------------------------------------------------

@patch("subprocess.run")
def test_flistPreflightMemory_warns_below_4gb(mockRun):
    mockRun.return_value = _resultProcess(
        iReturnCode=0, sStdout=str(2 * (2 ** 30)),
    )
    listResults = _flistPreflightMemory()
    assert len(listResults) == 1
    assert listResults[0].sLevel == "warn"
    assert "OOM" in listResults[0].sMessage


@patch("subprocess.run")
def test_flistPreflightMemory_silent_above_4gb(mockRun):
    mockRun.return_value = _resultProcess(
        iReturnCode=0, sStdout=str(8 * (2 ** 30)),
    )
    assert _flistPreflightMemory() == []


@patch("subprocess.run", side_effect=FileNotFoundError)
def test_flistPreflightMemory_not_checked_when_docker_missing(mockRun):
    listResults = _flistPreflightMemory()
    assert [r.sLevel for r in listResults] == ["not-checked"]


@patch("subprocess.run")
def test_flistPreflightMemory_not_checked_on_garbage_output(mockRun):
    mockRun.return_value = _resultProcess(
        iReturnCode=0, sStdout="not-an-int",
    )
    listResults = _flistPreflightMemory()
    assert [r.sLevel for r in listResults] == ["not-checked"]


@patch("subprocess.run")
def test_flistPreflightMemory_not_checked_on_nonzero_returncode(mockRun):
    mockRun.return_value = _resultProcess(iReturnCode=1)
    listResults = _flistPreflightMemory()
    assert [r.sLevel for r in listResults] == ["not-checked"]


# -------------------------------------------------------------------
# Build error hint (exit 137 -> OOM)
# -------------------------------------------------------------------

def test_fnHandleBuildError_names_an_out_of_memory_kill(capsys, monkeypatch):
    """The exit status the kernel gives a killed step names the cause.

    The CLI's own pattern table answered this before the dashboard's
    classifier knew it; the classifier now does, and both print it.
    """
    from vaibify.cli import commandBuild
    monkeypatch.setattr(
        commandBuild, "fdictMeasureBuildFailureFacts",
        lambda sProjectName: dict.fromkeys(commandBuild._T_FAILURE_FACT_KEYS))
    error = RuntimeError(
        "Docker command failed (exit 137): docker build ..."
    )
    try:
        _fnHandleBuildError(error)
    except SystemExit:
        pass
    sCaptured = capsys.readouterr().err
    assert "ran out of memory" in sCaptured
    assert "exit 137" in sCaptured


# -------------------------------------------------------------------
# Aggregator + CLI integration
# -------------------------------------------------------------------

@patch("vaibify.cli.commandBuild._flistPreflightMemory", return_value=[])
@patch("vaibify.cli.commandBuild._flistPreflightDisk", return_value=[])
@patch("vaibify.cli.commandBuild._flistPreflightArch", return_value=[])
@patch(
    "vaibify.cli.preflightChecks._ftDockerInfoProbe",
    return_value=(1, _S_DAEMON_UNREACHABLE_STDERR),
)
@patch(
    "vaibify.docker.dockerContext.fsActiveDockerContext",
    return_value="desktop-linux",
)
def test_flistRunBuildPreflight_short_circuits_on_daemon_fail(
    mockContext, mockProbe, mockArch, mockDisk, mockMem,
):
    listResults = flistRunBuildPreflight(_configWithGpu(False))
    assert len(listResults) == 1
    assert listResults[0].sLevel == "fail"
    mockArch.assert_not_called()
    mockDisk.assert_not_called()
    mockMem.assert_not_called()


@patch("vaibify.cli.commandBuild._flistPreflightMemory", return_value=[])
@patch("vaibify.cli.commandBuild._flistPreflightDisk", return_value=[])
@patch("vaibify.cli.commandBuild._flistPreflightArch", return_value=[])
@patch(
    "vaibify.cli.preflightChecks._ftDockerInfoProbe",
    return_value=(0, ""),
)
def test_flistRunBuildPreflight_runs_all_when_daemon_ok(
    mockProbe, mockArch, mockDisk, mockMem,
):
    listResults = flistRunBuildPreflight(_configWithGpu(False))
    assert listResults[0].sLevel == "ok"
    mockArch.assert_called_once()
    mockDisk.assert_called_once()
    mockMem.assert_called_once()


@patch("vaibify.cli.commandBuild.fnBuildFromConfig")
# `new=` rather than a plain patch: supplying the replacement
# explicitly stops mock injecting an extra positional argument,
# so the build command's second resolver is stubbed without
# rewriting the signature of every test below.
@patch("vaibify.cli.commandBuild.fsResolveProjectConfigPath",
       new=lambda sProjectName=None: "/projects/thisProject/vaibify.yml")
@patch("vaibify.cli.commandBuild.fconfigResolveProject")
@patch("vaibify.cli.commandBuild.fsDockerDir", return_value="/docker")
@patch("vaibify.cli.commandBuild._flistPreflightMemory", return_value=[])
@patch("vaibify.cli.commandBuild._flistPreflightDisk", return_value=[])
@patch("vaibify.cli.commandBuild.fsDockerVmArch", return_value="amd64")
@patch("vaibify.cli.commandBuild.fsHostArch", return_value="arm64")
@patch("vaibify.docker.dockerContext.fbColimaActive", return_value=True)
@patch(
    "vaibify.cli.preflightChecks._ftDockerInfoProbe",
    return_value=(0, ""),
)
def test_build_warns_but_proceeds_on_arch_mismatch(
    mockProbe, mockColima, mockHost, mockVm, mockDisk,
    mockMem, mockDir, mockConfig, mockBuild,
):
    from vaibify.cli.commandBuild import fnBuildCommand
    mockConfig.return_value = SimpleNamespace(
        sProjectName="testproj",
        features=SimpleNamespace(bGpu=False),
    )
    runner = CliRunner()
    result = runner.invoke(fnBuildCommand)
    assert result.exit_code == 0
    assert "QEMU" in result.output
    mockBuild.assert_called_once()


@patch("vaibify.cli.commandBuild.fnBuildFromConfig")
# `new=` rather than a plain patch: supplying the replacement
# explicitly stops mock injecting an extra positional argument,
# so the build command's second resolver is stubbed without
# rewriting the signature of every test below.
@patch("vaibify.cli.commandBuild.fsResolveProjectConfigPath",
       new=lambda sProjectName=None: "/projects/thisProject/vaibify.yml")
@patch("vaibify.cli.commandBuild.fconfigResolveProject")
@patch("vaibify.cli.commandBuild.fsDockerDir", return_value="/docker")
@patch("vaibify.cli.commandBuild._flistPreflightMemory", return_value=[])
@patch("vaibify.cli.commandBuild._flistPreflightDisk", return_value=[])
@patch("vaibify.cli.commandBuild.fsDockerVmArch", return_value="amd64")
@patch("vaibify.cli.commandBuild.fsHostArch", return_value="arm64")
@patch("vaibify.docker.dockerContext.fbColimaActive", return_value=True)
@patch(
    "vaibify.cli.preflightChecks._ftDockerInfoProbe",
    return_value=(0, ""),
)
def test_build_aborts_on_arm_host_with_gpu(
    mockProbe, mockColima, mockHost, mockVm, mockDisk,
    mockMem, mockDir, mockConfig, mockBuild,
):
    from vaibify.cli.commandBuild import fnBuildCommand
    mockConfig.return_value = SimpleNamespace(
        sProjectName="testproj",
        features=SimpleNamespace(bGpu=True),
    )
    runner = CliRunner()
    result = runner.invoke(fnBuildCommand)
    assert result.exit_code != 0
    assert "amd64-only" in result.output
    mockBuild.assert_not_called()


@patch("vaibify.cli.commandBuild._flistPreflightMemory", return_value=[])
@patch("vaibify.cli.commandBuild._flistPreflightDisk", return_value=[])
@patch("vaibify.cli.commandBuild._flistPreflightArch", return_value=[])
@patch(
    "vaibify.cli.preflightChecks._ftDockerInfoProbe",
    return_value=(0, ""),
)
def test_flistRunBuildPreflight_carries_the_package_name_verdict(
    mockProbe, mockArch, mockDisk, mockMem,
):
    """A name pypi.org does not know fails the CLI build's preflight,
    so `vaibify build` stops before the daemon is asked for anything."""
    from vaibify.cli import pythonPackagePreflight
    config = SimpleNamespace(
        features=SimpleNamespace(bGpu=False),
        listPythonPackages=["numpy", "matplolib"], sPipInstallFlags="",
    )
    with patch.object(
        pythonPackagePreflight, "fbNameExistsOnIndex",
        lambda sName: sName == "numpy",
    ):
        listResults = flistRunBuildPreflight(config)
    listNames = [
        preflightResult.sName for preflightResult in listResults
        if preflightResult.sLevel == "fail"
    ]
    assert listNames == [pythonPackagePreflight.S_PREFLIGHT_NAME]


@patch("vaibify.cli.commandBuild._flistPreflightMemory", return_value=[])
@patch("vaibify.cli.commandBuild._flistPreflightDisk", return_value=[])
@patch("vaibify.cli.commandBuild._flistPreflightArch", return_value=[])
@patch(
    "vaibify.cli.preflightChecks._ftDockerInfoProbe",
    return_value=(0, ""),
)
def test_flistRunBuildPreflight_carries_the_base_image_verdict(
    mockProbe, mockArch, mockDisk, mockMem,
):
    """Kills: dropping the base-image check from the CLI's table, so
    `vaibify build` on another Ubuntu release stops at the pinned apt
    step after the base image has been fetched."""
    from vaibify.cli import baseImagePreflight
    config = SimpleNamespace(
        features=SimpleNamespace(bGpu=False), sBaseImage="ubuntu:22.04",
    )
    listResults = flistRunBuildPreflight(config)
    listNames = [
        preflightResult.sName for preflightResult in listResults
        if preflightResult.sLevel == "fail"
    ]
    assert listNames == [baseImagePreflight.S_PREFLIGHT_NAME]


@patch("vaibify.cli.commandBuild._flistPreflightMemory", return_value=[])
@patch("vaibify.cli.commandBuild._flistPreflightDisk", return_value=[])
@patch("vaibify.cli.commandBuild._flistPreflightArch", return_value=[])
@patch(
    "vaibify.cli.preflightChecks._ftDockerInfoProbe",
    return_value=(0, ""),
)
def test_flistRunBuildPreflight_carries_the_free_disk_verdict(
    mockProbe, mockArch, mockDisk, mockMem,
):
    from vaibify.cli import daemonDiskPreflight
    with patch.object(daemonDiskPreflight, "fiDaemonFreeDiskBytes", lambda: 0):
        listResults = flistRunBuildPreflight(_configWithGpu(False))
    assert [
        preflightResult.sName for preflightResult in listResults
        if preflightResult.sLevel == "fail"
    ] == [daemonDiskPreflight.S_PREFLIGHT_NAME]


@patch("vaibify.cli.commandBuild._flistPreflightMemory", return_value=[])
@patch("vaibify.cli.commandBuild._flistPreflightDisk", return_value=[])
@patch("vaibify.cli.commandBuild._flistPreflightArch", return_value=[])
@patch(
    "vaibify.cli.preflightChecks._ftDockerInfoProbe",
    return_value=(0, ""),
)
def test_flistRunBuildPreflight_carries_the_branch_verdict(
    mockProbe, mockArch, mockDisk, mockMem,
):
    from vaibify.cli import repositoryPreflight
    config = SimpleNamespace(
        features=SimpleNamespace(bGpu=False),
        listRepositories=[{"name": "hextor", "url": "https://h/x",
                           "branch": "main"}],
    )
    with patch.object(
        repositoryPreflight, "fdictProbeRepositoryBranch",
        lambda sUrl, sBranch, *aArgs, **kwargs: {
            "bBranchExists": False, "sDefaultBranch": "master",
        },
    ):
        listResults = flistRunBuildPreflight(config)
    assert [
        preflightResult.sName for preflightResult in listResults
        if preflightResult.sLevel == "fail"
    ] == [repositoryPreflight.S_PREFLIGHT_NAME]
