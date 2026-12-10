"""Tests for build-error classification (F-B-08, F-B-11) and stderr capture."""

import subprocess
import sys

from unittest.mock import patch

import pytest

from vaibify.cli.commandBuild import _T_FAILURE_FACT_KEYS, _fnHandleBuildError
from vaibify.docker.dockerErrorDiagnosis import (
    fdictDescribeBuildOutcome, fdictDiagnoseBuildFailure,
)
from vaibify.docker.imageBuilder import (
    _fnRunDockerBuildCapturing,
    fsRedactBuildOutputCredentials,
)


# -------------------------------------------------------------------
# Every case the CLI's own pattern table knew, through the ONE
# classifier the dashboard and `vaibify build` now share. The table was
# deleted (2026-12-09) only once each of these landed in a branch.
# -------------------------------------------------------------------

@pytest.mark.parametrize("sStderr, sBranch", [
    ("ERROR: failed to solve: ubuntu:24.04: failed to authorize: "
     "toomanyrequests: You have reached your pull rate limit. You may "
     "increase the limit by authenticating ...", "registry-rate-limit"),
    ("Error response from daemon: pull rate limit exceeded",
     "registry-rate-limit"),
    ("ERROR: failed to solve: ubuntu:99.99: manifest unknown: manifest "
     "unknown", "base-image-unavailable"),
    ("docker: not found: manifest for fake/image:tag",
     "base-image-unavailable"),
    ("curl: (35) error:0A00010B:SSL routines::wrong version number",
     "network"),
    ("Python error: ssl.SSLEOFError: EOF occurred in violation", "network"),
    ("  - Download failed (likely a TLS or network failure between",
     "network"),
    ("      gcc: error: unrecognized command-line option '-Wfoo'\n"
     "      error: command '/usr/bin/gcc' failed with exit code 1\n",
     "python-package-build"),
    ("ERROR: Failed building wheel for h5py\n"
     "ERROR: Could not build wheels for h5py", "python-package-build"),
    ("error: invalid command 'bdist_wheel'", "python-package-build"),
    ("process was Killed signal 9", "out-of-memory"),
    ("ssl: warning ... toomanyrequests for image", "registry-rate-limit"),
])
def testTheSharedClassifierKnowsEveryCaseTheCliTableKnew(sStderr, sBranch):
    dictDiagnosis = fdictDiagnoseBuildFailure(sStderr, "proj", {})
    assert (dictDiagnosis or {}).get("sBranch") == sBranch


def testAKilledBuildIsNamedFromTheErrorAlone():
    """The exit status a killed docker client reports, with no tail."""
    dictDiagnosis = fdictDiagnoseBuildFailure(
        "", "proj", {}, sRawError="Docker command failed (exit 137): ...")
    assert dictDiagnosis["sBranch"] == "out-of-memory"


def testNothingRecognisedIsUnrecognised():
    assert fdictDiagnoseBuildFailure("nothing matches here", "proj", {}) is None
    assert fdictDiagnoseBuildFailure("", "proj", {}) is None


@pytest.mark.parametrize("sStderr, sExpected", [
    ("ERROR: toomanyrequests: You have reached your pull rate limit",
     "docker login"),
    ("      error: command '/usr/bin/gcc' failed with exit code 1\n",
     "--prefer-binary"),
])
def testTheDetailsKeepTheRemedyTheTableGave(sStderr, sExpected):
    dictOutcome = fdictDescribeBuildOutcome(
        "proj", RuntimeError("Docker command failed (exit 1)"), sStderr,
        dict.fromkeys(_T_FAILURE_FACT_KEYS), "", "")
    assert sExpected in dictOutcome["sDetails"]


# -------------------------------------------------------------------
# _fnHandleBuildError -- prints the shared outcome
# -------------------------------------------------------------------

@pytest.fixture
def fnUnmeasuredFacts(monkeypatch):
    from vaibify.cli import commandBuild
    monkeypatch.setattr(
        commandBuild, "fdictMeasureBuildFailureFacts",
        lambda sName: dict.fromkeys(_T_FAILURE_FACT_KEYS))


def test_fnHandleBuildError_prints_the_rate_limit_outcome(
    capsys, fnUnmeasuredFacts,
):
    error = RuntimeError("Docker command failed (exit 1): docker build ...")
    error.sStderrTail = (
        "ERROR: toomanyrequests: You have reached your pull rate limit"
    )
    with pytest.raises(SystemExit):
        _fnHandleBuildError(error)
    sCaptured = capsys.readouterr().err
    assert "Docker Hub has limited how many images" in sCaptured
    assert "Docker build failed" not in sCaptured


