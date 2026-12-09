"""Build progress: live tail, duplicate refusal, and lifecycle truth.

The dashboard build used to be a blank spinner holding one POST open
for up to an hour. The progress record these tests cover is what
replaced it, and the properties that matter are the honest ones: the
record must close (with the true outcome) no matter how the build
ends, a second build for the same project must be refused while one
is live — which is also how a reopened tab re-attaches — and every
line shown to the researcher must have passed credential redaction.
"""

import subprocess
import sys
from unittest.mock import patch

import pytest
from fastapi import FastAPI
from starlette.testclient import TestClient

from vaibify.docker import imageBuilder
from vaibify.gui import buildRoutes


@pytest.fixture(autouse=True)
def fixtureClearProgressRecords():
    buildRoutes._DICT_BUILD_PROGRESS.clear()
    yield
    buildRoutes._DICT_BUILD_PROGRESS.clear()


@pytest.fixture
def fixtureClient():
    app = FastAPI()
    buildRoutes.fnRegisterAll(
        app, {"require": lambda *aArgs: None, "docker": None},
    )
    return TestClient(app)


def _fnFakeBuildEmittingLines(
    configProject, sDockerDir, bNoCache=False, sProjectDirectory=None,
):
    """Stand in for fnBuildFromConfig: emit two lines through the sink.

    ``sProjectDirectory`` is asserted, not merely accepted: the hub
    serves projects from its own launch directory, so a build left to
    resolve the directory itself reads an unrelated repository's git
    remote (2026-08-21). A double that swallowed the argument would
    keep passing after the route stopped sending it.
    """
    assert sProjectDirectory, (
        "the route must tell the build which project directory it is "
        "building; without it the build reads the hub's own directory"
    )
    del configProject, sDockerDir, bNoCache
    sinkLocal = imageBuilder._threadLocalBuildSink
    fnLineSink = getattr(sinkLocal, "fnLineSink", None)
    assert fnLineSink is not None, (
        "the route must install the build line sink before building"
    )
    fnLineSink("Step 1/2 : FROM base\n")
    fnLineSink("Step 2/2 : RUN prepare\n")


def _fdictPatchedBuildDependencies(fnBuild):
    """Patch every seam _fnExecuteBuild reaches, returning the managers."""
    return [
        patch(
            "vaibify.gui.registryRoutes._fdictRequireProject",
            return_value={"sConfigPath": "/tmp/unused/vaibify.yml"},
        ),
        patch(
            "vaibify.cli.configLoader.fconfigLoadFromPath",
            return_value=object(),
        ),
        patch(
            "vaibify.cli.configLoader.fsDockerDir",
            return_value="/tmp/unused/docker",
        ),
        patch(
            "vaibify.cli.commandBuild.fnBuildFromConfig",
            side_effect=fnBuild,
        ),
        # The preflight's buildx check reads the chain's Dockerfiles for
        # the loaded config, which these tests replace with a bare object.
        patch(
            "vaibify.docker.imageBuilder.fnRefuseWhenChainNeedsBuildKit",
        ),
    ]


def _fdictRunBuild(fixtureClient, fnBuild, sName="proj"):
    """POST a build with all external seams patched; return the response."""
    listPatches = _fdictPatchedBuildDependencies(fnBuild)
    for managerPatch in listPatches:
        managerPatch.start()
    try:
        return fixtureClient.post(f"/api/containers/{sName}/build")
    finally:
        for managerPatch in listPatches:
            managerPatch.stop()


def test_progress_is_unknown_before_any_build(fixtureClient):
    dictProgress = fixtureClient.get(
        "/api/containers/proj/build/progress"
    ).json()
    assert dictProgress["bKnown"] is False
    assert dictProgress["bLive"] is False


