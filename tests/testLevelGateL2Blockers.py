"""Unit tests for ``flistLevel2Blockers``.

Stage 3 of the PROOF-ladder plan introduces a per-step blocker surface
for the Publication gate, parallel to ``flistLevel1Blockers``. The L2
blockers cover only the GitHub mirror and Zenodo deposit endpoints in
this stage (arXiv + Overleaf land in Stage 4) plus the
workflow-scope ``missing-ai-declaration-step``. The boolean L2 gate
``_fbComputeLevel2`` is unchanged; this surface adds visibility, not
new gate semantics.

The tests pin three structural rules: per-step rows are only emitted
when the sync cache is fresh (stale cache suppresses per-step rows and
falls back to a single workflow-scope ``*-verify-stale`` entry); L1's
blockers gain the unified schema fields without losing semantics; and
workflow-scope entries carry ``iStepIndex=-1`` and
``sStepLabel="(workflow)"``.
"""

import json
import os
from datetime import datetime, timedelta, timezone

from vaibify.reproducibility.aiDeclarationStep import (
    S_AI_DECLARATION_STEP_KIND,
)
from vaibify.reproducibility.levelGates import (
    F_MAX_STALE_HOURS,
    flistLevel1Blockers,
    flistLevel2Blockers,
)


from tests.stepTestFixtures import fnDeclareTestsInEveryCategory
from tests.syncStatusFixtures import fdictBuildCachedVerify

# These fixtures declare five compared files because the blockers they
# assert are PER-STEP projections of the divergence list, and the step
# outputs must be inside the compared set for a divergence to project.
_LIST_COMPARED_FIVE = [
    "A/data.csv", "B/data.csv", "A/run.py", "B/run.py", "C/out.json",
]

# ------------------------------------------------------------------------
# Helpers
# ------------------------------------------------------------------------


def _fsBuildIsoTimestamp(fHoursAgo=0.0):
    """Return an ISO-8601 UTC timestamp ``fHoursAgo`` before now."""
    dtNow = datetime.now(timezone.utc) - timedelta(hours=fHoursAgo)
    return dtNow.strftime("%Y-%m-%dT%H:%M:%SZ")


def _fnWriteSyncStatusFile(sProjectRepo, dictPerService):
    """Write a per-service syncStatus.json under ``.vaibify/``."""
    sDir = os.path.join(sProjectRepo, ".vaibify")
    os.makedirs(sDir, exist_ok=True)
    sPath = os.path.join(sDir, "syncStatus.json")
    with open(sPath, "w", encoding="utf-8") as fileHandle:
        json.dump(dictPerService, fileHandle)


def _fdictGreenStep(sName="A"):
    """Return a step dict that satisfies every L1 criterion.

    Outputs are declared STEP-relative, which is the production
    convention: the collectors prefix sDirectory themselves, so
    declaring "B/data.csv" under sDirectory "B" resolves to
    "B/B/data.csv" — a path no manifest holds and no verify compares.
    """
    return {
        "sName": sName, "sDirectory": sName,
        "saOutputDataFiles": ["data.csv"],
        "saPlotFiles": ["plot.pdf"],
        "bNoInputData": True,
        "dictVerification": {
            "sUser": "passed",
            "sUnitTest": "passed",
            "sIntegrity": "passed",
            "sQualitative": "passed",
            "sQuantitative": "passed",
        },
    }


def _fdictAiDeclarationStep():
    """Return a minimal ai-declaration step dict."""
    dictStep = _fdictGreenStep(sName="Decl")
    dictStep["sStepKind"] = S_AI_DECLARATION_STEP_KIND
    return dictStep


def _fdictFreshGithubCache(listDiverged=None):
    """Return a syncStatus dict whose github entry verifies cleanly now."""
    return {
        "github": fdictBuildCachedVerify(
            sLastVerified=_fsBuildIsoTimestamp(fHoursAgo=1.0),
            listComparedPaths=_LIST_COMPARED_FIVE,
            listDivergedPaths=[
                dictEntry["sPath"] for dictEntry in (listDiverged or [])
            ],
            sCommittedShaVerified="abc123",
        ),
    }


def _fdictFreshZenodoCache(listDiverged=None):
    """Return a syncStatus dict whose zenodo entry verifies cleanly now."""
    return {
        "zenodo": fdictBuildCachedVerify(
            sService="zenodo",
            sLastVerified=_fsBuildIsoTimestamp(fHoursAgo=1.0),
            listComparedPaths=_LIST_COMPARED_FIVE,
            listDivergedPaths=[
                dictEntry["sPath"] for dictEntry in (listDiverged or [])
            ],
            sZenodoDoi="10.1000/example",
            sEndpointVerified="sandbox",
        ),
    }


