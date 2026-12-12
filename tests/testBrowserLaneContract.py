"""The browser lane's Docker fake must stay fail-closed and declared.

Lane 1 is only worth running if its Docker stand-in cannot invent
answers. This suite already carries about twenty hand-rolled Docker
mocks; the most-copied ends in `return (0, "")`, so changing `test -d`
to `[ -d ]` leaves it green. `testDockerConnectionLive.py` records
where that habit led -- mocks that accepted every attribute access
while a real daemon raised `URLSchemeUnknown` on every call.

These tests run in the ordinary suite: they need no browser, and the
property they protect must hold whether or not Playwright is
installed.
"""

import errno
import inspect
import io
import json
import os
import shlex

import pytest

from tests.browser import fakeDockerAdapter


@pytest.mark.falsification
def testTheFakeRaisesRatherThanInventingAnAnswer():
    """Kills: giving the adapter a permissive catch-all return.

    Mutation: replace the ``raise UnmodelledContainerCall`` with
    ``return (0, "")`` -- the exact shape of the mock this one exists
    not to become.
    """
    adapter = fakeDockerAdapter.FailClosedDockerAdapter()
    with pytest.raises(fakeDockerAdapter.UnmodelledContainerCall):
        adapter.ftResultExecuteCommand("cid", "some unmodelled command")


def testEveryModelledCommandNamesItsLaneTwoAssertion():
    """A modelled call with no real-container check is a contract hole.

    Declaring the contract as "whatever Lane 2 happened to exercise"
    would let a conditional path -- an error branch, a retry -- be
    modelled here and never confirmed against a real container. Each
    row must name the assertion that does confirm it.
    """
    listMissing = [
        dictCommand for dictCommand in
        fakeDockerAdapter.LIST_MODELLED_COMMANDS
        if not dictCommand.get("sLaneTwoAssertion", "").strip()
    ]
    assert not listMissing, (
        "These modelled commands name no Lane 2 assertion, so nothing "
        "proves a real container answers them the same way: "
        f"{[d.get('sMatch') for d in listMissing]}"
    )


@pytest.mark.falsification
def testModelledCommandsValidateTheirArgumentsNotJustTheVerb():
    """Kills: matching a command's verb while ignoring its target.

    A substring match on "test -d" answers 0 for *any* path, and on
    "cp -f" for any copy -- semantically wrong calls that a permissive
    mock waves through. Both are scoped to the paths they exist to
    serve, so a probe that has wandered outside the workspace, or a
    copy of something other than the state file, surfaces as an
    unmodelled call.

    Mutation: drop the scope check from ``_ftAnswerDirectoryProbe``.
    """
    adapter = fakeDockerAdapter.FailClosedDockerAdapter()
    with pytest.raises(fakeDockerAdapter.UnmodelledContainerCall):
        adapter.ftResultExecuteCommand("cid", "test -d /etc/shadow")
    with pytest.raises(fakeDockerAdapter.UnmodelledContainerCall):
        adapter.ftResultExecuteCommand(
            "cid", "cp -f /etc/passwd /tmp/stolen",
        )
    # The calls they DO exist for still work.
    assert adapter.ftResultExecuteCommand(
        "cid", f"test -d {fakeDockerAdapter.S_PROJECT_REPO}",
    ) == (0, "")


def testEveryNamedLaneTwoAssertionExists():
    """The named Lane 2 test must be a real test, not a comment.

    Without this, ``sLaneTwoAssertion`` could point at a function
    nobody ever wrote and the "declared contract" would be decorative
    -- the precise failure mode this repository keeps rediscovering:
    a guarantee stated in prose that no code enforces.
    """
    from tests import testContainerAcceptance
    listMissing = [
        dictCommand["sLaneTwoAssertion"]
        for dictCommand in fakeDockerAdapter.LIST_MODELLED_COMMANDS
        if not hasattr(
            testContainerAcceptance, dictCommand["sLaneTwoAssertion"]
        )
    ]
    assert not listMissing, (
        "The fake claims confirmation from Lane 2 tests that do not "
        f"exist in tests/testContainerAcceptance.py: {listMissing}"
    )


def testEveryModelledCommandIsActuallyMatched():
    """The declared contract must not drift from the implementation.

    A row nobody dispatches on is documentation of a capability the
    fake does not have.
    """
    sSource = inspect.getsource(
        fakeDockerAdapter.FailClosedDockerAdapter._ftAnswerModelledCommand
    )
    listUnmatched = [
        dictCommand["sMatch"]
        for dictCommand in fakeDockerAdapter.LIST_MODELLED_COMMANDS
        if dictCommand["sMatch"] not in sSource
    ]
    assert not listUnmatched, (
        "Declared in LIST_MODELLED_COMMANDS but never dispatched on: "
        f"{listUnmatched}"
    )


@pytest.mark.falsification
def testTheFakeDaemonReportsEveryPathMounted():
    """Kills: the fake answering the mount-source read with ``set()``.

    The lane's hub sweeps the ephemeral secret root at startup, and an
    empty answer reads as "no container mounts anything", so every
    secret file past its grace is deleted. That answer, against the
    researcher's real root, is how the lane deleted live secret files
    (2026-10-30). Every path must read as mounted, including one under
    the real secret root and one nobody has ever written.
    """
    setMounted = (
        fakeDockerAdapter.FailClosedDockerAdapter()
        .fsetListMountSourcesOfAllContainers()
    )
    sRealSecretFile = os.path.join(
        os.path.expanduser("~"), ".vaibify", "tmp", "vc_secret_name_x.tmp")
    assert sRealSecretFile in setMounted
    assert "/an/arbitrary/path/never/written" in setMounted


def testTheFakeKeepsContainerNameDistinctFromId():
    """name != id, for the reason AGENTS.md records.

    The owner-of-record map is name-keyed while every URL carries the
    id; a fixture with name == id once hid a bug that would have closed
    every real hub session.
    """
    assert (
        fakeDockerAdapter.S_CONTAINER_NAME
        != fakeDockerAdapter.S_CONTAINER_ID
    )
    dictContainer = (
        fakeDockerAdapter.FailClosedDockerAdapter()
        .flistGetRunningContainers()[0]
    )
    assert dictContainer["sName"] != dictContainer["sContainerId"]


@pytest.mark.falsification
def testTheStreamedExecAlsoRaisesRatherThanInventingAnAnswer():
    """The STREAMED exec API must be as fail-closed as the ordinary one.

    THE GENERAL RULE. The fake models two container-exec surfaces:
    ``ftResultExecuteCommand`` (blocking) and
    ``ftRunInContainerStreamed`` (streamed, used by the pipeline
    runner). ``testTheFakeRaisesRatherThanInventingAnAnswer`` proves the
    blocking one fails closed, but the streamed one currently accepts ANY
    command and returns ``iExitCode=0`` — a catch-all return, precisely
    the permissive-mock shape this suite exists to forbid. A step whose
    real command would fail (a failing test, a missing binary) would look
    green through the streamed path, so the browser lane could pass while
    modelling a success that never happened.

    Both exec APIs must answer only their modelled commands and raise
    ``UnmodelledContainerCall`` otherwise. This currently FAILS because
    the streamed method returns 0 instead of raising; it passes once the
    streamed path is routed through the same modelled-command contract.

    Kills: in fakeDockerAdapter.ftRunInContainerStreamed, replace
    ``iExitCode, sStdout = self._ftAnswerModelledCommand(sCommand)`` with
    a constant ``(0, "ok")``, restoring the catch-all that answers any
    streamed command with a green exit.
    """
    adapter = fakeDockerAdapter.FailClosedDockerAdapter()
    with pytest.raises(fakeDockerAdapter.UnmodelledContainerCall):
        adapter.ftRunInContainerStreamed(
            "cid", "some unmodelled streamed command",
        )