def test_successful_build_records_lines_and_outcome(fixtureClient):
    response = _fdictRunBuild(fixtureClient, _fnFakeBuildEmittingLines)
    assert response.status_code == 200
    dictProgress = fixtureClient.get(
        "/api/containers/proj/build/progress"
    ).json()
    assert dictProgress["bKnown"] is True
    assert dictProgress["bLive"] is False
    assert dictProgress["sOutcome"] == "succeeded"
    assert dictProgress["iLineCount"] == 2
    assert dictProgress["saTailLines"] == [
        "Step 1/2 : FROM base", "Step 2/2 : RUN prepare",
    ]


@pytest.mark.falsification
def test_failed_build_closes_the_record_as_failed(fixtureClient):
    """A dead build must never leave a live record behind.

    A record stuck at bLive=True after the build died would make every
    later build click answer 409 "already running" forever, and a
    re-attached tab would watch a build that no longer exists.

    Kills: In buildRoutes._fnExecuteBuild, drop the
    _fnCloseBuildProgress(dictProgress, "failed") call from the
    BaseException handler.
    """

    def fnExplodingBuild(*taArguments, **dictArguments):
        raise RuntimeError("simulated docker failure")

    response = _fdictRunBuild(fixtureClient, fnExplodingBuild)
    assert response.status_code == 500
    dictProgress = fixtureClient.get(
        "/api/containers/proj/build/progress"
    ).json()
    assert dictProgress["bLive"] is False
    assert dictProgress["sOutcome"] == "failed"


class _BuildFailureWithTail(RuntimeError):
    """A build error carrying Docker's output, as imageBuilder raises it."""

    def __init__(self, sStderrTail):
        super().__init__("Docker command failed (exit 1)")
        self.sStderrTail = sStderrTail


S_ARCHIVE_REFUSAL_TAIL = (
    "#7 419.1 E: Failed to fetch https://archive.example.org/ubuntu/dists/"
    "noble/main/binary-arm64/Packages  503  Service Unavailable "
    "[IP: 192.0.2.10 443]\n"
)


@pytest.mark.falsification
def test_both_routes_to_the_failure_window_carry_one_verdict(fixtureClient):
    """A tab that re-attached says what the requesting tab was told.

    A build outlives its request, so the failure window is reached
    either from the POST's answer or from this record. The record used
    to carry no sentence, so a re-attached tab showed a generic one and
    offered the host diagnosis for a fault on another machine.

    Kills: In buildRoutes._fnExecuteBuild, drop the
    _fnRecordBuildFailureExplanation call, so the record keeps no
    sentence and still offers the diagnosis.
    """

    def fnRefusedBuild(*taArguments, **dictArguments):
        raise _BuildFailureWithTail(S_ARCHIVE_REFUSAL_TAIL)

    listPatches = _fdictPatchedBuildDependencies(fnRefusedBuild)
    listPatches[0] = patch(
        "vaibify.gui.registryRoutes._fdictRequireProject",
        return_value={"sName": "proj",
                      "sConfigPath": "/tmp/unused/vaibify.yml"},
    )
    for managerPatch in listPatches:
        managerPatch.start()
    try:
        response = fixtureClient.post("/api/containers/proj/build")
    finally:
        for managerPatch in listPatches:
            managerPatch.stop()
    assert response.status_code == 500
    dictDetail = response.json()["detail"]
    assert "archive.example.org" in dictDetail["sMessage"]
    assert dictDetail["bOfferDiagnosis"] is False
    dictProgress = fixtureClient.get(
        "/api/containers/proj/build/progress"
    ).json()
    assert dictProgress["sOutcome"] == "failed"
    assert dictProgress["sFailureMessage"] == dictDetail["sMessage"]
    assert dictProgress["bOfferDiagnosis"] is False


def test_a_fault_in_explaining_keeps_the_defaults():
    """The record must close even when its sentence cannot be built."""
    dictProgress = buildRoutes._fdictOpenBuildProgress("proj")
    buildRoutes._fnRecordBuildFailureExplanation(
        dictProgress, RuntimeError("boom"), {})
    assert dictProgress["sFailureMessage"] == ""
    assert dictProgress["bOfferDiagnosis"] is True


