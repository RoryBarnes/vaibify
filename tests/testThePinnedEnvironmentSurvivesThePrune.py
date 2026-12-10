"""The image a Level 3 envelope pins is never deleted by a build.

A rebuild moves every tag the old environment held, the running
container runs the agent image rather than the environment, and
BuildKit images record no parent, so the ``docker image prune -f`` at
the end of every build could delete the pinned image. The build now
tags the pin ``<name>:pinned-environment`` before anything prunes, and
the envelope write tags a new pin the moment it names it.

The live leg measures both halves against a real daemon: an image whose
tag was moved away IS removed by a prune (the gap, measured), and the
pinned one is not (the fix). Its prune is filtered to this test's own
label, so it never touches a researcher's images.
"""

import subprocess
import uuid

import pytest

from vaibify.cli import commandBuild
from vaibify.docker import imageBuilder
from vaibify.reproducibility import dataArchiver, environmentSnapshot


S_PINNED = "sha256:" + "b" * 64


class _ConfigStub:
    sProjectName = "envalpha"
    sBaseImage = ""


def _fnRecordTheBuildOrder(monkeypatch, listOrder, tPinned):
    """Stub a build so each tag, build and prune appends to ``listOrder``."""
    monkeypatch.setattr(
        commandBuild, "_ftReadPinnedEnvironment",
        lambda sProjectDirectory=None: tPinned)
    monkeypatch.setattr(
        imageBuilder, "fbTagPinnedEnvironment",
        lambda sName, sPinned: listOrder.append(("tag", sName, sPinned)))
    monkeypatch.setattr(
        commandBuild, "_ffnImportBuildOrExit",
        lambda: (lambda *tArgs, **dictArgs: listOrder.append(
            ("build-then-prune",))))
    monkeypatch.setattr(
        commandBuild, "fnPruneDanglingImages",
        lambda: listOrder.append(("prune",)))
    monkeypatch.setattr(
        commandBuild, "fsStageBuildContext", lambda config, sDir: "/stage")
    for sName in ("fnPrepareBuildContext", "fnDiscardBuildContext",
                  "fnRecordBuildArgHash", "fnWarnIfBaseImageFloating",
                  "fnRecordBaseImageDigestIfFloating",
                  "flistWarnIfRebuildChangedEnvironment"):
        monkeypatch.setattr(commandBuild, sName, lambda *tArgs: None)
    monkeypatch.setattr(
        commandBuild, "_fbResolveNoCache", lambda config, bNoCache: False)


@pytest.mark.falsification
def testTheBuildTagsThePinBeforeAnythingPrunes(monkeypatch, tmp_path):
    """The tag names the pin and comes before the build's own prune.

    Kills: dropping the before-prune protection from
    ``fnBuildFromConfig``.
    """
    listOrder = []
    _fnRecordTheBuildOrder(monkeypatch, listOrder, (S_PINNED, "recipe"))
    commandBuild.fnBuildFromConfig(
        _ConfigStub(), "/docker", False, str(tmp_path))
    assert listOrder == [
        ("tag", "envalpha", S_PINNED), ("build-then-prune",), ("prune",),
    ]


def testAProjectWithNoPinTagsNothing(monkeypatch, tmp_path):
    """No pin, nothing to protect, and no ``docker tag`` is attempted."""
    listOrder = []
    _fnRecordTheBuildOrder(monkeypatch, listOrder, ("", ""))
    commandBuild.fnBuildFromConfig(
        _ConfigStub(), "/docker", False, str(tmp_path))
    assert listOrder == [("build-then-prune",), ("prune",)]


@pytest.mark.parametrize("sReference", [
    "--help", "envalpha:latest", "sha256:" + "b" * 63, "",
    "sha256:" + "B" * 64,
])
def testAReferenceThatIsNotAPinNeverReachesDocker(monkeypatch, sReference):
    """The value comes from a file in a repository; only pin shapes pass."""
    monkeypatch.setattr(
        "vaibify.docker.disposableContainer.fdockerCreateDisposableClient",
        lambda *tArgs, **dictArgs: pytest.fail("docker was called"))
    with pytest.raises(ValueError):
        imageBuilder.fbTagPinnedEnvironment("envalpha", sReference)