@pytest.mark.falsification
def testTheLaneHubNeverAsksTheRealDaemonAboutEgress(monkeypatch):
    """Kills: leaving the lane hub's egress commands on the real daemon.

    The lane's hub ran its egress reconcile with the real ``docker``
    and a throwaway registry, and removed the proxy of a developer's
    running sealed container. Its egress commands must be refused for
    the hub's whole life. Mutation: drop the ``_fprocessDocker`` patch
    from ``_fcontextKeepHubHooksOffTheRealDaemon``; the reconcile then
    reaches the stand-in for the real daemon below.
    """
    from tests.browser import conftest as laneConftest
    from vaibify.docker import projectEgress
    from vaibify.docker.egressProxy import EgressSetupError
    from vaibify.gui import projectEgressLifecycle

    listReached = []

    def fnStandInForTheRealDaemon(listArguments, fTimeoutSeconds=None):
        listReached.append(list(listArguments))
        raise AssertionError("the lane hub reached the real daemon")

    monkeypatch.setattr(projectEgress, "_fprocessDocker", fnStandInForTheRealDaemon)
    with laneConftest._fcontextKeepHubHooksOffTheRealDaemon():
        with pytest.raises(EgressSetupError):
            projectEgressLifecycle.fdictReconcileProjectEgress()
    assert listReached == []


def testTheLaneHubHoldsEveryStateStoreRedirect(tmp_path):
    """Every declared store lands in the lane's home while the hub lives."""
    import importlib
    from tests.conftest import (
        T_REDIRECTED_STATE_STORES, fcontextRedirectEveryStateStore,
        fsRedirectedStorePath,
    )
    with fcontextRedirectEveryStateStore(str(tmp_path)):
        for tStoreRedirect in T_REDIRECTED_STATE_STORES:
            valueStore = getattr(
                importlib.import_module(tStoreRedirect.sModule),
                tStoreRedirect.sAttribute)
            sPath = valueStore() if callable(valueStore) else valueStore
            assert sPath == fsRedirectedStorePath(str(tmp_path), tStoreRedirect)


def _fsBuildCandidateRepositoryProbe(jsonCandidates):
    return ("python3 -I -c "
        + shlex.quote(fakeDockerAdapter.S_REPOSITORY_PROBE_SCRIPT)
        + " <<< " + shlex.quote(json.dumps(jsonCandidates)))


def testTheRepositoryProbeUsesExistingParentsAndNearestSeededGit():
    from vaibify.gui import workflowManager
    connectionDocker = fakeDockerAdapter.FailClosedDockerAdapter()
    sProject = fakeDockerAdapter.S_PROJECT_REPO
    sSecond = "/workspace/secondProject"
    sNested = sProject + "/nestedProject"
    connectionDocker.setWorkspaceRepositories.update({"secondProject", "browserLaneProject/nestedProject"})
    for sDirectory in [sProject + "/Generate", sSecond + "/flows", sNested + "/flows",
            "/workspace/foreignProject/flows", "/workspace/browserLaneProjectSuffix/flows"]:
        connectionDocker.fnSeedDirectory(sDirectory)
    sKnown = fakeDockerAdapter.S_WORKFLOW_PATH
    sMissing = sProject + "/.vaibify/workflows/missing.json"
    sQuotedUnicode = sProject + "/quote'caf\u00e9.json"
    listCandidates = [sKnown, sMissing, sQuotedUnicode, sProject + "/new.json", sProject + "/Generate/new.json",
        sProject + "/absentParent/project.json", "/workspace/foreignProject/flows/project.json",
        "/workspace/browserLaneProjectSuffix/flows/project.json", sSecond + "/flows/project.json",
        sNested + "/flows/project.json", "project.json", ""]
    dictExpected = {sKnown: sProject, sMissing: sProject, sQuotedUnicode: sProject,
        sProject + "/new.json": sProject,
        sProject + "/Generate/new.json": sProject, sSecond + "/flows/project.json": sSecond,
        sNested + "/flows/project.json": sNested}
    with pytest.raises(FileNotFoundError):
        connectionDocker.fbaFetchFile(fakeDockerAdapter.S_CONTAINER_ID, sMissing)
    assert workflowManager._fdictDetectReposForCandidates(
        connectionDocker, fakeDockerAdapter.S_CONTAINER_ID, listCandidates) == dictExpected
    assert workflowManager._fdictDetectReposForCandidates(
        connectionDocker, fakeDockerAdapter.S_CONTAINER_ID, []) == {}
    assert workflowManager._fdictDetectReposForCandidates(
        connectionDocker, fakeDockerAdapter.S_CONTAINER_ID, [sKnown, sKnown]) == {sKnown: sProject}
    connectionDocker.setWorkspaceRepositories.clear()
    assert workflowManager._fdictDetectReposForCandidates(
        connectionDocker, fakeDockerAdapter.S_CONTAINER_ID, [sKnown]) == {}


@pytest.mark.parametrize("sPoison", ["extra-command", "quoted-operator", "escaped-operator",
    "wrong-python", "changed-script", "invalid-json", "not-list", "non-string", "relative-parent",
    "traversal", "outside", "symlink", "nul-parent", "surrogate-parent", "surrogateescape-parent"])
def testRecognizableRepositoryProbesRefuseUnsupportedWorlds(sPoison):
    connectionDocker = fakeDockerAdapter.FailClosedDockerAdapter()
    sCommand = _fsBuildCandidateRepositoryProbe([fakeDockerAdapter.S_WORKFLOW_PATH])
    if sPoison == "extra-command":
        sCommand += "; echo not-a-probe"
    elif sPoison == "quoted-operator":
        sCommand = sCommand.replace(" <<< ", " '<<<' ", 1)
    elif sPoison == "escaped-operator":
        sCommand = sCommand.replace(" <<< ", r" \<\<\< ", 1)
    elif sPoison == "wrong-python":
        sCommand = sCommand.replace("python3 -I -c", "python3 -E -c", 1)
    elif sPoison == "changed-script":
        sCommand = sCommand.replace("out = {}", "out = {1: 2}", 1)
    elif sPoison == "invalid-json":
        sCommand = ("python3 -I -c " + shlex.quote(fakeDockerAdapter.S_REPOSITORY_PROBE_SCRIPT)
            + " <<< 'not-json'")
    elif sPoison in ("not-list", "non-string"):
        sCommand = _fsBuildCandidateRepositoryProbe({} if sPoison == "not-list" else [1])
    else:
        dictPaths = {"relative-parent": "flows/project.json",
            "traversal": "/workspace/browserLaneProject/../other/project.json",
            "outside": "/outside/project.json",
            "symlink": "/workspace/browserLaneProject/link/project.json",
            "nul-parent": "/workspace/browserLaneProject/absent\x00Parent/x.json",
            "surrogate-parent": "/workspace/browserLaneProject/absent\ud800Parent/x.json",
            "surrogateescape-parent": "/workspace/browserLaneProject/absent\udc80Parent/x.json"}
        if sPoison == "symlink":
            connectionDocker.fnSeedSymlink("/workspace/browserLaneProject/link", "/workspace/other")
        listCandidates = [dictPaths[sPoison]]
        if sPoison in ("nul-parent", "surrogate-parent", "surrogateescape-parent"):
            listCandidates.insert(0, fakeDockerAdapter.S_WORKFLOW_PATH)
        sCommand = _fsBuildCandidateRepositoryProbe(listCandidates)
    with pytest.raises(fakeDockerAdapter.UnmodelledContainerCall):
        connectionDocker.ftResultExecuteCommand(fakeDockerAdapter.S_CONTAINER_ID, sCommand)


def testExactNewProbesRejectForeignContainersOnBothExecSurfaces():
    connectionDocker = fakeDockerAdapter.FailClosedDockerAdapter()
    for sCommand in [_fsBuildCandidateRepositoryProbe([]), fakeDockerAdapter.S_READINESS_PROBE_COMMAND]:
        with pytest.raises(fakeDockerAdapter.UnmodelledContainerCall):
            connectionDocker.ftResultExecuteCommand("foreign-container", sCommand)
        with pytest.raises(fakeDockerAdapter.UnmodelledContainerCall):
            connectionDocker.ftRunInContainerStreamed("foreign-container", sCommand)
    assert connectionDocker.ftResultExecuteCommand("cid", "python3 -I -c 'print(1)'") == (0, "{}")