def test_config_load_failure_also_closes_the_record(fixtureClient):
    """A failure before the build starts must close the record too.

    The preflight now refuses an unreadable vaibify.yml before any
    record opens, so the file here goes bad between the preflight and
    the worker's own load -- the one way it can still reach the build.
    """
    listPatches = [
        patch(
            "vaibify.gui.registryRoutes._fdictRequireProject",
            return_value={"sConfigPath": "/tmp/unused/vaibify.yml"},
        ),
        patch(
            "vaibify.cli.configLoader.fconfigLoadFromPath",
            side_effect=ValueError("bad vaibify.yml"),
        ),
    ] + [
        patch.object(buildRoutes, sName, return_value=None)
        for sName in ("_fnRefuseUnbuildableConfiguration",
                      "_fnRefuseWhenDaemonDiskIsFull",
                      "_fnRefuseWhenBuildxIsNeeded")
    ] + [patch.object(
        buildRoutes, "_flistHostResourceWarnings", return_value=[])]
    for managerPatch in listPatches:
        managerPatch.start()
    try:
        response = fixtureClient.post("/api/containers/proj/build")
    finally:
        for managerPatch in listPatches:
            managerPatch.stop()
    assert response.status_code == 500
    dictProgress = fixtureClient.get(
        "/api/containers/proj/build/progress"
    ).json()
    assert dictProgress["bLive"] is False
    assert dictProgress["sOutcome"] == "failed"


def test_second_build_is_refused_while_one_is_live(fixtureClient):
    buildRoutes._fdictOpenBuildProgress("proj")
    with patch(
        "vaibify.gui.registryRoutes._fdictRequireProject",
        return_value={"sConfigPath": "/tmp/unused/vaibify.yml"},
    ):
        response = fixtureClient.post("/api/containers/proj/build")
    assert response.status_code == 409
    assert "already running" in response.json()["detail"]["sMessage"]


def test_finished_build_does_not_block_the_next_one(fixtureClient):
    response = _fdictRunBuild(fixtureClient, _fnFakeBuildEmittingLines)
    assert response.status_code == 200
    response = _fdictRunBuild(fixtureClient, _fnFakeBuildEmittingLines)
    assert response.status_code == 200


@pytest.mark.falsification
def test_sink_lines_pass_credential_redaction(tmp_path):
    """Lines reaching the sink must be credential-redacted.

    The build tail shown in the dashboard goes through the same
    redaction the failure tail does; an unredacted sink would put a
    researcher's token on screen (and in any screenshot they share).

    Kills: In imageBuilder._fnOfferLineToSink, hand the sink sLine
    directly instead of fsRedactBuildOutputCredentials(sLine).
    """
    listCaptured = []
    imageBuilder.fnSetThreadBuildLineSink(listCaptured.append)
    try:
        procBuild = subprocess.Popen(
            [
                sys.executable, "-c",
                "import sys; sys.stderr.write("
                "'fetch https://user:secretToken@example.com/repo\\n')",
            ],
            stderr=subprocess.PIPE, text=True, bufsize=1,
        )
        imageBuilder._fsStreamAndCaptureStderr(procBuild)
        procBuild.wait()
    finally:
        imageBuilder.fnSetThreadBuildLineSink(None)
    assert len(listCaptured) == 1
    assert "secretToken" not in listCaptured[0]
    assert "example.com/repo" in listCaptured[0]


def test_sink_failure_does_not_fail_the_stream(capsys):
    """A broken progress display must never break the build itself."""

    def fnExplodingSink(sLine):
        raise ValueError("display gone")

    imageBuilder.fnSetThreadBuildLineSink(fnExplodingSink)
    try:
        procBuild = subprocess.Popen(
            [
                sys.executable, "-c",
                "import sys; sys.stderr.write('one line\\n')",
            ],
            stderr=subprocess.PIPE, text=True, bufsize=1,
        )
        sTail = imageBuilder._fsStreamAndCaptureStderr(procBuild)
        procBuild.wait()
    finally:
        imageBuilder.fnSetThreadBuildLineSink(None)
    assert "one line" in sTail


