"""The one Docker stand-in the browser lane is allowed to use.

Why this exists as a single, fail-closed object rather than another
per-test mock: the suite already carries about twenty hand-rolled Docker
mocks, and the most-copied of them ends with ``return (0, "")`` -- a
permissive catch-all that answers success to any command it does not
recognise. `testDockerConnectionLive.py` records where that leads: the
mocks accepted every attribute access while, against a real daemon,
every container call raised ``URLSchemeUnknown``. A fake that agrees
with whatever the code under test happens to do cannot falsify
anything.

So this adapter has two rules:

1. **Declared contract.** Every command it models is listed in
   ``LIST_MODELLED_COMMANDS``, each with the Lane 2 assertion that
   proves the real container answers the same way. The contract is the
   list, not "whatever Lane 2 happened to exercise" -- live observation
   silently misses conditional paths such as error branches and
   retries, which is exactly where the transport bug lived.
2. **Fail closed.** An unmodelled command raises
   ``UnmodelledContainerCall``. It never returns a default. A journey
   that trips this is telling you the contract is incomplete, which is
   information; a green default would be the absence of information.

The container NAME and ID are kept distinct for the reason recorded in
AGENTS.md: the owner-of-record map is name-keyed while every URL
carries the id, and a ``name == id`` fixture once hid a bug that would
have closed every real session.
"""

import errno
import hashlib
import io
import json
import posixpath
import shlex
import tarfile

from vaibify.config import mutationAdmission
from vaibify.docker.confinedRead import ContainerReadRefusedError
from vaibify.docker.confinedWrite import (
    ContainerWriteExistsError,
    ContainerWriteRefusedError,
)


S_CONTAINER_ID ="browserlane0container0id0000000000000000000000000000000000000000"
S_CONTAINER_NAME = "browser-lane-project"
# The immutable image id a real daemon reports for every running
# container. The council credential gate compares it against the
# maintainer's evidence record, so a fake that omitted it would leave
# the gate resolving against nothing.
S_IMAGE_IDENTITY = "sha256:" + "fa4e" * 16
S_WORKSPACE_ROOT = "/workspace"
# Imported from the product rather than re-spelled: a fake that drifted
# from the real marker path would answer the recognition probe for a
# path nothing asks about, and report its own container unrecognized.
from vaibify.gui.registryRoutes import (  # noqa: E402
    S_VAIBIFY_MARKER_DIRECTORY,
)
S_PROJECT_REPO = "/workspace/browserLaneProject"
S_WORKFLOW_PATH = f"{S_PROJECT_REPO}/.vaibify/workflows/project.json"


S_REPOSITORY_PROBE_SCRIPT = (
    "import json, os, subprocess, sys\n"
    "paths = json.loads(sys.stdin.read())\n"
    "out = {}\n"
    "for p in paths:\n"
    "    d = os.path.dirname(p)\n"
    "    if not d: continue\n"
    "    r = subprocess.run(\n"
    "        ['git', '-C', d, 'rev-parse', '--show-toplevel'],\n"
    "        capture_output=True, text=True, timeout=5,\n"
    "    )\n"
    "    if r.returncode == 0:\n"
    "        out[p] = r.stdout.strip()\n"
    "print(json.dumps(out))\n"
)
S_READINESS_PROBE_COMMAND = (
    "if [ -f /workspace/.vaibify/.entrypoint_ready ]; "
    "then echo MARKER_PRESENT; "
    "cat /workspace/.vaibify/.entrypoint_ready; "
    "elif [ -d /workspace/.vaibify ]; "
    "then iNow=$(date +%s); iAge=0; "
    "if iModified=$(stat -c %Y /workspace/.vaibify 2>/dev/null) "
    "&& [ -n \"$iModified\" ]; then iAge=$((iNow - iModified)); fi; "
    "echo \"DIR_ONLY $iAge\"; "
    "else echo NOTHING; "
    "fi"
)
S_READY_MARKER_PATH = S_VAIBIFY_MARKER_DIRECTORY + "/.entrypoint_ready"
BA_DEFAULT_READY_MARKER = (
    b'{"sStatus":"ok","saWarnings":[],"listObservations":[],'
    b'"sEntrypointVersion":"2"}'
)
TA_WORKFLOW_PARENT_DIRECTORIES = (
    S_WORKSPACE_ROOT, S_PROJECT_REPO, S_PROJECT_REPO + "/.vaibify",
    posixpath.dirname(S_WORKFLOW_PATH),
)

DICT_WORKFLOW = {
    "sWorkflowName": "Browser Lane Project",
    "sPlotDirectory": "Plot",
    "sFigureType": "pdf",
    "iNumberOfCores": 2,
    "sProjectRepoPath": S_PROJECT_REPO,
    "listSteps": [
        {
            "sName": "Generate",
            "sDirectory": "Generate",
            "sLabel": "A01",
            "bRunEnabled": True,
            "bInteractive": False,
            "saDataCommands": ["python generate.py"],
            "saOutputDataFiles": ["Generate/output.dat"],
            "saTestCommands": [],
            "saPlotCommands": [],
            "saPlotFiles": [],
            "dictRunStats": {},
            "dictVerification": {
                "sUnitTest": "untested", "sUser": "untested",
            },
        },
        {
            "sName": "Analyze",
            "sDirectory": "Analyze",
            "sLabel": "A02",
            "bRunEnabled": True,
            "bInteractive": False,
            "saDataCommands": [
                "python analyze.py {A01.saOutputDataFiles}"
            ],
            "saOutputDataFiles": ["Analyze/summary.json"],
            "saTestCommands": [],
            "saPlotCommands": [],
            "saPlotFiles": [],
            "dictRunStats": {},
            "dictVerification": {
                "sUnitTest": "untested", "sUser": "untested",
            },
        },
    ],
}


# Every command this adapter answers, and the Lane 2 assertion that
# proves a real container answers it the same way. A row with no
# sLaneTwoAssertion is a contract hole; the invariant test refuses it.
LIST_MODELLED_COMMANDS = [
    {
        "sMatch": "paths = json.loads(sys.stdin.read())",
        "sPurpose": "exact candidate-parent repository discovery probe",
        "sLaneTwoAssertion": "testRealContainerMapsCandidateParentsToRepositories",
    },
    {
        "sMatch": "MARKER_PRESENT",
        "sPurpose": "exact readiness marker, directory-age and absence probe",
        "sLaneTwoAssertion": "testRealContainerClassifiesTheExactReadinessProbe",
    },
    {
        "sMatch": "git rev-parse --show-toplevel",
        "sPurpose": "project-repo detection",
        "sLaneTwoAssertion": "testRealContainerDetectsProjectRepo",
    },
    {
        "sMatch": ".vaibify/workflows",
        "sPurpose": "workflow discovery",
        "sLaneTwoAssertion": "testRealContainerListsWorkflows",
    },
    {
        "sMatch": "pipeline_state",
        "sPurpose": "pipeline-state read (absent on a fresh project)",
        "sLaneTwoAssertion": "testRealContainerHasNoPipelineStateYet",
    },
    {
        "sMatch": "test -d",
        "sPurpose": "directory probe during workflow discovery",
        "sLaneTwoAssertion": "testRealContainerProbesDirectories",
    },
    {
        "sMatch": "cp -f",
        "sPurpose": "state.json backup before an atomic save",
        "sLaneTwoAssertion": "testRealContainerCopiesAndRenamesFiles",
    },
    {
        "sMatch": "mv -f",
        "sPurpose": "atomic state.json rename from its .tmp",
        "sLaneTwoAssertion": "testRealContainerCopiesAndRenamesFiles",
    },
    {
        "sMatch": "mkdir -p",
        "sPurpose": (
            "state-directory bootstrap before a state.json save (a "
            "legacy root-layout repo has no .vaibify directory yet)"
        ),
        "sLaneTwoAssertion": "testRealContainerMakesDirectories",
    },
    {
        "sMatch": "printenv CONTAINER_USER",
        "sPurpose": "resolving the unprivileged container user",
        "sLaneTwoAssertion": "testRealContainerReportsItsContainerUser",
    },
    {
        "sMatch": "python3 -I -c",
        "sPurpose": (
            "conftest-version scan, marker directory creation, and "
            "marker copy -- all run as the hub's isolated python3 "
            "(execLane.S_HUB_PYTHON_COMMAND) reading stdin"
        ),
        "sLaneTwoAssertion": "testRealContainerRunsPython3OverStdin",
    },
]


