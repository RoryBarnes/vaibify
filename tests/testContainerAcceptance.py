"""Lane 2: the same questions Lane 1 asks a fake, asked of a container.

Lane 1's Docker adapter models a declared set of container commands.
This file is what makes that contract real: each assertion named in
``fakeDockerAdapter.LIST_MODELLED_COMMANDS`` exists here and puts the
same question to a live container, so a fake that drifts from the
daemon is caught rather than believed.

These are the only tests that speak for the host-to-Docker boundary:
container launch, the real transport, and file ownership on write. Lane
1 says nothing about any of it.

Running them needs a real container:

    export VAIBIFY_ACCEPTANCE_CONTAINER=<name or id>
    python -m pytest tests/testContainerAcceptance.py -m docker

Unset, they skip -- unless ``VAIBIFY_REQUIRE_DOCKER_DAEMON`` is set,
which turns the skip into a failure so the nightly job cannot report
success for having run nothing.
"""

import json
import os
import re
import shlex
import uuid as moduleUuid

import pytest

from tests.testDockerConnectionLive import S_REQUIRE_DAEMON_ENV


pytestmark = pytest.mark.docker

S_ACCEPTANCE_CONTAINER_ENV = "VAIBIFY_ACCEPTANCE_CONTAINER"
S_ACCEPTANCE_REPO_ENV = "VAIBIFY_ACCEPTANCE_REPO"


def _fsAcceptanceRepo():
    """Return the seeded project repo path inside the container.

    Deliberately NOT ``/workspace``. That is a Docker-managed named
    volume and the workflow discovery root, never itself a repository
    -- making it one reintroduces the all-grey-badges bug. The
    bootstrap seeds a real repo one level down and passes its path
    here.
    """
    return os.environ.get(
        S_ACCEPTANCE_REPO_ENV, "/workspace/acceptanceProject",
    )


def _fsRequireAcceptanceContainer():
    """Return the container to drive, or skip/fail per the run's demand."""
    sContainer = os.environ.get(S_ACCEPTANCE_CONTAINER_ENV, "")
    if sContainer:
        return sContainer
    if os.environ.get(S_REQUIRE_DAEMON_ENV):
        pytest.fail(
            f"{S_ACCEPTANCE_CONTAINER_ENV} is unset while "
            f"{S_REQUIRE_DAEMON_ENV} demands live coverage. A lane "
            "that skips itself green is the failure this exists to "
            "prevent."
        )
    pytest.skip(f"{S_ACCEPTANCE_CONTAINER_ENV} not set")


def _fconnectionOpen():
    """Return a real DockerConnection, or skip when no daemon answers."""
    from tests.testDockerConnectionLive import fnRequireDaemonReachable
    fnRequireDaemonReachable()
    from vaibify.docker.dockerConnection import DockerConnection
    return DockerConnection()


def testRealContainerDetectsProjectRepo():
    """`git rev-parse --show-toplevel` answers with a repo path.

    Lane 1's fake returns a fixed path for this command. If a real
    container answers differently -- non-zero, empty, or an error
    string -- every Lane 1 journey that depends on project-repo
    detection is testing a fiction.
    """
    sContainer = _fsRequireAcceptanceContainer()
    connection = _fconnectionOpen()
    sRepo = _fsAcceptanceRepo()
    iCode, sOutput = connection.ftResultExecuteCommand(
        sContainer,
        f"cd {sRepo} && git rev-parse --show-toplevel",
    )
    assert iCode == 0, f"exit {iCode}: {sOutput!r}"
    assert sOutput.strip() == sRepo, (
        f"expected the seeded repo {sRepo!r}, got {sOutput.strip()!r}"
    )


def testRealContainerListsWorkflows():
    """The workflow-discovery find must run and exit cleanly.

    An empty result is acceptable -- a container need not host a
    workflow -- but the command must execute, which is what the fake
    asserts by returning exit 0.
    """
    sContainer = _fsRequireAcceptanceContainer()
    connection = _fconnectionOpen()
    iCode, sOutput = connection.ftResultExecuteCommand(
        sContainer,
        "find /workspace -maxdepth 4 -path '*/.vaibify/workflows/*' "
        "-name '*.json' 2>/dev/null || true",
    )
    assert iCode == 0, f"exit {iCode}: {sOutput!r}"


def testRealContainerHasNoPipelineStateYet():
    """Reading an absent pipeline_state must fail, not fabricate.

    Lane 1's fake returns exit 1 with empty output for this. The
    property that matters is that a missing file is reported as
    missing -- a container that answered 0 with empty output would
    make "no state" indistinguishable from "empty state".
    """
    sContainer = _fsRequireAcceptanceContainer()
    connection = _fconnectionOpen()
    iCode, _sOutput = connection.ftResultExecuteCommand(
        sContainer,
        "cat /workspace/.vaibify/pipeline_state_does_not_exist.json",
    )
    assert iCode != 0, (
        "A missing pipeline-state file was reported as readable."
    )


