"""Tests for vaibify.gui.routes.reproducibilityRoutes — L3 endpoints.

Covers all four endpoints registered by ``reproducibilityRoutes.fnRegisterAll``:

* ``GET .../level3/readiness`` — returns the L3 readiness gap dict.
* ``GET .../level3/attestation`` — returns the most-recent + history.
* ``POST .../level3/verify`` — kicks off a background rebuild task.
* ``POST .../level3/reproduce-script`` — generates ``reproduce.sh``.
"""

import asyncio
import json
import os
import time
from unittest.mock import patch

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from tests.carrierStandDown import fnStandCarrierDown
from vaibify.gui import verificationProgress
from vaibify.gui.routes import reproducibilityRoutes
from vaibify.reproducibility import reproductionRecord
from vaibify.gui.routes.reproducibilityRoutes import (
    _DICT_VERIFY_TASKS,
    _fdictBuildAttestationResponse,
    _fdictRunReproductionSync,
    _fbPersistAttestation,
    _fsResolveImageDigest,
    fnRegisterAll,
)
from vaibify.reproducibility.rerunVerification import (
    S_DIVERGENCE_PIPELINE_FAILED,
    fiCountManifestEntriesOrZero,
)
from vaibify.reproducibility.l3Attestation import (
    S_STATUS_PASSED,
    fdictBuildAttestation,
    fnWriteAttestation,
    fsCurrentManifestDigest,
)


S_CONTAINER_ID = "repro_cid"


def _fdictBuildWorkflow(sProjectRepo):
    """Return a minimal workflow dict with project repo + L3 readiness."""
    return {
        "sProjectRepoPath": sProjectRepo,
        "dictRemotes": {},
        "listSteps": [],
        # The determinism question answered (one question since
        # 2026-10-17); an unanswered fixture would exercise the
        # REFUSAL path in every test below.
        "dictDeterminism": {
            "sRepeatabilityAnswer": "speed",
            "sExecutionProfile": "speed-v1",
        },
        "bNoStandaloneBinaries": True,
        "listDeclaredBinaries": [],
    }


@pytest.fixture
def fixtureProjectRepo(tmp_path):
    """Create a tmpdir to act as the project repo root."""
    sRepo = str(tmp_path / "project")
    os.makedirs(sRepo, exist_ok=True)
    return sRepo


@pytest.fixture
def fixtureCarrierStoodDown(monkeypatch):
    """Stand the carrier down for the routes this module drives bare.

    Every mutating route in reproducibilityRoutes now binds its work to
    the container's owner record, which this module's bare
    ``FastAPI()`` has not got. Requested only by the tests that reach a
    carrier, so the ones asserting a 400/409 still prove the route
    refuses BEFORE it gets there. What this module proves is what each
    route DOES -- where the script is written, what the readiness
    payload says, that the declaration is cleared -- and nothing about
    the admission it runs under; that lives in
    ``tests/testCarrierMigratedRoutes.py``. See
    ``tests/carrierStandDown.py`` for what the stand-down costs.
    """
    fnStandCarrierDown(monkeypatch, reproducibilityRoutes)


@pytest.fixture(autouse=True)
def fixtureClearTaskRegistry():
    """Ensure each test starts with a clean verify-task registry."""
    _DICT_VERIFY_TASKS.clear()
    verificationProgress.DICT_LAST_SETTLED.clear()
    yield
    _DICT_VERIFY_TASKS.clear()
    verificationProgress.DICT_LAST_SETTLED.clear()


@pytest.fixture
def fixtureWorkflow(fixtureProjectRepo):
    return _fdictBuildWorkflow(fixtureProjectRepo)


def _fclientBuildTestClient(dictWorkflow, connectionDocker=None):
    """Build the test app around one workflow; return its client."""
    app = FastAPI()
    app.state.listLifespanStartup = []
    app.state.listLifespanShutdown = []
    dictWorkflows = {S_CONTAINER_ID: dictWorkflow}
    sWorkflowPath = (
        dictWorkflow["sProjectRepoPath"]
        + "/.vaibify/workflows/project.json"
    )

    def _fnSave(sId, dictWf):
        pass

    dictCtx = {
        "docker": connectionDocker,
        "workflows": dictWorkflows,
        "paths": {S_CONTAINER_ID: sWorkflowPath},
        "pipelineTasks": {},
        "sourceCodeDeps": {},
        "setAllowedContainers": {S_CONTAINER_ID},
        "sSessionToken": "tok",
        "require": lambda *aArgs: None,
        "save": _fnSave,
        "variables": lambda sId: {},
        "workflowDir": lambda sId: dictWorkflow["sProjectRepoPath"],
    }
    fnRegisterAll(app, dictCtx)
    return TestClient(app)


@pytest.fixture
def fixtureClient(fixtureWorkflow):
    return _fclientBuildTestClient(fixtureWorkflow)


def _fnSeedReadyL3Repo(sProjectRepo):
    """Seed a project repo so it passes every L3 readiness verifier.

    Sets up MANIFEST.sha256, requirements.lock, .vaibify/environment.json,
    Dockerfile, reproduce.sh and the rerun assessor beside it — all the
    artefacts the L3 readiness composition needs to return True.
    """
    import hashlib
    pathDir = os.path.join(sProjectRepo, ".vaibify")
    os.makedirs(pathDir, exist_ok=True)
    # environment.json with digest-pinned image.
    dictEnv = {
        "dictContainer": {"sImageDigest": "img@sha256:" + "a" * 64},
        "sSchemaVersion": "1",
    }
    with open(os.path.join(pathDir, "environment.json"), "w") as fh:
        json.dump(dictEnv, fh)
    # Dockerfile with digest-pinned base + SOURCE_DATE_EPOCH.
    sDockerBody = (
        "FROM python@sha256:" + "b" * 64 + "\n"
        "ENV SOURCE_DATE_EPOCH=1700000000\n"
    )
    with open(os.path.join(sProjectRepo, "Dockerfile"), "w") as fh:
        fh.write(sDockerBody)
    # requirements.lock with hash.
    sLockBody = (
        "click==8.1.7 \\\n"
        "    --hash=sha256:" + "a" * 64 + "\n"
    )
    with open(os.path.join(sProjectRepo, "requirements.lock"), "w") as fh:
        fh.write(sLockBody)
    # reproduce.sh.
    sReproBody = "#!/usr/bin/env bash\nset -e\n"
    with open(os.path.join(sProjectRepo, "reproduce.sh"), "w") as fh:
        fh.write(sReproBody)
    # Manifest listing the whole envelope: its scope widened on
    # 2026-09-14, so one naming only reproduce.sh and the Dockerfile
    # reads as incomplete and the readiness route refuses.
    sReproHash = hashlib.sha256(sReproBody.encode()).hexdigest()
    from tests.levelGateStubs import fsWriteRerunAssessor
    import pathlib
    sAssessor = fsWriteRerunAssessor(pathlib.Path(sProjectRepo), {"listSteps": []})
    with open(os.path.join(sProjectRepo, sAssessor), "rb") as fileAssessor:
        sAssessorHash = hashlib.sha256(fileAssessor.read()).hexdigest()
    sDockerHash = hashlib.sha256(sDockerBody.encode()).hexdigest()
    sLockHash = hashlib.sha256(sLockBody.encode()).hexdigest()
    with open(
        os.path.join(pathDir, "environment.json"), "rb",
    ) as fileEnvelope:
        sEnvelopeHash = hashlib.sha256(fileEnvelope.read()).hexdigest()
    sManifestBody = (
        f"{sReproHash}  reproduce.sh\n"
        f"{sAssessorHash}  {sAssessor}\n"
        f"{sDockerHash}  Dockerfile\n"
        f"{sLockHash}  requirements.lock\n"
        f"{sEnvelopeHash}  .vaibify/environment.json\n"
    )
    with open(os.path.join(sProjectRepo, "MANIFEST.sha256"), "w") as fh:
        fh.write(sManifestBody)


# ============================================================================
# GET .../level3/readiness
# ============================================================================