@pytest.mark.falsification
def testTheEnvelopeWriteTagsThePinUnderTheRegisteredName(monkeypatch):
    """The dashboard hands the archiver a container ID; the tag uses the name.

    A container ID is a well-formed repository name, so tagging under it
    files the pin where no rename, deletion or later build looks.

    Kills: tagging under the identifier the archiver was handed.
    """
    sContainerId = "4f" * 32
    listTagged = []
    monkeypatch.setattr(
        dataArchiver, "_fdictBuildEnvironmentPayload",
        lambda *tArgs, **dictArgs: {
            "dictContainer": {"sImageDigest": S_PINNED}})
    monkeypatch.setattr(
        environmentSnapshot, "fnWriteEnvironmentJson",
        lambda filesRepo, dictEnvironment: None)
    monkeypatch.setattr(
        environmentSnapshot, "fsReadContainerName",
        lambda sReference: "envalpha" if sReference == sContainerId else "")
    monkeypatch.setattr(
        "vaibify.config.registryManager.fdictGetProject",
        lambda sName: {"sName": "envalpha", "sContainerName": "envalpha",
                       "sMode": "container"} if sName == "envalpha" else None)
    monkeypatch.setattr(
        imageBuilder, "fbTagPinnedEnvironment",
        lambda sName, sPinned: listTagged.append((sName, sPinned)))
    dictOutcome = dataArchiver._fdictWriteEnvironmentTier(
        "/repo", sContainerId, [])
    assert listTagged == [("envalpha", S_PINNED)]
    assert dictOutcome == dataArchiver._fdictTierOutcome()


def testAnEnvelopeTagFailureNeverFailsTheTier(monkeypatch):
    """The envelope is written; a tag that cannot be set is only logged."""
    monkeypatch.setattr(
        dataArchiver, "_fdictBuildEnvironmentPayload",
        lambda *tArgs, **dictArgs: {
            "dictContainer": {"sImageDigest": S_PINNED}})
    monkeypatch.setattr(
        environmentSnapshot, "fnWriteEnvironmentJson",
        lambda filesRepo, dictEnvironment: None)

    def _fnInspectFails(sReference):
        raise subprocess.CalledProcessError(1, ["docker", "inspect"])

    monkeypatch.setattr(
        environmentSnapshot, "fsReadContainerName", _fnInspectFails)
    assert dataArchiver._fdictWriteEnvironmentTier(
        "/repo", "envalpha", []) == dataArchiver._fdictTierOutcome()


# ---------------------------------------------------------------------
# Live leg: a real daemon, a real prune, filtered to this test's label.
# ---------------------------------------------------------------------


def _fsBuildTinyImage(sTag, sMarker, sLabel):
    """Build a one-layer image from alpine with a unique marker; return its ID."""
    sDockerfile = (
        "FROM alpine:3.20\n"
        f"LABEL {sLabel}=1\n"
        f"RUN echo {sMarker} > /marker\n"
    )
    subprocess.run(
        ["docker", "build", "-q", "-t", sTag, "-"],
        input=sDockerfile, text=True, check=True, capture_output=True,
        timeout=600,
    )
    return imageBuilder.fsReadImageId(sTag)


def _fbImagePresent(sImageId):
    """True iff the daemon still holds ``sImageId``."""
    return subprocess.run(
        ["docker", "image", "inspect", sImageId], capture_output=True,
    ).returncode == 0


def _fnRemoveQuietly(listReferences):
    """Remove every listed reference, ignoring the ones already gone."""
    for sReference in listReferences:
        subprocess.run(["docker", "rmi", "-f", sReference], capture_output=True)


@pytest.mark.docker_live
def testAPinnedEnvironmentSurvivesARebuildAndAPruneLive():
    """Measured: the unprotected old image is pruned, the pinned one is kept."""
    from tests.testDockerConnectionLive import fnRequireDaemonReachable
    fnRequireDaemonReachable()
    sSuffix = uuid.uuid4().hex[:10]
    sLabel = f"vaibify.test.pinprune{sSuffix}"
    sPinnedRepository = f"envpinned{sSuffix}"
    sControlRepository = f"envcontrol{sSuffix}"
    listCleanup = []
    try:
        sPinnedId = _fsBuildTinyImage(f"{sPinnedRepository}:base", "one", sLabel)
        sControlId = _fsBuildTinyImage(
            f"{sControlRepository}:base", "three", sLabel)
        listCleanup += [sPinnedId, sControlId]
        assert imageBuilder.fbTagPinnedEnvironment(sPinnedRepository, sPinnedId)
        listCleanup.append(f"{sPinnedRepository}:pinned-environment")
        for sRepository, sMarker in ((sPinnedRepository, "two"),
                                     (sControlRepository, "four")):
            listCleanup.append(_fsBuildTinyImage(
                f"{sRepository}:base", sMarker, sLabel))
            listCleanup.append(f"{sRepository}:base")
        subprocess.run(
            ["docker", "image", "prune", "-f", "--filter", f"label={sLabel}"],
            check=True, capture_output=True, timeout=120,
        )
        assert not _fbImagePresent(sControlId), (
            "the prune kept an image whose only tag was moved away; the "
            "gap this protects against did not reproduce")
        assert _fbImagePresent(sPinnedId)
    finally:
        _fnRemoveQuietly(listCleanup)
