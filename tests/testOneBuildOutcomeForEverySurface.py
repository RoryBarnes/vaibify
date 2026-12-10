"""One description of a failed build, read by the dashboard and the CLI.

A researcher whose rebuild failed on 2026-12-09 read an accurate,
complete sentence and called it "too technical": it was the whole of
what they were shown. The outcome now leads with one plain headline,
says what is safe only from facts measured after the failure, offers
one next step, and keeps the full sentence as the details. The
dashboard's failure card and ``vaibify build`` print the same outcome,
from the same function, so they cannot drift apart again (the CLI kept
a second pattern table that never printed the build's own sentence).

Headlines are literals from the plan's table, never computed here by
the code under test. The fixtures are captured build output: the
December outage's apt lines verbatim, and the earlier captures in
``testDockerErrorDiagnosis``. The three causes the CLI's table knew
and the classifier did not (a rate limit, a source build, a killed
step) use the tools' own message formats.
"""

import pytest
from click.testing import CliRunner

from tests.testDockerErrorDiagnosis import (
    S_FULL_DISK_OVERLAY_BUILD_TAIL,
    S_LEGACY_MOUNT_REFUSAL,
    S_MISSING_DISTRIBUTION_BUILD_TAIL,
    S_TOOLCHAIN_BUILD_TAIL,
)
from vaibify.cli import commandBuild
from vaibify.config.containerLock import LifecycleLockedError
from vaibify.docker.dockerErrorDiagnosis import (
    fdictDescribeBuildOutcome,
    fsDescribeBuildFailureSafety,
)


# The nested-sampling overlay's apt step on 2026-12-09, verbatim from
# the hub's build log: snapshot.ubuntu.com answered 503 for two
# packages after apt's own retries.
S_DECEMBER_OUTAGE_TAIL = (
    "#5 517.0 Err:3 https://snapshot.ubuntu.com/ubuntu/20261209T000000Z "
    "noble/main amd64 librhash0 amd64 1.4.3-3build1\n"
    "#5 517.0   503  Service Unavailable [IP: 185.125.189.37 443]\n"
    "#5 521.9 Err:4 https://snapshot.ubuntu.com/ubuntu/20261209T000000Z "
    "noble/main amd64 cmake-data all 3.28.3-1build7\n"
    "#5 521.9   503  Service Unavailable [IP: 185.125.189.37 443]\n"
    "#5 521.9 E: Failed to fetch https://snapshot.ubuntu.com/ubuntu/"
    "20261209T000000Z/pool/main/r/rhash/librhash0_1.4.3-3build1_amd64.deb"
    "  503  Service Unavailable [IP: 185.125.189.37 443]\n"
    "#5 521.9 E: Failed to fetch https://snapshot.ubuntu.com/ubuntu/"
    "20261209T000000Z/pool/main/c/cmake/cmake-data_3.28.3-1build7_all.deb"
    "  503  Service Unavailable [IP: 185.125.189.37 443]\n"
    "#5 521.9 E: Unable to fetch some archives, maybe run apt-get update or "
    "try with --fix-missing?\n"
    "#5 521.9 Fetched 32.9 MB in 6min 2s (91.0 kB/s)\n"
    '#5 ERROR: process "/bin/bash -o pipefail -c apt-get update && apt-get '
    "install -y --no-install-recommends         gfortran         cmake      "
    '   liblapack-dev         libblas-dev     && rm -rf /var/lib/apt/lists/*" '
    "did not complete successfully: exit code: 100\n"
    "nestedSampling.dockerfile:29\n"
    "ERROR: failed to build: failed to solve: process \"/bin/bash -o "
    'pipefail -c apt-get update" did not complete successfully: exit code: '
    "100\n"
)

S_RAW_ERROR = "Docker command failed (exit 1): docker buildx build -f x"
S_STARTED = "2026-12-09T17:00:43+00:00"
S_FINISHED = "2026-12-09T17:11:31+00:00"
DICT_REBUILD_FACTS = {
    "bContainerRunning": True, "bPreviousImagePresent": True,
    "bWorkspaceVolumePresent": True,
}