def test_fnHandleBuildError_without_a_tail_still_explains(
    capsys, fnUnmeasuredFacts,
):
    error = RuntimeError("Docker command failed (exit 1): docker build ...")
    assert not hasattr(error, "sStderrTail")
    with pytest.raises(SystemExit):
        _fnHandleBuildError(error)
    sCaptured = capsys.readouterr().err
    assert "stopped for a reason vaibify doesn't recognize" in sCaptured
    assert "Details:" in sCaptured


# -------------------------------------------------------------------
# _fnRunDockerBuildCapturing -- streams + captures stderr
# -------------------------------------------------------------------

def test_fnRunDockerBuildCapturing_success_returns_none(capsys):
    saCommand = [sys.executable, "-c", "import sys; sys.stderr.write('ok\\n')"]
    assert _fnRunDockerBuildCapturing(saCommand) is None
    sCaptured = capsys.readouterr().err
    assert "ok" in sCaptured


def test_fnRunDockerBuildCapturing_failure_attaches_stderr_tail(capsys):
    sScript = (
        "import sys\n"
        "for i in range(70):\n"
        "    sys.stderr.write(f'line{i}\\n')\n"
        "sys.exit(1)\n"
    )
    saCommand = [sys.executable, "-c", sScript]
    with pytest.raises(RuntimeError) as excInfo:
        _fnRunDockerBuildCapturing(saCommand)
    sStderrTail = getattr(excInfo.value, "sStderrTail", "")
    assert "line69" in sStderrTail
    # Tail capped at 50 lines: earliest lines should NOT be in tail.
    assert "line0\n" not in sStderrTail
    sCapturedStream = capsys.readouterr().err
    # Streaming preserves the full stream regardless of capture cap.
    assert "line0" in sCapturedStream
    assert "line69" in sCapturedStream


def test_fnRunDockerBuildCapturing_classifies_rate_limit_via_handler(capsys):
    # End-to-end: a captured rate-limit message reaches the handler.
    sScript = (
        "import sys\n"
        "sys.stderr.write('toomanyrequests: pull rate limit hit\\n')\n"
        "sys.exit(1)\n"
    )
    saCommand = [sys.executable, "-c", sScript]
    from vaibify.cli import commandBuild
    with patch.object(
        commandBuild, "fdictMeasureBuildFailureFacts",
        lambda sName: dict.fromkeys(_T_FAILURE_FACT_KEYS),
    ):
        try:
            _fnRunDockerBuildCapturing(saCommand)
        except RuntimeError as error:
            with pytest.raises(SystemExit):
                _fnHandleBuildError(error)
    sCaptured = capsys.readouterr().err
    assert "Docker Hub has limited how many images" in sCaptured


# -------------------------------------------------------------------
# fsRedactBuildOutputCredentials -- credential redaction in stderr tail
# -------------------------------------------------------------------

def test_fsRedactBuildOutputCredentials_strips_https_userinfo():
    sInput = "fatal: 'https://x-access-token:abc123@github.com/foo.git/' not found"
    sRedacted = fsRedactBuildOutputCredentials(sInput)
    assert "abc123" not in sRedacted
    assert "https://REDACTED@github.com" in sRedacted


def test_fsRedactBuildOutputCredentials_strips_http_userpass():
    sInput = "tried http://user:pw@registry.example.com/v2/"
    sRedacted = fsRedactBuildOutputCredentials(sInput)
    assert "user:pw" not in sRedacted
    assert "http://REDACTED@registry.example.com" in sRedacted


def test_fsRedactBuildOutputCredentials_preserves_clean_urls():
    sInput = "pulling https://github.com/foo/bar"
    assert fsRedactBuildOutputCredentials(sInput) == sInput


def test_fsRedactBuildOutputCredentials_preserves_ssh_style():
    # git@host:repo is SSH; no credentials, should not match.
    sInput = "Permission denied: git@github.com:foo/bar.git"
    assert fsRedactBuildOutputCredentials(sInput) == sInput


def test_ferrorBuildFailed_attaches_redacted_tail():
    sScript = (
        "import sys\n"
        "sys.stderr.write("
        "'fatal: https://x-access-token:LEAKED@github.com/x.git: not found\\n')\n"
        "sys.exit(1)\n"
    )
    saCommand = [sys.executable, "-c", sScript]
    with pytest.raises(RuntimeError) as excInfo:
        _fnRunDockerBuildCapturing(saCommand)
    sStderrTail = getattr(excInfo.value, "sStderrTail", "")
    assert "LEAKED" not in sStderrTail
    assert "REDACTED" in sStderrTail

