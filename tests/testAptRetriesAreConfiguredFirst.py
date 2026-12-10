"""apt retries every fetch ten times, configured before the first fetch.

On 2026-12-09 snapshot.ubuntu.com answered 503 for two packages and
served them again minutes later; apt's default of three retries ran out
in between and the rebuild stopped. The base Dockerfile now writes
``Acquire::Retries "10"`` into apt's configuration before its first
fetch, and the image keeps it, so every later apt step -- the pinned
toolchain, each overlay, an ``apt-get`` in a running container --
retries the same way. A command-line ``-o Acquire::Retries`` would
override the file, so none may remain.

The structural tests read the Dockerfile text. The live leg runs the
Dockerfile's own line inside the image the Dockerfile pins and asks
``apt-config dump`` whether the value is in effect, which a text check
cannot say.
"""

import re
import subprocess

import pytest

from tests.testDockerfileNetworkRetries import DOCKER_DIR, fsReadDockerfile


S_RETRIES_FILE = "/etc/apt/apt.conf.d/80vaibify-retries"
_RE_APT_INVOCATION = re.compile(r"(?<![\w/-])apt-get\s")


def _flistCodeLines(sSource):
    """Return the Dockerfile's lines with comment lines removed."""
    return [
        sLine for sLine in sSource.splitlines()
        if not sLine.lstrip().startswith("#")
    ]


def _fsRetriesLine(sSource):
    """Return the one code line that writes the retries file."""
    listMatches = [
        sLine for sLine in _flistCodeLines(sSource) if S_RETRIES_FILE in sLine
    ]
    assert len(listMatches) == 1, listMatches
    return listMatches[0]


def testRetriesAreWrittenBeforeTheFirstFetch():
    sSource = fsReadDockerfile("Dockerfile")
    listLines = _flistCodeLines(sSource)
    iRetries = listLines.index(_fsRetriesLine(sSource))
    iFirstFetch = next(
        iIndex for iIndex, sLine in enumerate(listLines)
        if _RE_APT_INVOCATION.search(sLine))
    assert iRetries < iFirstFetch
    assert 'Acquire::Retries "10";' in listLines[iRetries]


def testTheRetriesFileIsWrittenInTheBaseStageTheImageKeeps():
    """Written in a RUN of the base stage, never removed afterwards."""
    sSource = fsReadDockerfile("Dockerfile")
    listCode = _flistCodeLines(sSource)
    iRetries = listCode.index(_fsRetriesLine(sSource))
    assert not any(
        "80vaibify-retries" in sLine and "rm " in sLine
        for sLine in listCode[iRetries + 1:])


def testNoDockerfilePassesARetriesOptionThatWouldOverrideTheFile():
    listOffenders = [
        str(pathDockerfile.relative_to(DOCKER_DIR))
        for pathDockerfile in sorted(DOCKER_DIR.rglob("*"))
        if pathDockerfile.is_file() and (
            pathDockerfile.name.startswith("Dockerfile")
            or pathDockerfile.suffix == ".dockerfile")
        and any("Acquire::Retries=" in sLine for sLine in _flistCodeLines(
            pathDockerfile.read_text(encoding="utf-8")))
    ]
    assert listOffenders == []


def _fsPinnedBaseImage():
    """Return the base image the Dockerfile pins by default."""
    matchBase = re.search(
        r"^ARG BASE_IMAGE=(\S+)$", fsReadDockerfile("Dockerfile"), re.M)
    return matchBase.group(1)


def _fsRetriesCommand():
    """Return the Dockerfile's own shell command that writes the file."""
    sLine = _fsRetriesLine(fsReadDockerfile("Dockerfile")).strip()
    return sLine.rstrip("\\").strip().rstrip(";")


@pytest.mark.docker_live
def testTheRetriesValueIsInEffectInThePinnedBaseImageLive():
    from tests.testDockerConnectionLive import fnRequireDaemonReachable
    fnRequireDaemonReachable()
    from tests.liveContainerLabels import flistLabelArguments
    processResult = subprocess.run(
        ["docker", "run", "--rm", "--network", "none",
         *flistLabelArguments(), _fsPinnedBaseImage(),
         "bash", "-c", _fsRetriesCommand() + " && apt-config dump"],
        capture_output=True, text=True, timeout=600,
    )
    assert processResult.returncode == 0, processResult.stderr
    assert 'Acquire::Retries "10";' in processResult.stdout.splitlines()