def _fdictOutcome(sTail, sRawError=S_RAW_ERROR, dictFacts=None, error=None):
    """Describe a failed rebuild of ``envalpha`` from one build tail."""
    return fdictDescribeBuildOutcome(
        "envalpha", error or RuntimeError(sRawError), sTail,
        DICT_REBUILD_FACTS if dictFacts is None else dictFacts,
        S_STARTED, S_FINISHED,
    )


@pytest.mark.falsification
def testTheDecemberOutageReadsAsTryAgainLater():
    """Ubuntu's server failed; the researcher can only wait and retry.

    Kills: the 5xx branch returning the 404 description.
    """
    dictOutcome = _fdictOutcome(S_DECEMBER_OUTAGE_TAIL)
    assert dictOutcome["sKind"] == "try-again-later"
    assert dictOutcome["sHeadline"] == (
        "The rebuild stopped because Ubuntu's package server was "
        "temporarily unavailable.")
    assert dictOutcome["sNextAction"] == "Try again"
    assert dictOutcome["bOfferDiagnosis"] is False
    assert "HTTP 503 Service Unavailable" in dictOutcome["sDetails"]
    assert (dictOutcome["sAttemptedIso"], dictOutcome["sFinishedIso"]) == (
        S_STARTED, S_FINISHED)


S_APT_UNKNOWN_PACKAGE_TAIL = (
    "#8 0.512 E: Unable to locate package gfortrn\n"
    '#8 ERROR: process "/bin/sh -c apt-get install -y gfortrn" did not '
    "complete successfully: exit code: 100\n"
)
S_ARCHIVE_404_TAIL = (
    "#7 3.20 E: Failed to fetch https://archive.example.org/ubuntu/"
    "dists/noble/main/binary-arm64/Packages  404  Not Found "
    "[IP: 192.0.2.10 443]\n"
)
S_NETWORK_TAIL = (
    "#6 1.00 E: Failed to fetch http://archive.example.org/ubuntu/dists/"
    "noble/InRelease  Temporary failure resolving 'archive.example.org'\n"
)
S_PULL_DENIED_TAIL = (
    "#2 ERROR: pull access denied for imaginary/base, repository does not "
    "exist or may require 'docker login'\n"
)
S_RATE_LIMIT_TAIL = (
    "#2 ERROR: failed to copy: httpReadSeeker: failed open: unexpected "
    "status code https://registry-1.docker.io/v2/library/ubuntu/manifests/"
    "noble: 429 Too Many Requests - Server message: toomanyrequests: You "
    "have reached your pull rate limit.\n"
)
S_SOURCE_BUILD_TAIL = (
    "#9 41.2   gcc: error: unrecognized command-line option '-mavx512f'\n"
    "#9 41.3   ERROR: Failed building wheel for imaginarypkg\n"
    '#9 ERROR: process "/bin/bash -o pipefail -c pip install" did not '
    "complete successfully: exit code: 1\n"
)
S_KILLED_STEP_TAIL = (
    '#9 ERROR: process "/bin/bash -o pipefail -c pip install -r '
    '/tmp/requirements.txt" did not complete successfully: exit code: 137\n'
)
S_UNRECOGNISED_TAIL = (
    "#9 2.10 Something entirely new went wrong\n"
    "#9 ERROR: process did not complete successfully: exit code: 1\n"
)


