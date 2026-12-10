"""A Rebuild asks every refusal before it touches the container.

The page asks the build route a preflight-only question before it
stops anything. Three refusals used to escape that question and arrive
only from the build itself, after the container had been removed: an
unreadable ``vaibify.yml``, the machine checks (the GPU feature on
Apple Silicon), and a chain only buildx can build on a machine without
it. Each now answers the preflight, with a refusal code, and no build
starts and no progress record opens.
"""

import pytest

from tests.testCoverageRoutesBBuild import (  # noqa: F401 -- fixtures
    S_PROJECT_NAME,
    clientBuild,
    fdictWriteProjectEntry,
    fixtureIsolateRegistryAndHome,
)
from vaibify.cli import commandBuild
from vaibify.cli.preflightResult import PreflightResult
from vaibify.docker import imageBuilder
from vaibify.gui import buildRoutes


@pytest.fixture
def fnPostPreflight(clientBuild, tmp_path, monkeypatch):
    """Register the project, quiet the machine, forbid any build; return a poster."""
    fdictWriteProjectEntry(tmp_path, bObtained=False)
    monkeypatch.setattr(buildRoutes, "_fnRefuseWhenDaemonDiskIsFull",
                        lambda: None)
    monkeypatch.setattr(commandBuild, "_flistPreflightArch", lambda config: [])
    monkeypatch.setattr(commandBuild, "_flistPreflightMemory", lambda: [])
    monkeypatch.setattr(
        buildRoutes, "_fnExecuteBuild",
        lambda *tArgs, **dictArgs: pytest.fail("a build started"))

    def _fresponsePost():
        return clientBuild.post(
            f"/api/containers/{S_PROJECT_NAME}/build?bPreflightOnly=true")

    return _fresponsePost


def _fnAssertRefusedBeforeAnything(responseHttp, sRefusal):
    assert responseHttp.status_code == 409, responseHttp.text
    assert responseHttp.json()["detail"]["sRefusal"] == sRefusal
    assert S_PROJECT_NAME not in buildRoutes._DICT_BUILD_PROGRESS


@pytest.mark.falsification
def testAnUnreadableConfigurationIsAPreflightRefusal(
    fnPostPreflight, monkeypatch,
):
    """Kills: an unreadable vaibify.yml escaping the preflight as a crash."""
    from vaibify.cli import configLoader

    def _fnUnreadable(sPath):
        raise ValueError("mapping values are not allowed here")

    monkeypatch.setattr(configLoader, "fconfigLoadFromPath", _fnUnreadable)
    responseHttp = fnPostPreflight()
    _fnAssertRefusedBeforeAnything(responseHttp, "unusable-configuration")
    assert responseHttp.json()["detail"]["sMessage"] == (
        f"vaibify.yml for '{S_PROJECT_NAME}' could not be read: mapping "
        "values are not allowed here. Fix it, then rebuild.")


@pytest.mark.falsification
def testTheGpuFeatureOnAppleSiliconIsAPreflightRefusal(
    fnPostPreflight, monkeypatch,
):
    """Kills: returning the preflight answer before the host checks again."""
    monkeypatch.setattr(commandBuild, "_flistPreflightArch", lambda config: [
        PreflightResult(
            sName="arch-gpu", sLevel="fail",
            sMessage="NVIDIA CUDA images are amd64-only.",
            sRemediation="Disable in vaibify.yml.")])
    _fnAssertRefusedBeforeAnything(fnPostPreflight(), "host-cannot-build")


@pytest.mark.falsification
def testAChainNeedingBuildxOnAMachineWithoutItIsAPreflightRefusal(
    fnPostPreflight, monkeypatch, tmp_path,
):
    """Kills: the buildx refusal escaping the preflight as a server error."""
    pathDocker = tmp_path / "shippedContext"
    pathDocker.mkdir()
    (pathDocker / "Dockerfile").write_text(
        "FROM scratch\nRUN --mount=type=cache,target=/c true\n")
    monkeypatch.setattr(
        "vaibify.cli.configLoader.fsDockerDir", lambda: str(pathDocker))
    monkeypatch.setattr(imageBuilder, "fbBuildxAvailable", lambda: False)
    monkeypatch.setattr(
        imageBuilder, "_fsDescribeBuildxInstallHere",
        lambda: "install docker-buildx")
    responseHttp = fnPostPreflight()
    _fnAssertRefusedBeforeAnything(responseHttp, "buildx-missing")
    assert "needs docker buildx" in responseHttp.json()["detail"]["sMessage"]


def testAChainNeedingBuildxPassesWhereBuildxIsInstalled(
    fnPostPreflight, monkeypatch, tmp_path,
):
    pathDocker = tmp_path / "shippedContext"
    pathDocker.mkdir()
    (pathDocker / "Dockerfile").write_text(
        "FROM scratch\nRUN --mount=type=cache,target=/c true\n")
    monkeypatch.setattr(
        "vaibify.cli.configLoader.fsDockerDir", lambda: str(pathDocker))
    monkeypatch.setattr(imageBuilder, "fbBuildxAvailable", lambda: True)
    responseHttp = fnPostPreflight()
    assert responseHttp.status_code == 200, responseHttp.text
    assert responseHttp.json()["bReady"] is True
    # The fixture's container is not running, so nothing needs stopping.
    assert responseHttp.json()["dictBuildBeside"]["bBeside"] is True


def testTheShippedChainNeedsNoBuildxProbe(monkeypatch):
    """Only a Dockerfile with BuildKit syntax costs a buildx probe."""
    from types import SimpleNamespace
    from vaibify.cli.configLoader import fsDockerDir
    monkeypatch.setattr(
        imageBuilder, "fbBuildxAvailable",
        lambda: pytest.fail("the shipped base chain probed for buildx"))
    configBare = SimpleNamespace(features=SimpleNamespace())
    imageBuilder.fnRefuseWhenChainNeedsBuildKit(configBare, fsDockerDir())