@pytest.mark.falsification
def test_a_paused_probe_still_gets_snapshot_backed_gates(
    fixtureWorkflow, monkeypatch,
):
    """The gates run over the one-exec snapshot even when the probe pauses.

    The snapshot's first placement was INSIDE the pausable probe --
    it is the one read of the three that never needed an admission,
    being a declared typed read -- so the open-time race that pauses
    the probe on every dashboard open silenced the fix entirely:
    "container probe 0.01s, gates 10.91s", measured 2026-09-16 on a
    real project. The snapshot is taken before the probe now, and
    this drives the route with the probe FORCED paused to hold that.

    Kills: emptying the route's snapshot phase (``filesSnapshot =
    None``), which is behaviourally the shipped placement -- a paused
    probe hands the gates the live adapter, and every read is a
    container round trip again.
    """
    objSentinel = object()
    dictSeen = {}

    def _fobjSnapshot(dictCtx, sContainerId, dictWorkflow):
        return objSentinel

    async def _fdictPausedDrain(sContainerId, fnRead, sName, request):
        return {"bPaused": True, "sPausedBy": "test-holder",
                "objResult": None}

    def _fdictCapturePayload(dictCtx, sContainerId, dictWorkflow,
                             filesRepo, dictProbed, dictImageCurrency):
        dictSeen["filesRepo"] = filesRepo
        dictSeen["dictProbed"] = dictProbed
        return {"bStub": True}

    monkeypatch.setattr(
        reproducibilityRoutes, "ffilesSnapshotForWorkflow",
        _fobjSnapshot,
    )
    monkeypatch.setattr(
        reproducibilityRoutes, "fdictRunAutomaticReadUnderTheDrain",
        _fdictPausedDrain,
    )
    monkeypatch.setattr(
        reproducibilityRoutes, "_fdictBuildReadinessPayload",
        _fdictCapturePayload,
    )
    monkeypatch.setattr(
        reproducibilityRoutes, "fdictAssessEnvelopeImageCurrency",
        lambda dictCtx, sContainerId, filesRepo: {
            "sLiveImageDigest": "",
        },
    )
    clientApp = _fclientBuildTestClient(fixtureWorkflow)
    response = clientApp.get(
        f"/api/workflow/{S_CONTAINER_ID}/level3/readiness",
    )
    assert response.status_code == 200, response.text
    assert dictSeen["dictProbed"]["bProbePaused"] is True, (
        "the probe was not paused, so this run proves nothing about "
        "the placement it exists to hold"
    )
    assert dictSeen["filesRepo"] is objSentinel, (
        "a paused probe handed the gates the live adapter; the "
        "snapshot is being taken inside the probe again"
    )



def test_l3_readiness_returns_gap_dict(
    fixtureClient, fixtureCarrierStoodDown,
):
    """A bare workflow returns iProofLevel=0 and the readiness gap dict.

    Stood down since 2026-09-15: the readiness GET execs twice -- the
    lock probe and the record-kind question -- so it opens a mode-(b)
    carrier and binds to the container's owner record, which this
    module's bare ``FastAPI()`` has not got. What the admission is
    lives in ``tests/testCarrierMigratedRoutes.py``; what the payload
    SAYS lives here.
    """
    response = fixtureClient.get(
        f"/api/workflow/{S_CONTAINER_ID}/level3/readiness",
    )
    assert response.status_code == 200
    dictBody = response.json()
    assert "iProofLevel" in dictBody
    dictGaps = dictBody["dictL3ReadinessGaps"]
    for sKey in (
        "bManifestComplete", "bDependencyLockHashed",
        "bEnvironmentDigestPinned", "bDockerfilePinned",
        "bReproduceScriptPinned", "bDeterminismDeclared",
        "bL3ReadinessOK", "bL3AttestationCurrent",
        "sManifestDigest",
    ):
        assert sKey in dictGaps


def test_l3_readiness_unknown_container_404(fixtureClient):
    """An unregistered container id returns 404."""
    response = fixtureClient.get("/api/workflow/no-such-id/level3/readiness")
    assert response.status_code == 404


# ============================================================================
# GET .../level3/attestation
# ============================================================================


def test_l3_attestation_returns_empty_when_no_file(fixtureClient):
    """With no attestation on disk, dictCurrentAttestation is None."""
    response = fixtureClient.get(
        f"/api/workflow/{S_CONTAINER_ID}/level3/attestation",
    )
    assert response.status_code == 200
    dictBody = response.json()
    assert dictBody["dictCurrentAttestation"] is None
    assert dictBody["listHistory"] == []
    assert dictBody["dictInFlight"] is None
    assert dictBody["sLiveManifestDigest"] == ""


def test_l3_attestation_returns_current_and_history(
    fixtureClient, fixtureWorkflow,
):
    """A written attestation surfaces under dictCurrentAttestation."""
    sRepo = fixtureWorkflow["sProjectRepoPath"]
    pathManifest = os.path.join(sRepo, "MANIFEST.sha256")
    with open(pathManifest, "w") as fh:
        fh.write("# minimal\n")
    sDigest = fsCurrentManifestDigest(sRepo)
    dictAttestation = fdictBuildAttestation(
        S_STATUS_PASSED, sDigest, "img@sha256:def",
        1.5, 1, 1, [], "",
    )
    fnWriteAttestation(sRepo, dictAttestation)
    response = fixtureClient.get(
        f"/api/workflow/{S_CONTAINER_ID}/level3/attestation",
    )
    assert response.status_code == 200
    dictBody = response.json()
    assert dictBody["dictCurrentAttestation"] is not None
    assert dictBody["dictCurrentAttestation"]["sStatus"] == S_STATUS_PASSED
    assert len(dictBody["listHistory"]) == 1


def test_l3_attestation_empty_project_repo(
    fixtureClient, fixtureWorkflow,
):
    """A workflow without sProjectRepoPath returns empty fields without crashing."""
    fixtureWorkflow["sProjectRepoPath"] = ""
    response = fixtureClient.get(
        f"/api/workflow/{S_CONTAINER_ID}/level3/attestation",
    )
    assert response.status_code == 200
    dictBody = response.json()
    assert dictBody["dictCurrentAttestation"] is None
    assert dictBody["listHistory"] == []
    assert dictBody["sLiveManifestDigest"] == ""


def test_attestation_response_includes_in_flight_status(fixtureProjectRepo):
    """_fdictBuildAttestationResponse reports an in-flight status when present."""
    dictStatus = {"sPhase": "running", "sProjectRepoPath": fixtureProjectRepo}
    _DICT_VERIFY_TASKS[S_CONTAINER_ID] = {
        "task": None, "dictStatus": dictStatus,
    }
    dictResp = _fdictBuildAttestationResponse(
        S_CONTAINER_ID, fixtureProjectRepo,
    )
    assert dictResp["dictInFlight"] == dictStatus
    dictOther = _fdictBuildAttestationResponse(
        S_CONTAINER_ID, fixtureProjectRepo + "Other",
    )
    assert dictOther["dictInFlight"] is None, (
        "another project's verification was shown as this project's"
    )


# ============================================================================
# POST .../level3/verify
# ============================================================================


def test_l3_verify_without_project_repo_returns_409(
    fixtureClient, fixtureWorkflow,
):
    """An empty sProjectRepoPath blocks verify with 409."""
    fixtureWorkflow["sProjectRepoPath"] = ""
    response = fixtureClient.post(
        f"/api/workflow/{S_CONTAINER_ID}/level3/verify",
    )
    assert response.status_code == 409
    assert "no project repo" in response.text.lower()


def test_l3_verify_without_readiness_returns_409(
    fixtureClient, fixtureCarrierStoodDown,
):
    """Failing readiness checks block verify with 409, and say which.

    The refusal used to point at a tab; from 2026-08-30 it names the
    failing verifiers, because a researcher met the old one over a
    single gap on a row the dashboard was painting green and had no
    way to connect the two.

    Asserted on MEANING, not wording: the phrasing will be edited
    again, and a test pinned to a sentence gets rewritten rather than
    consulted. What must survive an edit is that the body identifies a
    specific gap instead of sending the reader somewhere.
    """
    response = fixtureClient.post(
        f"/api/workflow/{S_CONTAINER_ID}/level3/verify",
    )
    assert response.status_code == 409
    sDetail = response.json()["detail"].lower()
    assert "level 3" in sDetail
    assert any(
        sGap in sDetail for sGap in (
            "manifest", "dependency lock", "environment snapshot",
            "dockerfile", "reproduce.sh", "repeatability rules",
            "standalone packages",
        )
    ), (
        "the refusal names no specific readiness gap, so the "
        f"researcher must go hunting for it: {sDetail!r}"
    )