def testRealContainerProbesDirectories():
    """`test -d` must distinguish a directory from a missing path.

    Lane 1's fake answers 0 for the discovery probe. A container whose
    shell answered 0 for both cases would make workflow discovery
    report directories that are not there.
    """
    sContainer = _fsRequireAcceptanceContainer()
    connection = _fconnectionOpen()
    iPresent, _ = connection.ftResultExecuteCommand(
        sContainer, "test -d /workspace",
    )
    iAbsent, _ = connection.ftResultExecuteCommand(
        sContainer, "test -d /workspace/thisDirectoryDoesNotExist",
    )
    assert iPresent == 0, "an existing directory probed as absent"
    assert iAbsent != 0, "a missing directory probed as present"


def testRealContainerCopiesAndRenamesFiles():
    """`cp -f` and `mv -f` must actually move bytes.

    These carry the atomic state.json save: write a .tmp, back up the
    original, rename over it. Lane 1's fake answers 0 for both; if a
    real container's shell did not honour them, every workflow save
    would report success and change nothing -- state loss that looks
    like success, which is the worst shape this project has.
    """
    sContainer = _fsRequireAcceptanceContainer()
    connection = _fconnectionOpen()
    sDirectory = "/tmp/vaibifyAcceptance"
    connection.ftResultExecuteCommand(
        sContainer, f"mkdir -p {sDirectory}",
    )
    connection.ftResultExecuteCommand(
        sContainer, f"printf 'original' > {sDirectory}/state.json",
    )
    connection.ftResultExecuteCommand(
        sContainer, f"printf 'updated' > {sDirectory}/state.json.tmp",
    )
    iCopy, _ = connection.ftResultExecuteCommand(
        sContainer,
        f"if [ -f '{sDirectory}/state.json' ]; then cp -f "
        f"'{sDirectory}/state.json' '{sDirectory}/state.json.bak'; fi",
    )
    iMove, _ = connection.ftResultExecuteCommand(
        sContainer,
        f"mv -f '{sDirectory}/state.json.tmp' "
        f"'{sDirectory}/state.json'",
    )
    assert iCopy == 0 and iMove == 0
    _iCode, sLive = connection.ftResultExecuteCommand(
        sContainer, f"cat {sDirectory}/state.json",
    )
    _iCode, sBackup = connection.ftResultExecuteCommand(
        sContainer, f"cat {sDirectory}/state.json.bak",
    )
    assert sLive.strip() == "updated", (
        f"the rename did not take effect: {sLive!r}"
    )
    assert sBackup.strip() == "original", (
        f"the backup did not capture the previous state: {sBackup!r}"
    )
    connection.ftResultExecuteCommand(
        sContainer, f"rm -rf {sDirectory}",
    )


def testRealContainerMakesDirectories():
    """`mkdir -p` must create nested directories and be idempotent.

    It carries the state-directory bootstrap: the first state.json
    save in a legacy root-layout repo runs ``mkdir -p
    <repo>/.vaibify`` before writing, and every later save repeats it
    against the existing directory. Lane 1's fake answers 0 for both
    shapes; a shell where either failed would crash the very save
    that records run results.
    """
    sContainer = _fsRequireAcceptanceContainer()
    connection = _fconnectionOpen()
    sDirectory = "/tmp/vaibifyAcceptanceMkdir/.vaibify"
    iFirst, _ = connection.ftResultExecuteCommand(
        sContainer, f"mkdir -p '{sDirectory}'",
    )
    iProbe, _ = connection.ftResultExecuteCommand(
        sContainer, f"test -d '{sDirectory}'",
    )
    iRepeat, _ = connection.ftResultExecuteCommand(
        sContainer, f"mkdir -p '{sDirectory}'",
    )
    assert (iFirst, iProbe, iRepeat) == (0, 0, 0), (
        "mkdir -p must create the directory once and answer 0 again "
        f"on repeat: first={iFirst} probe={iProbe} repeat={iRepeat}"
    )
    connection.ftResultExecuteCommand(
        sContainer, "rm -rf /tmp/vaibifyAcceptanceMkdir",
    )


def testRealContainerReportsItsContainerUser():
    """`printenv CONTAINER_USER` must name the unprivileged user.

    Lane 1's fake answers "researcher". The value drives file
    ownership on host-to-container writes, so an empty answer here is
    how files start landing root-owned and the in-container agent
    stops being able to edit them.
    """
    sContainer = _fsRequireAcceptanceContainer()
    connection = _fconnectionOpen()
    iCode, sUser = connection.ftResultExecuteCommand(
        sContainer, "printenv CONTAINER_USER",
    )
    assert iCode == 0, f"exit {iCode}"
    assert sUser.strip(), "CONTAINER_USER is empty in the container"
    assert sUser.strip() != "root", (
        "CONTAINER_USER is root; the unprivileged-user protection is "
        "not in effect."
    )