# The typed operations the Files tab's upload and download reach, each
# with the real-container test that shows a real container answers the
# same way. They are adapter METHODS, not commands, so they are declared
# here rather than in LIST_MODELLED_COMMANDS; the same rule holds: a row
# with no sLaneTwoAssertion, or naming a test that does not exist in
# tests/testConfinedStreamingLive.py, is a contract hole.
LIST_MODELLED_FILE_OPERATIONS = [
    {
        "sMethod": "fnWriteFileFromStream",
        "sPurpose": (
            "streamed write: refuses an existing file unless replacing "
            "was allowed, a body of the wrong length, a path outside "
            "its root or through a forbidden name, and a full disk"
        ),
        "sLaneTwoAssertion":
            "testReplacementAndShortBodiesAreRefusedByTheRealProgram",
    },
    {
        "sMethod": "fnMakeDirectory",
        "sPurpose": "folder creation below the authorized root",
        "sLaneTwoAssertion":
            "testANestedFileLandsWithItsParentsCreatedAsTheContainerUser",
    },
    {
        "sMethod": "fiterReadFileConfined",
        "sPurpose": (
            "file read: follows a link that stays inside the root, "
            "refuses one that leaves it, and reports a missing path"
        ),
        "sLaneTwoAssertion":
            "testTheConfinedReadFollowsInRootLinksAndRefusesTheRest",
    },
    {
        "sMethod": "fiterReadDirectoryAsTar",
        "sPurpose": "folder read as a tar whose links stay links",
        "sLaneTwoAssertion":
            "testAFolderArchiveRoundTripsTheTreeAsTheContainerSeesIt",
    },
    {
        "sMethod": "fdictReadFilesystemUsage",
        "sPurpose": "free space behind a path, for the upfront check",
        "sLaneTwoAssertion":
            "testAFilePastTheFetchCeilingIsWrittenIntactInBoundedMemory",
    },
    {
        "sMethod": "fbImageExists",
        "sPurpose": "known image tags in the same finite lifecycle world as discovery",
        "sLaneTwoAssertion": "testRealContainerPublicLifecycleReadsMatchKnownFacts",
    },
    {
        "sMethod": "fsReadStagedImageCreatedIso",
        "sPurpose": "explicit staged-image timestamp or explicit absence",
        "sLaneTwoAssertion": "testRealContainerPublicLifecycleReadsMatchKnownFacts",
    },
    {
        "sMethod": "fdictGetContainerStatus",
        "sPurpose": "known container lifecycle state keyed by name, not id",
        "sLaneTwoAssertion": "testRealContainerPublicLifecycleReadsMatchKnownFacts",
    },
]

I_FILE_STREAM_CHUNK_BYTES = 1 << 20
I_DEFAULT_FREE_BYTES = 1 << 40

# When the modelled Claude login expires, in epoch milliseconds. Zero
# means the document states no expiry, which is what every journey but
# the login-cap one wants. Set and reset by that test; kept here rather
# than on the adapter instance because the hub builds its own.
I_LOGIN_EXPIRES_AT_EPOCH_MILLISECONDS = 0


class UnmodelledContainerCall(RuntimeError):
    """Raised when the fake is asked something its contract omits."""


class EveryPathMountedSet(set):
    """A mount-source answer under which every host path is mounted.

    The secret sweep only ever asks membership, so this protects every
    file it could reach; it enumerates nothing.
    """

    def __contains__(self, sPath):
        return True