@pytest.mark.falsification
def test_the_stale_image_refusal_survives_a_docker_id_path_parameter(
    fixtureWorkflow, fixtureCarrierStoodDown, monkeypatch,
):
    """The package check must fire when the route is addressed by ID.

    The dashboard addresses this route by DOCKER CONTAINER ID (the
    tile's ``data-container-id``), while the registry that maps a
    project to its ``vaibify.yml`` is keyed by project NAME. Fed the
    raw path parameter, the lookup finds nothing, answers
    ``bChecked: False``, and the stale-image refusal is silently
    disabled for every real dashboard request — which is how it
    shipped (found by external review, 2026-09-01). The two identities
    are kept distinct here for the same reason the owner-map lesson
    demands it: with name == id the defect is invisible.

    Kills: In fdictL3Verify, assign sContainerName = sContainerId
    instead of resolving it through fsContainerNameForId, so the
    registry lookup misses and the declaration comparison is disabled.
    """
    from types import SimpleNamespace

    sProjectName = "distinct-project-name"
    assert sProjectName != S_CONTAINER_ID
    sRepo = fixtureWorkflow["sProjectRepoPath"]
    os.makedirs(os.path.join(sRepo, ".vaibify"), exist_ok=True)
    with open(
        os.path.join(sRepo, ".vaibify", "requirements.txt"), "w",
    ) as fileMirror:
        fileMirror.write("numpy\n")
    monkeypatch.setattr(
        "vaibify.config.registryManager.fdictLoadRegistry",
        lambda: {"listProjects": [{
            "sName": sProjectName,
            "sContainerName": sProjectName,
            "sMode": "container",
            "sConfigPath": "/nonexistent/vaibify.yml",
        }]},
    )
    monkeypatch.setattr(
        "vaibify.cli.configLoader.fconfigLoadFromPath",
        lambda sPath: SimpleNamespace(
            listPythonPackages=["numpy", "pytest"],
        ),
    )

    class _FakeDaemon:
        def flistGetRunningContainers(self):
            return [{"sContainerId": S_CONTAINER_ID,
                     "sName": sProjectName}]

    clientTest = _fclientBuildTestClient(fixtureWorkflow, _FakeDaemon())
    response = clientTest.post(
        f"/api/workflow/{S_CONTAINER_ID}/level3/verify",
    )
    assert response.status_code == 409
    sDetail = response.json()["detail"]
    assert "missing from the image" in sDetail, (
        "the declaration mismatch did not refuse, so the lookup never "
        f"found the project: {sDetail!r}"
    )
    assert "pytest" in sDetail
    # The remedy is direction-specific: a declared-but-missing package
    # is fixed by a rebuild. The other direction says the opposite, so
    # a shared remedy sentence would send one researcher in circles —
    # which it did (2026-09-01).
    assert "rebuild the image" in sDetail


def test_l3_verify_returns_202_with_handle_when_ready(
    fixtureClient, fixtureWorkflow, fixtureCarrierStoodDown,
):
    """An L3-ready workflow accepts the verify request and returns a handle."""
    _fnSeedReadyL3Repo(fixtureWorkflow["sProjectRepoPath"])
    # Patch the heavy work to a no-op that just sets a passing result.
    with patch(
        "vaibify.gui.routes.reproducibilityRoutes."
        "fdictRerunAndVerifyThroughShadow",
        return_value={
            "bPassed": True,
            "iOutputHashesMatched": 2,
            "iOutputHashesTotal": 2,
            "listDivergedHashes": [],
        },
    ):
        response = fixtureClient.post(
            f"/api/workflow/{S_CONTAINER_ID}/level3/verify",
        )
    assert response.status_code == 200
    dictBody = response.json()
    assert dictBody["bAccepted"] is True
    assert dictBody["sPhase"] == "starting"
    assert "sManifestDigestAtAttestation" in dictBody


def test_l3_verify_refuses_when_already_in_flight(
    fixtureClient, fixtureWorkflow,
):
    """A second verify while one is in flight returns 409."""
    _fnSeedReadyL3Repo(fixtureWorkflow["sProjectRepoPath"])

    # Build a "running" task so the gate trips.
    class _StubTask:
        def done(self):
            return False

    _DICT_VERIFY_TASKS[S_CONTAINER_ID] = {
        "task": _StubTask(),
        "dictStatus": {"sPhase": "running"},
    }
    response = fixtureClient.post(
        f"/api/workflow/{S_CONTAINER_ID}/level3/verify",
    )
    assert response.status_code == 409
    assert "already running" in response.text.lower()


# ============================================================================
# Background worker helpers — exercise via direct calls
# ============================================================================


S_WORKFLOW_PATH_SUFFIX = "/.vaibify/workflows/project.json"


def _fdictRunSyncWithOutcome(fixtureProjectRepo, dictOutcome):
    """Drive _fdictRunReproductionSync with a canned shared-lane outcome.

    The shared entry point is patched, not the manifest primitives, so
    these tests stay about what the route does with an outcome —
    threading it out with the image digest — rather than re-testing the
    derivation that ``testRerunHashCompareMutationCoverage`` owns.

    The patched name is the SHADOW entry point, which is what the route
    calls since tier 5 stopped re-running in the researcher's own
    container. Patching it also keeps these tests from touching a
    daemon: the real function creates a container. That the route
    really does call this name rather than the old one is not asserted
    here — ``testRerunVerifiesWhatItRan`` drives the route with the
    lane unpatched and the three trees distinct.
    """
    with patch(
        "vaibify.gui.routes.reproducibilityRoutes."
        "fdictRerunAndVerifyThroughShadow",
        return_value=dictOutcome,
    ):
        return _fdictRunReproductionSync(
            None, S_CONTAINER_ID, {"listSteps": []},
            fixtureProjectRepo + S_WORKFLOW_PATH_SUFFIX,
            fixtureProjectRepo,
        )


def test_run_reproduction_sync_reports_mismatches(fixtureProjectRepo):
    """_fdictRunReproductionSync surfaces manifest mismatches in listDiverged."""
    dictResult = _fdictRunSyncWithOutcome(fixtureProjectRepo, {
        "bPassed": False,
        "iOutputHashesMatched": 4,
        "iOutputHashesTotal": 5,
        "listDivergedHashes": ["a.txt"],
    })
    assert dictResult["bPassed"] is False  # mismatches block pass
    assert "a.txt" in dictResult["listDivergedHashes"]
    assert dictResult["iOutputHashesMatched"] == 4
    assert dictResult["iOutputHashesTotal"] == 5


def test_run_reproduction_sync_reports_pipeline_failure(fixtureProjectRepo):
    """A rerun failure leads listDiverged with the run-failed line.

    Pinned to the CONSTANT, not to its wording: the wording is
    researcher-facing and has already been rewritten once, and a test
    carrying its own copy of the sentence pins the phrasing rather
    than the behaviour.
    """
    dictResult = _fdictRunSyncWithOutcome(fixtureProjectRepo, {
        "bPassed": False,
        "iOutputHashesMatched": 2,
        "iOutputHashesTotal": 2,
        "listDivergedHashes": [S_DIVERGENCE_PIPELINE_FAILED],
    })
    assert dictResult["bPassed"] is False
    assert dictResult["listDivergedHashes"][0] == (
        S_DIVERGENCE_PIPELINE_FAILED
    )


def test_run_reproduction_sync_passes_when_clean(fixtureProjectRepo):
    """A successful rerun + clean manifest yields bPassed=True."""
    dictResult = _fdictRunSyncWithOutcome(fixtureProjectRepo, {
        "bPassed": True,
        "iOutputHashesMatched": 3,
        "iOutputHashesTotal": 3,
        "listDivergedHashes": [],
    })
    assert dictResult["bPassed"] is True
    assert dictResult["iOutputHashesMatched"] == 3


def test_run_reproduction_sync_passes_the_active_workflow_through(
    fixtureProjectRepo,
):
    """The route's own workflow and path must reach the shared lane.

    Rediscovering a workflow below this point is how a container hosting
    two project repos ends up re-running one and attesting the other.
    """
    dictWorkflow = {"sWorkflowName": "Active", "listSteps": []}
    sWorkflowPath = fixtureProjectRepo + S_WORKFLOW_PATH_SUFFIX
    listSeen = []

    def _fdictRecord(
        connectionDocker, sContainerId, dictRunWorkflow, sRunWorkflowPath,
        filesRepo, fnStatusCallback=None, dictImageOrigin=None,
    ):
        listSeen.append((sContainerId, dictRunWorkflow, sRunWorkflowPath))
        return {
            "bPassed": True, "iOutputHashesMatched": 0,
            "iOutputHashesTotal": 0, "listDivergedHashes": [],
        }

    with patch(
        "vaibify.gui.routes.reproducibilityRoutes."
        "fdictRerunAndVerifyThroughShadow",
        side_effect=_fdictRecord,
    ):
        _fdictRunReproductionSync(
            None, S_CONTAINER_ID, dictWorkflow, sWorkflowPath,
            fixtureProjectRepo,
        )
    assert listSeen == [(S_CONTAINER_ID, dictWorkflow, sWorkflowPath)]


# ----------------------------------------------------------------------
# The verify worker must never leave a task hanging. These four cases
# were previously asserted one frame lower, against a CLI helper the
# dashboard no longer calls (it resolved a *host* path, which a
# container project repo can never be). The guarantee is unchanged and
# is now asserted where it actually lives: whatever the rerun raises,
# the worker records a verdict.
# ----------------------------------------------------------------------