@pytest.mark.parametrize("iAge,sExpectedStatus", [(-1, "missing"), (0, "missing"),
    (29, "missing"), (30, "stale-image"), (31, "stale-image")])
def testTheReadinessProbeUsesExplicitDirectoryAge(iAge, sExpectedStatus):
    from vaibify.gui.routes import systemRoutes
    connectionDocker = fakeDockerAdapter.FailClosedDockerAdapter()
    connectionDocker._dictFiles.pop(fakeDockerAdapter.S_READY_MARKER_PATH)
    connectionDocker.dictReadinessDirectoryAges[fakeDockerAdapter.S_VAIBIFY_MARKER_DIRECTORY] = iAge
    sCommand = systemRoutes._fsBuildReadinessProbeCommand()
    iCode, sRaw = connectionDocker.ftResultExecuteCommand(fakeDockerAdapter.S_CONTAINER_ID, sCommand)
    assert iCode == 0 and sRaw == "DIR_ONLY " + str(iAge) + "\n"
    assert systemRoutes._ftParseProbeOutput(sRaw)[0] == sExpectedStatus


def testReadinessSharesSeededBytesWritesAbsenceCreationAndReset():
    from vaibify.gui.routes import systemRoutes
    connectionDocker = fakeDockerAdapter.FailClosedDockerAdapter()
    sMarker = fakeDockerAdapter.S_READY_MARKER_PATH
    sDirectory = fakeDockerAdapter.S_VAIBIFY_MARKER_DIRECTORY
    sContainer = fakeDockerAdapter.S_CONTAINER_ID
    sCommand = systemRoutes._fsBuildReadinessProbeCommand()
    baExpected = (b'{"sStatus":"ok","saWarnings":[],"listObservations":[],'
        b'"sEntrypointVersion":"2"}')
    listDirectories = [sDirectory, "/workspace", fakeDockerAdapter.S_PROJECT_REPO,
        fakeDockerAdapter.S_PROJECT_REPO + "/.vaibify",
        fakeDockerAdapter.S_PROJECT_REPO + "/.vaibify/workflows"]
    assert connectionDocker.flistContainerPathsExist(sContainer, listDirectories) == [True] * len(listDirectories)
    assert connectionDocker.flistContainerDirectoriesExist(sContainer, listDirectories) == [True] * len(listDirectories)
    assert connectionDocker.flistContainerDirectoriesExist(
        sContainer, [sMarker, fakeDockerAdapter.S_WORKFLOW_PATH]) == [False, False]
    assert connectionDocker.fbaFetchFile(sContainer, sMarker) == baExpected
    assert connectionDocker.ftResultExecuteCommand(sContainer, sCommand) == (
        0, "MARKER_PRESENT\n" + baExpected.decode())
    connectionDocker.fnSeedFile(sMarker, b"not-json\n")
    assert connectionDocker.ftResultExecuteCommand(sContainer, sCommand) == (0, "MARKER_PRESENT\nnot-json\n")
    connectionDocker.fnWriteFile(sContainer, sMarker, b"written")
    assert connectionDocker.fbaFetchFile(sContainer, sMarker) == b"written"
    connectionDocker.fnSeedFile(sMarker, b"last-seed")
    assert connectionDocker.ftResultExecuteCommand(sContainer, sCommand) == (0, "MARKER_PRESENT\nlast-seed")
    connectionDocker._dictFiles.pop(sMarker)
    connectionDocker.dictReadinessDirectoryAges.clear()
    connectionDocker.setProjectDirectories.discard(sDirectory)
    assert not connectionDocker._fbPathExists(sMarker) and not connectionDocker._fbPathExists(sDirectory)
    assert connectionDocker.flistContainerPathsExist(sContainer, [sMarker, sDirectory]) == [False, False]
    assert connectionDocker.flistContainerDirectoriesExist(sContainer, [sMarker, sDirectory]) == [False, False]
    assert connectionDocker.ftResultExecuteCommand(sContainer, sCommand) == (0, "NOTHING\n")
    assert connectionDocker.ftResultExecuteCommand(sContainer, "mkdir -p " + sDirectory) == (0, "")
    assert connectionDocker._fbPathExists(sDirectory) and not connectionDocker._fbPathExists(sMarker)
    assert connectionDocker.flistContainerDirectoriesExist(sContainer, [sMarker, sDirectory]) == [False, True]
    assert connectionDocker.ftResultExecuteCommand(sContainer, sCommand) == (0, "DIR_ONLY 0\n")
    connectionDocker.fnResetProjectFiles()
    assert connectionDocker.dictProjectFiles == {} and connectionDocker.setProjectDirectories == set()
    assert connectionDocker._fbPathExists(sDirectory) and connectionDocker.fbaFetchFile(sContainer, sMarker) == baExpected
    assert connectionDocker.flistContainerPathsExist(sContainer, listDirectories) == [True] * len(listDirectories)
    assert connectionDocker.flistContainerDirectoriesExist(sContainer, listDirectories) == [True] * len(listDirectories)


@pytest.mark.parametrize("sPoison", ["extra-command", "foreign-path", "changed-order",
    "unknown-age", "boolean-age", "symlink", "missing-parent", "invalid-encoding"])
def testReadinessRefusesMalformedProbesAndUnsupportedFacts(sPoison):
    connectionDocker = fakeDockerAdapter.FailClosedDockerAdapter()
    sCommand = fakeDockerAdapter.S_READINESS_PROBE_COMMAND
    sMarker = fakeDockerAdapter.S_READY_MARKER_PATH
    sDirectory = fakeDockerAdapter.S_VAIBIFY_MARKER_DIRECTORY
    if sPoison == "extra-command":
        sCommand += "; echo not-a-probe"
    elif sPoison == "foreign-path":
        sCommand = sCommand.replace("/workspace/.vaibify", "/workspace/elsewhere")
    elif sPoison == "changed-order":
        sCommand = sCommand.replace("if [ -f", "if [ -d", 1)
    elif sPoison in ("unknown-age", "boolean-age"):
        connectionDocker._dictFiles.pop(sMarker)
        connectionDocker.dictReadinessDirectoryAges[sDirectory] = None if sPoison == "unknown-age" else False
    elif sPoison == "symlink":
        connectionDocker.fnSeedSymlink(sDirectory, "/workspace/elsewhere")
    elif sPoison == "missing-parent":
        connectionDocker.dictReadinessDirectoryAges.clear()
    else:
        connectionDocker.fnWriteFile(fakeDockerAdapter.S_CONTAINER_ID, sMarker, b"\xff")
    with pytest.raises(fakeDockerAdapter.UnmodelledContainerCall):
        connectionDocker.ftResultExecuteCommand(fakeDockerAdapter.S_CONTAINER_ID, sCommand)