# ------------------------------------------------------------------------
# Per-step zenodo / github divergence
# ------------------------------------------------------------------------


def testGithubMirrorDivergenceFiresPerStepBlocker(tmp_path):
    sProjectRepo = str(tmp_path)
    _fnWriteSyncStatusFile(sProjectRepo, _fdictFreshGithubCache(
        listDiverged=[{
            "sPath": "B/data.csv",
            "sExpected": "deadbeef",
            "sActual": "feedface",
        }],
    ))
    dictWorkflow = {
        "listSteps": [
            _fdictGreenStep(sName="A"),
            _fdictGreenStep(sName="B"),
            _fdictAiDeclarationStep(),
        ],
    }
    listBlockers = flistLevel2Blockers(dictWorkflow, sProjectRepo)
    listGithub = [
        dictEntry for dictEntry in listBlockers
        if dictEntry["sCriterion"] == "not-in-github-mirror"
    ]
    assert len(listGithub) == 1
    dictEntry = listGithub[0]
    assert dictEntry["iLevel"] == 2
    assert dictEntry["sScope"] == "step"
    assert dictEntry["iStepIndex"] == 1
    assert dictEntry["listOffendingFiles"] == ["B/data.csv"]
    assert dictEntry["sRemediationHint"]


def testZenodoDepositDivergenceFiresPerStepBlocker(tmp_path):
    sProjectRepo = str(tmp_path)
    _fnWriteSyncStatusFile(sProjectRepo, _fdictFreshZenodoCache(
        listDiverged=[{
            "sPath": "B/data.csv",
            "sExpected": "deadbeef",
            "sActual": "feedface",
        }],
    ))
    dictWorkflow = {
        "listSteps": [
            _fdictGreenStep(sName="A"),
            _fdictGreenStep(sName="B"),
            _fdictAiDeclarationStep(),
        ],
    }
    listBlockers = flistLevel2Blockers(dictWorkflow, sProjectRepo)
    listZenodo = [
        dictEntry for dictEntry in listBlockers
        if dictEntry["sCriterion"] == "not-in-zenodo-deposit"
    ]
    assert len(listZenodo) == 1
    dictEntry = listZenodo[0]
    assert dictEntry["iLevel"] == 2
    assert dictEntry["sScope"] == "step"
    assert dictEntry["iStepIndex"] == 1
    assert dictEntry["listOffendingFiles"] == ["B/data.csv"]


# ------------------------------------------------------------------------
# Stale-cache workflow-scope suppression
# ------------------------------------------------------------------------


def testStaleSyncCacheFiresWorkflowScopeOnly(tmp_path):
    sProjectRepo = str(tmp_path)
    _fnWriteSyncStatusFile(sProjectRepo, {
        "github": {
            "sService": "github",
            "sLastVerified": _fsBuildIsoTimestamp(
                fHoursAgo=F_MAX_STALE_HOURS + 1.0,
            ),
            "iTotalFiles": 5, "iMatching": 4,
            "listDiverged": [{
                "sPath": "B/data.csv",
                "sExpected": "x", "sActual": "y",
            }],
            "sCommittedShaVerified": "abc123",
        },
        "zenodo": _fdictFreshZenodoCache()["zenodo"],
    })
    dictWorkflow = {
        "listSteps": [
            _fdictGreenStep(sName="A"),
            _fdictGreenStep(sName="B"),
            _fdictAiDeclarationStep(),
        ],
    }
    listBlockers = flistLevel2Blockers(dictWorkflow, sProjectRepo)
    listGithub = [
        dictEntry for dictEntry in listBlockers
        if dictEntry["sCriterion"].startswith("github")
        or dictEntry["sCriterion"] == "not-in-github-mirror"
    ]
    assert len(listGithub) == 1
    dictEntry = listGithub[0]
    assert dictEntry["sCriterion"] == "github-verify-stale"
    assert dictEntry["sScope"] == "workflow"
    assert dictEntry["iStepIndex"] == -1
    assert dictEntry["sStepLabel"] == "(workflow)"