def testRealContainerStatsAndFingerprints():
    """The poll's two typed reads must work in a real container.

    Lane 1's fake answers these with synthetic mtimes and a constant
    fingerprint, and the whole staleness model rests on them: if the
    stat batch or the hash misbehaves in a real container, every step
    reads as fresh forever and the dashboard silently stops reporting
    invalidation.

    Driven through the ADAPTERS rather than through composed shell,
    which is the point of the migration this test followed. It ran
    ``stat -c '%n %Y'`` and ``sha256sum`` before — GNU spellings a BSD
    userland does not have — and, more to the point, the poll issues no
    command at all now: a probe of the old command text would verify a
    mechanism the product does not use.
    """
    sContainer = _fsRequireAcceptanceContainer()
    connection = _fconnectionOpen()
    connection.ftResultExecuteCommand(
        sContainer, "printf 'x' > /tmp/vaibifyStatProbe",
    )
    dictMtimes = connection.fdictStatPathMtimes(
        sContainer, ["/tmp/vaibifyStatProbe", "/tmp/vaibifyNoSuchFile"],
    )
    assert list(dictMtimes) == ["/tmp/vaibifyStatProbe"], (
        f"absent paths must be omitted, not reported: {dictMtimes}"
    )
    assert dictMtimes["/tmp/vaibifyStatProbe"].isdigit(), (
        f"mtime is not an integer string: {dictMtimes!r}"
    )
    sFingerprint = connection.fsHashContainerFileSha256(
        sContainer, "/tmp/vaibifyStatProbe",
    )
    assert len(sFingerprint) == 64, (
        f"fingerprint is not a sha256 hex digest: {sFingerprint!r}"
    )
    assert connection.fsHashContainerFileSha256(
        sContainer, "/tmp/vaibifyNoSuchFile",
    ) == "", (
        "an absent file must answer the empty string, which the reload "
        "detector reads as 'cannot compare'"
    )
    connection.ftResultExecuteCommand(
        sContainer, "rm -f /tmp/vaibifyStatProbe",
    )


def testRealContainerRunsPython3OverStdin():
    """`python3 -c` scripts must run and return their stdout.

    Three separate helpers ride this path -- the conftest-version
    scan, marker-directory creation, and the marker copy -- and the
    first parses stdout as JSON. A container without python3, or one
    whose stdin is empty, fails all three at once. That second case
    has bitten before: a heredoc without `-i` runs python on empty
    stdin and exits 0, which looks exactly like success.
    """
    sContainer = _fsRequireAcceptanceContainer()
    connection = _fconnectionOpen()
    iCode, sOutput = connection.ftResultExecuteCommand(
        sContainer,
        "python3 -c 'import json; print(json.dumps({\"ok\": True}))'",
    )
    assert iCode == 0, f"exit {iCode}: {sOutput!r}"
    assert json.loads(sOutput.strip()) == {"ok": True}


# ----------------------------------------------------------------------
# L3 tier 5: the rerun's hash compare, against a real container
#
# The host-side suite (tests/testRerunVerifiesWhatItRan.py) drives these
# same four conditions through a shell stand-in. What it cannot speak
# for is the real transport: ContainerRepoFiles hashes by shipping a
# base64-embedded python3 script over docker exec and parsing one JSON
# blob back. If that round trip returns nothing, every hash reads None,
# every entry "diverges", and tier 5 becomes an unconditional FAIL that
# looks like diligence. These assertions are what make the stand-in's
# answers a contract rather than a hope.
# ----------------------------------------------------------------------


S_RERUN_ACCEPTANCE_ROOT = "/tmp/vaibifyRerunAcceptance"


def _fnRunInContainer(connection, sContainer, sCommand):
    """Run one shell command in the container, failing loudly on non-zero."""
    iCode, sOutput = connection.ftResultExecuteCommand(sContainer, sCommand)
    assert iCode == 0, f"setup command failed ({iCode}): {sCommand}\n{sOutput}"
    return sOutput


def _fnSeedRerunRepo(connection, sContainer, sRepo, sWorkflowName):
    """Create a git repo with one pinned artefact and one workflow file."""
    _fnRunInContainer(
        connection, sContainer,
        f"rm -rf {sRepo} && mkdir -p {sRepo}/.vaibify/workflows "
        f"&& cd {sRepo} && git init -q . "
        f"&& printf 'answer = 42\\n' > result.txt "
        f"&& sha256sum result.txt | "
        f"awk '{{print $1\"  \"$2}}' > MANIFEST.sha256 "
        f"&& printf '{{\"sWorkflowName\": \"{sWorkflowName}\", "
        f"\"listSteps\": []}}' > .vaibify/workflows/project.json",
    )


def _ffilesForContainerRepo(connection, sContainer, sRepo):
    """Return a ContainerRepoFiles rooted at a container-side repo."""
    from vaibify.reproducibility.repoFiles import ContainerRepoFiles
    return ContainerRepoFiles(connection, sContainer, sRepo)