@pytest.mark.falsification
def test_a_build_naming_an_unknown_python_package_is_refused_before_it_starts(
    fixtureClient,
):
    """The GUI build runs the same name check as the CLI, first.

    The refusal carries a code because the dashboard reads a bare 409
    from this route as "a build is already running" and attaches to
    it; and no progress record opens, so nothing later says a build
    happened.

    Kills: dropping the refusal from the route, under which the build
    runs and pip discovers the name minutes later.
    """
    from types import SimpleNamespace
    from vaibify.cli import pythonPackagePreflight

    listBuilds = []

    def fnBuildNeverExpected(*aArgs, **kwargs):
        listBuilds.append(aArgs)

    listPatches = _fdictPatchedBuildDependencies(fnBuildNeverExpected)
    listPatches[1] = patch(
        "vaibify.cli.configLoader.fconfigLoadFromPath",
        return_value=SimpleNamespace(
            listPythonPackages=["numpy", "matplolib"], sPipInstallFlags="",
        ),
    )
    for managerPatch in listPatches:
        managerPatch.start()
    try:
        with patch.object(
            pythonPackagePreflight, "fbNameExistsOnIndex",
            lambda sName: sName == "numpy",
        ):
            response = fixtureClient.post("/api/containers/proj/build")
    finally:
        for managerPatch in listPatches:
            managerPatch.stop()
    assert response.status_code == 409, response.text
    dictDetail = response.json()["detail"]
    assert "'matplolib'" in dictDetail["sMessage"]
    assert dictDetail["sRefusal"] == buildRoutes.S_REFUSAL_UNKNOWN_PYTHON_PACKAGE
    assert listBuilds == []
    dictProgress = fixtureClient.get(
        "/api/containers/proj/build/progress"
    ).json()
    assert dictProgress["bKnown"] is False


@pytest.mark.falsification
def test_a_build_the_daemon_disk_cannot_hold_is_refused_before_it_starts(
    fixtureClient,
):
    """Kills: dropping the disk refusal from the route, under which the
    build runs for minutes and fails at whichever step next writes."""
    from vaibify.cli import daemonDiskPreflight

    listBuilds = []
    listPatches = _fdictPatchedBuildDependencies(
        lambda *aArgs, **kwargs: listBuilds.append(aArgs),
    )
    for managerPatch in listPatches:
        managerPatch.start()
    try:
        with patch.object(
            daemonDiskPreflight, "fiDaemonFreeDiskBytes", lambda: 0,
        ):
            response = fixtureClient.post("/api/containers/proj/build")
    finally:
        for managerPatch in listPatches:
            managerPatch.stop()
    assert response.status_code == 409, response.text
    dictDetail = response.json()["detail"]
    assert "0.0 GB free" in dictDetail["sMessage"]
    assert dictDetail["sRefusal"] == buildRoutes.S_REFUSAL_DAEMON_DISK_FULL
    assert listBuilds == []
    assert fixtureClient.get(
        "/api/containers/proj/build/progress"
    ).json()["bKnown"] is False