@pytest.mark.parametrize("sTail, sKind, sHeadline, sNextAction", [
    (S_APT_UNKNOWN_PACKAGE_TAIL, "fix-the-file",
     "The rebuild stopped because vaibify.yml names a system package "
     "Ubuntu doesn't have.", "Fix vaibify.yml, then try again."),
    (S_MISSING_DISTRIBUTION_BUILD_TAIL, "fix-the-file",
     "The rebuild stopped because PyPI has no 'matplolib' matching "
     "vaibify.yml.", "Fix vaibify.yml, then try again."),
    (S_SOURCE_BUILD_TAIL, "fix-the-file",
     "The rebuild stopped because a Python package in vaibify.yml could "
     "not be compiled on this platform.", "Fix vaibify.yml, then try again."),
    (S_FULL_DISK_OVERLAY_BUILD_TAIL, "fix-this-computer",
     "The rebuild stopped because Docker ran out of disk space.",
     "Free space for Docker, then try again."),
    (S_KILLED_STEP_TAIL, "fix-this-computer",
     "The rebuild stopped because Docker ran out of memory.",
     "Give Docker more memory, then try again."),
    (S_LEGACY_MOUNT_REFUSAL, "fix-this-computer",
     "This rebuild needs Docker's buildx plugin, which this computer "
     "doesn't have.", "Install Docker's buildx plugin, then try again."),
    (S_TOOLCHAIN_BUILD_TAIL, "update-vaibify",
     "The rebuild stopped while installing vaibify's own pinned compilers. "
     "This is vaibify's problem, not your project's.",
     "Update vaibify, then try again. If it still fails, report it with "
     "the details below."),
    (S_ARCHIVE_404_TAIL, "update-vaibify",
     "The rebuild stopped because Ubuntu's package archive no longer has a "
     "file the build asked for.",
     "Update vaibify, then try again. If it still fails, report it with "
     "the details below."),
    (S_RATE_LIMIT_TAIL, "try-again-later",
     "The rebuild stopped because Docker Hub has limited how many images "
     "this computer may download for now.", "Try again"),
    (S_NETWORK_TAIL, "diagnose",
     "The rebuild stopped because Docker couldn't download what it needed.",
     "Run a diagnosis"),
    (S_PULL_DENIED_TAIL, "diagnose",
     "The rebuild stopped because the base image in vaibify.yml couldn't "
     "be downloaded.", "Run a diagnosis"),
    (S_UNRECOGNISED_TAIL, "diagnose",
     "The rebuild stopped for a reason vaibify doesn't recognize.",
     "Run a diagnosis"),
])
def testEachClassifierBranchHasOneOutcome(sTail, sKind, sHeadline, sNextAction):
    dictOutcome = _fdictOutcome(sTail)
    assert (dictOutcome["sKind"], dictOutcome["sHeadline"],
            dictOutcome["sNextAction"]) == (sKind, sHeadline, sNextAction)
    assert dictOutcome["sDetails"]


def testAPackageServerThatIsNotUbuntusIsNamed():
    sTail = S_DECEMBER_OUTAGE_TAIL.replace(
        "snapshot.ubuntu.com", "mirror.example.org")
    assert _fdictOutcome(sTail)["sHeadline"] == (
        "The rebuild stopped because the package server at "
        "mirror.example.org was temporarily unavailable.")


def testTheToolchainCommandRidesInTheDetailsForACheckout():
    dictOutcome = _fdictOutcome(S_TOOLCHAIN_BUILD_TAIL)
    assert dictOutcome["sCommand"] == "pip install --upgrade vaibify"
    assert ("In a vaibify checkout: python tools/checkToolchainEpoch.py "
            "--verify") in dictOutcome["sDetails"]


def testAFirstBuildIsCalledABuild():
    dictOutcome = _fdictOutcome(S_DECEMBER_OUTAGE_TAIL, dictFacts={
        "bContainerRunning": False, "bPreviousImagePresent": False,
        "bWorkspaceVolumePresent": False})
    assert dictOutcome["sHeadline"].startswith("The build stopped because")


# ---------------------------------------------------------------------
# Test 5: the safety line claims only what was measured.
# ---------------------------------------------------------------------


@pytest.mark.falsification
def testTheSafetyLineNeverClaimsWhatItDidNotMeasure():
    """Each sentence follows from its facts; an unknown fact claims nothing.

    Kills: a fixed "your container is safe" sentence.
    """
    assert fsDescribeBuildFailureSafety(DICT_REBUILD_FACTS) == (
        "Nothing changed: your container is still running on its previous "
        "image, and your files are untouched.")
    assert fsDescribeBuildFailureSafety({
        "bContainerRunning": False, "bPreviousImagePresent": True,
        "bWorkspaceVolumePresent": True,
    }) == (
        "Your files are untouched and your previous image is unchanged. "
        "Start the container to keep working on it.")
    assert fsDescribeBuildFailureSafety({
        "bContainerRunning": False, "bPreviousImagePresent": False,
        "bWorkspaceVolumePresent": True,
    }) == (
        "Your files are untouched. There is no earlier image to fall back "
        "on yet.")
    assert fsDescribeBuildFailureSafety({
        "bContainerRunning": True, "bPreviousImagePresent": None,
        "bWorkspaceVolumePresent": True,
    }) == "vaibify could not check the container after the failure."