def testRealContainerRerunSeesUnchangedArtefactsAsMatching():
    """The control: an untouched container repo must hash clean.

    Without this, the three failure assertions below would be satisfied
    by a transport that returns nothing at all -- a tier 5 that fails
    everything is no more honest than one that passes everything.
    """
    from vaibify.reproducibility.rerunVerification import (
        fdictSnapshotExpectedManifest, fdictVerifyRerunOutputs,
    )
    sContainer = _fsRequireAcceptanceContainer()
    connection = _fconnectionOpen()
    sRepo = f"{S_RERUN_ACCEPTANCE_ROOT}/Clean"
    _fnSeedRerunRepo(connection, sContainer, sRepo, "Clean")
    filesRepo = _ffilesForContainerRepo(connection, sContainer, sRepo)
    dictExpected = fdictSnapshotExpectedManifest(filesRepo)
    assert dictExpected["bReadable"], (
        "MANIFEST.sha256 could not be read back over docker exec"
    )
    assert len(dictExpected["listEntries"]) == 1
    dictOutcome = fdictVerifyRerunOutputs(filesRepo, True, dictExpected)
    assert dictOutcome["bPassed"] is True, dictOutcome["listDivergedHashes"]
    assert dictOutcome["iOutputHashesMatched"] == 1
    _fnRunInContainer(connection, sContainer, f"rm -rf {sRepo}")


def testRealContainerRerunDetectsAContainerSideByteChange():
    """A zero-exit step that rewrites one byte must diverge.

    The change happens only inside the container volume. Any
    verification rooted anywhere else -- notably the host clone
    ``--repo`` names -- re-hashes bytes the run never touched and
    certifies a reproduction nobody observed.
    """
    from vaibify.reproducibility.rerunVerification import (
        fdictSnapshotExpectedManifest, fdictVerifyRerunOutputs,
    )
    sContainer = _fsRequireAcceptanceContainer()
    connection = _fconnectionOpen()
    sRepo = f"{S_RERUN_ACCEPTANCE_ROOT}/Changed"
    _fnSeedRerunRepo(connection, sContainer, sRepo, "Changed")
    filesRepo = _ffilesForContainerRepo(connection, sContainer, sRepo)
    dictExpected = fdictSnapshotExpectedManifest(filesRepo)
    _fnRunInContainer(
        connection, sContainer,
        f"printf 'answer = 43\\n' > {sRepo}/result.txt",
    )
    dictOutcome = fdictVerifyRerunOutputs(filesRepo, True, dictExpected)
    assert dictOutcome["bPassed"] is False, (
        "a container-side byte change was certified as a reproduction"
    )
    assert "result.txt" in dictOutcome["listDivergedHashes"]
    assert dictOutcome["iOutputHashesMatched"] == 0
    _fnRunInContainer(connection, sContainer, f"rm -rf {sRepo}")


def testRealContainerRerunDetectsAManifestRewrittenMidRun():
    """Re-pinning the manifest during the run must not bless the change.

    After the re-pin the tree is perfectly self-consistent, so the
    entry-by-entry compare has nothing left to report. Only the
    manifest's own digest, taken before the run, still disagrees.
    """
    from vaibify.reproducibility.rerunVerification import (
        S_DIVERGENCE_MANIFEST_MUTATED,
        fdictSnapshotExpectedManifest, fdictVerifyRerunOutputs,
    )
    sContainer = _fsRequireAcceptanceContainer()
    connection = _fconnectionOpen()
    sRepo = f"{S_RERUN_ACCEPTANCE_ROOT}/Repinned"
    _fnSeedRerunRepo(connection, sContainer, sRepo, "Repinned")
    filesRepo = _ffilesForContainerRepo(connection, sContainer, sRepo)
    dictExpected = fdictSnapshotExpectedManifest(filesRepo)
    _fnRunInContainer(
        connection, sContainer,
        f"cd {sRepo} && printf 'answer = 43\\n' > result.txt "
        f"&& sha256sum result.txt | "
        f"awk '{{print $1\"  \"$2}}' > MANIFEST.sha256",
    )
    dictOutcome = fdictVerifyRerunOutputs(filesRepo, True, dictExpected)
    assert dictOutcome["bPassed"] is False, (
        "a step re-pinned the manifest over its own changed output and "
        "the run was still certified"
    )
    assert S_DIVERGENCE_MANIFEST_MUTATED in dictOutcome["listDivergedHashes"]
    _fnRunInContainer(connection, sContainer, f"rm -rf {sRepo}")