def _fnRunWorkerWith(fixtureProjectRepo, **kwargsPatch):
    """Run the verify worker once and return the resulting phase."""
    from vaibify.gui.routes import reproducibilityRoutes

    _DICT_VERIFY_TASKS[S_CONTAINER_ID] = {
        "task": None,
        "dictStatus": {"sPhase": "starting"},
    }
    with patch(
        "vaibify.gui.routes.reproducibilityRoutes."
        "_fdictRunReproductionSync",
        **kwargsPatch,
    ):
        asyncio.run(reproducibilityRoutes._fnRunVerificationWorker(
            S_CONTAINER_ID, fixtureProjectRepo, "sha256:m",
            {"listSteps": []}, None,
            fixtureProjectRepo + S_WORKFLOW_PATH_SUFFIX,
        ))
    return _DICT_VERIFY_TASKS[S_CONTAINER_ID]["dictStatus"]["sPhase"]


def test_verify_worker_records_no_verdict_on_import_error(
    fixtureProjectRepo,
):
    """An ImportError beneath the rerun reaches no verdict."""
    assert _fnRunWorkerWith(
        fixtureProjectRepo, side_effect=ImportError("not installed"),
    ) == "no-verdict"


def test_verify_worker_records_no_verdict_on_runtime_exception(
    fixtureProjectRepo,
):
    """An Exception inside the rerun is caught, not left to hang."""
    assert _fnRunWorkerWith(
        fixtureProjectRepo, side_effect=RuntimeError("boom"),
    ) == "no-verdict"


def test_verify_worker_records_no_verdict_on_system_exit(
    fixtureProjectRepo,
):
    """A SystemExit must not leave the phase stuck on "running".

    SystemExit is not an Exception, so an ``except Exception`` alone
    lets the task die done-with-exception: no attestation, no phase
    change, and a dashboard that spins forever. The phase this
    settles into is the property; that it is spelled "no-verdict"
    rather than "failed" is the separate guarantee below.
    """
    assert _fnRunWorkerWith(
        fixtureProjectRepo, side_effect=SystemExit(1),
    ) == "no-verdict"


def test_a_crashed_verification_writes_no_attestation(fixtureProjectRepo):
    """A crash says nothing about whether the workflow reproduces.

    Writing one as ``failed`` put a scientific claim on a researcher's
    disk -- keyed to a manifest digest, saying the project failed to
    reproduce -- on the strength of vaibify's own machinery breaking.
    It also destroyed any EARLIER passing attestation, which the
    unchanged manifest digest still entitled the project to.
    """
    from vaibify.reproducibility.l3Attestation import fdictReadAttestation

    assert _fnRunWorkerWith(
        fixtureProjectRepo, side_effect=RuntimeError("boom"),
    ) == "no-verdict"
    assert fdictReadAttestation(fixtureProjectRepo) is None


def test_a_crash_is_reported_to_the_researcher(fixtureProjectRepo):
    """Not attesting must not mean saying nothing.

    The refusal outlives its task -- the task entry is evicted on
    completion -- so the reason has to live somewhere the attestation
    response can still read it.
    """
    from vaibify.gui.routes import reproducibilityRoutes

    _fnRunWorkerWith(fixtureProjectRepo, side_effect=RuntimeError("boom"))
    dictNoVerdict = reproducibilityRoutes._DICT_LAST_NO_VERDICT[
        (S_CONTAINER_ID, fixtureProjectRepo)
    ]
    assert any(
        "boom" in sReason
        for sReason in dictNoVerdict["listReasons"]
    ), dictNoVerdict


def test_verify_worker_records_success_path(fixtureProjectRepo):
    """A clean reproduction ends on the passed phase."""
    assert _fnRunWorkerWith(fixtureProjectRepo, return_value={
        "bPassed": True,
        "iOutputHashesMatched": 1,
        "iOutputHashesTotal": 1,
        "listDivergedHashes": [],
        "sImageDigest": "",
        "sRunLogPath": "",
    }) == "passed"


# ============================================================================
# manifest entry count, _fsResolveImageDigest
# ============================================================================


def test_manifest_entry_count_handles_missing_manifest(fixtureProjectRepo):
    """A missing manifest yields 0, not an exception."""
    assert fiCountManifestEntriesOrZero(fixtureProjectRepo) == 0


def test_resolve_image_digest_handles_missing_environment(fixtureProjectRepo):
    """A missing environment.json yields an empty digest string."""
    assert _fsResolveImageDigest(fixtureProjectRepo) == ""


def test_resolve_image_digest_prefers_nested_field(fixtureProjectRepo):
    """dictContainer.sImageDigest wins over the flat field."""
    pathDir = os.path.join(fixtureProjectRepo, ".vaibify")
    os.makedirs(pathDir, exist_ok=True)
    with open(os.path.join(pathDir, "environment.json"), "w") as fh:
        json.dump({
            "dictContainer": {"sImageDigest": "img@sha256:abc"},
            "sImageDigest": "flat@sha256:def",
        }, fh)
    assert _fsResolveImageDigest(fixtureProjectRepo) == "img@sha256:abc"


def test_resolve_image_digest_falls_back_to_flat(fixtureProjectRepo):
    """When dictContainer is absent, returns the flat sImageDigest."""
    pathDir = os.path.join(fixtureProjectRepo, ".vaibify")
    os.makedirs(pathDir, exist_ok=True)
    with open(os.path.join(pathDir, "environment.json"), "w") as fh:
        json.dump({"sImageDigest": "flat@sha256:def"}, fh)
    assert _fsResolveImageDigest(fixtureProjectRepo) == "flat@sha256:def"


# ============================================================================
# _fbPersistAttestation
# ============================================================================


def test_persist_attestation_writes_passed_status(fixtureProjectRepo):
    """A passed rerun result writes a passed attestation."""
    dictResult = {
        "bPassed": True,
        "iOutputHashesMatched": 5,
        "iOutputHashesTotal": 5,
        "listDivergedHashes": [],
        "sImageDigest": "img@sha256:abc",
        "sRunLogPath": "",
    }
    _fbPersistAttestation(
        fixtureProjectRepo, "sha256:manifest", dictResult, 2.5,
    )
    pathAttestation = os.path.join(
        fixtureProjectRepo, ".vaibify", "l3_attestation.json",
    )
    assert os.path.isfile(pathAttestation)
    with open(pathAttestation) as fh:
        dictPayload = json.load(fh)
    assert dictPayload["sStatus"] == "passed"
    assert dictPayload["iOutputHashesMatched"] == 5


@pytest.mark.falsification
def test_the_outcome_names_this_attempts_dated_manifest(fixtureProjectRepo):
    """The settled report opens the attempt's own file, never the root.

    Kills: naming the root REPRODUCED.sha256 -- on a reader's clone that
    is the author's file, and in any repository it is whichever attempt
    wrote last, not necessarily this one.
    """
    dictResult = {
        "bPassed": False,
        "iOutputHashesMatched": 0,
        "iOutputHashesTotal": 1,
        "listDivergedHashes": ["out.csv"],
        "listFileOutcomes": [{
            "sPath": "out.csv", "sExpected": "a" * 64,
            "sObserved": "b" * 64, "sStatus": "diverged",
        }],
        "sImageDigest": "img@sha256:abc",
        "sRunLogPath": "",
    }
    assert _fbPersistAttestation(
        fixtureProjectRepo, "sha256:manifest", dictResult, 2.5,
    ) is True
    sNamed = dictResult["sReproducedManifestPath"]
    assert sNamed.startswith(".vaibify/reproducedManifests/"), sNamed
    assert sNamed.endswith("_failed.sha256"), sNamed
    assert sNamed in dictResult["listRecordPathsWritten"]
    assert os.path.isfile(os.path.join(fixtureProjectRepo, sNamed))


def test_persist_attestation_writes_failed_status(fixtureProjectRepo):
    """A failed rerun result writes a failed attestation."""
    dictResult = {
        "bPassed": False,
        "iOutputHashesMatched": 0,
        "iOutputHashesTotal": 3,
        "listDivergedHashes": ["a", "b"],
        "sImageDigest": "",
        "sRunLogPath": "",
    }
    _fbPersistAttestation(
        fixtureProjectRepo, "sha256:manifest", dictResult, 1.0,
    )
    pathAttestation = os.path.join(
        fixtureProjectRepo, ".vaibify", "l3_attestation.json",
    )
    with open(pathAttestation) as fh:
        dictPayload = json.load(fh)
    assert dictPayload["sStatus"] == "failed"


def test_persist_attestation_logs_on_oserror(fixtureProjectRepo, caplog):
    """An OSError during write is logged and swallowed."""
    dictResult = {
        "bPassed": True,
        "iOutputHashesMatched": 1,
        "iOutputHashesTotal": 1,
        "listDivergedHashes": [],
        "sImageDigest": "",
        "sRunLogPath": "",
    }
    with patch(
        "vaibify.reproducibility.reproductionRecord.fnWriteAttestation",
        side_effect=OSError("disk full"),
    ):
        # Should not raise.
        _fbPersistAttestation(
            fixtureProjectRepo, "sha256:manifest", dictResult, 1.0,
        )


