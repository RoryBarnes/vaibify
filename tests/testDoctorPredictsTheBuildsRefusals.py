"""`vaibify doctor --build` predicts the build's refusals; `--online` asks the servers.

Doctor's build scope used to check the machine and nothing the build
itself refuses on, so a researcher who ran it before a rebuild heard
nothing about a misspelled package, a missing branch or a chain only
buildx can build. It now runs the build's own configuration checks,
the free-disk refusal, the buildx check over every Dockerfile in the
chain, and the Rebuild's memory decision.

The build-sources probe asks Ubuntu's snapshot archive, PyPI, the base
image's registry and each repository's host whether they answer, and
the 2026-09-10 network ruling allows that only when the researcher asks
(``--online``). Test 17 proves no request leaves this computer without
it: the opener raises if it is ever called.
"""

import io
import urllib.error

import pytest

from vaibify.cli import (
    buildSourcesProbe, commandBuild, commandDoctor, doctorBuildChecks,
)
from vaibify.cli.preflightResult import (
    S_LEVEL_FAIL, S_SCOPE_PROJECT, PreflightResult,
)
from vaibify.docker import imageBuilder


class _FeaturesStub:
    bGpu = False


class _ConfigStub:
    sProjectName = "envalpha"
    sBaseImage = ""
    features = _FeaturesStub()
    listRepositories = [
        {"name": "alpha", "url": "git@github.com:example/alpha.git"},
        {"name": "beta", "url": "https://gitlab.example.org/team/beta"},
    ]


# ---------------------------------------------------------------------
# Test 16: the build's own checks join --build, and a failed one exits 1.
# ---------------------------------------------------------------------


def testPassingConfigurationChecksReadAsOneOkLine(monkeypatch):
    monkeypatch.setattr(
        commandBuild, "T_CONFIGURATION_PREFLIGHTS",
        (lambda config: None, lambda config: None))
    listResults = doctorBuildChecks.flistCheckBuildConfiguration(_ConfigStub())
    assert [(r.sName, r.sLevel) for r in listResults] == [
        ("build-configuration", "ok")]


def testAFailedConfigurationCheckIsReportedAndExitsOne(monkeypatch):
    resultFailed = PreflightResult(
        sName="python-package-names", sLevel=S_LEVEL_FAIL,
        sMessage="'matplolib' does not exist on the package index.")
    monkeypatch.setattr(
        commandBuild, "T_CONFIGURATION_PREFLIGHTS",
        (lambda config: None, lambda config: resultFailed))
    listResults = doctorBuildChecks.flistCheckBuildConfiguration(_ConfigStub())
    assert listResults == [resultFailed]
    assert listResults[0].sScope == S_SCOPE_PROJECT
    assert commandDoctor.fiResolveDoctorExitCode(
        listResults, commandDoctor._ftRequestedScopes(True, False, False),
    ) == commandDoctor.I_EXIT_SOMETHING_FAILED


@pytest.mark.falsification
def testAChainOnlyBuildxCanBuildFailsWhereBuildxIsMissing(
    monkeypatch, tmp_path,
):
    """Kills: the chain check reading no Dockerfile of the chain."""
    (tmp_path / "Dockerfile").write_text(
        "FROM scratch\nRUN --mount=type=cache,target=/c true\n")
    monkeypatch.setattr(
        "vaibify.cli.configLoader.fsDockerDir", lambda: str(tmp_path))
    monkeypatch.setattr(imageBuilder, "fbBuildxAvailable", lambda: False)
    monkeypatch.setattr(
        imageBuilder, "_fsDescribeBuildxInstallHere",
        lambda: "install docker-buildx")
    listResults = doctorBuildChecks.flistCheckBuildxForTheChain(_ConfigStub())
    assert [(r.sName, r.sLevel) for r in listResults] == [
        ("buildx-for-the-chain", "fail")]
    assert "needs docker buildx" in listResults[0].sMessage


@pytest.mark.parametrize("bBeside, sLevel", [
    (True, "ok"), (False, "warn"), (None, "not-checked")])
def testTheMemoryDecisionIsReportedInItsOwnWords(monkeypatch, bBeside, sLevel):
    monkeypatch.setattr(
        commandBuild, "fdictAssessBuildBesideContainer",
        lambda sName: {"bBeside": bBeside, "sMessage": "Figures.",
                       "sRemedy": "Give it room.", "sCommand": "colima x"})
    listResults = doctorBuildChecks.flistCheckBuildBesideTheContainer(
        _ConfigStub())
    assert [(r.sName, r.sLevel) for r in listResults] == [
        ("build-beside-container", sLevel)]
    assert "Figures." in listResults[0].sMessage


# ---------------------------------------------------------------------
# Test 17: the probe runs only when asked, and reports what it got.
# ---------------------------------------------------------------------


def _fnQuietEveryOtherCheck(monkeypatch):
    """Leave only the build-sources probe able to add a result."""
    for sName in ("_flistInterpreterChecks", "_flistLoginShellChecks",
                  "_flistSharedChecks", "_flistBuildOnlyChecks"):
        monkeypatch.setattr(commandDoctor, sName, lambda *tArgs: [])
    monkeypatch.setattr(
        commandDoctor, "fpreflightInstalledCheckout",
        lambda: PreflightResult(sName="checkout", sLevel="ok", sMessage=""))
    monkeypatch.setattr(
        commandDoctor, "_fdictHostProjectOrNone", lambda config: None)