def testStreamedReadinessWritesReachEveryFileReader():
    connectionDocker = fakeDockerAdapter.FailClosedDockerAdapter()
    sContainer = fakeDockerAdapter.S_CONTAINER_ID
    sMarker = fakeDockerAdapter.S_READY_MARKER_PATH
    baExpected = b"streamed-marker-bytes"
    connectionDocker.fnWriteFileFromStream(
        sContainer, sMarker, io.BytesIO(baExpected),
        iExpectedBytes=21, bReplaceAllowed=True,
        sAuthorizedRoot="/workspace")
    assert connectionDocker.fbaFetchFile(sContainer, sMarker) == baExpected
    assert b"".join(connectionDocker.fiterReadFileConfined(
        sContainer, sMarker, sAuthorizedRoot="/workspace")) == baExpected
    assert connectionDocker.ftResultExecuteCommand(
        sContainer, fakeDockerAdapter.S_READINESS_PROBE_COMMAND) == (
            0, "MARKER_PRESENT\nstreamed-marker-bytes")
    assert connectionDocker.flistContainerPathsExist(sContainer, [sMarker]) == [True]
    assert connectionDocker.flistContainerDirectoriesExist(sContainer, [sMarker]) == [False]
    assert sMarker not in connectionDocker.dictProjectFiles
    assert connectionDocker.listStreamedWrites == [{
        "sPath": sMarker, "iBytes": 21, "bReplaceAllowed": True,
        "sAuthorizedRoot": "/workspace", "tForbiddenNames": (),
        "bCreateParents": False}]
    connectionDocker._dictFiles.pop(sMarker)
    connectionDocker.fnWriteFileFromStream(
        sContainer, sMarker, io.BytesIO(b"created-marker"),
        iExpectedBytes=14, bReplaceAllowed=False,
        sAuthorizedRoot="/workspace")
    assert connectionDocker.fbaFetchFile(sContainer, sMarker) == b"created-marker"
    assert b"".join(connectionDocker.fiterReadFileConfined(
        sContainer, sMarker, sAuthorizedRoot="/workspace")) == b"created-marker"
    assert connectionDocker.ftResultExecuteCommand(
        sContainer, fakeDockerAdapter.S_READINESS_PROBE_COMMAND) == (
            0, "MARKER_PRESENT\ncreated-marker")
    assert len(connectionDocker.listStreamedWrites) == 2
    assert connectionDocker.listStreamedWrites[-1]["bReplaceAllowed"] is False


def testReadinessNoReplaceRefusesBeforeReadingAStream():
    connectionDocker = fakeDockerAdapter.FailClosedDockerAdapter()
    sContainer = fakeDockerAdapter.S_CONTAINER_ID
    sMarker = fakeDockerAdapter.S_READY_MARKER_PATH
    baExpected = (b'{"sStatus":"ok","saWarnings":[],"listObservations":[],'
        b'"sEntrypointVersion":"2"}')
    fileSource = io.BytesIO(b"must-remain-unread")
    with pytest.raises(fakeDockerAdapter.ContainerWriteExistsError):
        connectionDocker.fnWriteFileFromStream(
            sContainer, sMarker, fileSource, iExpectedBytes=18,
            bReplaceAllowed=False, sAuthorizedRoot="/workspace")
    assert fileSource.tell() == 0
    assert connectionDocker.fbaFetchFile(sContainer, sMarker) == baExpected
    assert b"".join(connectionDocker.fiterReadFileConfined(
        sContainer, sMarker, sAuthorizedRoot="/workspace")) == baExpected
    assert connectionDocker.ftResultExecuteCommand(
        sContainer, fakeDockerAdapter.S_READINESS_PROBE_COMMAND) == (
            0, "MARKER_PRESENT\n" + baExpected.decode())
    assert connectionDocker.dictProjectFiles == {}
    assert connectionDocker.listStreamedWrites == []


@pytest.mark.parametrize("sRefusal", ["short-body", "no-space"])
def testRefusedReadinessStreamsPreserveEveryPreviousByte(sRefusal):
    connectionDocker = fakeDockerAdapter.FailClosedDockerAdapter()
    sContainer = fakeDockerAdapter.S_CONTAINER_ID
    sMarker = fakeDockerAdapter.S_READY_MARKER_PATH
    connectionDocker.fnSeedFile(sMarker, b"before-refused-stream")
    setDirectoriesBefore = set(connectionDocker.setProjectDirectories)
    if sRefusal == "short-body":
        with pytest.raises(fakeDockerAdapter.ContainerWriteRefusedError):
            connectionDocker.fnWriteFileFromStream(
                sContainer, sMarker, io.BytesIO(b"replacement"),
                iExpectedBytes=12, sAuthorizedRoot="/workspace")
    else:
        connectionDocker.iFreeBytes = 10
        with pytest.raises(OSError) as errorFull:
            connectionDocker.fnWriteFileFromStream(
                sContainer, sMarker, io.BytesIO(b"replacement"),
                iExpectedBytes=11, sAuthorizedRoot="/workspace")
        assert errorFull.value.errno == errno.ENOSPC
    assert connectionDocker.fbaFetchFile(sContainer, sMarker) == b"before-refused-stream"
    assert b"".join(connectionDocker.fiterReadFileConfined(
        sContainer, sMarker, sAuthorizedRoot="/workspace")) == b"before-refused-stream"
    assert connectionDocker.ftResultExecuteCommand(
        sContainer, fakeDockerAdapter.S_READINESS_PROBE_COMMAND) == (
            0, "MARKER_PRESENT\nbefore-refused-stream")
    assert connectionDocker.dictReadinessDirectoryAges == {
        fakeDockerAdapter.S_VAIBIFY_MARKER_DIRECTORY: 0}
    assert connectionDocker.setProjectDirectories == setDirectoriesBefore
    assert connectionDocker.dictProjectFiles == {}
    assert connectionDocker.listStreamedWrites == []


def testAReadinessMarkerCannotBecomeAModelledDirectory():
    connectionDocker = fakeDockerAdapter.FailClosedDockerAdapter()
    sContainer = fakeDockerAdapter.S_CONTAINER_ID
    sMarker = fakeDockerAdapter.S_READY_MARKER_PATH
    connectionDocker.fnSeedFile(sMarker, b"existing-regular-marker")
    setDirectoriesBefore = set(connectionDocker.setProjectDirectories)
    with pytest.raises(fakeDockerAdapter.ContainerWriteRefusedError):
        connectionDocker.fnMakeDirectory(
            sContainer, sMarker, sAuthorizedRoot="/workspace")
    assert connectionDocker.setProjectDirectories == setDirectoriesBefore
    assert connectionDocker.flistContainerDirectoriesExist(sContainer, [sMarker]) == [False]
    assert connectionDocker.fbaFetchFile(sContainer, sMarker) == b"existing-regular-marker"
    assert b"".join(connectionDocker.fiterReadFileConfined(
        sContainer, sMarker, sAuthorizedRoot="/workspace")) == b"existing-regular-marker"
    assert connectionDocker.listStreamedWrites == []


def testReadinessWriterInterleavingKeepsOneMarkerAndResetRestoresIt():
    connectionDocker = fakeDockerAdapter.FailClosedDockerAdapter()
    sContainer = fakeDockerAdapter.S_CONTAINER_ID
    sMarker = fakeDockerAdapter.S_READY_MARKER_PATH
    dictPayloads = {"seed": b"seed-v3", "legacy": b"legacy-v3",
        "tar": b"tar-v3", "stream": b"stream-v3"}
    for sWriter, baExpected in dictPayloads.items():
        if sWriter == "seed":
            connectionDocker.fnSeedFile(sMarker, baExpected)
        elif sWriter == "legacy":
            connectionDocker.fnWriteFile(sContainer, sMarker, baExpected)
        elif sWriter == "tar":
            connectionDocker.fnWriteFileViaTar(sContainer, sMarker, baExpected)
        else:
            connectionDocker.fnWriteFileFromStream(
                sContainer, sMarker, io.BytesIO(baExpected),
                iExpectedBytes=9, sAuthorizedRoot="/workspace")
        assert connectionDocker.fbaFetchFile(sContainer, sMarker) == baExpected
        assert b"".join(connectionDocker.fiterReadFileConfined(
            sContainer, sMarker, sAuthorizedRoot="/workspace")) == baExpected
        assert connectionDocker.ftResultExecuteCommand(
            sContainer, fakeDockerAdapter.S_READINESS_PROBE_COMMAND) == (
                0, "MARKER_PRESENT\n" + baExpected.decode())
        assert sMarker not in connectionDocker.dictProjectFiles
        fileSource = io.BytesIO(b"unread-after-writer")
        with pytest.raises(fakeDockerAdapter.ContainerWriteExistsError):
            connectionDocker.fnWriteFileFromStream(
                sContainer, sMarker, fileSource, bReplaceAllowed=False,
                sAuthorizedRoot="/workspace")
        assert fileSource.tell() == 0
    connectionDocker.fnResetProjectFiles()
    baDefault = (b'{"sStatus":"ok","saWarnings":[],"listObservations":[],'
        b'"sEntrypointVersion":"2"}')
    assert connectionDocker.fbaFetchFile(sContainer, sMarker) == baDefault
    assert b"".join(connectionDocker.fiterReadFileConfined(
        sContainer, sMarker, sAuthorizedRoot="/workspace")) == baDefault
    assert connectionDocker.ftResultExecuteCommand(
        sContainer, fakeDockerAdapter.S_READINESS_PROBE_COMMAND) == (
            0, "MARKER_PRESENT\n" + baDefault.decode())
    assert connectionDocker.dictProjectFiles == {}
    assert connectionDocker.setProjectDirectories == set()
    assert connectionDocker.listStreamedWrites == []