def testStaleZenodoCacheFiresWorkflowScopeOnly(tmp_path):
    sProjectRepo = str(tmp_path)
    _fnWriteSyncStatusFile(sProjectRepo, {
        "github": _fdictFreshGithubCache()["github"],
        "zenodo": {
            "sService": "zenodo",
            "sLastVerified": _fsBuildIsoTimestamp(
                fHoursAgo=F_MAX_STALE_HOURS + 1.0,
            ),
            "iTotalFiles": 5, "iMatching": 4,
            "listDiverged": [{
                "sPath": "B/data.csv",
                "sExpected": "x", "sActual": "y",
            }],
            "sZenodoDoi": "10.1000/example",
            "sEndpointVerified": "sandbox",
        },
    })
    dictWorkflow = {
        "listSteps": [
            _fdictGreenStep(sName="A"),
            _fdictGreenStep(sName="B"),
            _fdictAiDeclarationStep(),
        ],
    }
    listBlockers = flistLevel2Blockers(dictWorkflow, sProjectRepo)
    listZenodo = [
        dictEntry for dictEntry in listBlockers
        if dictEntry["sCriterion"] in
        ("zenodo-verify-stale", "not-in-zenodo-deposit")
    ]
    assert len(listZenodo) == 1
    assert listZenodo[0]["sCriterion"] == "zenodo-verify-stale"
    assert listZenodo[0]["sScope"] == "workflow"
    assert listZenodo[0]["iStepIndex"] == -1


def testNeverVerifiedSyncCacheFiresWorkflowScopeOnly(tmp_path):
    """A cache with no ``sLastVerified`` is treated as stale, not as clean.

    When the dashboard first lands on a workflow the sync cache may
    exist (manifest counts populated, divergence list populated) but
    have never been verified against the remote. Treating this as
    fresh would silently emit per-step ``not-in-github-mirror`` rows
    from divergence data that no live verify has ever blessed. The
    correct surface is the workflow-scope ``github-verify-stale``
    blocker that prompts the researcher to run verify now.
    """
    sProjectRepo = str(tmp_path)
    _fnWriteSyncStatusFile(sProjectRepo, {
        "github": {
            "sService": "github",
            "sLastVerified": None,
            "iTotalFiles": 5, "iMatching": 4,
            "listDiverged": [{
                "sPath": "B/data.csv",
                "sExpected": "x", "sActual": "y",
            }],
            "sCommittedShaVerified": "abc123",
        },
        "zenodo": _fdictFreshZenodoCache()["zenodo"],
    })
    dictWorkflow = {
        "listSteps": [
            _fdictGreenStep(sName="A"),
            _fdictGreenStep(sName="B"),
            _fdictAiDeclarationStep(),
        ],
    }
    listBlockers = flistLevel2Blockers(dictWorkflow, sProjectRepo)
    listGithub = [
        dictEntry for dictEntry in listBlockers
        if dictEntry["sCriterion"] in
        ("github-verify-stale", "not-in-github-mirror")
    ]
    assert len(listGithub) == 1
    assert listGithub[0]["sCriterion"] == "github-verify-stale"
    assert listGithub[0]["sScope"] == "workflow"
    assert listGithub[0]["iStepIndex"] == -1
    assert listGithub[0]["sStepLabel"] == "(workflow)"


# ------------------------------------------------------------------------
# Missing AI declaration (workflow-scope)
# ------------------------------------------------------------------------


def testMissingAiDeclarationStepFiresWorkflowScope(tmp_path):
    sProjectRepo = str(tmp_path)
    _fnWriteSyncStatusFile(sProjectRepo, {
        "github": _fdictFreshGithubCache()["github"],
        "zenodo": _fdictFreshZenodoCache()["zenodo"],
    })
    dictWorkflow = {
        "listSteps": [_fdictGreenStep(sName="A")],
    }
    listBlockers = flistLevel2Blockers(dictWorkflow, sProjectRepo)
    listDecl = [
        dictEntry for dictEntry in listBlockers
        if dictEntry["sCriterion"] == "missing-ai-declaration-step"
    ]
    assert len(listDecl) == 1
    dictEntry = listDecl[0]
    assert dictEntry["iLevel"] == 2
    assert dictEntry["sScope"] == "workflow"
    assert dictEntry["iStepIndex"] == -1
    assert dictEntry["sStepLabel"] == "(workflow)"
    assert dictEntry["sRemediationHint"]


def testAiDeclarationPresentSuppressesWorkflowScope(tmp_path):
    sProjectRepo = str(tmp_path)
    _fnWriteSyncStatusFile(sProjectRepo, {
        "github": _fdictFreshGithubCache()["github"],
        "zenodo": _fdictFreshZenodoCache()["zenodo"],
    })
    dictWorkflow = {
        "listSteps": [
            _fdictGreenStep(sName="A"),
            _fdictAiDeclarationStep(),
        ],
    }
    listBlockers = flistLevel2Blockers(dictWorkflow, sProjectRepo)
    listDecl = [
        dictEntry for dictEntry in listBlockers
        if dictEntry["sCriterion"] == "missing-ai-declaration-step"
    ]
    assert listDecl == []