# ============================================================================
# POST .../level3/reproduce-script
# ============================================================================


class _FakeDockerForScript:
    """Capture writes + commands so we can assert nothing reaches the host."""

    def __init__(self):
        self.dictWritten = {}
        self.listCommands = []

    def fnWriteFile(self, sContainerId, sFilePath, baContent):
        self.dictWritten[(sContainerId, sFilePath)] = baContent

    def fbaFetchFile(self, sContainerId, sFilePath):
        """Nothing is on disk yet, as in a project generating its first script."""
        raise FileNotFoundError(sFilePath)

    def ftResultExecuteCommand(self, sContainerId, sCommand):
        self.listCommands.append((sContainerId, sCommand))
        return (0, "")


def test_generate_reproduce_script_writes_to_container_not_host(
    fixtureWorkflow, tmp_path, fixtureCarrierStoodDown,
):
    """The endpoint must write inside the container, never to the host."""
    fakeDocker = _FakeDockerForScript()
    fixtureWorkflow["sProjectRepoPath"] = "/workspace/foo"
    app = FastAPI()
    app.state.listLifespanStartup = []
    app.state.listLifespanShutdown = []
    dictCtx = {
        "docker": fakeDocker,
        "workflows": {S_CONTAINER_ID: fixtureWorkflow},
        "paths": {}, "pipelineTasks": {}, "sourceCodeDeps": {},
        "setAllowedContainers": {S_CONTAINER_ID},
        "sSessionToken": "tok",
        "require": lambda *aArgs: None,
        "save": lambda sId, dictWf: None,
        "variables": lambda sId: {},
        "workflowDir": lambda sId: "/workspace/foo",
    }
    fnRegisterAll(app, dictCtx)
    clientTest = TestClient(app)
    response = clientTest.post(
        f"/api/workflow/{S_CONTAINER_ID}/level3/reproduce-script",
    )
    assert response.status_code == 200
    dictBody = response.json()
    assert dictBody["bWritten"] is True
    assert dictBody["sScriptFilename"] == "reproduce.sh"
    assert dictBody["sScriptPath"] == "/workspace/foo/reproduce.sh"
    sHostShadow = "/workspace/foo/reproduce.sh"
    assert not os.path.exists(sHostShadow)
    assert (S_CONTAINER_ID, "/workspace/foo/reproduce.sh") in (
        fakeDocker.dictWritten
    )


def test_generate_reproduce_script_requires_project_repo(
    fixtureClient, fixtureWorkflow,
):
    """Without a project repo, the endpoint returns 409."""
    fixtureWorkflow["sProjectRepoPath"] = ""
    response = fixtureClient.post(
        f"/api/workflow/{S_CONTAINER_ID}/level3/reproduce-script",
    )
    assert response.status_code == 409


def test_generate_reproduce_script_handles_oserror(
    fixtureClient, fixtureWorkflow, fixtureCarrierStoodDown,
):
    """An OSError during write surfaces as 500."""
    with patch(
        "vaibify.gui.routes.reproducibilityRoutes.fsGenerateReproduceScript",
        side_effect=OSError("disk full"),
    ):
        response = fixtureClient.post(
            f"/api/workflow/{S_CONTAINER_ID}/level3/reproduce-script",
        )
    assert response.status_code == 500
    assert "Could not write" in response.text


# ============================================================================
# _fnRunVerificationWorker — exercise the asyncio worker directly
# ============================================================================


def test_verification_worker_persists_passed_attestation(fixtureProjectRepo):
    """The async worker writes a passed attestation when reproduction passes."""
    from vaibify.gui.routes import reproducibilityRoutes

    _DICT_VERIFY_TASKS[S_CONTAINER_ID] = {
        "task": None,
        "dictStatus": {"sPhase": "starting"},
    }
    with patch(
        "vaibify.gui.routes.reproducibilityRoutes._fdictRunReproductionSync",
        return_value={
            "bPassed": True,
            "iOutputHashesMatched": 1,
            "iOutputHashesTotal": 1,
            "listDivergedHashes": [],
            "sImageDigest": "",
            "sRunLogPath": "",
        },
    ):
        asyncio.run(reproducibilityRoutes._fnRunVerificationWorker(
            S_CONTAINER_ID, fixtureProjectRepo,
            "sha256:m", {"listSteps": []}, None,
            fixtureProjectRepo + "/.vaibify/workflows/project.json",
        ))
    dictStatus = _DICT_VERIFY_TASKS[S_CONTAINER_ID]["dictStatus"]
    assert dictStatus["sPhase"] == "passed"


@pytest.mark.falsification
def test_a_running_verification_says_which_record_it_writes(
    fixtureProjectRepo,
):
    """The record kind is on the live status while the rerun runs.

    Read inside the rerun, not after it: the Attestation row needs it
    to decide whether to pulse for the whole time the rerun takes.

    Kills: keeping the record kind off the live status until the run
    has ended.
    """
    from vaibify.gui.routes import reproducibilityRoutes

    _DICT_VERIFY_TASKS[S_CONTAINER_ID] = {
        "task": None,
        "dictStatus": {"sPhase": "starting"},
    }
    listSeenDuringRerun = []

    def fdictCaptureThenStop(*args, **kwargs):
        listSeenDuringRerun.append(_DICT_VERIFY_TASKS[S_CONTAINER_ID][
            "dictStatus"].get("sRecordKindInFlight"))
        raise RuntimeError("stop after the capture")

    with patch(
        "vaibify.gui.routes.reproducibilityRoutes._fsRecordKindForProject",
        return_value="reproduction",
    ), patch(
        "vaibify.gui.routes.reproducibilityRoutes._fdictRunReproductionSync",
        side_effect=fdictCaptureThenStop,
    ):
        asyncio.run(reproducibilityRoutes._fnRunVerificationWorker(
            S_CONTAINER_ID, fixtureProjectRepo,
            "sha256:m", {"listSteps": []}, None,
            fixtureProjectRepo + "/.vaibify/workflows/project.json",
        ))
    assert listSeenDuringRerun == ["reproduction"]


def test_verification_worker_marks_no_verdict_on_exception(
    fixtureProjectRepo,
):
    """An exception inside reproduction settles the phase, without attesting."""
    from vaibify.gui.routes import reproducibilityRoutes

    _DICT_VERIFY_TASKS[S_CONTAINER_ID] = {
        "task": None,
        "dictStatus": {"sPhase": "starting"},
    }
    with patch(
        "vaibify.gui.routes.reproducibilityRoutes._fdictRunReproductionSync",
        side_effect=RuntimeError("boom"),
    ):
        asyncio.run(reproducibilityRoutes._fnRunVerificationWorker(
            S_CONTAINER_ID, fixtureProjectRepo,
            "sha256:m", {"listSteps": []}, None,
            fixtureProjectRepo + "/.vaibify/workflows/project.json",
        ))
    dictStatus = _DICT_VERIFY_TASKS[S_CONTAINER_ID]["dictStatus"]
    assert dictStatus["sPhase"] == "no-verdict"


def test_verification_worker_marks_failed_on_diverged(fixtureProjectRepo):
    """A reproduction with bPassed=False marks the phase as failed."""
    from vaibify.gui.routes import reproducibilityRoutes

    _DICT_VERIFY_TASKS[S_CONTAINER_ID] = {
        "task": None,
        "dictStatus": {"sPhase": "starting"},
    }
    with patch(
        "vaibify.gui.routes.reproducibilityRoutes._fdictRunReproductionSync",
        return_value={
            "bPassed": False,
            "iOutputHashesMatched": 0,
            "iOutputHashesTotal": 1,
            "listDivergedHashes": ["x"],
            "sImageDigest": "",
            "sRunLogPath": "",
        },
    ):
        asyncio.run(reproducibilityRoutes._fnRunVerificationWorker(
            S_CONTAINER_ID, fixtureProjectRepo,
            "sha256:m", {"listSteps": []}, None,
            fixtureProjectRepo + "/.vaibify/workflows/project.json",
        ))
    dictStatus = _DICT_VERIFY_TASKS[S_CONTAINER_ID]["dictStatus"]
    assert dictStatus["sPhase"] == "failed"


# ============================================================================
# Lifecycle hygiene: completed verify tasks self-evict from the registry
# ============================================================================


def test_register_verify_task_self_evicts_on_completion():
    """The done-callback drops the entry once the verify task finishes."""
    from vaibify.gui.routes import reproducibilityRoutes

    async def fnRunOnce():
        async def fnQuick():
            return None
        taskWorker = asyncio.create_task(fnQuick())
        reproducibilityRoutes._fnRegisterVerifyTask(
            S_CONTAINER_ID, taskWorker, {"sPhase": "running"},
        )
        await taskWorker
        # Give the event loop a tick to run the done-callback.
        await asyncio.sleep(0)
    asyncio.run(fnRunOnce())
    assert S_CONTAINER_ID not in _DICT_VERIFY_TASKS