def testTheFilesSentenceNeedsTheVolume():
    """'Your files are untouched' only when the volume was found."""
    for bRunning, bImage in ((True, True), (False, True), (False, False)):
        sSafety = fsDescribeBuildFailureSafety({
            "bContainerRunning": bRunning, "bPreviousImagePresent": bImage,
            "bWorkspaceVolumePresent": False})
        assert "files" not in sSafety


def testAnUnreachableDaemonMeasuresNothing(monkeypatch):
    """Every probe answers False when the daemon is down; that is not 'gone'."""
    monkeypatch.setattr(
        "vaibify.docker.fbDockerDaemonReachable", lambda: False)
    assert commandBuild.fdictMeasureBuildFailureFacts("envalpha") == {
        "bContainerRunning": None, "bPreviousImagePresent": None,
        "bWorkspaceVolumePresent": None}


# ---------------------------------------------------------------------
# Test 6: `vaibify build` prints the dashboard's outcome.
# ---------------------------------------------------------------------


class _FeaturesStub:
    bGpu = False


class _ConfigStub:
    sProjectName = "envalpha"
    features = _FeaturesStub()


def _fnInvokeBuildRaising(monkeypatch, error):
    """Run ``vaibify build`` with the build raising ``error``; return output."""
    monkeypatch.setattr(
        commandBuild, "fconfigResolveProject", lambda sName: _ConfigStub())
    monkeypatch.setattr(commandBuild, "fsDockerDir", lambda: "/docker")
    monkeypatch.setattr(
        commandBuild, "fsResolveProjectConfigPath",
        lambda sName=None: "/projects/envalpha/vaibify.yml")
    monkeypatch.setattr(
        commandBuild, "flistRunBuildPreflight", lambda config: [])

    def _fnRaise(*tArgs, **dictArgs):
        raise error

    monkeypatch.setattr(commandBuild, "fnBuildFromConfig", _fnRaise)
    monkeypatch.setattr(
        commandBuild, "fdictMeasureBuildFailureFacts",
        lambda sName: dict(DICT_REBUILD_FACTS))
    return CliRunner().invoke(commandBuild.fnBuildCommand, [])


@pytest.mark.falsification
def testTheCliPrintsTheDashboardsOutcome(monkeypatch):
    """Headline, safety, next step and details; never the old table's text.

    Kills: routing a build error back to the CLI's own message
    ("Error: Docker build failed.").
    """
    error = RuntimeError(S_RAW_ERROR)
    error.sStderrTail = S_DECEMBER_OUTAGE_TAIL
    resultInvoke = _fnInvokeBuildRaising(monkeypatch, error)
    assert resultInvoke.exit_code == 1
    assert (
        "The rebuild stopped because Ubuntu's package server was "
        "temporarily unavailable.") in resultInvoke.output
    assert "Nothing changed: your container is still running" in (
        resultInvoke.output)
    assert "Try again Command: vaibify build --project envalpha" in (
        resultInvoke.output)
    assert "Details:" in resultInvoke.output
    assert "HTTP 503 Service Unavailable" in resultInvoke.output
    assert "Docker build failed." not in resultInvoke.output


def testTheCliPrintsALockRefusalInItsOwnWords(monkeypatch):
    error = LifecycleLockedError("envalpha", "renamed", 4242)
    resultInvoke = _fnInvokeBuildRaising(monkeypatch, error)
    assert resultInvoke.exit_code == 1
    assert "'envalpha' is being renamed by another vaibify process" in (
        resultInvoke.output)
    assert "stopped" not in resultInvoke.output


# ---------------------------------------------------------------------
# The dashboard's route carries the outcome, and refuses a locked name
# before a progress record exists for the page to attach to.
# ---------------------------------------------------------------------


@pytest.fixture
def fixtureBuildClient():
    from fastapi import FastAPI
    from starlette.testclient import TestClient
    from vaibify.gui import buildRoutes
    buildRoutes._DICT_BUILD_PROGRESS.clear()
    app = FastAPI()
    buildRoutes.fnRegisterAll(
        app, {"require": lambda *aArgs: None, "docker": None})
    yield TestClient(app)
    buildRoutes._DICT_BUILD_PROGRESS.clear()