def testUndeclaredAiProvenanceFiresWorkflowScopeBlockers(tmp_path):
    """Undeclared models / unanswered layer surface as workflow-scope
    L2 blockers, so both count in the header cell (2026-08-27 ruling)."""
    sProjectRepo = str(tmp_path)
    _fnWriteSyncStatusFile(sProjectRepo, {
        "github": _fdictFreshGithubCache()["github"],
        "zenodo": _fdictFreshZenodoCache()["zenodo"],
    })
    dictWorkflow = {
        "listSteps": [_fdictGreenStep(sName="A")],
    }
    listBlockers = flistLevel2Blockers(dictWorkflow, sProjectRepo)
    for sCriterion in (
        "ai-models-undeclared", "personal-layer-unanswered",
    ):
        listMatching = [
            dictEntry for dictEntry in listBlockers
            if dictEntry["sCriterion"] == sCriterion
        ]
        assert len(listMatching) == 1, sCriterion
        dictEntry = listMatching[0]
        assert dictEntry["iLevel"] == 2
        assert dictEntry["sScope"] == "workflow"
        assert dictEntry["iStepIndex"] == -1
        assert dictEntry["sRemediationHint"]


def testDeclaredAiProvenanceSuppressesWorkflowScopeBlockers(tmp_path):
    sProjectRepo = str(tmp_path)
    _fnWriteSyncStatusFile(sProjectRepo, {
        "github": _fdictFreshGithubCache()["github"],
        "zenodo": _fdictFreshZenodoCache()["zenodo"],
    })
    dictWorkflow = {
        "listSteps": [_fdictGreenStep(sName="A")],
        "dictAiProvenance": {
            "listDeclaredModels": [{
                "sVendor": "ExampleVendor",
                "sModelId": "example-model-1",
                "sUseStartDate": "2026-01-01",
                "sUseEndDate": "2026-02-01",
            }],
            "dictPersonalLayer": {"sStatus": "none"},
        },
    }
    listBlockers = flistLevel2Blockers(dictWorkflow, sProjectRepo)
    setCriteria = {
        dictEntry["sCriterion"] for dictEntry in listBlockers
    }
    assert "ai-models-undeclared" not in setCriteria
    assert "personal-layer-unanswered" not in setCriteria


def testUnattestedAiDeclarationFiresPerStepLevel2Blocker(tmp_path):
    """RULING 2026-07-02: the declaration's sign-off is a LEVEL 2
    requirement (it only has meaning at publication). A present but
    unattested declaration step must fire a per-step L2 blocker on
    its own row — and it no longer participates in L1 at all."""
    sProjectRepo = str(tmp_path)
    _fnWriteSyncStatusFile(sProjectRepo, {
        "github": _fdictFreshGithubCache()["github"],
        "zenodo": _fdictFreshZenodoCache()["zenodo"],
    })
    dictDecl = _fdictAiDeclarationStep()
    dictDecl["dictVerification"]["sUser"] = "untested"
    dictWorkflow = {
        "listSteps": [_fdictGreenStep(sName="A"), dictDecl],
    }
    listBlockers = flistLevel2Blockers(dictWorkflow, sProjectRepo)
    listUnattested = [
        dictEntry for dictEntry in listBlockers
        if dictEntry["sCriterion"] == "ai-declaration-unattested"
    ]
    assert len(listUnattested) == 1
    assert listUnattested[0]["iLevel"] == 2
    assert listUnattested[0]["sScope"] == "step"
    assert listUnattested[0]["iStepIndex"] == 1
    assert listUnattested[0]["sRemediationHint"]


# ------------------------------------------------------------------------
# Composition rules
# ------------------------------------------------------------------------


def testMissingProjectRepoReturnsEmpty():
    dictWorkflow = {"listSteps": [_fdictGreenStep(sName="A")]}
    assert flistLevel2Blockers(dictWorkflow, "") == []