class FailClosedDockerAdapter:
    """A Docker stand-in that refuses to invent answers."""

    def __init__(self):
        self._dictFiles = {S_READY_MARKER_PATH: BA_DEFAULT_READY_MARKER}
        self.dictReadinessDirectoryAges = {S_VAIBIFY_MARKER_DIRECTORY: 0}
        self.listSeenCommands = []
        # Container paths a workspace seed landed, in the order they
        # crossed. A journey asserts against this to prove the
        # researcher's SELECTION reached the container, not merely that
        # the route answered 200.
        self.listSeededPaths = []
        # Containers a journey started after conversion; see
        # fnRecordContainerStarted.
        self.listStartedContainers = []
        self.dictLifecycleFacts = {
            S_CONTAINER_NAME: {
                "sContainerId": S_CONTAINER_ID,
                "sImageIdentity": S_IMAGE_IDENTITY,
                "bImageExists": True,
                "sState": "running",
                "sStagedCreatedIso": "",
            },
        }
        # Modification times the file-status poll reports, keyed by
        # container path. Mutable on purpose: the stale-state journey
        # ages an upstream artifact by bumping its stamp here, which is
        # what a real edit inside the container would do.
        self.dictFileModifiedTimes = {
            f"{S_PROJECT_REPO}/Generate/output.dat": 1000,
            f"{S_PROJECT_REPO}/Analyze/summary.json": 2000,
        }
        # What the council's snapshot pre-flight measures. Comfortably
        # inside the capture bounds so a council is convenable; a
        # journey may raise it to drive the refusal.
        self.dictRepositoryWeight = {
            "iFileCount": 120,
            "iTotalBytes": 2 * 1024 * 1024,
            "bTruncated": False,
            "bLargestFilesTruncated": False,
            "listLargestFiles": [
                {"sPath": "README.md", "iSizeBytes": 2048},
            ],
            "listEscapingSymlinks": [], "listSpecialFiles": [],
            "listSubmodules": [],
        }
        # The git-tracked snapshot scope's two reads. None means "every
        # byte is tracked and nothing is untracked", so a journey that
        # only raises the weight still meets the size wall; a journey
        # about the tracked-files offer supplies both answers.
        self.dictTrackedIdentities = None
        self.dictUntrackedInventory = None
        # How many times the untracked inventory was read: the read
        # whose cost grows with the project, which a project's open
        # must never make and a council click must.
        self.iUntrackedInventoryReads = 0
        # What the Repos panel's discovery finds under the workspace
        # root: the lane's one project repository.
        self.setWorkspaceRepositories = {
            S_PROJECT_REPO[len(S_WORKSPACE_ROOT) + 1:],
        }
        # The files and folders the Files tab lists, uploads into and
        # downloads from. Kept apart from ``_dictFiles`` (what the
        # product wrote through the older writers) so a listing shows
        # only what a journey seeded or uploaded. Free space is a knob
        # a journey lowers to drive the no-space refusals; every
        # streamed write is recorded with the confinement it was handed.
        self.dictProjectFiles = {}
        self.dictProjectSymlinks = {}
        self.setProjectDirectories = set()
        self.iFreeBytes = I_DEFAULT_FREE_BYTES
        self.listStreamedWrites = []

    def _fdictRequireLifecycleFacts(self, sName):
        if (type(self.dictLifecycleFacts) is not dict or type(sName) is not str
                or sName not in self.dictLifecycleFacts):
            raise UnmodelledContainerCall("Lifecycle read targets an unknown name")
        dictFacts = self.dictLifecycleFacts[sName]
        setFields = {"sContainerId", "sImageIdentity", "bImageExists", "sState", "sStagedCreatedIso"}
        if (type(dictFacts) is not dict or set(dictFacts) != setFields
                or type(dictFacts["bImageExists"]) is not bool
                or type(dictFacts["sContainerId"]) is not str
                or dictFacts["sContainerId"] == sName
                or type(dictFacts["sImageIdentity"]) is not str
                or dictFacts["sImageIdentity"] not in ("", S_IMAGE_IDENTITY)
                or type(dictFacts["sState"]) is not str
                or dictFacts["sState"] not in (
                    "created", "restarting", "running", "removing", "paused", "exited", "dead", "not found")
                or type(dictFacts["sStagedCreatedIso"]) is not str
                or dictFacts["sStagedCreatedIso"].strip() != dictFacts["sStagedCreatedIso"]
                or any(sCharacter in dictFacts["sStagedCreatedIso"] for sCharacter in "\x00\r\n")):
            raise UnmodelledContainerCall("Lifecycle facts are outside the declared world")
        if (dictFacts["sState"] != "not found" and (
                not dictFacts["sContainerId"] or dictFacts["sImageIdentity"] != S_IMAGE_IDENTITY)
                or dictFacts["bImageExists"] and dictFacts["sImageIdentity"] != S_IMAGE_IDENTITY):
            raise UnmodelledContainerCall("Present lifecycle facts need the modeled identity")
        return dictFacts

    def fbImageExists(self, sImageName):
        if type(sImageName) is not str or not sImageName.endswith(":latest"):
            raise UnmodelledContainerCall("Lifecycle image reference is unmodeled")
        sName = sImageName[:-len(":latest")]
        return self._fdictRequireLifecycleFacts(sName)["bImageExists"]

    def fsReadStagedImageCreatedIso(self, sProjectName):
        return self._fdictRequireLifecycleFacts(sProjectName)["sStagedCreatedIso"]

    def fdictGetContainerStatus(self, sProjectName):
        sState = self._fdictRequireLifecycleFacts(sProjectName)["sState"]
        return {"bExists": sState != "not found", "bRunning": sState == "running", "sStatus": sState}

    def fdictReadDaemonCapacity(self):
        """Report an unmeasurable daemon, so the bounds are the floors.

        A daemon reading is not a container call, so it has no
        container assertion to make — but it must be MODELLED rather
        than left to the fail-closed default, because the council's
        snapshot bounds ask for it on every pre-flight. Zero means
        "unknown", which pins the lane to the declared floors instead
        of to whatever machine is running the suite.
        """
        return {"iMemoryBytes": 0, "iCpuCount": 0}

    def fdictWeighRepository(self, sContainerId, sRepositoryPath):
        """Answer the council's snapshot pre-flight: a small repository.

        Modelled rather than left to raise, because the lane's project
        repo IS small and a council must be convenable in the browser
        journey. A journey wanting the too-large refusal raises
        dictRepositoryWeight, exactly as a researcher's output tree does
        to the real probe.
        """
        if not sRepositoryPath.startswith(S_WORKSPACE_ROOT):
            raise UnmodelledContainerCall(
                "Repository weigh outside the workspace volume, which "
                f"this fake does not speak for: {sRepositoryPath}"
            )
        return dict(self.dictRepositoryWeight)

    def fdictFetchTrackedIdentities(self, sContainerId, sRepositoryPath):
        """Answer the tracked-scope read; scoped to the workspace volume."""
        self._fnRefuseOutsideWorkspace(sRepositoryPath)
        if self.dictTrackedIdentities is not None:
            return dict(self.dictTrackedIdentities)
        return {
            "bSuccess": True, "sReason": "", "sHeadSha": "lanehead0001",
            "sPorcelainDigest": "laneporcelain0001", "iChangedCount": 0,
            "dictEntries": {"project.json": {
                "sMode": "100644", "listStages": [0], "bSkipWorktree": False,
                "sType": "file", "sIdentity": "0" * 40,
                "iSizeBytes": self.dictRepositoryWeight["iTotalBytes"]}}}

    def fdictFetchUntrackedInventory(self, sContainerId, sRepositoryPath):
        """Answer the omission inventory read; scoped like the weigh."""
        self._fnRefuseOutsideWorkspace(sRepositoryPath)
        self.iUntrackedInventoryReads += 1
        if self.dictUntrackedInventory is not None:
            return dict(self.dictUntrackedInventory)
        return {"bSuccess": True, "sReason": "", "bComplete": True,
                "listEntries": []}

    def _fnRefuseOutsideWorkspace(self, sRepositoryPath):
        if not sRepositoryPath.startswith(S_WORKSPACE_ROOT):
            raise UnmodelledContainerCall(
                "Repository read outside the workspace volume, which "
                f"this fake does not speak for: {sRepositoryPath}"
            )

    def fnTouchFile(self, sPath, iModifiedTime):
        """Age or freshen one watched path, as an in-container edit would."""
        self.dictFileModifiedTimes[sPath] = iModifiedTime

    def flistGetRunningContainers(self):
        self._fdictRequireLifecycleFacts(S_CONTAINER_NAME)
        listContainers = []
        for sName in self.dictLifecycleFacts:
            dictFacts = self._fdictRequireLifecycleFacts(sName)
            if dictFacts["sState"] == "running":
                listContainers.append({
                    "sContainerId": dictFacts["sContainerId"],
                    "sShortId": dictFacts["sContainerId"][:12],
                    "sName": sName,
                    "sImage": "ubuntu:24.04",
                    "sImageIdentity": dictFacts["sImageIdentity"],
                })
        return listContainers

    # The reaper loop and the remnant scanner run inside the lane's hub
    # on their own cadence. Each call they make is modelled with a world
    # that holds nothing left over, so the glyph stays hidden unless a
    # journey seeds the scan itself; an unmodelled call would be recorded
    # as a failed cleanup and paint the glyph red for a reason that has
    # nothing to do with the behaviour under test.
    # Every path reads as mounted, so the secret sweep keeps every file.
    # The lane's hub resolves a redirected root (tests/conftest.py), and
    # this is the second layer: an empty answer told a hub running
    # against the researcher's real ~/.vaibify/tmp that no live
    # container mounted anything, and it deleted their secret files.
    # The cost is stated, not hidden: THE BROWSER LANE DOES NOT TEST
    # CLEANUP. Cleanup is tested in tests/testEphemeralStore.py,
    # tests/testSecretFilesFollowTheirContainer.py and
    # tests/testSecretFilesStayOutOfTheResearchersHome.py.
    def fsetListMountSourcesOfAllContainers(self):
        return EveryPathMountedSet()

    def flistListAllContainers(self):
        self._fdictRequireLifecycleFacts(S_CONTAINER_NAME)
        listContainers = []
        for sName in self.dictLifecycleFacts:
            dictFacts = self._fdictRequireLifecycleFacts(sName)
            if dictFacts["sState"] != "not found":
                listContainers.append({
                    "sContainerId": dictFacts["sContainerId"], "sName": sName,
                    "sStatus": dictFacts["sState"], "dictLabels": {},
                })
        return listContainers

    def fsReadProcessTable(self, sContainerId):
        self._fnRequireKnownContainer(sContainerId)
        return "@@ clock 1700000000 100 4096 900 899\n1 0 1 1 0 S 10 300 0 sleep\n"

    def fdictReadContainerHostConfig(self, sContainerId):
        self._fnRequireKnownContainer(sContainerId)
        return {"Init": True}

    def flistRunningExecIdentifiers(self, sContainerId):
        self._fnRequireKnownContainer(sContainerId)
        return []

    def _fnRequireKnownContainer(self, sContainerId):
        setKnown = {dictRow["sContainerId"] for dictRow in self.flistGetRunningContainers()}
        if sContainerId not in setKnown:
            raise UnmodelledContainerCall(
                f"the hub asked about container {sContainerId!r}, which this "
                "lane is not running")

    def fnRecordConvertedContainer(self, dictProject):
        """Admit an explicit absent object only after its registry conversion."""
        self._fdictRequireLifecycleFacts(S_CONTAINER_NAME)
        if type(dictProject) is not dict:
            raise UnmodelledContainerCall("Converted lifecycle identity is missing")
        sName = dictProject.get("sContainerName")
        if (dictProject.get("sMode") != "container" or type(sName) is not str
                or not sName or dictProject.get("sName") != sName
                or sName[0] not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"
                or any(sCharacter not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_.-"
                       for sCharacter in sName)):
            raise UnmodelledContainerCall("Converted lifecycle identity is outside the model")
        for sKnownName in self.dictLifecycleFacts:
            if sName == self._fdictRequireLifecycleFacts(sKnownName)["sContainerId"]:
                raise UnmodelledContainerCall("Converted name collides with a modeled id")
        if sName in self.dictLifecycleFacts:
            self._fdictRequireLifecycleFacts(sName)
            return
        self.dictLifecycleFacts[sName] = {
            "sContainerId": "", "sImageIdentity": "", "bImageExists": False,
            "sState": "not found", "sStagedCreatedIso": "",
        }

    def fnRecordContainerStarted(self, sName, sContainerId):
        """Make a container the lane just STARTED report as running.

        A journey that converts a project and then acts on the result
        needs the world to agree that the new container exists: the
        start executor is patched to avoid a real daemon, so without
        this the lane would insist the container it just started is
        not running, and every follow-on route would 404 for a reason
        that has nothing to do with the behaviour under test.
        """
        self._fdictRequireLifecycleFacts(S_CONTAINER_NAME)
        if (type(sName) is not str or not sName or type(sContainerId) is not str
                or not sContainerId or sName == sContainerId):
            raise UnmodelledContainerCall("Started lifecycle identity is outside the model")
        for sKnownName in self.dictLifecycleFacts:
            dictFacts = self._fdictRequireLifecycleFacts(sKnownName)
            if sKnownName != sName and (
                    dictFacts["sContainerId"] == sContainerId or sName == dictFacts["sContainerId"]
                    or sContainerId == sKnownName):
                raise UnmodelledContainerCall("Started identity collides with another modeled object")
        sStagedCreatedIso = (self._fdictRequireLifecycleFacts(sName)["sStagedCreatedIso"]
            if sName in self.dictLifecycleFacts else "")
        self.listStartedContainers.append({
            "sContainerId": sContainerId,
            "sShortId": sContainerId[:12],
            "sName": sName,
            "sImage": "ubuntu:24.04",
            "sImageIdentity": S_IMAGE_IDENTITY,
        })
        self.dictLifecycleFacts[sName] = {
            "sContainerId": sContainerId, "sImageIdentity": S_IMAGE_IDENTITY,
            "bImageExists": True, "sState": "running", "sStagedCreatedIso": sStagedCreatedIso,
        }

    def _ftAnswerDirectoryCreate(self, sCommand):
        """Answer `mkdir -p`, but only for paths inside the workspace.

        Same scoping rule as the directory probe below: a bare verb
        match would answer 0 for a creation anywhere at all, including
        outside the volume. A creation that has wandered surfaces as
        an unmodelled call instead.
        """
        if S_WORKSPACE_ROOT not in sCommand:
            raise UnmodelledContainerCall(
                "Directory creation outside the workspace volume, "
                f"which the lane never legitimately does: {sCommand}"
            )
        if sCommand in (
            "mkdir -p " + S_VAIBIFY_MARKER_DIRECTORY,
            "mkdir -p '" + S_VAIBIFY_MARKER_DIRECTORY + "'",
            'mkdir -p "' + S_VAIBIFY_MARKER_DIRECTORY + '"',
        ):
            self.setProjectDirectories.add(S_VAIBIFY_MARKER_DIRECTORY)
            self.dictReadinessDirectoryAges.setdefault(S_VAIBIFY_MARKER_DIRECTORY, 0)
        return (0, "")

    def _ftAnswerDirectoryProbe(self, sCommand):
        """Answer `test -d`, but only for paths inside the workspace.

        A bare substring match on "test -d" would answer 0 for any
        path at all, including one outside the volume -- which is
        exactly the kind of semantically-wrong-but-green answer a
        permissive mock gives. Scoping it to the workspace means a
        probe that has wandered surfaces as an unmodelled call.
        """
        if S_WORKSPACE_ROOT not in sCommand:
            raise UnmodelledContainerCall(
                "Directory probe outside the workspace volume, which "
                f"this fake does not speak for:\n  {sCommand}"
            )
        return (0, "")

    def _ftAnswerFileMove(self, sCommand):
        """Answer `cp -f`/`mv -f` only for the atomic state-save paths.

        These commands carry the state.json backup-and-rename. Answering
        0 for an arbitrary copy or move would let a test pass while the
        code moved the wrong file.
        """
        if ".vaibify/state.json" not in sCommand:
            raise UnmodelledContainerCall(
                "Copy/move of something other than the workflow state "
                f"file, which this fake does not model:\n  {sCommand}"
            )
        return (0, "")

    def _fnRequireProbeContainer(self, sContainerId, sCommand):
        bRepository = ("paths = json.loads(sys.stdin.read())" in sCommand
            or "out[p] = r.stdout.strip()" in sCommand
            or "subprocess.run(" in sCommand and "rev-parse" in sCommand)
        bReadiness = ("MARKER_PRESENT" in sCommand or "DIR_ONLY" in sCommand
            or ".entrypoint_ready" in sCommand)
        if (bRepository or bReadiness) and sContainerId not in (
            S_CONTAINER_ID, S_CONTAINER_NAME,
        ):
            raise UnmodelledContainerCall("Probe targets an unmodeled container")

    def _fnRequireProbePath(self, sPath):
        """Keep unsupported byte-filename worlds outside this UTF-8 fixture."""
        if "\x00" in sPath or any(0xD800 <= ord(sCharacter) <= 0xDFFF
                for sCharacter in sPath):
            raise UnmodelledContainerCall("Probe path uses unmodeled NUL or surrogate codepoints")
        if not posixpath.dirname(sPath):
            return
        if (not posixpath.isabs(sPath) or posixpath.normpath(sPath) != sPath
                or not self._fbIsInsideWorkspace(sPath)
                or any(sPath == sLink or sPath.startswith(sLink + "/")
                       for sLink in self.dictProjectSymlinks)):
            raise UnmodelledContainerCall("Probe path is outside its modeled world")

    def _ftAnswerRepositoryProbe(self, sCommand):
        try:
            listParts = shlex.split(sCommand)
            if (len(listParts) != 6 or listParts[:3] != ["python3", "-I", "-c"]
                    or listParts[3] != S_REPOSITORY_PROBE_SCRIPT
                    or listParts[4] != "<<<"):
                raise ValueError("Unmodeled repository probe shape")
            listCandidates = json.loads(listParts[5])
            if (type(listCandidates) is not list
                    or any(type(sPath) is not str for sPath in listCandidates)):
                raise ValueError("Repository probe needs a string list")
            sCanonicalCommand = ("python3 -I -c " + shlex.quote(S_REPOSITORY_PROBE_SCRIPT)
                + " <<< " + shlex.quote(json.dumps(listCandidates)))
            if sCommand != sCanonicalCommand:
                raise ValueError("Repository probe is not the exact public command")
        except (ValueError, TypeError) as errorProbe:
            raise UnmodelledContainerCall("Malformed repository probe") from errorProbe
        setRoots = set()
        for sRelative in self.setWorkspaceRepositories:
            sRoot = S_WORKSPACE_ROOT + "/" + sRelative
            self._fnRequireProbePath(sRoot)
            setRoots.add(sRoot)
        setDirectories = (self.setProjectDirectories | setRoots
            | set(TA_WORKFLOW_PARENT_DIRECTORIES)
            | set(self.dictReadinessDirectoryAges))
        dictResults = {}
        for sPath in listCandidates:
            self._fnRequireProbePath(sPath)
            sParent = posixpath.dirname(sPath)
            if not sParent:
                continue
            if sParent not in setDirectories:
                continue
            listRoots = [sRoot for sRoot in setRoots
                if sParent == sRoot or sParent.startswith(sRoot + "/")]
            if listRoots:
                dictResults[sPath] = max(listRoots, key=len)
        return (0, json.dumps(dictResults))

    def _ftAnswerReadinessProbe(self, sCommand):
        if sCommand != S_READINESS_PROBE_COMMAND:
            raise UnmodelledContainerCall("Malformed readiness probe")
        self._fnRequireProbePath(S_READY_MARKER_PATH)
        bDirectory = self._fbPathExists(S_VAIBIFY_MARKER_DIRECTORY)
        bMarker = (S_READY_MARKER_PATH in self._dictFiles
            or S_READY_MARKER_PATH in self.dictProjectFiles)
        if bMarker:
            if not bDirectory:
                raise UnmodelledContainerCall("Marker has no modeled parent directory")
            baMarker = self.fbaFetchFile(S_CONTAINER_ID, S_READY_MARKER_PATH)
            if type(baMarker) is not bytes:
                raise UnmodelledContainerCall("Readiness marker must contain bytes")
            try:
                return (0, "MARKER_PRESENT\n" + baMarker.decode("utf-8"))
            except UnicodeError as errorMarker:
                raise UnmodelledContainerCall("Unmodeled marker encoding") from errorMarker
        if bDirectory:
            iAge = self.dictReadinessDirectoryAges.get(S_VAIBIFY_MARKER_DIRECTORY)
            if type(iAge) is not int:
                raise UnmodelledContainerCall("Directory age is not an explicit fixture fact")
            return (0, "DIR_ONLY " + str(iAge) + "\n")
        return (0, "NOTHING\n")

    def _ftAnswerModelledCommand(self, sCommand):
        """Return ``(iExitCode, sStdout)`` for a modelled command, else raise.

        The single fail-closed contract shared by BOTH exec surfaces —
        the blocking ``ftResultExecuteCommand`` and the streamed
        ``ftRunInContainerStreamed``. Only commands the browser lane's
        journeys actually issue are modelled, each mirrored by a Lane 2
        assertion; anything else raises ``UnmodelledContainerCall`` so a
        fabricated success can never stand in for a real one on either API.
        """
        self.listSeenCommands.append(sCommand)
        if ("paths = json.loads(sys.stdin.read())" in sCommand
                or "out[p] = r.stdout.strip()" in sCommand
                or "subprocess.run(" in sCommand and "rev-parse" in sCommand):
            return self._ftAnswerRepositoryProbe(sCommand)
        if ("MARKER_PRESENT" in sCommand or "DIR_ONLY" in sCommand
                or ".entrypoint_ready" in sCommand):
            return self._ftAnswerReadinessProbe(sCommand)
        if "git rev-parse --show-toplevel" in sCommand:
            return (0, S_PROJECT_REPO + "\n")
        if "find" in sCommand and ".vaibify/workflows" in sCommand:
            return (0, S_WORKFLOW_PATH + "\n")
        if "pipeline_state" in sCommand:
            return (1, "")
        if "test -d" in sCommand:
            return self._ftAnswerDirectoryProbe(sCommand)
        if "cp -f" in sCommand or "mv -f" in sCommand:
            return self._ftAnswerFileMove(sCommand)
        if "mkdir -p" in sCommand:
            return self._ftAnswerDirectoryCreate(sCommand)
        if "printenv CONTAINER_USER" in sCommand:
            return (0, "researcher\n")
        if "python3 -I -c" in sCommand:
            # The conftest-version scan parses stdout as JSON; the
            # directory-creation and marker-copy helpers ignore it.
            # An empty object satisfies all three.
            return (0, "{}")
        raise UnmodelledContainerCall(
            "The browser lane's Docker adapter was asked to run a "
            f"command its contract does not model:\n  {sCommand}\n"
            "Add it to LIST_MODELLED_COMMANDS together with the Lane 2 "
            "assertion proving a real container answers the same way. "
            "Do NOT add a default return -- a fake that answers "
            "everything proves nothing."
        )

    # The file-status poll's two TYPED READS. They are adapter methods,
    # not commands, so they are modelled here rather than in
    # LIST_MODELLED_COMMANDS -- the poll stopped composing `xargs -a`
    # over a scratch file when it moved onto typed reads, and the
    # command entry that used to stand for it was retired with it.
    #
    # MEASURED, and worth knowing: no journey in this lane currently
    # reaches either method. A version of them that raised on every
    # call left all seventy tests green, because the lane's journeys do
    # not dwell in an open workflow long enough to poll. They are
    # modelled correctly anyway -- a fake that answers wrongly is a
    # trap for the journey that finally does -- but the coverage claim
    # belongs to whoever writes that journey, not to this file.
    def fdictStatPathMtimes(self, sContainerId, listPaths):
        return {
            sPath: str(self.dictFileModifiedTimes[sPath])
            for sPath in listPaths
            if sPath in self.dictFileModifiedTimes
        }

    def fsHashContainerFileSha256(self, sContainerId, sPath):
        """Hash a file the Files tab models; answer as before for the rest.

        A modelled file answers its real digest, and a path inside a
        modelled folder that holds nothing answers ``""`` (the typed
        read's spelling of "absent"), so an upload's prior hash is a
        real comparison. Every other path keeps the constant it always
        had, which nothing compares.
        """
        if sPath in self.dictProjectFiles:
            return hashlib.sha256(self.dictProjectFiles[sPath]).hexdigest()
        if posixpath.dirname(sPath) in self.setProjectDirectories:
            return ""
        return "0" * 64

    # The Repos panel's discovery, as TYPED READS. Two `find` execs
    # became one directory listing plus one batched existence probe
    # when the panel's poll stopped being able to mutate.
    #
    # MEASURED, on the same terms as the two above: no journey in this
    # lane reaches either method. Versions that raised on every call
    # left all seventy tests green. Modelled correctly regardless --
    # the trap is a fake that answers WRONGLY for the journey that
    # finally arrives -- but claiming no coverage this lane lacks.
    def flistDirectoryEntries(self, sContainerId, sDirectoryPath):
        if not self._fbIsInsideWorkspace(sDirectoryPath):
            raise UnmodelledContainerCall(
                "The browser lane's adapter was asked to list a "
                f"directory its contract does not model: {sDirectoryPath}"
            )
        if not self._fbIsModelledDirectory(sDirectoryPath):
            raise FileNotFoundError(
                f"Cannot list directory in container: {sDirectoryPath}"
            )
        return self._flistChildNames(sDirectoryPath)

    def flistContainerPathsExist(self, sContainerId, listPaths):
        return [
            self._fbPathExists(sPath) for sPath in listPaths
        ]

    def flistContainerDirectoriesExist(self, sContainerId, listPaths):
        """Answer discovery's type probe for the paths it models.

        Every workspace entry this adapter knows about is a
        repository directory, so this and the existence probe agree
        here. They do not agree in production, which is the point of
        asking separately: a plain FILE has no ``.git`` child either,
        and used to be offered as somewhere to run ``git init``.
        """
        return [
            self._fbIsModelledDirectory(self._fsFollowLinkLexically(sPath))
            for sPath in listPaths
        ]

    def flistReadGitRepoStatuses(self, sContainerId, listRepoPaths):
        """Answer the Repos panel's batched git-status typed read.

        A typed read, not a command, so it is exempt from
        ``LIST_MODELLED_COMMANDS`` — the fail-closed COMMAND contract is
        untouched. The fake models no git history, so every requested
        repo reports a clean, empty status rather than raising an
        ``AttributeError`` the caller does not catch (it guards only
        ``OSError``/``ValueError``). Returning the empty list per repo is
        the honest "nothing to report" answer for a container with no
        commits, and it keeps a project-open journey free of a spurious
        500 the moment the panel polls.
        """
        return [
            {"sPath": sRepoPath, "bMissing": False, "sBranch": "main",
             "sPorcelain": "", "sUrl": ""}
            for sRepoPath in listRepoPaths
        ]

    def _fbPathExists(self, sPath):
        """Answer existence from the same fixture facts the probes read."""
        if sPath == S_VAIBIFY_MARKER_DIRECTORY:
            return (sPath in self.dictReadinessDirectoryAges
                or sPath in self.setProjectDirectories)
        if sPath == S_READY_MARKER_PATH:
            return sPath in self._dictFiles or sPath in self.dictProjectFiles
        if sPath == S_WORKFLOW_PATH or sPath in TA_WORKFLOW_PARENT_DIRECTORIES:
            return True
        if (sPath in self.dictProjectFiles
                or sPath in self.dictProjectSymlinks
                or sPath in self.setProjectDirectories):
            return True
        return (
            sPath[len(S_WORKSPACE_ROOT) + 1:].rsplit("/.git", 1)[0]
            in self.setWorkspaceRepositories
        )

    # --- The Files tab's files -------------------------------------
    #
    # An in-memory project volume that REFUSES where the real programs
    # refuse (LIST_MODELLED_FILE_OPERATIONS names the live test behind
    # each). A fake that always succeeded would report every upload
    # landed and every download whole.

    def fnResetProjectFiles(self):
        """Clear project-volume edits and restore default readiness facts."""
        self.dictProjectFiles.clear()
        self.dictProjectSymlinks.clear()
        self.setProjectDirectories.clear()
        self.listStreamedWrites.clear()
        self.iFreeBytes = I_DEFAULT_FREE_BYTES
        self._dictFiles[S_READY_MARKER_PATH] = BA_DEFAULT_READY_MARKER
        self.dictReadinessDirectoryAges.clear()
        self.dictReadinessDirectoryAges[S_VAIBIFY_MARKER_DIRECTORY] = 0

    def fnSeedDirectory(self, sPath):
        """Make a folder exist, with every folder above it."""
        self._fnRequireInsideWorkspace(sPath)
        self._fnRegisterDirectoryChain(sPath)

    def fnSeedFile(self, sPath, baContent):
        """Make a file exist, as an in-container writer would have."""
        self._fnRequireInsideWorkspace(sPath)
        self._fnRegisterDirectoryChain(posixpath.dirname(sPath))
        if sPath == S_READY_MARKER_PATH:
            self._dictFiles[sPath] = baContent
            self.dictProjectFiles.pop(sPath, None)
            self.dictReadinessDirectoryAges.setdefault(S_VAIBIFY_MARKER_DIRECTORY, 0)
            return
        self.dictProjectFiles[sPath] = baContent

    def fnSeedSymlink(self, sPath, sTarget):
        """Make a symlink exist; its target is text, as on a real disk."""
        self._fnRequireInsideWorkspace(sPath)
        self._fnRegisterDirectoryChain(posixpath.dirname(sPath))
        self.dictProjectSymlinks[sPath] = sTarget

    def _fbIsInsideWorkspace(self, sPath):
        return sPath == S_WORKSPACE_ROOT or sPath.startswith(
            S_WORKSPACE_ROOT + "/")

    def _fnRequireInsideWorkspace(self, sPath):
        if not self._fbIsInsideWorkspace(sPath):
            raise UnmodelledContainerCall(
                "A file operation outside the workspace volume, which "
                f"this fake does not speak for: {sPath}"
            )

    def _fnRegisterDirectoryChain(self, sDirectory):
        while sDirectory.startswith(S_WORKSPACE_ROOT + "/"):
            self.setProjectDirectories.add(sDirectory)
            sDirectory = posixpath.dirname(sDirectory)

    def _fbIsModelledDirectory(self, sPath):
        return (
            sPath == S_WORKSPACE_ROOT
            or sPath in self.dictReadinessDirectoryAges
            or sPath in TA_WORKFLOW_PARENT_DIRECTORIES
            or sPath in self.setProjectDirectories
            or sPath[len(S_WORKSPACE_ROOT) + 1:]
            in self.setWorkspaceRepositories
        )

    def _flistChildNames(self, sDirectory):
        setNames = set()
        if sDirectory == S_WORKSPACE_ROOT:
            setNames.update(self.setWorkspaceRepositories)
        for sPath in (
            list(self.dictProjectFiles) + list(self.dictProjectSymlinks)
            + list(self.setProjectDirectories)
        ):
            if posixpath.dirname(sPath) == sDirectory:
                setNames.add(posixpath.basename(sPath))
        return sorted(setNames)

    def _fsFollowLinkLexically(self, sPath):
        """Resolve a chain of modelled links as text; any other path as is."""
        for _ in range(8):
            if sPath not in self.dictProjectSymlinks:
                return sPath
            sTarget = self.dictProjectSymlinks[sPath]
            sPath = posixpath.normpath(posixpath.join(
                posixpath.dirname(sPath), sTarget))
        return sPath

    def _fnRefuseBelowRootOrForbidden(
        self, sPath, sAuthorizedRoot, tForbiddenNames, sVerb,
    ):
        sRoot = posixpath.normpath(sAuthorizedRoot or "/")
        sBelow = posixpath.relpath(sPath, sRoot)
        if sBelow.startswith("..") or sBelow == ".":
            raise ContainerWriteRefusedError(
                f"{sVerb} to {sPath} refused: refused: the path is not "
                "below its authorized root")
        for sName in sBelow.split("/"):
            if sName in tForbiddenNames:
                raise ContainerWriteRefusedError(
                    f"{sVerb} to {sPath} refused: refused: writes "
                    f"through '{sName}' are not permitted")

    def _fnRequireParentFolders(self, sPath, sAuthorizedRoot, bCreate):
        sParent = posixpath.dirname(sPath)
        if self._fbIsModelledDirectory(sParent):
            return
        if not bCreate or not sParent.startswith(
            posixpath.normpath(sAuthorizedRoot or "/") + "/"
        ):
            raise FileNotFoundError(
                errno.ENOENT, f"Cannot write {sPath}: not found: "
                f"'{posixpath.basename(sParent)}'")
        self._fnRegisterDirectoryChain(sParent)

    def _fnRefuseUnwritableFinal(self, sPath, bReplaceAllowed):
        sName = posixpath.basename(sPath)
        if (sPath in self.dictProjectSymlinks
                or self._fbIsModelledDirectory(sPath)):
            raise ContainerWriteRefusedError(
                f"Write to {sPath} refused: refused: '{sName}' is a "
                "symlink or a directory")
        bExists = (sPath in self.dictProjectFiles or (
            sPath == S_READY_MARKER_PATH and sPath in self._dictFiles))
        if bExists and not bReplaceAllowed:
            raise ContainerWriteExistsError(
                f"Write to {sPath} refused: refused: '{sName}' already "
                "exists")

    def _fbaReceiveStream(self, fileSource, iExpectedBytes, sPath):
        listChunks = []
        iReceived = 0
        for baChunk in iter(
            lambda: fileSource.read(I_FILE_STREAM_CHUNK_BYTES), b""
        ):
            iReceived += len(baChunk)
            listChunks.append(baChunk)
        if iExpectedBytes is not None and iReceived != iExpectedBytes:
            raise ContainerWriteRefusedError(
                f"Write to {sPath} refused: refused: {iReceived} bytes "
                f"arrived but {iExpectedBytes} were expected")
        return b"".join(listChunks)

    def fnWriteFileFromStream(
        self, sContainerId, sFilePath, fileSource,
        iExpectedBytes=None, bReplaceAllowed=True, iMode=None,
        sAuthorizedRoot=None, tForbiddenNames=(), bCreateParents=False,
    ):
        """Write one file from a stream; the old bytes survive a refusal."""
        mutationAdmission.fnAssertContainerWriteAdmitted(
            sContainerId, "fnWriteFileFromStream")
        self._fnRequireInsideWorkspace(sFilePath)
        self._fnRefuseBelowRootOrForbidden(
            sFilePath, sAuthorizedRoot, tForbiddenNames, "Write")
        self._fnRequireParentFolders(
            sFilePath, sAuthorizedRoot, bCreateParents)
        self._fnRefuseUnwritableFinal(sFilePath, bReplaceAllowed)
        baContent = self._fbaReceiveStream(
            fileSource, iExpectedBytes, sFilePath)
        if len(baContent) > self.iFreeBytes:
            raise OSError(
                errno.ENOSPC,
                f"Cannot write {sFilePath} in the container: no space "
                "left on device")
        if sFilePath == S_READY_MARKER_PATH:
            self._dictFiles[sFilePath] = baContent
            self.dictProjectFiles.pop(sFilePath, None)
        else:
            self.dictProjectFiles[sFilePath] = baContent
        self.listStreamedWrites.append({
            "sPath": sFilePath, "iBytes": len(baContent),
            "bReplaceAllowed": bReplaceAllowed,
            "sAuthorizedRoot": sAuthorizedRoot,
            "tForbiddenNames": tuple(tForbiddenNames),
            "bCreateParents": bCreateParents,
        })

    def fnMakeDirectory(
        self, sContainerId, sDirectoryPath,
        sAuthorizedRoot=None, tForbiddenNames=(),
    ):
        """Create a folder (and its missing parents below the root)."""
        mutationAdmission.fnAssertContainerWriteAdmitted(
            sContainerId, "fnMakeDirectory")
        self._fnRequireInsideWorkspace(sDirectoryPath)
        self._fnRefuseBelowRootOrForbidden(
            sDirectoryPath, sAuthorizedRoot, tForbiddenNames, "Write")
        if (sDirectoryPath in self.dictProjectFiles
                or (sDirectoryPath == S_READY_MARKER_PATH
                    and sDirectoryPath in self._dictFiles)
                or sDirectoryPath in self.dictProjectSymlinks):
            raise ContainerWriteRefusedError(
                f"Write to {sDirectoryPath} refused: it is not a folder")
        self._fnRegisterDirectoryChain(sDirectoryPath)

    def fdictReadFilesystemUsage(self, sContainerId, sPath):
        """Report the volume's space; ``iFreeBytes`` is the knob."""
        self._fnRequireInsideWorkspace(sPath)
        return {
            "iTotalBytes": I_DEFAULT_FREE_BYTES,
            "iUsedBytes": I_DEFAULT_FREE_BYTES - self.iFreeBytes,
            "iFreeBytes": self.iFreeBytes,
        }

    def _fnRefuseReadOutsideRoot(self, sPath, sAuthorizedRoot):
        sRoot = posixpath.normpath(sAuthorizedRoot or "/")
        if not (sPath + "/").startswith(sRoot.rstrip("/") + "/"):
            raise ContainerReadRefusedError(
                f"Read of {sPath} refused: {sPath!r} is not below "
                f"{sRoot!r}")

    def _fsResolveReadableFile(self, sFilePath, sAuthorizedRoot):
        """Follow in-root links as text; refuse one that leaves the root."""
        sRoot = posixpath.normpath(sAuthorizedRoot or "/")
        sCurrent = sFilePath
        for _ in range(8):
            if sCurrent not in self.dictProjectSymlinks:
                return sCurrent
            sTarget = self.dictProjectSymlinks[sCurrent]
            sResolved = posixpath.normpath(posixpath.join(
                posixpath.dirname(sCurrent), sTarget))
            if not (sResolved + "/").startswith(sRoot.rstrip("/") + "/"):
                raise ContainerReadRefusedError(
                    f"Read of {sFilePath} refused: refused: "
                    f"'{posixpath.basename(sCurrent)}' points to "
                    f"'{sTarget}', which is outside the project")
            sCurrent = sResolved
        raise ContainerReadRefusedError(
            f"Read of {sFilePath} refused: refused: more than 8 links "
            "in a row")

    def fiterReadFileConfined(
        self, sContainerId, sFilePath, sAuthorizedRoot=None,
    ):
        """Yield a file's bytes; every refusal surfaces on the first pull."""
        self._fnRequireInsideWorkspace(sFilePath)
        self._fnRefuseReadOutsideRoot(sFilePath, sAuthorizedRoot)
        sReal = self._fsResolveReadableFile(sFilePath, sAuthorizedRoot)
        if self._fbIsModelledDirectory(sReal):
            raise ContainerReadRefusedError(
                f"Read of {sFilePath} refused: refused: "
                f"'{sFilePath}' is not a regular file")
        dictReadableFiles = (self._dictFiles if sReal == S_READY_MARKER_PATH
            else self.dictProjectFiles)
        if sReal not in dictReadableFiles:
            raise FileNotFoundError(
                errno.ENOENT,
                f"{sFilePath}: not found: '{posixpath.basename(sReal)}'")
        baContent = dictReadableFiles[sReal]
        for iStart in range(0, len(baContent), I_FILE_STREAM_CHUNK_BYTES):
            yield baContent[iStart:iStart + I_FILE_STREAM_CHUNK_BYTES]

    def _fnAddFolderToTar(self, tarOut, sFolder, sArchiveName):
        tarOut.addfile(self._finfoDirectory(sArchiveName))
        for sPath in sorted(self.setProjectDirectories):
            if posixpath.dirname(sPath) == sFolder:
                self._fnAddFolderToTar(
                    tarOut, sPath,
                    f"{sArchiveName}/{posixpath.basename(sPath)}")
        for sPath, baContent in sorted(self.dictProjectFiles.items()):
            if posixpath.dirname(sPath) == sFolder:
                infoFile = tarfile.TarInfo(
                    f"{sArchiveName}/{posixpath.basename(sPath)}")
                infoFile.size = len(baContent)
                tarOut.addfile(infoFile, io.BytesIO(baContent))
        for sPath, sTarget in sorted(self.dictProjectSymlinks.items()):
            if posixpath.dirname(sPath) == sFolder:
                infoLink = tarfile.TarInfo(
                    f"{sArchiveName}/{posixpath.basename(sPath)}")
                infoLink.type = tarfile.SYMTYPE
                infoLink.linkname = sTarget
                tarOut.addfile(infoLink)

    @staticmethod
    def _finfoDirectory(sName):
        infoDirectory = tarfile.TarInfo(sName)
        infoDirectory.type = tarfile.DIRTYPE
        infoDirectory.mode = 0o755
        return infoDirectory

    def fiterReadDirectoryAsTar(
        self, sContainerId, sDirectoryPath, sAuthorizedRoot=None,
    ):
        """Yield a folder as a tar whose links stay links."""
        self._fnRequireInsideWorkspace(sDirectoryPath)
        self._fnRefuseReadOutsideRoot(sDirectoryPath, sAuthorizedRoot)
        if not self._fbIsModelledDirectory(sDirectoryPath):
            raise FileNotFoundError(
                errno.ENOENT, f"{sDirectoryPath}: not found")
        bufferTar = io.BytesIO()
        with tarfile.open(fileobj=bufferTar, mode="w") as tarOut:
            self._fnAddFolderToTar(
                tarOut, sDirectoryPath, posixpath.basename(sDirectoryPath))
        baArchive = bufferTar.getvalue()
        for iStart in range(0, len(baArchive), I_FILE_STREAM_CHUNK_BYTES):
            yield baArchive[iStart:iStart + I_FILE_STREAM_CHUNK_BYTES]

    def ftResultExecuteCommand(self, sContainerId, sCommand, sLane=None):
        self._fnRequireProbeContainer(sContainerId, sCommand)
        return self._ftAnswerModelledCommand(sCommand)

    def fbaFetchCredentialFile(self, sContainerId, sPath):
        """The council's bounded credential read, same modelled paths."""
        return self.fbaFetchFile(sContainerId, sPath)

    def fbaFetchFile(self, sContainerId, sPath, iMaxBytes=None, sLane=None):
        if sPath in self._dictFiles:
            return self._dictFiles[sPath]
        if sPath in self.dictProjectFiles:
            return self.dictProjectFiles[sPath]
        if sPath == S_WORKFLOW_PATH:
            return json.dumps(DICT_WORKFLOW).encode("utf-8")
        # The council's launch-time login-presence probe: the journey
        # models a project the researcher has already logged in to.
        if sPath.endswith("/.claude/.credentials.json"):
            dictOauth = {"accessToken": "fixture-access-token"}
            # Absent by default, exactly as the ordinary journeys want:
            # a login with no stated expiry clamps nothing and the
            # convene form says nothing about it. A test that needs the
            # cap notice sets the module knob and resets it.
            if I_LOGIN_EXPIRES_AT_EPOCH_MILLISECONDS:
                dictOauth["expiresAt"] = I_LOGIN_EXPIRES_AT_EPOCH_MILLISECONDS
            return json.dumps({"claudeAiOauth": dictOauth}).encode("utf-8")
        raise FileNotFoundError(sPath)

    def fnWriteFile(
        self, sContainerId, sPath, baContent,
        iMode=None, iUid=None, iGid=None,
        sAuthorizedRoot=None, tForbiddenNames=(),
    ):
        self._dictFiles[sPath] = baContent

    def fnWriteFileViaTar(
        self, sContainerId, sPath, baContent,
        iMode=None, iUid=None, iGid=None,
        sAuthorizedRoot=None, tForbiddenNames=(),
    ):
        self._dictFiles[sPath] = baContent

    def fnWriteTreeViaTar(
        self, sContainerId, sDestinationDirectory, listHostPaths,
        iUid=None, iGid=None, sArchiveName=None,
        sAuthorizedRoot=None, tForbiddenNames=(),
        bCreateDestination=False, ffnMemberFilter=None,
    ):
        """Record the tree copy as one entry per archived top-level path.

        Recorded rather than ignored so a journey can assert WHAT
        crossed into the container. The real primitive walks each
        directory; the lane only ever asserts the selection it passed,
        so the top level is the honest granularity to model -- pretending
        to expand a host tree here would be inventing content the fake
        never read.
        """
        import os
        for sHostPath in listHostPaths:
            sLanded = f"{sDestinationDirectory}/{os.path.basename(sHostPath)}"
            self.listSeededPaths.append(sLanded)

    def ftRunInContainerStreamed(
        self, sContainerId, sCommand, sWorkdir=None, sUser=None, sLane=None
    ):
        from types import SimpleNamespace
        # Same fail-closed contract as the blocking API: only modelled
        # commands answer; anything else raises rather than inventing a
        # green exit code the browser lane would read as a real success.
        self._fnRequireProbeContainer(sContainerId, sCommand)
        iExitCode, sStdout = self._ftAnswerModelledCommand(sCommand)
        return SimpleNamespace(
            iExitCode=iExitCode, sStdout=sStdout, sStderr="",
        )