def _fresponsePostBuild(fixtureBuildClient, fnBuild):
    """POST a build of a registered ``proj`` whose build is ``fnBuild``."""
    from unittest.mock import patch
    from tests.testBuildProgressRoutes import _fdictPatchedBuildDependencies
    listPatches = _fdictPatchedBuildDependencies(fnBuild)
    listPatches[0] = patch(
        "vaibify.gui.registryRoutes._fdictRequireProject",
        return_value={"sName": "proj", "sContainerName": "proj",
                      "sConfigPath": "/tmp/unused/vaibify.yml"})
    for managerPatch in listPatches:
        managerPatch.start()
    try:
        return fixtureBuildClient.post("/api/containers/proj/build")
    finally:
        for managerPatch in listPatches:
            managerPatch.stop()


def testAFailedBuildRecordCarriesTheOutcomeAndBothTimes(
    fixtureBuildClient, monkeypatch,
):
    monkeypatch.setattr(
        commandBuild, "fdictMeasureBuildFailureFacts",
        lambda sName: dict(DICT_REBUILD_FACTS))

    def _fnFailWithTheOutage(*tArgs, **dictArgs):
        error = RuntimeError(S_RAW_ERROR)
        error.sStderrTail = S_DECEMBER_OUTAGE_TAIL
        raise error

    response = _fresponsePostBuild(fixtureBuildClient, _fnFailWithTheOutage)
    assert response.status_code == 500
    dictDetailOutcome = response.json()["detail"]["dictOutcome"]
    dictProgress = fixtureBuildClient.get(
        "/api/containers/proj/build/progress").json()
    assert dictProgress["dictOutcome"] == dictDetailOutcome
    assert dictDetailOutcome["sKind"] == "try-again-later"
    assert dictProgress["sStartedIso"] and dictProgress["sFinishedIso"]
    assert dictProgress["sStartedIso"] <= dictProgress["sFinishedIso"]
    assert dictDetailOutcome["sAttemptedIso"] == dictProgress["sStartedIso"]


def testASucceededBuildRecordCarriesBothTimesAndNoOutcome(fixtureBuildClient):
    from tests.testBuildProgressRoutes import (
        _fdictRunBuild, _fnFakeBuildEmittingLines,
    )
    assert _fdictRunBuild(
        fixtureBuildClient, _fnFakeBuildEmittingLines).status_code == 200
    dictProgress = fixtureBuildClient.get(
        "/api/containers/proj/build/progress").json()
    assert dictProgress["dictOutcome"] is None
    assert dictProgress["sStartedIso"] and dictProgress["sFinishedIso"]


def testAnUnknownProgressAnswersEveryKey(fixtureBuildClient):
    dictProgress = fixtureBuildClient.get(
        "/api/containers/proj/build/progress").json()
    assert (dictProgress["dictOutcome"], dictProgress["sStartedIso"],
            dictProgress["sFinishedIso"]) == (None, "", "")


@pytest.mark.falsification
@pytest.mark.parametrize("bPreflightOnly", [True, False])
def testALockedNameIsARefusalBeforeAnyRecordOpens(
    fixtureBuildClient, monkeypatch, bPreflightOnly,
):
    """A rename holding the name is not a build the page should attach to.

    Kills: the build route asking the lifecycle lock nothing.
    """
    from tests.testBuildProgressRoutes import _fdictPatchedBuildDependencies
    from vaibify.gui import buildRoutes

    def _fnHeld(sName):
        raise LifecycleLockedError(sName, "renamed", 4242)

    monkeypatch.setattr(
        "vaibify.config.containerLock.fnRefuseWhileLifecycleLockHeld", _fnHeld)
    listPatches = _fdictPatchedBuildDependencies(
        lambda *tArgs, **dictArgs: pytest.fail("the build started"))
    for managerPatch in listPatches:
        managerPatch.start()
    try:
        response = fixtureBuildClient.post(
            "/api/containers/proj/build",
            params={"bPreflightOnly": bPreflightOnly})
    finally:
        for managerPatch in listPatches:
            managerPatch.stop()
    assert response.status_code == 409
    assert response.json()["detail"]["sRefusal"] == "lifecycle-locked"
    assert "proj" not in buildRoutes._DICT_BUILD_PROGRESS