def testL1BoundariesPreserved(tmp_path):
    """L2 surfacing is independent of L1 outcome.

    ``flistLevel2Blockers`` runs unconditionally — it does not short-
    circuit on L1 failure. This decouples *what is wrong at L2* from
    *whether L1 is closed yet*, so the dashboard can render the user's
    full ladder picture in one poll instead of waiting for L1 to clear
    before showing the L2 readiness landscape. The boolean L2 gate
    (``_fbComputeLevel2``) still gates the level integer.
    """
    sProjectRepo = str(tmp_path)
    _fnWriteSyncStatusFile(sProjectRepo, {
        "github": _fdictFreshGithubCache(
            listDiverged=[{
                "sPath": "B/data.csv",
                "sExpected": "x", "sActual": "y",
            }],
        )["github"],
        "zenodo": _fdictFreshZenodoCache()["zenodo"],
    })
    dictStepA = _fdictGreenStep(sName="A")
    dictStepA["dictVerification"]["sUser"] = "untested"  # L1 blocker
    dictStepB = _fdictGreenStep(sName="B")
    dictWorkflow = {
        "listSteps": [
            dictStepA, dictStepB, _fdictAiDeclarationStep(),
        ],
    }
    listBlockers = flistLevel2Blockers(dictWorkflow, sProjectRepo)
    listMirror = [
        dictEntry for dictEntry in listBlockers
        if dictEntry["sCriterion"] == "not-in-github-mirror"
    ]
    assert len(listMirror) == 1
    assert listMirror[0]["iStepIndex"] == 1
    for dictEntry in listBlockers:
        assert dictEntry["iLevel"] == 2
        assert dictEntry["sScope"] in ("step", "workflow")


# ------------------------------------------------------------------------
# Schema unification on the L1 surface
# ------------------------------------------------------------------------


def testSchemaUnificationAppliedToL1():
    """Every L1 blocker entry carries ``sScope`` and ``sRemediationHint``.

    Stage 3 unifies the schema across L1/L2 (and the future L3) so the
    frontend can iterate one shape regardless of level. This test fails
    if any L1 builder forgets to stamp the new fields. All four L1
    criteria (``upstream-modified``, ``axis-not-green``,
    ``attestation-stale``, ``user-not-approved``) are exercised so a
    missed builder is caught regardless of which one regressed.
    """
    dictStepUpstreamModified = {
        "sName": "Up", "sDirectory": "Up",
        "saOutputDataFiles": ["Up/data.csv"], "saPlotFiles": [],
        "bNoInputData": True,
        "dictVerification": {
            "sUser": "passed",
            "sUnitTest": "passed",
            "sIntegrity": "passed",
            "sQualitative": "passed",
            "sQuantitative": "passed",
            "bUpstreamModified": True,
        },
    }
    dictStepUserUntested = {
        "sName": "A", "sDirectory": "A",
        "saOutputDataFiles": ["A/data.csv"], "saPlotFiles": [],
        "bNoInputData": True,
        "dictVerification": {
            "sUser": "untested",
            "sUnitTest": "passed",
            "sIntegrity": "passed",
            "sQualitative": "passed",
            "sQuantitative": "passed",
        },
    }
    dictStepAxisFail = {
        "sName": "B", "sDirectory": "B",
        "saOutputDataFiles": ["B/data.csv"], "saPlotFiles": [],
        "bNoInputData": True,
        "dictVerification": {
            "sUser": "passed",
            "sUnitTest": "failed",
            "sIntegrity": "passed",
            "sQualitative": "passed",
            "sQuantitative": "passed",
        },
    }
    dictStepAttestStale = {
        "sName": "C", "sDirectory": "C",
        "saOutputDataFiles": ["C/data.csv"], "saPlotFiles": [],
        "bNoInputData": True,
        "dictVerification": {
            "sUser": "stale",
            "sLastUserUpdate": "2026-01-01T00:00:00Z",
            "sUnitTest": "passed",
            "sIntegrity": "passed",
            "sQualitative": "passed",
            "sQuantitative": "passed",
        },
    }
    dictStepUndeclared = {
        "sName": "D", "sDirectory": "D",
        "saOutputDataFiles": ["D/data.csv"], "saPlotFiles": [],
        "dictVerification": {
            "sUser": "passed",
            "sUnitTest": "passed",
            "sIntegrity": "passed",
            "sQualitative": "passed",
            "sQuantitative": "passed",
        },
    }
    listSteps = [
        dictStepUpstreamModified, dictStepUserUntested,
        dictStepAxisFail, dictStepAttestStale,
        dictStepUndeclared,
    ]
    for dictStep in listSteps:
        fnDeclareTestsInEveryCategory(dictStep)
    listBlockers = flistLevel1Blockers(
        {"listSteps": listSteps}, {}, "/repo",
    )
    assert len(listBlockers) == 5
    setCriteria = {dictEntry["sCriterion"] for dictEntry in listBlockers}
    assert setCriteria == {
        "upstream-modified", "axis-not-green",
        "attestation-stale", "user-not-approved",
        "input-data-undeclared",
    }
    for dictEntry in listBlockers:
        assert dictEntry["iLevel"] == 1
        assert dictEntry["sScope"] == "step"
        assert isinstance(dictEntry["sRemediationHint"], str)
        assert dictEntry["sRemediationHint"]