@pytest.mark.falsification
def test_a_build_naming_a_branch_the_remote_lacks_is_refused_before_it_starts(
    fixtureClient,
):
    """Kills: dropping the branch refusal from the route, under which the
    container starts without the repository after the whole build."""
    from types import SimpleNamespace
    from vaibify.cli import repositoryPreflight

    listBuilds = []
    listPatches = _fdictPatchedBuildDependencies(
        lambda *aArgs, **kwargs: listBuilds.append(aArgs),
    )
    listPatches[1] = patch(
        "vaibify.cli.configLoader.fconfigLoadFromPath",
        return_value=SimpleNamespace(listRepositories=[
            {"name": "hextor", "url": "https://host.example/g/hextor",
             "branch": "main"},
        ]),
    )
    for managerPatch in listPatches:
        managerPatch.start()
    try:
        with patch.object(
            repositoryPreflight, "fdictProbeRepositoryBranch",
            lambda sUrl, sBranch, *aArgs, **kwargs: {
                "bBranchExists": False, "sDefaultBranch": "master",
            },
        ):
            response = fixtureClient.post("/api/containers/proj/build")
    finally:
        for managerPatch in listPatches:
            managerPatch.stop()
    assert response.status_code == 409, response.text
    dictDetail = response.json()["detail"]
    assert "'hextor' names branch 'main'" in dictDetail["sMessage"]
    assert "'master'" in dictDetail["sMessage"]
    assert dictDetail["sRefusal"] == buildRoutes.S_REFUSAL_UNKNOWN_REPOSITORY_BRANCH
    assert listBuilds == []


@pytest.mark.falsification
def test_a_preflight_only_request_answers_the_refusals_and_builds_nothing(
    fixtureClient,
):
    """The Rebuild flow asks this before it stops the container, because
    a stop is a `docker rm` and a refusal raised only by the build left
    the researcher with no container and no build (2026-09-21).

    Kills: ignoring bPreflightOnly, under which the request builds.
    """
    listBuilds = []
    listPatches = _fdictPatchedBuildDependencies(
        lambda *aArgs, **kwargs: listBuilds.append(aArgs),
    )
    for managerPatch in listPatches:
        managerPatch.start()
    try:
        response = fixtureClient.post(
            "/api/containers/proj/build?bPreflightOnly=true",
        )
    finally:
        for managerPatch in listPatches:
            managerPatch.stop()
    assert response.status_code == 200, response.text
    assert response.json() == {"bReady": True}
    assert listBuilds == []
    assert fixtureClient.get(
        "/api/containers/proj/build/progress"
    ).json()["bKnown"] is False


def test_a_preflight_only_request_still_refuses(fixtureClient):
    from vaibify.cli import daemonDiskPreflight
    listPatches = _fdictPatchedBuildDependencies(
        lambda *aArgs, **kwargs: None,
    )
    for managerPatch in listPatches:
        managerPatch.start()
    try:
        with patch.object(
            daemonDiskPreflight, "fiDaemonFreeDiskBytes", lambda: 0,
        ):
            response = fixtureClient.post(
                "/api/containers/proj/build?bPreflightOnly=true",
            )
    finally:
        for managerPatch in listPatches:
            managerPatch.stop()
    assert response.status_code == 409
    assert response.json()["detail"]["sRefusal"] == (
        buildRoutes.S_REFUSAL_DAEMON_DISK_FULL
    )


def _fresponseBuildWithConfig(fixtureClient, configProject, dictPatches=None):
    """POST a build with the project's config replaced; return the response."""
    from unittest.mock import patch as patchObject
    listPatches = _fdictPatchedBuildDependencies(
        lambda *aArgs, **kwargs: None,
    )
    listPatches[1] = patchObject(
        "vaibify.cli.configLoader.fconfigLoadFromPath",
        return_value=configProject,
    )
    for managerPatch in listPatches:
        managerPatch.start()
    try:
        with (dictPatches or patchObject(
            "vaibify.gui.buildRoutes.logger",
        )):
            return fixtureClient.post("/api/containers/proj/build")
    finally:
        for managerPatch in listPatches:
            managerPatch.stop()