def testRealContainerRefusesToGuessAmongTwoWorkflows():
    """Discovery over a real container must not silently pick one repo.

    Attesting workflow Alpha for a run of workflow Beta produces a
    record that reads as complete and describes something that did not
    happen, so ambiguity is refused and ``--workflow`` decides.
    """
    from vaibify.reproducibility.reproductionSource import (
        fdictSelectWorkflowEntry,
    )
    from vaibify.gui.workflowManager import flistFindWorkflowsInContainer
    sContainer = _fsRequireAcceptanceContainer()
    connection = _fconnectionOpen()
    _fnSeedRerunRepo(
        connection, sContainer, f"{S_RERUN_ACCEPTANCE_ROOT}/Alpha", "Alpha",
    )
    _fnSeedRerunRepo(
        connection, sContainer, f"{S_RERUN_ACCEPTANCE_ROOT}/Beta", "Beta",
    )
    listWorkflows = flistFindWorkflowsInContainer(
        connection, sContainer, sSearchRoot=S_RERUN_ACCEPTANCE_ROOT,
    )
    listNames = sorted(dictEntry["sName"] for dictEntry in listWorkflows)
    assert listNames == ["Alpha", "Beta"], (
        f"real workflow discovery returned {listNames!r}; the ambiguity "
        "this test exists to exercise was never set up"
    )
    with pytest.raises(ValueError) as excInfo:
        fdictSelectWorkflowEntry(listWorkflows, None, "the running container")
    assert "--workflow" in str(excInfo.value)
    dictChosen = fdictSelectWorkflowEntry(
        listWorkflows, "Beta", "the running container",
    )
    assert dictChosen["sName"] == "Beta"
    assert dictChosen["sPath"].startswith(
        f"{S_RERUN_ACCEPTANCE_ROOT}/Beta/",
    )
    _fnRunInContainer(
        connection, sContainer, f"rm -rf {S_RERUN_ACCEPTANCE_ROOT}",
    )


# ----------------------------------------------------------------------
# Adopting a directory as a Project, against a real container
# ----------------------------------------------------------------------
#
# tests/testProjectAdoption.py drives the same sequence against a stub
# that answers the commands the module issues. That stub cannot show
# those answers are what a real git gives, and it cannot show the
# adopted project is one the dashboard will actually list -- which is
# the whole claim. Both are asked here.

# Adoption hands a bare repository NAME to the tracking sidecar, which
# resolves it against the resource's own repository root -- so the
# directory has to sit directly under that root, not under a /tmp path
# this lane invented. Driving it from /tmp is how the root divergence
# below was found, and pinning it here is what keeps the lane honest:
# the sandbox lives where a researcher's would.
S_ADOPTION_DIRECTORY = "adoptionSandbox"
S_ADOPTION_PROJECT_NAME = "Adoption acceptance project"
S_ADOPTION_FILE_NAME = "adoptionAcceptance.json"


def _fsAdoptionSandboxPath(sContainer):
    """Return the sandbox path under this resource's repository root."""
    from vaibify.gui import trackedReposManager
    return (
        trackedReposManager.fsRepositoryRootFor(sContainer)
        + "/" + S_ADOPTION_DIRECTORY
    )


def _fnRemoveAdoptionSandbox(connection, sContainer):
    """Delete the throwaway directory this lane adopts."""
    connection.ftResultExecuteCommand(
        sContainer, f"rm -rf {_fsAdoptionSandboxPath(sContainer)}",
    )


def _fnMakeAdoptionSandbox(connection, sContainer):
    """Create an empty throwaway directory for the lane to adopt."""
    _fnRemoveAdoptionSandbox(connection, sContainer)
    _fnRunInContainer(
        connection, sContainer,
        f"mkdir -p {_fsAdoptionSandboxPath(sContainer)}",
    )


def _fdictAdoptInContainer(connection, sContainer):
    """Adopt the throwaway directory through the production code path."""
    from vaibify.gui import projectAdoption
    return projectAdoption.fdictAdoptDirectoryAsProject(
        connection, sContainer, S_ADOPTION_DIRECTORY,
        S_ADOPTION_PROJECT_NAME, S_ADOPTION_FILE_NAME,
    )


def testAdoptingARealDirectoryProducesADiscoverableProject():
    """The end-to-end claim: adoption yields a project discovery LISTS.

    This is the failure the whole action exists to end. An agent wrote
    a ``project.json`` by hand, the file was real, and the dashboard
    had never heard of the repository -- so the researcher could see
    the directories appear and had no way to open the project. A stub
    cannot catch that, because the stub IS the discovery answer. Here
    the project is written by the real code into a real container and
    then looked for by the real finder.
    """
    sContainer = _fsRequireAcceptanceContainer()
    connection = _fconnectionOpen()
    from vaibify.gui import projectAdoption, workflowManager
    _fnMakeAdoptionSandbox(connection, sContainer)
    try:
        dictReport = _fdictAdoptInContainer(connection, sContainer)
        # The three stages a bare directory must need. Tracking is
        # deliberately NOT asserted as newly-performed: the sidecar
        # persists in the container across runs, so a second run of
        # this lane legitimately finds the repository already tracked,
        # and demanding otherwise would make the lane pass once and
        # then fail forever on the same container.
        for sStage in [
            projectAdoption.S_STAGE_CREATED_REPOSITORY,
            projectAdoption.S_STAGE_CREATED_INITIAL_COMMIT,
            projectAdoption.S_STAGE_WROTE_PROJECT_FILE,
        ]:
            assert sStage in dictReport["saStagesPerformed"], (
                f"a bare directory should have needed {sStage}: "
                f"{dictReport}"
            )
        listFound = workflowManager.flistFindWorkflowsInContainer(
            connection, sContainer,
        )
        listNames = [dictEntry["sName"] for dictEntry in listFound]
        assert S_ADOPTION_PROJECT_NAME in listNames, (
            f"adoption produced a project discovery cannot see: "
            f"{listFound!r}"
        )
    finally:
        _fnRemoveAdoptionSandbox(connection, sContainer)