def test_register_verify_task_old_callback_does_not_evict_new_entry():
    """A late-firing done-callback must not pop a fresh same-slot entry."""
    from vaibify.gui.routes import reproducibilityRoutes

    async def fnRunOnce():
        async def fnQuick():
            return None
        taskOld = asyncio.create_task(fnQuick())
        reproducibilityRoutes._fnRegisterVerifyTask(
            S_CONTAINER_ID, taskOld, {"sPhase": "running"},
        )
        await taskOld
        # Re-use the slot before letting the callback fire.
        taskNew = asyncio.create_task(fnQuick())
        reproducibilityRoutes._fnRegisterVerifyTask(
            S_CONTAINER_ID, taskNew, {"sPhase": "starting"},
        )
        await asyncio.sleep(0)
        # The new task should still own the slot.
        return _DICT_VERIFY_TASKS.get(S_CONTAINER_ID, {}).get("task")
    objectTaskInSlot = asyncio.run(fnRunOnce())
    assert objectTaskInSlot is not None


def _fdictSettleOneTask(dictStatus, fnMutateWhileRunning=None):
    """Run one registered task to completion; return the settled record."""
    async def fnRunOnce():
        async def fnWork():
            if fnMutateWhileRunning:
                fnMutateWhileRunning(dictStatus)
        taskWorker = asyncio.create_task(fnWork())
        reproducibilityRoutes._fnRegisterVerifyTask(
            S_CONTAINER_ID, taskWorker, dictStatus,
        )
        await taskWorker
        await asyncio.sleep(0)
    asyncio.run(fnRunOnce())
    return verificationProgress.fdictReadLastSettled(
        S_CONTAINER_ID, dictStatus["sProjectRepoPath"],
    )


def _fnSettleAsPassed(dictStatus):
    dictStatus["sPhase"] = "passed"
    dictStatus["sReproducedManifestPath"] = "REPRODUCED.sha256"


@pytest.mark.falsification
def test_a_finished_verification_still_says_how_it_ended(fixtureProjectRepo):
    """The outcome is readable after the task's own entry is evicted.

    Kills: dropping the settled record from the eviction callback --
    the entry vanishes with the task, and a dashboard that watched the
    run go quiet can only say that it ended, never how.
    """
    dictSettled = _fdictSettleOneTask(
        {"sPhase": "running", "sProjectRepoPath": fixtureProjectRepo},
        _fnSettleAsPassed,
    )
    assert S_CONTAINER_ID not in _DICT_VERIFY_TASKS
    assert dictSettled is not None
    assert dictSettled["sPhase"] == "passed"
    assert dictSettled["sReproducedManifestPath"] == "REPRODUCED.sha256"
    dictResponse = _fdictBuildAttestationResponse(
        S_CONTAINER_ID, fixtureProjectRepo,
    )
    assert dictResponse["dictLastSettled"]["sPhase"] == "passed"
    dictOther = _fdictBuildAttestationResponse(
        S_CONTAINER_ID, fixtureProjectRepo + "Other",
    )
    assert dictOther["dictLastSettled"] is None, (
        "another project's outcome was shown as this project's"
    )


@pytest.mark.falsification
def test_a_task_that_ended_unsettled_is_recorded_as_stopped(
    fixtureProjectRepo,
):
    """A worker that died mid-run is not remembered as still running.

    Kills: keeping the live phase on the settled record -- the
    dashboard would read a run that is over as one that is not.
    """
    dictSettled = _fdictSettleOneTask(
        {"sPhase": "running", "sProjectRepoPath": fixtureProjectRepo},
    )
    assert dictSettled["sPhase"] == verificationProgress.S_PHASE_STOPPED


def test_a_settled_phase_answers_before_the_task_is_evicted(
    fixtureProjectRepo,
):
    """The window between the outcome and the eviction reads the outcome."""
    _DICT_VERIFY_TASKS[S_CONTAINER_ID] = {
        "task": None,
        "dictStatus": {"sPhase": "failed",
                       "sProjectRepoPath": fixtureProjectRepo},
    }
    dictSettled = verificationProgress.fdictReadLastSettled(
        S_CONTAINER_ID, fixtureProjectRepo,
    )
    assert dictSettled["sPhase"] == "failed"


# --- delete-determinism / verify-dependency-lock / regenerate-envelope ---

def test_delete_determinism_clears_the_declaration(
    fixtureClient, fixtureWorkflow, fixtureCarrierStoodDown,
):
    fixtureWorkflow["dictDeterminism"] = {"iOmpNumThreads": 4}
    response = fixtureClient.delete(
        f"/api/workflow/{S_CONTAINER_ID}/determinism")
    assert response.status_code == 200
    assert response.json()["dictDeterminism"] == {}
    assert fixtureWorkflow["dictDeterminism"] == {}


def test_verify_dependency_lock_reports_problems(fixtureClient):
    from unittest.mock import patch
    with patch(
        "vaibify.reproducibility.dependencyPinning."
        "flistVerifyRequirementsLock",
        return_value=["numpy is unpinned"],
    ):
        response = fixtureClient.post(
            f"/api/workflow/{S_CONTAINER_ID}/dependencies/verify")
    assert response.status_code == 200
    assert response.json()["listProblems"] == ["numpy is unpinned"]


def test_regenerate_envelope_runs_and_returns_readiness(
    fixtureClient, fixtureCarrierStoodDown,
):
    from unittest.mock import patch
    with patch(
        "vaibify.reproducibility.dataArchiver."
        "fdictGenerateReproducibilityEnvelope",
    ) as mockGenerate, patch(
        "vaibify.gui.routes.reproducibilityRoutes.fdictL3ReadinessGaps",
        return_value={"bManifest": True},
    ), patch(
        "vaibify.reproducibility.gitEvidence.fsManifestOwnershipForRepoFiles",
        return_value="own",
    ):
        response = fixtureClient.post(
            f"/api/workflow/{S_CONTAINER_ID}/level3/envelope")
    assert response.status_code == 200
    assert "dictL3ReadinessGaps" in response.json()
    mockGenerate.assert_called_once()


@pytest.mark.falsification
def test_regenerate_refuses_a_foreign_manifest_then_accepts_consent(
    fixtureClient, fixtureCarrierStoodDown,
):
    """The route asks before replacing the author's manifest, and a body
    carrying consent lets the same request through.

    Kills: regenerating over a manifest another identity committed
    without the researcher's say-so.
    """
    from unittest.mock import patch
    with patch(
        "vaibify.reproducibility.dataArchiver."
        "fdictGenerateReproducibilityEnvelope",
    ) as mockGenerate, patch(
        "vaibify.gui.routes.reproducibilityRoutes.fdictL3ReadinessGaps",
        return_value={"bManifest": True},
    ), patch(
        "vaibify.reproducibility.gitEvidence.fsManifestOwnershipForRepoFiles",
        return_value="foreign",
    ):
        responseRefused = fixtureClient.post(
            f"/api/workflow/{S_CONTAINER_ID}/level3/envelope")
        assert responseRefused.status_code == 409
        assert responseRefused.json()["detail"]["sAction"] == (
            "confirm-replace-foreign-manifest"
        )
        assert not mockGenerate.called
        responseConsented = fixtureClient.post(
            f"/api/workflow/{S_CONTAINER_ID}/level3/envelope",
            json={"bReplaceForeignManifest": True},
        )
    assert responseConsented.status_code == 200
    mockGenerate.assert_called_once()


# ---------------------------------------------------------------------------
# The unsettled-teardown record
# ---------------------------------------------------------------------------


def test_a_quarantined_teardown_is_recorded_and_shipped(
    fixtureProjectRepo,
):
    """A shadow not proven destroyed must reach the PROOF tab.

    The teardown fields ride the outcome dict, the attestation writer
    ignores them, and the verify task self-evicts on completion — so
    without a standing record the quarantine was absorbed into a
    passed attestation's response and shown nowhere, while a container
    possibly still ran on the researcher's daemon (external review,
    2026-09-01).
    """
    from vaibify.gui import verificationProgress
    from vaibify.gui.routes.reproducibilityRoutes import (
        _fnRecordTeardownOutcome,
    )

    verificationProgress.DICT_UNSETTLED_TEARDOWN.clear()
    _fnRecordTeardownOutcome("teardown_cid", {
        "sShadowTeardown": "quarantined",
        "sShadowTeardownReason": "the absence probe answered present",
    })
    dictResponse = _fdictBuildAttestationResponse(
        "teardown_cid", fixtureProjectRepo,
    )
    assert dictResponse["dictUnsettledTeardown"] == {
        "sOutcome": "quarantined",
        "sReason": "the absence probe answered present",
    }