@pytest.mark.falsification
def test_a_build_naming_an_unpublished_system_package_is_refused(
    fixtureClient,
):
    """Kills: dropping the system-package check from the route's table,
    under which apt discovers the typo after the base image is fetched."""
    from types import SimpleNamespace
    from vaibify.cli import systemPackagePreflight

    response = _fresponseBuildWithConfig(
        fixtureClient,
        SimpleNamespace(
            listSystemPackages=["gcc", "libopnmpi-dev"],
            sBaseImage="ubuntu:24.04",
        ),
        patch.object(
            systemPackagePreflight, "fbPackageExistsInArchive",
            lambda sName, sSeries: sName == "gcc",
        ),
    )
    assert response.status_code == 409, response.text
    dictDetail = response.json()["detail"]
    assert "'libopnmpi-dev'" in dictDetail["sMessage"]
    assert dictDetail["sRefusal"] == (
        buildRoutes.S_REFUSAL_UNKNOWN_SYSTEM_PACKAGE
    )


@pytest.mark.falsification
def test_a_build_on_another_ubuntu_release_is_refused(fixtureClient):
    """Kills: dropping the base-image check from the route's table,
    under which the dashboard builds jammy under noble pins and
    reports the failure from inside the apt step."""
    from types import SimpleNamespace

    response = _fresponseBuildWithConfig(
        fixtureClient,
        SimpleNamespace(
            sBaseImage="ubuntu:22.04",
            features=SimpleNamespace(bGpu=False),
        ),
    )
    assert response.status_code == 409, response.text
    dictDetail = response.json()["detail"]
    assert "ubuntu:22.04" in dictDetail["sMessage"]
    assert dictDetail["sRefusal"] == (
        buildRoutes.S_REFUSAL_UNSUPPORTED_BASE_IMAGE
    )


@pytest.mark.falsification
def test_a_build_whose_fields_cannot_make_a_container_is_refused(
    fixtureClient,
):
    """Kills: dropping the configuration-field check from the route's
    table, under which `apt-get install python3.12.1` reports the typo
    minutes into the build and never names the field."""
    from types import SimpleNamespace

    response = _fresponseBuildWithConfig(
        fixtureClient,
        SimpleNamespace(
            sContainerUser="researcher", sPythonVersion="3.12.1",
            sWorkspaceRoot="/workspace",
        ),
    )
    assert response.status_code == 409, response.text
    dictDetail = response.json()["detail"]
    assert "pythonVersion" in dictDetail["sMessage"]
    assert dictDetail["sRefusal"] == (
        buildRoutes.S_REFUSAL_UNUSABLE_CONFIGURATION
    )


@pytest.mark.falsification
def test_the_legacy_builders_stdout_reaches_the_live_pane():
    """Without buildx, every step is written to STDOUT; the pane must see it.

    Driven through the real launcher with a real process shaped like
    the legacy builder: step lines and command output on stdout, the
    failure sentence on stderr. The pane once showed only the stderr
    deprecation notice for a whole legacy build, and the failure tail
    held the failure sentence without the output that explained it.

    Kills: piping only stderr in _fnRunDockerBuildCapturing.
    """
    sScript = (
        "import sys\n"
        "sys.stderr.write('DEPRECATED: The legacy builder is deprecated\\n')\n"
        "sys.stdout.write('Step 5/37 : RUN apt-get install -y gfortran\\n')\n"
        "sys.stdout.write('E: Unable to locate package gfortran\\n')\n"
        "sys.stdout.flush()\n"
        "sys.stderr.write(\"The command '/bin/sh -c apt-get install' "
        "returned a non-zero code: 100\\n\")\n"
        "sys.exit(100)\n"
    )
    listCaptured = []
    imageBuilder.fnSetThreadBuildLineSink(listCaptured.append)
    try:
        with pytest.raises(RuntimeError) as excinfo:
            imageBuilder._fnRunDockerBuildCapturing([sys.executable, "-c", sScript])
    finally:
        imageBuilder.fnSetThreadBuildLineSink(None)
    sPane = "".join(listCaptured)
    assert "Step 5/37 : RUN apt-get install" in sPane
    assert "Unable to locate package gfortran" in sPane
    sTail = excinfo.value.sStderrTail
    assert "Unable to locate package gfortran" in sTail
    assert "returned a non-zero code: 100" in sTail