@pytest.mark.parametrize("sState,bImageExists,sDisplay", [
    ("not found", False, "not built"),
    ("exited", False, "not built"),
    ("running", False, "running"),
    ("not found", True, "stopped"),
    ("exited", True, "stopped"),
    ("running", True, "running"),
])
@pytest.mark.parametrize("sStagedCreatedIso", ["", "2000-01-02T03:04:05Z"])
def testLifecycleReadsAndDiscoveryShareExplicitFacts(sState, bImageExists, sDisplay, sStagedCreatedIso):
    from tests.browser import conftest as moduleBrowserConftest
    from vaibify.config import registryManager as moduleRegistryManager
    from vaibify.docker import (
        containerManager as moduleContainerManager,
        imageBuilder as moduleImageBuilder,
    )
    connectionDocker = fakeDockerAdapter.FailClosedDockerAdapter()
    dictFacts = connectionDocker.dictLifecycleFacts[fakeDockerAdapter.S_CONTAINER_NAME]
    dictFacts.update(sState=sState, bImageExists=bImageExists, sStagedCreatedIso=sStagedCreatedIso)
    dictExpectedStatus = {
        "bExists": sState != "not found", "bRunning": sState == "running", "sStatus": sState,
    }
    assert connectionDocker.fdictGetContainerStatus(fakeDockerAdapter.S_CONTAINER_NAME) == dictExpectedStatus
    assert connectionDocker.fbImageExists(fakeDockerAdapter.S_CONTAINER_NAME + ":latest") is bImageExists
    assert connectionDocker.fsReadStagedImageCreatedIso(fakeDockerAdapter.S_CONTAINER_NAME) == sStagedCreatedIso
    assert len(connectionDocker.flistGetRunningContainers()) == (1 if sState == "running" else 0)
    assert len(connectionDocker.flistListAllContainers()) == (0 if sState == "not found" else 1)
    with moduleBrowserConftest._fnIsolateProjectRegistry(), moduleBrowserConftest._fcontextKeepHubHooksOffTheRealDaemon(connectionDocker):
        listProjects = moduleRegistryManager.flistGetAllProjectsWithStatus()
        dictProject = next(dictRow for dictRow in listProjects if dictRow["sName"] == fakeDockerAdapter.S_CONTAINER_NAME)
        assert dictProject["bImageExists"] is bImageExists
        assert dictProject["bRunning"] is (sState == "running")
        assert dictProject["sStatus"] == sDisplay
        assert moduleImageBuilder.fbImageExists(fakeDockerAdapter.S_CONTAINER_NAME + ":latest") is bImageExists
        assert moduleContainerManager.fdictGetContainerStatus(fakeDockerAdapter.S_CONTAINER_NAME) == dictExpectedStatus
        assert moduleImageBuilder.fsReadStagedImageCreatedIso(fakeDockerAdapter.S_CONTAINER_NAME) == sStagedCreatedIso


def testLifecycleStageAndRecordedStartAreFiniteFacts():
    connectionDocker = fakeDockerAdapter.FailClosedDockerAdapter()
    sName = fakeDockerAdapter.S_CONTAINER_NAME
    assert connectionDocker.fsReadStagedImageCreatedIso(sName) == ""
    connectionDocker.dictLifecycleFacts[sName]["sStagedCreatedIso"] = "2000-01-02T03:04:05Z"
    assert connectionDocker.fsReadStagedImageCreatedIso(sName) == "2000-01-02T03:04:05Z"
    dictBefore = {sKey: dict(dictValue) for sKey, dictValue in connectionDocker.dictLifecycleFacts.items()}
    connectionDocker.fnResetProjectFiles()
    assert connectionDocker.dictLifecycleFacts == dictBefore
    with pytest.raises(fakeDockerAdapter.UnmodelledContainerCall):
        connectionDocker.fdictGetContainerStatus("recorded-project")
    connectionDocker.fnRecordContainerStarted("recorded-project", "recorded-container-id")
    assert connectionDocker.fdictGetContainerStatus("recorded-project") == {
        "bExists": True, "bRunning": True, "sStatus": "running"}
    assert connectionDocker.fbImageExists("recorded-project:latest") is True
    assert connectionDocker.fsReadStagedImageCreatedIso("recorded-project") == ""
    assert [(dictRow["sName"], dictRow["sContainerId"]) for dictRow in connectionDocker.flistGetRunningContainers()] == [
        (fakeDockerAdapter.S_CONTAINER_NAME, fakeDockerAdapter.S_CONTAINER_ID),
        ("recorded-project", "recorded-container-id")]


@pytest.mark.parametrize("sMethod,jsonArgument", [
    ("fbImageExists", "foreign:latest"),
    ("fbImageExists", fakeDockerAdapter.S_CONTAINER_NAME + ":rebuilt"),
    ("fbImageExists", fakeDockerAdapter.S_CONTAINER_NAME),
    ("fbImageExists", None),
    ("fbImageExists", True),
    ("fdictGetContainerStatus", "foreign"),
    ("fdictGetContainerStatus", fakeDockerAdapter.S_CONTAINER_ID),
    ("fdictGetContainerStatus", None),
    ("fsReadStagedImageCreatedIso", "foreign"),
    ("fsReadStagedImageCreatedIso", fakeDockerAdapter.S_CONTAINER_ID),
    ("fsReadStagedImageCreatedIso", []),
])
def testLifecycleReadsRefuseForeignOrMalformedInputs(sMethod, jsonArgument):
    connectionDocker = fakeDockerAdapter.FailClosedDockerAdapter()
    with pytest.raises(fakeDockerAdapter.UnmodelledContainerCall):
        getattr(connectionDocker, sMethod)(jsonArgument)


@pytest.mark.parametrize("sField,jsonValue", [
    ("bImageExists", 1),
    ("sState", "ready"),
    ("sContainerId", fakeDockerAdapter.S_CONTAINER_NAME),
    ("sImageIdentity", "sha256:foreign"),
    ("sStagedCreatedIso", None),
    ("sStagedCreatedIso", " trailing "),
    ("sStagedCreatedIso", "line\nbreak"),
])
def testLifecycleReadsRefuseMalformedSharedFacts(sField, jsonValue):
    connectionDocker = fakeDockerAdapter.FailClosedDockerAdapter()
    connectionDocker.dictLifecycleFacts[fakeDockerAdapter.S_CONTAINER_NAME][sField] = jsonValue
    with pytest.raises(fakeDockerAdapter.UnmodelledContainerCall):
        connectionDocker.fbImageExists(fakeDockerAdapter.S_CONTAINER_NAME + ":latest")
    with pytest.raises(fakeDockerAdapter.UnmodelledContainerCall):
        connectionDocker.fdictGetContainerStatus(fakeDockerAdapter.S_CONTAINER_NAME)
    with pytest.raises(fakeDockerAdapter.UnmodelledContainerCall):
        connectionDocker.fsReadStagedImageCreatedIso(fakeDockerAdapter.S_CONTAINER_NAME)
    with pytest.raises(fakeDockerAdapter.UnmodelledContainerCall):
        connectionDocker.flistGetRunningContainers()
    with pytest.raises(fakeDockerAdapter.UnmodelledContainerCall):
        connectionDocker.flistListAllContainers()