def _fnOpenAnsweringFiveHundredThree(requestHead, timeout):
    """Answer the snapshot archive with 503 and everything else with 200."""
    if "snapshot.ubuntu.com" in requestHead.full_url:
        raise urllib.error.HTTPError(
            requestHead.full_url, 503, "Service Unavailable", {},
            io.BytesIO(b""))
    return io.BytesIO(b"")


@pytest.mark.falsification
def testTheBuildSourcesProbeRunsOnlyWhenAsked(monkeypatch):
    """No request without --online; with it, a 503 is reported with its status.

    Kills: running the build-sources probe without --online.
    """
    _fnQuietEveryOtherCheck(monkeypatch)

    def _fnNeverOpen(*tArgs, **dictArgs):
        raise AssertionError("a build source was contacted without --online")

    monkeypatch.setattr(buildSourcesProbe.urllib.request, "urlopen", _fnNeverOpen)
    listOffline = commandDoctor.flistRunDoctorChecks(
        _ConfigStub(), True, False, bOnline=False)
    assert not any(r.sName.startswith("build-source:") for r in listOffline)
    monkeypatch.setattr(
        buildSourcesProbe.urllib.request, "urlopen",
        _fnOpenAnsweringFiveHundredThree)
    listOnline = commandDoctor.flistRunDoctorChecks(
        _ConfigStub(), True, False, bOnline=True)
    dictByName = {r.sName: r for r in listOnline}
    resultSnapshot = dictByName["build-source:snapshot.ubuntu.com"]
    assert resultSnapshot.sLevel == "warn"
    assert resultSnapshot.sMessage == (
        "snapshot.ubuntu.com is answering with errors (503); builds will "
        "fail until it recovers.")
    assert dictByName["build-source:pypi.org"].sLevel == "ok"


def testTheSourcesAreTheBuildsOwnHostsAndNothingElse(monkeypatch):
    monkeypatch.setattr(
        imageBuilder, "fsArchiveSnapshotForBuild",
        lambda datetimeNow=None: "20261209T000000Z")
    assert buildSourcesProbe.flistBuildSourceUrls(_ConfigStub()) == [
        ("snapshot.ubuntu.com", "https://snapshot.ubuntu.com/ubuntu/"
         "20261209T000000Z/dists/noble/Release"),
        ("pypi.org", "https://pypi.org/simple/"),
        ("registry-1.docker.io", "https://registry-1.docker.io/v2/"),
        ("github.com", "https://github.com/"),
        ("gitlab.example.org", "https://gitlab.example.org/"),
    ]


@pytest.mark.parametrize("sImage, sRegistry", [
    ("ubuntu:24.04", "registry-1.docker.io"),
    ("nvidia/cuda:12.2.0-devel-ubuntu22.04", "registry-1.docker.io"),
    ("ghcr.io/example/base:1", "ghcr.io"),
    ("localhost:5000/base@sha256:" + "a" * 64, "localhost:5000"),
])
def testTheRegistryIsReadFromTheImageReference(sImage, sRegistry):
    assert buildSourcesProbe.fsRegistryHostForImage(sImage) == sRegistry


def testAnUnreachableSourceIsNotAnError():
    def _fnRefused(requestHead, timeout):
        raise urllib.error.URLError("connection refused")

    dictAnswer = buildSourcesProbe.fdictProbeOneSource(
        "pypi.org", "https://pypi.org/simple/", _fnRefused)
    assert (dictAnswer["sState"], dictAnswer["iStatus"],
            dictAnswer["sSummary"]) == ("unreachable", 0, "could not be reached")


def testARegistryAskingForCredentialsIsAnswering():
    def _fnUnauthorized(requestHead, timeout):
        assert requestHead.get_method() == "HEAD"
        assert not requestHead.has_header("Authorization")
        raise urllib.error.HTTPError(
            requestHead.full_url, 401, "Unauthorized", {}, io.BytesIO(b""))

    dictAnswer = buildSourcesProbe.fdictProbeOneSource(
        "registry-1.docker.io", "https://registry-1.docker.io/v2/",
        _fnUnauthorized)
    assert dictAnswer["sState"] == "answering"


# ---------------------------------------------------------------------
# The dashboard's route: the failure card's "Check whether it's back".
# ---------------------------------------------------------------------


def testTheBuildSourcesRouteProbesTheProjectsOwnConfiguration(
    monkeypatch, tmp_path,
):
    from fastapi import FastAPI
    from starlette.testclient import TestClient
    from vaibify.gui.routes import rebuildRoutes
    (tmp_path / "vaibify.yml").write_text("projectName: envalpha\n")
    monkeypatch.setattr(
        "vaibify.gui.registryRoutes._fdictRequireProject",
        lambda sName: {"sName": sName, "sContainerName": sName,
                       "sConfigPath": str(tmp_path / "vaibify.yml")})
    listProbed = []
    monkeypatch.setattr(
        buildSourcesProbe, "flistProbeBuildSources",
        lambda config, fnOpen=None: listProbed.append(config.sProjectName)
        or [{"sHost": "pypi.org", "sState": "answering"}])
    app = FastAPI()
    rebuildRoutes.fnRegisterAll(app, {"require": lambda *t: None,
                                      "docker": None})
    response = TestClient(app).get("/api/containers/envalpha/build-sources")
    assert response.status_code == 200, response.text
    assert response.json() == {"listSources": [
        {"sHost": "pypi.org", "sState": "answering"}]}
    assert listProbed == ["envalpha"]