def test_a_clean_teardown_clears_the_standing_record(fixtureProjectRepo):
    """The warning is about the daemon NOW, not about history."""
    from vaibify.gui import verificationProgress
    from vaibify.gui.routes.reproducibilityRoutes import (
        _fnRecordTeardownOutcome,
    )

    verificationProgress.DICT_UNSETTLED_TEARDOWN.clear()
    _fnRecordTeardownOutcome("teardown_cid", {
        "sShadowTeardown": "quarantined",
        "sShadowTeardownReason": "removal raised",
    })
    _fnRecordTeardownOutcome("teardown_cid", {
        "sShadowTeardown": "destroyed",
    })
    dictResponse = _fdictBuildAttestationResponse(
        "teardown_cid", fixtureProjectRepo,
    )
    assert dictResponse["dictUnsettledTeardown"] is None


def test_a_refusal_before_any_shadow_leaves_the_record_alone(
    fixtureProjectRepo,
):
    """A rerun that built nothing learned nothing about the daemon."""
    from vaibify.gui import verificationProgress
    from vaibify.gui.routes.reproducibilityRoutes import (
        _fnRecordTeardownOutcome,
    )

    verificationProgress.DICT_UNSETTLED_TEARDOWN.clear()
    _fnRecordTeardownOutcome("teardown_cid", {
        "sShadowTeardown": "quarantined",
        "sShadowTeardownReason": "removal raised",
    })
    _fnRecordTeardownOutcome("teardown_cid", {
        "bRerunAttempted": False,
    })
    dictResponse = _fdictBuildAttestationResponse(
        "teardown_cid", fixtureProjectRepo,
    )
    assert dictResponse["dictUnsettledTeardown"] is not None


def test_an_undeclared_package_is_not_answered_with_rebuild_alone():
    """Each mismatch direction must carry ITS OWN remedy.

    A package in the image but absent from vaibify.yml cannot be fixed
    by rebuilding — the rebuild reads the same declaration and produces
    the same mismatch. The first version of this refusal said "rebuild
    the image, then try again" for both directions; a researcher
    rebuilt, changed nothing, and asked whether to rebuild again
    (2026-09-01).
    """
    from vaibify.gui.routes.reproducibilityRoutes import (
        _fsDescribePackageMismatch,
    )

    sDetail = _fsDescribePackageMismatch({
        "bChecked": True,
        "bMatches": False,
        "listMissingFromImage": [],
        "listExtraInImage": ["pytest"],
    })
    assert "pytest" in sDetail
    assert "pythonPackages" in sDetail
    assert "Rebuilding alone cannot fix this direction" in sDetail
    assert "missing from the image" not in sDetail, (
        "the refusal names a direction with nothing in it"
    )


def test_readiness_resolves_the_docker_id_before_the_package_lookup(
    fixtureWorkflow, monkeypatch, fixtureCarrierStoodDown,
):
    """The readiness payload's package flag must survive an ID path.

    Same defect class as the verify route's, on its sibling: the
    pre-flight modal reads bImageMatchesDeclaredPackages from this
    payload, and a lookup fed the raw Docker ID answers bChecked
    False — flag True — so the modal shows nothing and the researcher
    meets the mismatch as a bare failure toast after the POST.
    """
    from types import SimpleNamespace

    sProjectName = "distinct-project-name"
    sRepo = fixtureWorkflow["sProjectRepoPath"]
    os.makedirs(os.path.join(sRepo, ".vaibify"), exist_ok=True)
    with open(
        os.path.join(sRepo, ".vaibify", "requirements.txt"), "w",
    ) as fileMirror:
        fileMirror.write("numpy\n")
    monkeypatch.setattr(
        "vaibify.config.registryManager.fdictLoadRegistry",
        lambda: {"listProjects": [{
            "sName": sProjectName,
            "sContainerName": sProjectName,
            "sMode": "container",
            "sConfigPath": "/nonexistent/vaibify.yml",
        }]},
    )
    monkeypatch.setattr(
        "vaibify.cli.configLoader.fconfigLoadFromPath",
        lambda sPath: SimpleNamespace(
            listPythonPackages=["numpy", "pytest"],
        ),
    )

    class _FakeDaemon:
        def flistGetRunningContainers(self):
            return [{"sContainerId": S_CONTAINER_ID,
                     "sName": sProjectName}]

    clientTest = _fclientBuildTestClient(fixtureWorkflow, _FakeDaemon())
    dictBody = clientTest.get(
        f"/api/workflow/{S_CONTAINER_ID}/level3/readiness",
    ).json()
    assert dictBody["dictL3ReadinessGaps"][
        "bImageMatchesDeclaredPackages"] is False
    assert "dictImageCurrency" in dictBody


def test_one_refusal_names_every_unmet_precondition(
    fixtureWorkflow, fixtureCarrierStoodDown, monkeypatch,
):
    """A researcher with two problems must not be told them one POST
    at a time.

    Both refusal classes are staged here — a package mismatch AND an
    unready envelope — and the single 409 must name both, because the
    old ordering refused on the package first, was fixed, and then
    refused again on readiness (researcher-requested, 2026-09-01).
    """
    from types import SimpleNamespace

    sProjectName = "distinct-project-name"
    sRepo = fixtureWorkflow["sProjectRepoPath"]
    os.makedirs(os.path.join(sRepo, ".vaibify"), exist_ok=True)
    with open(
        os.path.join(sRepo, ".vaibify", "requirements.txt"), "w",
    ) as fileMirror:
        fileMirror.write("numpy\n")
    monkeypatch.setattr(
        "vaibify.config.registryManager.fdictLoadRegistry",
        lambda: {"listProjects": [{
            "sName": sProjectName,
            "sContainerName": sProjectName,
            "sMode": "container",
            "sConfigPath": "/nonexistent/vaibify.yml",
        }]},
    )
    monkeypatch.setattr(
        "vaibify.cli.configLoader.fconfigLoadFromPath",
        lambda sPath: SimpleNamespace(
            listPythonPackages=["numpy", "pytest"],
        ),
    )

    class _FakeDaemon:
        def flistGetRunningContainers(self):
            return [{"sContainerId": S_CONTAINER_ID,
                     "sName": sProjectName}]

    clientTest = _fclientBuildTestClient(fixtureWorkflow, _FakeDaemon())
    response = clientTest.post(
        f"/api/workflow/{S_CONTAINER_ID}/level3/verify",
    )
    assert response.status_code == 409
    sDetail = response.json()["detail"]
    assert "pytest" in sDetail, "the package mismatch is missing"
    assert "manifest" in sDetail.lower(), (
        "the readiness gaps are missing — the refusal reverted to "
        "one problem per POST"
    )


# ============================================================================
# The environment-archive re-check the worker records
# ============================================================================


def _fdictPassingReproductionOutcome():
    """Return the outcome of a rerun whose every hash matched."""
    return {
        "bPassed": True,
        "iOutputHashesMatched": 1,
        "iOutputHashesTotal": 1,
        "listDivergedHashes": [],
        "sImageDigest": "",
        "sRunLogPath": "",
    }


@pytest.mark.falsification
def test_the_archive_recheck_runs_off_the_event_loop(fixtureProjectRepo):
    """The re-check re-saves a multi-gigabyte image; that is minutes.

    On the event loop it would freeze every poll and every socket the
    hub serves for the length of the save, and a frozen dashboard reads
    as a hung hub. The verdict still lands in the attestation.

    Kills: awaiting the re-check inline instead of in a worker thread.
    """
    import threading
    from vaibify.reproducibility import imageDeposit

    listThreads = []

    def fdictRecordTheThread(
        filesRepo, dictEnvironment=None, bLoadedFromArchive=False,
    ):
        del filesRepo, dictEnvironment, bLoadedFromArchive
        listThreads.append(threading.current_thread())
        return {"sVerdict": "matched", "sReason": "stub"}

    _DICT_VERIFY_TASKS[S_CONTAINER_ID] = {
        "task": None,
        "dictStatus": {"sPhase": "starting"},
    }
    with patch(
        "vaibify.gui.routes.reproducibilityRoutes._fdictRunReproductionSync",
        return_value=_fdictPassingReproductionOutcome(),
    ), patch.object(
        imageDeposit, "fdictRecheckArchiveAgainstLocalImage",
        fdictRecordTheThread,
    ):
        asyncio.run(reproducibilityRoutes._fnRunVerificationWorker(
            S_CONTAINER_ID, fixtureProjectRepo,
            "sha256:m", {"listSteps": []}, None,
            fixtureProjectRepo + "/.vaibify/workflows/project.json",
        ))
    assert listThreads, "the re-check never ran, so this asserts nothing"
    assert all(
        threadSeen is not threading.main_thread() for threadSeen in listThreads
    ), "the re-check ran on the event loop's thread"
    with open(
        os.path.join(fixtureProjectRepo, ".vaibify", "l3_attestation.json"),
        encoding="utf-8",
    ) as fileIn:
        dictAttestation = json.load(fileIn)
    assert dictAttestation["dictImageArchiveCheck"]["sVerdict"] == "matched"


