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

import inspect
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