@pytest.mark.parametrize("sPoison", ["missing-field", "extra-field", "missing-name", "wrong-map"])
def testLifecycleReadsRefuseIncompleteWorlds(sPoison):
    connectionDocker = fakeDockerAdapter.FailClosedDockerAdapter()
    if sPoison == "missing-field":
        connectionDocker.dictLifecycleFacts[fakeDockerAdapter.S_CONTAINER_NAME].pop("bImageExists")
    elif sPoison == "extra-field":
        connectionDocker.dictLifecycleFacts[fakeDockerAdapter.S_CONTAINER_NAME]["bInvented"] = True
    elif sPoison == "missing-name":
        connectionDocker.dictLifecycleFacts.clear()
    else:
        connectionDocker.dictLifecycleFacts = None
    with pytest.raises(fakeDockerAdapter.UnmodelledContainerCall):
        connectionDocker.fdictGetContainerStatus(fakeDockerAdapter.S_CONTAINER_NAME)
    with pytest.raises(fakeDockerAdapter.UnmodelledContainerCall):
        connectionDocker.flistGetRunningContainers()


def testPublicLifecycleBridgeHasNoNativeFallback(monkeypatch):
    from tests.browser import conftest as moduleBrowserConftest
    from vaibify.docker import (
        containerManager as moduleContainerManager,
        imageBuilder as moduleImageBuilder,
    )
    listUnexpectedReads = []

    def fnRefuseUnexpectedRead(*args, **kwargs):
        listUnexpectedReads.append(1)
        raise AssertionError("the bridge reached a real daemon reader")

    monkeypatch.setattr(moduleImageBuilder, "fbImageExists", fnRefuseUnexpectedRead)
    monkeypatch.setattr(moduleImageBuilder, "fsReadStagedImageCreatedIso", fnRefuseUnexpectedRead)
    monkeypatch.setattr(moduleContainerManager, "fdictGetContainerStatus", fnRefuseUnexpectedRead)
    connectionDocker = fakeDockerAdapter.FailClosedDockerAdapter()
    with moduleBrowserConftest._fcontextKeepHubHooksOffTheRealDaemon(connectionDocker):
        assert moduleImageBuilder.fbImageExists(fakeDockerAdapter.S_CONTAINER_NAME + ":latest") is True
        assert moduleImageBuilder.fsReadStagedImageCreatedIso(fakeDockerAdapter.S_CONTAINER_NAME) == ""
        assert moduleContainerManager.fdictGetContainerStatus(fakeDockerAdapter.S_CONTAINER_NAME) == {
            "bExists": True, "bRunning": True, "sStatus": "running"}
        with pytest.raises(fakeDockerAdapter.UnmodelledContainerCall):
            moduleImageBuilder.fbImageExists("foreign:latest")
        with pytest.raises(fakeDockerAdapter.UnmodelledContainerCall):
            moduleImageBuilder.fsReadStagedImageCreatedIso("foreign")
        with pytest.raises(fakeDockerAdapter.UnmodelledContainerCall):
            moduleContainerManager.fdictGetContainerStatus("foreign")
    assert listUnexpectedReads == []
    assert moduleImageBuilder.fbImageExists is fnRefuseUnexpectedRead
    assert moduleContainerManager.fdictGetContainerStatus is fnRefuseUnexpectedRead


def testTheDefaultDockerRegistryConfigIsRealAndPrivate():
    from tests.browser import conftest as moduleBrowserConftest
    from vaibify.cli.configLoader import fconfigLoadFromPath
    from vaibify.config import (
        registryManager as moduleRegistryManager,
        reachApproval as moduleReachApproval,
    )
    from vaibify.docker import containerManager as moduleContainerManager
    with moduleBrowserConftest._fnIsolateProjectRegistry() as sHome:
        dictProject = moduleRegistryManager.fdictGetProject(fakeDockerAdapter.S_CONTAINER_NAME)
        sPath = dictProject["sConfigPath"]
        assert os.path.commonpath([sHome, sPath]) == sHome
        configProject = fconfigLoadFromPath(sPath)
        assert configProject.sProjectName == fakeDockerAdapter.S_CONTAINER_NAME
        assert dictProject["sContainerName"] == fakeDockerAdapter.S_CONTAINER_NAME
        assert os.path.isfile(sPath)
        assert configProject.sNetworkMode == "isolated"
        moduleContainerManager._fnRequireStatedNetworkMode(configProject)
        assert moduleReachApproval.fbConfigurationWidensReach(configProject) is False
        with open(sPath, encoding="utf-8") as fileConfig:
            sConfig = fileConfig.read()
        assert sConfig.count("networkMode: isolated\n") == 1
        with open(sPath, "w", encoding="utf-8") as fileConfig:
            fileConfig.write(sConfig.replace("networkMode: isolated\n", "", 1))
        configUnstated = fconfigLoadFromPath(sPath)
        with pytest.raises(RuntimeError, match="names no networkMode"):
            moduleContainerManager._fnRequireStatedNetworkMode(configUnstated)
        os.unlink(sPath)
        with pytest.raises(ValueError):
            fconfigLoadFromPath(sPath)
    assert not os.path.exists(sHome)


def testThePageLifecycleBridgeRunsAfterTheOrdinaryDaemonStubs(monkeypatch):
    from argparse import Namespace
    from tests.browser import conftest as moduleBrowserConftest
    from vaibify.config import registryManager as moduleRegistryManager
    from vaibify.docker import (
        containerManager as moduleContainerManager,
        imageBuilder as moduleImageBuilder,
    )
    monkeypatch.setattr(moduleImageBuilder, "fbImageExists", lambda sName: False)
    monkeypatch.setattr(moduleImageBuilder, "fsReadStagedImageCreatedIso", lambda sName: "")
    monkeypatch.setattr(moduleContainerManager, "fdictGetContainerStatus", lambda sName: {
        "bExists": False, "bRunning": False, "sStatus": "",
    })
    connectionDocker = fakeDockerAdapter.FailClosedDockerAdapter()
    namespaceHub = Namespace(adapterDocker=connectionDocker)
    fnApplyBridge = inspect.unwrap(
        moduleBrowserConftest.fnKeepBrowserLifecycleReadsOnTheDeclaredAdapter,
    )
    assert "fnStubTheDockerBinaryStatusProbes" in inspect.signature(fnApplyBridge).parameters
    assert "fnKeepBrowserLifecycleReadsOnTheDeclaredAdapter" in inspect.signature(
        moduleBrowserConftest.pageDashboard,
    ).parameters
    with moduleBrowserConftest._fnIsolateProjectRegistry():
        dictBefore = next(dictProject for dictProject in moduleRegistryManager.flistGetAllProjectsWithStatus()
            if dictProject["sName"] == fakeDockerAdapter.S_CONTAINER_NAME)
        assert dictBefore["bImageExists"] is False and dictBefore["bRunning"] is False
        fnApplyBridge(fnStubTheDockerBinaryStatusProbes=None, serverHub=namespaceHub, monkeypatch=monkeypatch)
        dictAfter = next(dictProject for dictProject in moduleRegistryManager.flistGetAllProjectsWithStatus()
            if dictProject["sName"] == fakeDockerAdapter.S_CONTAINER_NAME)
        assert dictAfter["bImageExists"] is True and dictAfter["bRunning"] is True
        assert dictAfter["sStatus"] == "running"
        assert moduleImageBuilder.fbImageExists.__self__ is connectionDocker
        assert moduleImageBuilder.fsReadStagedImageCreatedIso.__self__ is connectionDocker
        assert moduleContainerManager.fdictGetContainerStatus.__self__ is connectionDocker
        connectionDocker.dictLifecycleFacts[fakeDockerAdapter.S_CONTAINER_NAME]["sState"] = "exited"
        connectionDocker.dictLifecycleFacts[fakeDockerAdapter.S_CONTAINER_NAME]["bImageExists"] = False
        connectionDocker.dictLifecycleFacts[fakeDockerAdapter.S_CONTAINER_NAME]["sStagedCreatedIso"] = "2000-01-01T00:00:00Z"
        assert moduleImageBuilder.fbImageExists(fakeDockerAdapter.S_CONTAINER_NAME + ":latest") is False
        assert moduleContainerManager.fdictGetContainerStatus(fakeDockerAdapter.S_CONTAINER_NAME)["bRunning"] is False
        assert moduleImageBuilder.fsReadStagedImageCreatedIso(fakeDockerAdapter.S_CONTAINER_NAME) == "2000-01-01T00:00:00Z"
        with pytest.raises(fakeDockerAdapter.UnmodelledContainerCall):
            moduleImageBuilder.fbImageExists("foreign:latest")
        with pytest.raises(fakeDockerAdapter.UnmodelledContainerCall):
            moduleContainerManager.fdictGetContainerStatus("foreign")
        with pytest.raises(fakeDockerAdapter.UnmodelledContainerCall):
            moduleImageBuilder.fsReadStagedImageCreatedIso("foreign")