def testAdoptedProjectIsDiscoveredUnderItsOwnNameNotItsFileName():
    """Discovery reports the display name, so the Project field shows it.

    Both hand-authored projects in the field displayed their file names
    because the template omitted ``sWorkflowName``. Asserting the name
    through REAL discovery is what ties the key adoption writes to the
    string the toolbar renders; asserting the written JSON alone would
    only prove adoption wrote a key nobody reads.
    """
    sContainer = _fsRequireAcceptanceContainer()
    connection = _fconnectionOpen()
    from vaibify.gui import workflowManager
    _fnMakeAdoptionSandbox(connection, sContainer)
    try:
        dictReport = _fdictAdoptInContainer(connection, sContainer)
        listFound = workflowManager.flistFindWorkflowsInContainer(
            connection, sContainer,
        )
        dictEntry = next(
            dictCandidate for dictCandidate in listFound
            if dictCandidate["sPath"] == dictReport["sProjectPath"]
        )
        assert dictEntry["sName"] == S_ADOPTION_PROJECT_NAME
        assert dictEntry["sName"] != S_ADOPTION_FILE_NAME
        assert dictEntry["sProjectRepoPath"] == (
            dictReport["sRepositoryPath"]
        ), "the adopted repo is not the repo discovery resolves"
    finally:
        _fnRemoveAdoptionSandbox(connection, sContainer)


def testAdoptionIsIdempotentAgainstARealContainer():
    """A second adoption changes nothing and says so.

    Idempotence is asserted against a stub too, but only here does the
    "already there" answer come from a real filesystem and a real git
    -- the two things an agent's retry actually meets.
    """
    sContainer = _fsRequireAcceptanceContainer()
    connection = _fconnectionOpen()
    _fnMakeAdoptionSandbox(connection, sContainer)
    try:
        _fdictAdoptInContainer(connection, sContainer)
        _fnRunInContainer(
            connection, sContainer,
            f"printf 'sentinel' >> "
            f"{_fsAdoptionSandboxPath(sContainer)}"
            f"/.vaibify/projects/{S_ADOPTION_FILE_NAME}",
        )
        dictSecond = _fdictAdoptInContainer(connection, sContainer)
        assert dictSecond["saStagesPerformed"] == []
        assert dictSecond["bProjectIsNew"] is False
        sContent = _fnRunInContainer(
            connection, sContainer,
            f"cat {dictSecond['sProjectPath']}",
        )
        assert sContent.rstrip().endswith("sentinel"), (
            "the second adoption overwrote the project file"
        )
    finally:
        _fnRemoveAdoptionSandbox(connection, sContainer)


def testAdoptionWritesTheProjectFileAsTheContainerUser():
    """The adopted project.json must be editable by the in-container agent.

    A backend write whose tar entry defaults to uid 0 lands root-owned,
    and the agent -- which has no sudo by design -- then cannot add a
    step to the project adoption just made for it. This is exactly the
    boundary Lane 1 cannot speak for.
    """
    sContainer = _fsRequireAcceptanceContainer()
    connection = _fconnectionOpen()
    _fnMakeAdoptionSandbox(connection, sContainer)
    try:
        dictReport = _fdictAdoptInContainer(connection, sContainer)
        sOwner = _fnRunInContainer(
            connection, sContainer,
            f"stat -c '%u' {dictReport['sProjectPath']}",
        )
        assert sOwner.strip() == "1000", (
            f"project file is owned by uid {sOwner.strip()}, so the "
            "container user cannot edit it"
        )
    finally:
        _fnRemoveAdoptionSandbox(connection, sContainer)