def test_a_rerun_that_reached_no_verdict_spends_no_save_on_the_recheck(
    fixtureProjectRepo,
):
    """No attestation is written for a no-verdict, so nothing is re-saved."""
    from vaibify.reproducibility import imageDeposit

    listCalls = []
    _DICT_VERIFY_TASKS[S_CONTAINER_ID] = {
        "task": None,
        "dictStatus": {"sPhase": "starting"},
    }
    with patch(
        "vaibify.gui.routes.reproducibilityRoutes._fdictRunReproductionSync",
        side_effect=RuntimeError("boom"),
    ), patch.object(
        imageDeposit, "fdictRecheckArchiveAgainstLocalImage",
        lambda filesRepo, dictEnvironment=None: listCalls.append(filesRepo),
    ):
        asyncio.run(reproducibilityRoutes._fnRunVerificationWorker(
            S_CONTAINER_ID, fixtureProjectRepo,
            "sha256:m", {"listSteps": []}, None,
            fixtureProjectRepo + "/.vaibify/workflows/project.json",
        ))
    assert listCalls == []


@pytest.mark.falsification
def test_a_written_attestation_is_staged_and_committed(fixtureProjectRepo):
    """The file vaibify writes must reach the repository by itself.

    The attestation is vaibify's own artefact and sits in the set the
    remote verifies compare, so leaving it untracked made it
    permanently absent from GitHub and Zenodo -- and unreachable by
    any action the researcher had. The Repos panel's Push stages with
    ``git add -u``, which by ruling covers TRACKED files only, so a
    file nobody ever added could never be pushed. A project sat at
    "24 of 25 files matching" with no way to reach 25
    (researcher-reported, 2026-09-08).

    The pathspec is asserted, not just the call: a bare commit in a
    repository the researcher is working in would sweep in whatever
    else happened to be staged.

    Kills: dropping the `_fnCommitAttestation` call from the worker.
    """
    listAdded, listCommitted = [], []
    _DICT_VERIFY_TASKS[S_CONTAINER_ID] = {
        "task": None,
        "dictStatus": {"sPhase": "starting"},
    }
    with patch.object(
        reproducibilityRoutes, "_fbPersistAttestation",
        lambda *aArgs, **dictKwargs: True,
    ), patch.object(
        # No connection is passed below, and an ownership question git
        # cannot answer refuses the run; this test is about staging,
        # so the answer is supplied.
        reproducibilityRoutes, "_fsRecordKindForProject",
        lambda *aArgs: reproductionRecord.S_RECORD_KIND_ATTESTATION,
    ), patch(
        "vaibify.gui.containerGit.ftResultGitAddInContainer",
        lambda cx, sid, listPaths, sWorkspace="": (
            listAdded.append((listPaths, sWorkspace)) or (0, "")
        ),
    ), patch(
        "vaibify.gui.containerGit.ftResultGitCommitInContainer",
        lambda cx, sid, sMessage, sWorkspace="", listFilePaths=None: (
            listCommitted.append((listFilePaths, sWorkspace)) or (0, "")
        ),
    ), patch(
        "vaibify.gui.routes.reproducibilityRoutes._fdictRunReproductionSync",
        return_value={
            "bPassed": True, "bRerunAttempted": True,
            "iOutputHashesMatched": 1, "iOutputHashesTotal": 1,
            "listDivergedHashes": [], "sImageDigest": "sha256:i",
            "sRunLogPath": "", "sManifestDigest": "sha256:m",
        },
    ):
        asyncio.run(reproducibilityRoutes._fnRunVerificationWorker(
            S_CONTAINER_ID, fixtureProjectRepo,
            "sha256:m", {"listSteps": [],
                         "sProjectRepoPath": "/workspace/repo"}, None,
            fixtureProjectRepo + "/.vaibify/workflows/project.json",
        ))

    assert listAdded, "the attestation was never staged"
    assert listAdded[0][0] == [".vaibify/l3_attestation.json"], (
        "staged the wrong paths: " + str(listAdded)
    )
    assert listAdded[0][1] == "/workspace/repo", (
        "staged outside the project repo: " + str(listAdded)
    )
    assert listCommitted[0][0] == [".vaibify/l3_attestation.json"], (
        "committed without an explicit pathspec, so unrelated staged "
        "work would be swept in: " + str(listCommitted)
    )


@pytest.mark.falsification
def test_a_rerun_with_no_verdict_commits_nothing(fixtureProjectRepo):
    """No attestation written means nothing to commit.

    A refused rerun establishes nothing, and committing on that path
    would put a file in the researcher's history describing a
    verification that never happened.

    Kills: committing unconditionally instead of on the
    `_fbRecordOutcome` verdict.
    """
    listAdded = []
    _DICT_VERIFY_TASKS[S_CONTAINER_ID] = {
        "task": None,
        "dictStatus": {"sPhase": "starting"},
    }
    with patch(
        "vaibify.gui.containerGit.ftResultGitAddInContainer",
        lambda cx, sid, listPaths, sWorkspace="": (
            listAdded.append(listPaths) or (0, "")
        ),
    ), patch(
        "vaibify.gui.routes.reproducibilityRoutes._fdictRunReproductionSync",
        side_effect=RuntimeError("boom"),
    ):
        asyncio.run(reproducibilityRoutes._fnRunVerificationWorker(
            S_CONTAINER_ID, fixtureProjectRepo,
            "sha256:m", {"listSteps": [],
                         "sProjectRepoPath": "/workspace/repo"}, None,
            fixtureProjectRepo + "/.vaibify/workflows/project.json",
        ))

    assert listAdded == [], (
        "a no-verdict rerun committed an attestation anyway: "
        + str(listAdded)
    )


@pytest.mark.falsification
def test_an_undetermined_owner_refuses_before_any_step_runs(fixtureProjectRepo):
    """Git that cannot say whose attestation this clone carries ends the
    verification BEFORE the rerun, with nothing written.

    Kills: deciding the record kind after the rerun (the run is spent
    and then cannot be written honestly), and answering ATTESTATION
    when git cannot be asked (the fail-open that overwrites somebody
    else's tracked record).
    """
    listRuns = []
    _DICT_VERIFY_TASKS[S_CONTAINER_ID] = {
        "task": None,
        "dictStatus": {"sPhase": "starting"},
    }

    def fsRefuse(*aArgs):
        raise reproductionRecord.RecordKindUndeterminedError(
            "git could not be asked",
        )
    with patch.object(
        reproducibilityRoutes, "_fsRecordKindForProject", fsRefuse,
    ), patch.object(
        reproducibilityRoutes, "_fdictRunReproductionSync",
        lambda *aArgs, **dictKwargs: listRuns.append(aArgs) or {
            "bPassed": True, "bRerunAttempted": True,
            "iOutputHashesMatched": 1, "iOutputHashesTotal": 1,
            "listDivergedHashes": [], "sImageDigest": "sha256:i",
            "sRunLogPath": "", "sManifestDigest": "sha256:m",
        },
    ):
        asyncio.run(reproducibilityRoutes._fnRunVerificationWorker(
            S_CONTAINER_ID, fixtureProjectRepo,
            "sha256:m", {"listSteps": [],
                         "sProjectRepoPath": "/workspace/repo"}, None,
            fixtureProjectRepo + "/.vaibify/workflows/project.json",
        ))
    assert listRuns == [], "the rerun was spent before the owner was settled"
    assert not os.path.exists(
        os.path.join(fixtureProjectRepo, ".vaibify", "l3_attestation.json"),
    )
    dictStatus = _DICT_VERIFY_TASKS[S_CONTAINER_ID]["dictStatus"]
    assert dictStatus["sRecordKind"] == ""
    assert any(
        "refused before any step ran" in sReason
        for sReason in dictStatus["listReasons"]
    ), dictStatus


@pytest.mark.falsification
def test_git_that_cannot_be_asked_in_the_container_is_undetermined():
    """Kills: swallowing the exec failure into ATTESTATION."""
    with pytest.raises(reproductionRecord.RecordKindUndeterminedError):
        reproducibilityRoutes._fsRecordKindForProject(
            None, S_CONTAINER_ID, {"sProjectRepoPath": "/workspace/repo"},
        )
    # Readiness keeps answering, by name, so the dialog can say the
    # verification would refuse before the researcher consents.
    assert reproducibilityRoutes._fsRecordKindOrUndetermined(
        None, S_CONTAINER_ID, {"sProjectRepoPath": "/workspace/repo"},
    ) == reproductionRecord.S_RECORD_KIND_UNDETERMINED
    assert reproducibilityRoutes._fsRecordKindForProject(
        None, S_CONTAINER_ID, {"sProjectRepoPath": ""},
    ) == reproductionRecord.S_RECORD_KIND_ATTESTATION