def testLifecycleReadDeclarationsNameTheActualPublicApiWitness():
    from tests import testContainerAcceptance as moduleContainerAcceptance
    setMethods = {"fbImageExists", "fsReadStagedImageCreatedIso", "fdictGetContainerStatus"}
    listDeclarations = [dictRow for dictRow in fakeDockerAdapter.LIST_MODELLED_FILE_OPERATIONS
        if dictRow["sMethod"] in setMethods]
    assert {dictRow["sMethod"] for dictRow in listDeclarations} == setMethods
    for dictRow in listDeclarations:
        assert dictRow["sLaneTwoAssertion"] == "testRealContainerPublicLifecycleReadsMatchKnownFacts"
        assert callable(getattr(moduleContainerAcceptance, dictRow["sLaneTwoAssertion"]))


@pytest.mark.parametrize("sCallShape", ["positional", "mixed", "keywords"])
def testConvertedIdentityIsAdmittedAfterTheUnchangedOriginalReturns(monkeypatch, sCallShape):
    from tests.browser import conftest as moduleBrowserConftest
    from vaibify.config import registryManager as moduleRegistryManager
    listCalls = []
    fnOriginal = moduleRegistryManager.fnConvertProjectToContainer

    def fnRecordOriginalCall(*args, **kwargs):
        listCalls.append((args, kwargs))
        fnOriginal(*args, **kwargs)

    monkeypatch.setattr(moduleRegistryManager, "fnConvertProjectToContainer", fnRecordOriginalCall)
    connectionDocker = fakeDockerAdapter.FailClosedDockerAdapter()
    sNewName = "converted-lifecycle-project"
    dictImageSource = {"sSource": "archive"}
    dictImageTrust = {"sChoice": "inspect"}
    dictPendingSeed = {"saPaths": []}
    dictReachApproval = {"sFingerprint": "fixture"}
    with moduleBrowserConftest._fnIsolateProjectRegistry(), moduleBrowserConftest._fcontextKeepHubHooksOffTheRealDaemon(connectionDocker):
        assert sNewName not in connectionDocker.dictLifecycleFacts
        tAllArguments = (moduleBrowserConftest.S_HOST_PROJECT_READY, sNewName,
            dictImageSource, dictImageTrust, dictPendingSeed, dictReachApproval)
        saKeys = ("sOldName", "sNewName", "dictImageSource", "dictImageTrust", "dictPendingSeed", "dictReachApproval")
        iPositional = 6 if sCallShape == "positional" else 3 if sCallShape == "mixed" else 0
        tArguments = tAllArguments[:iPositional]
        dictKeywords = dict(zip(saKeys[iPositional:], tAllArguments[iPositional:]))
        assert moduleRegistryManager.fnConvertProjectToContainer(*tArguments, **dictKeywords) is None
        assert listCalls == [(tArguments, dictKeywords)]
        for iIndex, dictExpected in enumerate((dictImageSource, dictImageTrust, dictPendingSeed, dictReachApproval), 2):
            if iIndex < iPositional:
                assert listCalls[0][0][iIndex] is dictExpected
            else:
                assert listCalls[0][1][saKeys[iIndex]] is dictExpected
        assert moduleRegistryManager.fdictGetProject(sNewName)["sMode"] == "container"
        assert connectionDocker.dictLifecycleFacts[sNewName] == {
            "sContainerId": "", "sImageIdentity": "", "bImageExists": False,
            "sState": "not found", "sStagedCreatedIso": ""}
        assert connectionDocker.fdictGetContainerStatus(sNewName) == {
            "bExists": False, "bRunning": False, "sStatus": "not found"}
        assert connectionDocker.fbImageExists(sNewName + ":latest") is False
        assert connectionDocker.fsReadStagedImageCreatedIso(sNewName) == ""
        connectionDocker.fnRecordContainerStarted(sNewName, "converted-container-id")
        assert connectionDocker.fdictGetContainerStatus(sNewName) == {
            "bExists": True, "bRunning": True, "sStatus": "running"}
        assert connectionDocker.fbImageExists(sNewName + ":latest") is True
        assert connectionDocker.fsReadStagedImageCreatedIso(sNewName) == ""
    assert moduleRegistryManager.fnConvertProjectToContainer is fnRecordOriginalCall


@pytest.mark.parametrize("sCase", ["missing-host", "non-host", "registry-collision"])
def testFailedOriginalConversionAdmitsNoLifecycleFact(sCase):
    from tests.browser import conftest as moduleBrowserConftest
    from vaibify.config import registryManager as moduleRegistryManager
    connectionDocker = fakeDockerAdapter.FailClosedDockerAdapter()
    dictBefore = {sName: dict(dictFacts) for sName, dictFacts in connectionDocker.dictLifecycleFacts.items()}
    with moduleBrowserConftest._fnIsolateProjectRegistry(), moduleBrowserConftest._fcontextKeepHubHooksOffTheRealDaemon(connectionDocker):
        sOldName = ("missing-host" if sCase == "missing-host" else
            fakeDockerAdapter.S_CONTAINER_NAME if sCase == "non-host" else moduleBrowserConftest.S_HOST_PROJECT_READY)
        sNewName = fakeDockerAdapter.S_CONTAINER_NAME if sCase == "registry-collision" else "refused-lifecycle-project"
        with pytest.raises(KeyError if sCase == "missing-host" else ValueError):
            moduleRegistryManager.fnConvertProjectToContainer(sOldName=sOldName, sNewName=sNewName)
        assert connectionDocker.dictLifecycleFacts == dictBefore
        assert moduleRegistryManager.fdictGetProject(moduleBrowserConftest.S_HOST_PROJECT_READY)["sMode"] == "host"
        with pytest.raises(fakeDockerAdapter.UnmodelledContainerCall):
            connectionDocker.fdictGetContainerStatus("refused-lifecycle-project")


def testConvertedIdentityPreservesExistingRunningAndStagedFacts():
    from tests.browser import conftest as moduleBrowserConftest
    from vaibify.config import registryManager as moduleRegistryManager
    connectionDocker = fakeDockerAdapter.FailClosedDockerAdapter()
    sName = "existing-lifecycle-project"
    connectionDocker.fnRecordContainerStarted(sName, "existing-container-id")
    connectionDocker.dictLifecycleFacts[sName]["sStagedCreatedIso"] = "2000-01-02T03:04:05Z"
    dictExisting = connectionDocker.dictLifecycleFacts[sName]
    dictBefore = dict(dictExisting)
    with moduleBrowserConftest._fnIsolateProjectRegistry(), moduleBrowserConftest._fcontextKeepHubHooksOffTheRealDaemon(connectionDocker):
        moduleRegistryManager.fnConvertProjectToContainer(
            sOldName=moduleBrowserConftest.S_HOST_PROJECT_READY, sNewName=sName)
        assert connectionDocker.dictLifecycleFacts[sName] is dictExisting
        assert connectionDocker.dictLifecycleFacts[sName] == dictBefore
        assert connectionDocker.fsReadStagedImageCreatedIso(sName) == "2000-01-02T03:04:05Z"
        connectionDocker.fnRecordContainerStarted(sName, "replacement-container-id")
        assert connectionDocker.fsReadStagedImageCreatedIso(sName) == "2000-01-02T03:04:05Z"