def testRealContainerMapsCandidateParentsToRepositories():
    """The exact batch ABI resolves existing parents, not file existence."""
    from vaibify.gui import workflowManager
    sContainer = _fsRequireAcceptanceContainer()
    connection = _fconnectionOpen()
    sDirectory = _fnRunInContainer(connection, sContainer,
        "mktemp -d /tmp/vaibifyRepositoryProbe.XXXXXXXX").strip()
    assert re.fullmatch(r"/tmp/vaibifyRepositoryProbe\.[A-Za-z0-9]+", sDirectory)
    sProject = sDirectory + "/project"
    sSecond = sDirectory + "/second"
    sNested = sProject + "/nested"
    try:
        for sPath in [sProject + "/flows", sProject + "/Generate", sSecond + "/flows",
                sNested + "/flows", sDirectory + "/foreign/flows", sDirectory + "/projectSuffix/flows"]:
            _fnRunInContainer(connection, sContainer, "mkdir -p " + shlex.quote(sPath))
        for sPath in [sProject, sSecond, sNested]:
            _fnRunInContainer(connection, sContainer, "git -C " + shlex.quote(sPath) + " init -q")
        sKnown = sProject + "/flows/project.json"
        _fnRunInContainer(connection, sContainer, "printf '{}' > " + shlex.quote(sKnown))
        sMissing = sProject + "/flows/missing.json"
        listCandidates = [sKnown, sMissing, sProject + "/new.json", sProject + "/Generate/new.json",
            sProject + "/absentParent/project.json", sDirectory + "/foreign/flows/project.json",
            sDirectory + "/projectSuffix/flows/project.json", sSecond + "/flows/project.json",
            sNested + "/flows/project.json", "project.json", ""]
        dictExpected = {sKnown: sProject, sMissing: sProject, sProject + "/new.json": sProject,
            sProject + "/Generate/new.json": sProject, sSecond + "/flows/project.json": sSecond,
            sNested + "/flows/project.json": sNested}
        assert workflowManager._fdictDetectReposForCandidates(
            connection, sContainer, listCandidates) == dictExpected
        assert workflowManager._fdictDetectReposForCandidates(connection, sContainer, []) == {}
    finally:
        _fnRunInContainer(connection, sContainer, "rm -rf -- " + shlex.quote(sDirectory))