@pytest.mark.parametrize("jsonProject", [
    None,
    {"sMode": "host", "sName": "foreign", "sContainerName": "foreign"},
    {"sMode": "container", "sName": "foreign", "sContainerName": "different"},
    {"sMode": "container", "sName": "", "sContainerName": ""},
    {"sMode": "container", "sName": "bad/name", "sContainerName": "bad/name"},
    {"sMode": "container", "sName": fakeDockerAdapter.S_CONTAINER_ID,
        "sContainerName": fakeDockerAdapter.S_CONTAINER_ID},
])
def testConvertedFactsRefuseInvalidIdentityWithoutChangingTheWorld(jsonProject):
    connectionDocker = fakeDockerAdapter.FailClosedDockerAdapter()
    dictBefore = {sName: dict(dictFacts) for sName, dictFacts in connectionDocker.dictLifecycleFacts.items()}
    with pytest.raises(fakeDockerAdapter.UnmodelledContainerCall):
        connectionDocker.fnRecordConvertedContainer(jsonProject)
    assert connectionDocker.dictLifecycleFacts == dictBefore
    with pytest.raises(fakeDockerAdapter.UnmodelledContainerCall):
        connectionDocker.fdictGetContainerStatus("foreign")


@pytest.mark.parametrize("sName,sContainerId", [
    ("foreign", fakeDockerAdapter.S_CONTAINER_ID),
    (fakeDockerAdapter.S_CONTAINER_ID, "foreign-container-id"),
    ("foreign", fakeDockerAdapter.S_CONTAINER_NAME),
])
def testStartedIdentityCollisionRefusesBeforeRecording(sName, sContainerId):
    connectionDocker = fakeDockerAdapter.FailClosedDockerAdapter()
    dictBefore = {sName: dict(dictFacts) for sName, dictFacts in connectionDocker.dictLifecycleFacts.items()}
    with pytest.raises(fakeDockerAdapter.UnmodelledContainerCall):
        connectionDocker.fnRecordContainerStarted(sName, sContainerId)
    assert connectionDocker.dictLifecycleFacts == dictBefore
    assert connectionDocker.listStartedContainers == []



def testUnexpectedOriginalConversionFailureAdmitsNothing(monkeypatch):
    from tests.browser import conftest as moduleBrowserConftest
    from vaibify.config import registryManager as moduleRegistryManager

    def fnRefuseOriginal(*args, **kwargs):
        raise OSError("injected registry write refusal")

    monkeypatch.setattr(moduleRegistryManager, "fnConvertProjectToContainer", fnRefuseOriginal)
    connectionDocker = fakeDockerAdapter.FailClosedDockerAdapter()
    dictBefore = {sName: dict(dictFacts) for sName, dictFacts in connectionDocker.dictLifecycleFacts.items()}
    with moduleBrowserConftest._fnIsolateProjectRegistry(), moduleBrowserConftest._fcontextKeepHubHooksOffTheRealDaemon(connectionDocker):
        with pytest.raises(OSError):
            moduleRegistryManager.fnConvertProjectToContainer("old-project", "refused-lifecycle-project")
        assert connectionDocker.dictLifecycleFacts == dictBefore


@pytest.mark.parametrize("sName", [
    "browser-codex", "browser-antigravity", "browser-opencode",
    "browser-cline", "browser-openhands", "browser-pi",
])
def testWizardRegistrationsStayReadableWithoutInventingContainers(sName):
    from tests.browser import conftest as moduleBrowserConftest
    from vaibify.config import registryManager as moduleRegistryManager
    from vaibify.docker import (
        containerManager as moduleContainerManager,
        imageBuilder as moduleImageBuilder,
    )
    connectionOriginal = fakeDockerAdapter.FailClosedDockerAdapter()
    listRunningBefore = connectionOriginal.flistGetRunningContainers()
    listAllBefore = connectionOriginal.flistListAllContainers()
    connectionDocker = moduleBrowserConftest.fconnectionCreateWizardDockerAdapter()
    assert fakeDockerAdapter.S_CONTAINER_NAME != fakeDockerAdapter.S_CONTAINER_ID
    assert connectionDocker.flistGetRunningContainers() == listRunningBefore
    assert connectionDocker.flistListAllContainers() == listAllBefore
    dictBefore = {sKey: dict(dictFacts)
        for sKey, dictFacts in connectionDocker.dictLifecycleFacts.items()}
    with moduleBrowserConftest._fnIsolateProjectRegistry() as sHome, moduleBrowserConftest._fcontextKeepHubHooksOffTheRealDaemon(connectionDocker):
        assert moduleRegistryManager.fdictGetProject(sName) is None
        for sRegisteredName in (sName, "browser-unlisted"):
            sDirectory = os.path.join(sHome, sRegisteredName)
            os.makedirs(sDirectory)
            with open(os.path.join(sDirectory, "vaibify.yml"), "w", encoding="utf-8") as fileConfig:
                fileConfig.write(f"projectName: {sRegisteredName}\nnetworkMode: isolated\n")
            moduleRegistryManager.fnAddProject(sDirectory, sMode="container")
            if sRegisteredName != sName:
                with pytest.raises(fakeDockerAdapter.UnmodelledContainerCall):
                    moduleRegistryManager.flistGetAllProjectsWithStatus()
                continue
            dictEnriched = next(dictProject for dictProject in
                moduleRegistryManager.flistGetAllProjectsWithStatus()
                if dictProject["sName"] == sName)
            assert dictEnriched["sContainerName"] == sName
            assert dictEnriched["bImageExists"] is False
            assert dictEnriched["bRunning"] is False
            assert dictEnriched["sStatus"] == "not built"
            assert dictEnriched["sRebuiltImageIso"] == ""
            assert len(connectionDocker.dictLifecycleFacts) == 7
            assert connectionDocker.dictLifecycleFacts[fakeDockerAdapter.S_CONTAINER_NAME] == (
                connectionOriginal.dictLifecycleFacts[fakeDockerAdapter.S_CONTAINER_NAME])
            assert connectionDocker.dictLifecycleFacts[sName] == {
                "sContainerId": "", "sImageIdentity": "", "bImageExists": False,
                "sState": "not found", "sStagedCreatedIso": "",
            }
        assert moduleImageBuilder.fbImageExists(sName + ":latest") is False
        assert moduleImageBuilder.fsReadStagedImageCreatedIso(sName) == ""
        assert moduleContainerManager.fdictGetContainerStatus(sName) == {
            "bExists": False, "bRunning": False, "sStatus": "not found",
        }
        for sUnknownName in ("browser-unlisted", "browser-codex-extra"):
            with pytest.raises(fakeDockerAdapter.UnmodelledContainerCall):
                moduleImageBuilder.fbImageExists(sUnknownName + ":latest")
            with pytest.raises(fakeDockerAdapter.UnmodelledContainerCall):
                moduleImageBuilder.fsReadStagedImageCreatedIso(sUnknownName)
            with pytest.raises(fakeDockerAdapter.UnmodelledContainerCall):
                moduleContainerManager.fdictGetContainerStatus(sUnknownName)
        assert connectionDocker.dictLifecycleFacts == dictBefore
        assert connectionDocker.flistGetRunningContainers() == listRunningBefore
        assert connectionDocker.flistListAllContainers() == listAllBefore