def testRealContainerClassifiesTheExactReadinessProbe():
    """Exercise the fixed ABI, restoring original bytes and preservable metadata.

    The original directory is moved aside intact, never recursively deleted.
    Inode change-time cannot be restored by a filesystem operation.
    """
    from vaibify.gui.routes import systemRoutes
    sContainer = _fsRequireAcceptanceContainer()
    connection = _fconnectionOpen()
    sSnapshotScript = """import json, os, stat, subprocess, tempfile
sDirectory = '/workspace/.vaibify'
sMarker = sDirectory + '/.entrypoint_ready'
def flistReadMetadata(sPath):
    tStat = os.lstat(sPath)
    return [stat.S_IMODE(tStat.st_mode), tStat.st_uid, tStat.st_gid,
            tStat.st_atime_ns, tStat.st_mtime_ns]
dictSnapshot = {'bDirectory': os.path.lexists(sDirectory),
                'bMarker': os.path.lexists(sMarker)}
if dictSnapshot['bDirectory']:
    if not stat.S_ISDIR(os.lstat(sDirectory).st_mode):
        raise RuntimeError('Readiness fixture directory is not a real directory')
    dictSnapshot['listDirectoryMetadata'] = flistReadMetadata(sDirectory)
    if dictSnapshot['listDirectoryMetadata'][1] != os.geteuid():
        raise RuntimeError('Original readiness directory is not owned by the test user')
if dictSnapshot['bMarker']:
    if not stat.S_ISREG(os.lstat(sMarker).st_mode):
        raise RuntimeError('Readiness fixture marker is not a regular file')
    dictSnapshot['listMarkerMetadata'] = flistReadMetadata(sMarker)
    if dictSnapshot['listMarkerMetadata'][1] != os.geteuid():
        raise RuntimeError('Original readiness marker is not owned by the test user')
    try:
        processDigest = subprocess.run(['sha256sum', '--', sMarker],
            check=True, capture_output=True, text=True)
        dictSnapshot['sMarkerSha256'] = processDigest.stdout.split()[0]
    finally:
        os.utime(sMarker, ns=tuple(dictSnapshot['listMarkerMetadata'][3:]))
sBackup = tempfile.mkdtemp(prefix='.vaibify-readiness-probe-', dir='/workspace')
dictSnapshot['sBackup'] = sBackup
if dictSnapshot['bDirectory']:
    os.rename(sDirectory, sBackup + '/original')
try:
    os.mkdir(sDirectory, 0o700)
    dictSnapshot['iFixtureInode'] = os.lstat(sDirectory).st_ino
except BaseException:
    if dictSnapshot['bDirectory']:
        os.rename(sBackup + '/original', sDirectory)
    os.rmdir(sBackup)
    raise
print(json.dumps(dictSnapshot))
"""
    dictSnapshot = json.loads(_fnRunInContainer(connection, sContainer,
        "python3 -I -c " + shlex.quote(sSnapshotScript)))
    sRestoreScript = """import json, os, stat, subprocess, sys
sDirectory = '/workspace/.vaibify'
sMarker = sDirectory + '/.entrypoint_ready'
dictSnapshot = json.loads(sys.stdin.read())
bUnexpected = False
if os.path.lexists(sDirectory):
    bExpected = (stat.S_ISDIR(os.lstat(sDirectory).st_mode)
        and os.lstat(sDirectory).st_ino == dictSnapshot['iFixtureInode']
        and not (set(os.listdir(sDirectory)) - {'.entrypoint_ready'})
        and (not os.path.lexists(sMarker)
             or stat.S_ISREG(os.lstat(sMarker).st_mode)))
    if bExpected:
        if os.path.lexists(sMarker):
            os.unlink(sMarker)
        os.rmdir(sDirectory)
    else:
        os.rename(sDirectory, dictSnapshot['sBackup'] + '/unexpected')
        bUnexpected = True
if dictSnapshot['bDirectory']:
    os.rename(dictSnapshot['sBackup'] + '/original', sDirectory)
    if dictSnapshot['bMarker']:
        try:
            processDigest = subprocess.run(['sha256sum', '--', sMarker],
                check=True, capture_output=True, text=True)
            sDigest = processDigest.stdout.split()[0]
        finally:
            os.utime(sMarker, ns=tuple(dictSnapshot['listMarkerMetadata'][3:]))
        if sDigest != dictSnapshot['sMarkerSha256']:
            raise RuntimeError('Original readiness marker bytes changed')
    os.utime(sDirectory, ns=tuple(dictSnapshot['listDirectoryMetadata'][3:]))
    for sPath, sKey in ([(sDirectory, 'listDirectoryMetadata')]
            + ([(sMarker, 'listMarkerMetadata')] if dictSnapshot['bMarker'] else [])):
        tStat = os.lstat(sPath)
        listActual = [stat.S_IMODE(tStat.st_mode), tStat.st_uid, tStat.st_gid,
                      tStat.st_atime_ns, tStat.st_mtime_ns]
        if listActual != dictSnapshot[sKey]:
            raise RuntimeError('Original readiness metadata changed')
if bUnexpected:
    raise RuntimeError('Unexpected test state retained after restoring readiness fixture')
os.rmdir(dictSnapshot['sBackup'])
"""
    try:
        sBody = ('{"sStatus":"ok","saWarnings":[],"listObservations":[],'
            '"sEntrypointVersion":"2"}')
        sWriteScript = ("with open('/workspace/.vaibify/.entrypoint_ready', 'wb') as fileMarker:\n"
            + "    fileMarker.write(" + repr(sBody.encode("utf-8")) + ")\n")
        _fnRunInContainer(connection, sContainer, "python3 -I -c " + shlex.quote(sWriteScript))
        sCommand = systemRoutes._fsBuildReadinessProbeCommand()
        iCode, sRaw = connection.ftResultExecuteCommand(sContainer, sCommand)
        assert iCode == 0 and sRaw == "MARKER_PRESENT\n" + sBody
        assert systemRoutes._ftParseProbeOutput(sRaw) == ("present", sBody)
        sDirectoryOnly = ("import os, time\n"
            "os.unlink('/workspace/.vaibify/.entrypoint_ready')\n"
            "fOld = time.time() - 60\n"
            "os.utime('/workspace/.vaibify', (fOld, fOld))\n")
        _fnRunInContainer(connection, sContainer, "python3 -I -c " + shlex.quote(sDirectoryOnly))
        iCode, sRaw = connection.ftResultExecuteCommand(sContainer, sCommand)
        assert iCode == 0 and sRaw.startswith("DIR_ONLY ")
        assert int(sRaw.split()[1]) >= 30
        assert systemRoutes._ftParseProbeOutput(sRaw)[0] == "stale-image"
        _fnRunInContainer(connection, sContainer,
            "python3 -I -c " + shlex.quote("import os; os.rmdir('/workspace/.vaibify')"))
        iCode, sRaw = connection.ftResultExecuteCommand(sContainer, sCommand)
        assert iCode == 0 and sRaw == "NOTHING\n"
        assert systemRoutes._ftParseProbeOutput(sRaw) == ("missing", "")
    finally:
        _fnRunInContainer(connection, sContainer,
            "python3 -I -c " + shlex.quote(sRestoreScript) + " <<< "
            + shlex.quote(json.dumps(dictSnapshot)))


def testRealContainerPublicLifecycleReadsMatchKnownFacts():
    """Compare public lifecycle read shapes with the real acceptance container."""
    from vaibify.docker import (
        containerManager as moduleContainerManager,
        imageBuilder as moduleImageBuilder,
    )
    sContainer = _fsRequireAcceptanceContainer()
    connection = _fconnectionOpen()
    container = connection.fcontainerGetById(sContainer)
    container.reload()
    sName = container.name
    sImageIdentity = container.attrs["Image"]
    assert sName and sName != container.id
    assert container.status == "running"
    assert moduleImageBuilder.fbImageExists(sImageIdentity) is True
    assert moduleContainerManager.fdictGetContainerStatus(sName) == {
        "bExists": True, "bRunning": True, "sStatus": "running"}
    sAbsentName = "vaibify-absent-" + moduleUuid.uuid4().hex
    assert moduleImageBuilder.fbImageExists(sAbsentName + ":latest") is False
    assert moduleContainerManager.fdictGetContainerStatus(sAbsentName) == {
        "bExists": False, "bRunning": False, "sStatus": "not found"}
    assert moduleImageBuilder.fsReadStagedImageCreatedIso(sAbsentName) == ""
