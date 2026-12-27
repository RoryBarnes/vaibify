"""Unit tests for the INDEPENDENT per-level state projection.

``fdictComputeStepLevelStates`` projects the already-computed L1/L2/L3
blocker lists plus the step dicts onto one cell per step per level::

    {"sState": "not-started" | "unassessed" | "none" | "partial"
               | "attained" | "unknown" | "not-applicable",
     "iSatisfied": int, "iTotal": int, "bRegression": bool}

Levels are independent — a blocked or partial lower level never
propagates upward, so L1 attained + L2 partial + L3 attained can
coexist on one step. L3 counts only the criteria whose domain is
non-empty on the step; a step with nothing to reproduce reads
``not-applicable``, never a vacuous attained.
``fdictComputeStepLevelWarnings`` consolidates the regression column;
``fdictComputeWorkflowScopeLevelStates`` covers the header row, whose
cells are the workflow-attached requirements only — NOT an aggregate
of the step rows (that is the scalar ``fiProofLevel`` gate).
"""

import pytest

from vaibify.reproducibility.levelGates import (
    fdictComputeStepLevelStates as _fdictComputeStepLevelStatesWire,
    fdictComputeStepLevelWarnings,
    fdictComputeWorkflowScopeLevelStates,
    fiLowestNonAttainedLevel,
    fiStepProofLevel,
)

from tests.stepTestFixtures import fnDeclareTestsInEveryCategory


def fdictComputeStepLevelStates(*tArgs, **dictKwargs):
    """The wire projection with ``listRequirements`` stripped.

    The tests in this module pin the count/state slice of each cell;
    the per-criterion breakdown (2026-07-18) is asserted by its own
    section at the bottom, against the unstripped wire shape.
    """
    dictStates = _fdictComputeStepLevelStatesWire(*tArgs, **dictKwargs)
    for dictCells in dictStates.values():
        for dictCell in dictCells.values():
            dictCell.pop("listRequirements", None)
    return dictStates


def _fdictActiveCleanStep(sName="stepOne"):
    """Return a step with activity whose L1 requirements are all met.

    Declares one data file so exactly one L3 criterion
    (``missing-from-manifest``) has a domain on the step — an
    "attained" L3 cell on this fixture is earned, not vacuous. A step
    that declares a data output answers its three test categories, so
    each one declares a test and records its pass.
    """
    dictStep = {
        "sName": sName, "sDirectory": sName,
        "saOutputDataFiles": [sName + "/output.json"], "saPlotFiles": [],
        "bNoInputData": True,
        "dictVerification": {
            "sUser": "passed", "sUnitTest": "passed",
            "sIntegrity": "passed", "sQualitative": "passed",
            "sQuantitative": "passed",
        },
    }
    fnDeclareTestsInEveryCategory(dictStep)
    return dictStep


def _fdictWorkflowWithSteps(listSteps, sProjectRepoPath="/repo"):
    """Return a merged workflow shell around explicit step dicts."""
    return {
        "sProjectRepoPath": sProjectRepoPath,
        "listSteps": listSteps,
    }


def _fdictWorkflowWithCleanSteps(iStepCount, sProjectRepoPath="/repo"):
    """Return a workflow with ``iStepCount`` active, L1-clean steps."""
    return _fdictWorkflowWithSteps(
        [_fdictActiveCleanStep(f"step{iIndex}")
         for iIndex in range(iStepCount)],
        sProjectRepoPath=sProjectRepoPath,
    )


def _fdictStepBlocker(iLevel, iStepIndex, sCriterion):
    """Return a per-step blocker entry in the unified schema."""
    return {
        "iLevel": iLevel,
        "iStepIndex": iStepIndex,
        "sStepLabel": f"A{iStepIndex + 1:02d}",
        "sScope": "step",
        "sCriterion": sCriterion,
        "listOffendingFiles": [],
        "listOffendingUpstreamSteps": [],
        "sRemediationHint": "fix it",
    }


def _fdictWorkflowBlocker(iLevel, sCriterion):
    """Return a workflow-scope blocker entry in the unified schema."""
    return {
        "iLevel": iLevel,
        "iStepIndex": -1,
        "sStepLabel": "(workflow)",
        "sScope": "workflow",
        "sCriterion": sCriterion,
        "listOffendingFiles": [],
        "listOffendingUpstreamSteps": [],
        "sRemediationHint": "fix it",
    }


def _fdictCell(sState, iSatisfied, iTotal, bRegression=False):
    """Return one expected wire cell."""
    return {
        "sState": sState,
        "iSatisfied": iSatisfied,
        "iTotal": iTotal,
        "bRegression": bRegression,
    }


# ------------------------------------------------------------------------
# Independence: cells never propagate up or down the ladder
# ------------------------------------------------------------------------


def testCleanStepAttainsAllThreeLevelsWithFullCounts():
    """Level 1 counts seven requirements on a step that declares a data
    output: the test aggregate, its three categories, the sign-off,
    timing and the input declaration."""
    dictStates = fdictComputeStepLevelStates(
        _fdictWorkflowWithCleanSteps(1), [], [], [],
    )
    assert dictStates == {0: {
        "s1": _fdictCell("attained", 7, 7),
        "s2": _fdictCell("attained", 2, 2),
        "s3": _fdictCell("attained", 1, 1),
    }}


def testLevel2PartialWhileLevel1None():
    """INDEPENDENCE: a fully failed L1 must not drag L2 down with it."""
    dictStep = {
        "sName": "stepOne", "sDirectory": "stepOne",
        "dictVerification": {
            "sUser": "untested", "sUnitTest": "failed",
            "bUpstreamModified": True,
        },
    }
    listLevel1 = [_fdictStepBlocker(1, 0, "upstream-modified")]
    listLevel2 = [_fdictStepBlocker(2, 0, "not-in-github-mirror")]
    dictStates = fdictComputeStepLevelStates(
        _fdictWorkflowWithSteps([dictStep]), listLevel1, listLevel2, [],
    )
    assert dictStates[0]["s1"] == _fdictCell("none", 0, 4)
    assert dictStates[0]["s2"] == _fdictCell("partial", 1, 2)


def testLevel3AttainedWhileLevel2Partial():
    """INDEPENDENCE: a partial L2 never blocks an otherwise-clean L3."""
    listLevel2 = [_fdictStepBlocker(2, 0, "not-in-zenodo-deposit")]
    dictStates = fdictComputeStepLevelStates(
        _fdictWorkflowWithCleanSteps(1), [], listLevel2, [],
    )
    assert dictStates[0]["s2"] == _fdictCell("partial", 1, 2)
    assert dictStates[0]["s3"] == _fdictCell("attained", 1, 1)


def testLevel3BlockerLeavesLevelsOneAndTwoAttained():
    """The fixture's only applicable L3 criterion fails, so its L3
    cell reads none — a failed sole requirement is red, not a
    flattering 4-of-5 partial."""
    listLevel3 = [_fdictStepBlocker(3, 0, "missing-from-manifest")]
    dictStates = fdictComputeStepLevelStates(
        _fdictWorkflowWithCleanSteps(1), [], [], listLevel3,
    )
    assert dictStates[0]["s1"]["sState"] == "attained"
    assert dictStates[0]["s2"]["sState"] == "attained"
    assert dictStates[0]["s3"] == _fdictCell("none", 0, 1)


def testBlockersOnlyAffectTheirOwnStep():
    listLevel1 = [_fdictStepBlocker(1, 1, "axis-not-green")]
    dictWorkflow = _fdictWorkflowWithCleanSteps(3)
    dictWorkflow["listSteps"][1]["dictVerification"]["sUnitTest"] = (
        "failed"
    )
    dictStates = fdictComputeStepLevelStates(
        dictWorkflow, listLevel1, [], [],
    )
    assert dictStates[0]["s1"]["sState"] == "attained"
    assert dictStates[1]["s1"] == _fdictCell("partial", 6, 7)
    assert dictStates[2]["s1"]["sState"] == "attained"


def testProjectionCoversEveryStepIndex():
    dictStates = fdictComputeStepLevelStates(
        _fdictWorkflowWithCleanSteps(4), [], [], [],
    )
    assert sorted(dictStates.keys()) == [0, 1, 2, 3]


# ------------------------------------------------------------------------
# L1 requirement counting (present axes + attestation + timing)
# ------------------------------------------------------------------------


def testLevel1TotalCountsEachPresentAxisPlusUserPlusTimingPlusInput():
    """A category is counted whether or not its field is present.

    The step declares a data output, so each of its three categories is
    a requirement; a category whose result is not on record is one the
    step fails, never one that goes uncounted.
    """
    dictStep = _fdictActiveCleanStep()
    del dictStep["dictVerification"]["sQuantitative"]
    dictStates = fdictComputeStepLevelStates(
        _fdictWorkflowWithSteps([dictStep]), [], [], [],
    )
    assert dictStates[0]["s1"] == _fdictCell("partial", 6, 7)


def testLevel1FailedAxisAndMissingAttestationCountedSeparately():
    dictStep = {
        "sName": "stepOne", "sDirectory": "stepOne",
        "dictVerification": {
            "sUser": "untested", "sUnitTest": "failed",
            "sQualitative": "passed",
        },
    }
    dictStates = fdictComputeStepLevelStates(
        _fdictWorkflowWithSteps([dictStep]), [], [], [],
    )
    assert dictStates[0]["s1"] == _fdictCell("partial", 2, 5)


def testLevel1TimingRequirementFailsOnUpstreamModifiedFlag():
    dictStep = _fdictActiveCleanStep()
    dictStep["dictVerification"]["bUpstreamModified"] = True
    dictStates = fdictComputeStepLevelStates(
        _fdictWorkflowWithSteps([dictStep]), [], [], [],
    )
    assert dictStates[0]["s1"] == _fdictCell("partial", 6, 7)


def testLevel1TimingRequirementFailsOnScriptStaleBlocker():
    listLevel1 = [_fdictStepBlocker(1, 0, "script-stale")]
    dictStates = fdictComputeStepLevelStates(
        _fdictWorkflowWithCleanSteps(1), listLevel1, [], [],
    )
    assert dictStates[0]["s1"] == _fdictCell("partial", 6, 7)


def testLevel1TimingRequirementFailsOnStaleAttestation():
    dictStep = _fdictActiveCleanStep()
    dictStep["dictVerification"]["sUser"] = "stale"
    dictStep["dictVerification"]["sLastUserUpdate"] = (
        "2026-06-01T00:00:00Z"
    )
    dictStates = fdictComputeStepLevelStates(
        _fdictWorkflowWithSteps([dictStep]), [], [], [],
    )
    assert dictStates[0]["s1"] == _fdictCell("partial", 5, 7)


# ------------------------------------------------------------------------
# not-started detection
# ------------------------------------------------------------------------


def testStepWithNoActivityIsNotStartedAtEveryLevel():
    """A step with requirements at every level (it declares an output,
    so Level 3 has a domain on it) and no activity reads not-started
    at each of them; the declared output is nowhere on disk."""
    dictStep = {
        "sName": "stepOne", "sDirectory": "stepOne",
        "saOutputDataFiles": ["stepOne/output.json"],
        "dictVerification": {
            "sUser": "untested", "sUnitTest": "untested",
        },
    }
    dictStates = fdictComputeStepLevelStates(
        _fdictWorkflowWithSteps([dictStep]), [], [], [],
    )
    for sLevelKey in ("s1", "s2", "s3"):
        assert dictStates[0][sLevelKey]["sState"] == "not-started"


def testBareStepDictIsNotStarted():
    dictStates = fdictComputeStepLevelStates(
        _fdictWorkflowWithSteps([{"sName": "stepOne"}]), [], [], [],
    )
    assert dictStates[0]["s1"]["sState"] == "not-started"


def testInactiveStepWithOutputsOnDiskIsUnassessedAtEveryLevel():
    """No recorded activity + declared outputs on disk = unassessed.

    The poll's ``dictMaxMtimeByStep`` keys are step-index STRINGS —
    the discriminator must accept the wire shape verbatim, or every
    on-disk step silently falls back to not-started (the 54-grey-steps
    presentation this state exists to fix)."""
    dictStep = {
        "sName": "stepOne", "sDirectory": "stepOne",
        "saOutputDataFiles": ["stepOne/output.json"],
        "dictVerification": {"sUser": "untested"},
    }
    dictStates = fdictComputeStepLevelStates(
        _fdictWorkflowWithSteps([dictStep]), [], [], [],
        dictMaxMtimeByStep={"0": "1750000000"},
    )
    for sLevelKey in ("s1", "s2", "s3"):
        assert dictStates[0][sLevelKey]["sState"] == "unassessed"


def testInactiveStepWithoutOnDiskEntryStaysNotStarted():
    """An mtime entry for a DIFFERENT step must not leak across."""
    dictStep = {"sName": "stepOne", "sDirectory": "stepOne"}
    dictStates = fdictComputeStepLevelStates(
        _fdictWorkflowWithSteps([dictStep]), [], [], [],
        dictMaxMtimeByStep={"7": "1750000000"},
    )
    assert dictStates[0]["s1"]["sState"] == "not-started"


def testRecordedActivityBeatsUnassessed():
    """Any recorded activity renders count-derived states, never the
    inactivity override — outputs on disk must not mask a real
    assessment."""
    dictStep = {
        "sName": "stepOne", "sDirectory": "stepOne",
        "dictRunStats": {"fLastDurationSeconds": 1.0},
        "bNoInputData": True,
        "dictVerification": {"sUser": "untested"},
    }
    dictStates = fdictComputeStepLevelStates(
        _fdictWorkflowWithSteps([dictStep]), [], [], [],
        dictMaxMtimeByStep={"0": "1750000000"},
    )
    assert dictStates[0]["s1"] == _fdictCell("partial", 2, 3)


def testRunStatsAloneCountAsActivity():
    dictStep = {
        "sName": "stepOne", "sDirectory": "stepOne",
        "dictRunStats": {"fLastDurationSeconds": 1.0},
        "bNoInputData": True,
        "dictVerification": {"sUser": "untested"},
    }
    dictStates = fdictComputeStepLevelStates(
        _fdictWorkflowWithSteps([dictStep]), [], [], [],
    )
    assert dictStates[0]["s1"] == _fdictCell("partial", 2, 3)


def testAttestationAloneCountsAsActivity():
    dictStep = {
        "sName": "stepOne", "sDirectory": "stepOne",
        "bNoInputData": True,
        "dictVerification": {"sUser": "passed"},
    }
    dictStates = fdictComputeStepLevelStates(
        _fdictWorkflowWithSteps([dictStep]), [], [], [],
    )
    assert dictStates[0]["s1"] == _fdictCell("attained", 3, 3)


# ------------------------------------------------------------------------
# unknown: only from a stale sync-verify cache, only at L2, and only
# when NOTHING at that level is known to be satisfied.
#
# These three tests asserted plain "unknown" until 2026-08-25, when a
# researcher whose GitHub mirror had verified and whose Zenodo deposit
# had never been verified was shown "?" and read it as "vaibify lost
# my passing result". It had: `bUnknown` short-circuited ahead of the
# counts, so ONE unknowable requirement erased every requirement that
# was positively satisfied. The property those tests were really
# defending -- a stale cache can never produce "attained" -- is not
# supplied by that short-circuit at all: `iSatisfied` counts only
# `bMet is True`, so an unknown requirement already forces
# `iSatisfied < iTotal`. Each test below therefore keeps asserting the
# never-attained property explicitly, and asserts partial credit where
# credit is known.
# ------------------------------------------------------------------------


def testGithubVerifyStaleNeverAttainsAndKeepsKnownCredit():
    listLevel2 = [_fdictWorkflowBlocker(2, "github-verify-stale")]
    dictStates = fdictComputeStepLevelStates(
        _fdictWorkflowWithCleanSteps(1), [], listLevel2, [],
    )
    assert dictStates[0]["s2"] == _fdictCell("partial", 1, 2)


def testZenodoVerifyStaleNeverAttainsAndKeepsKnownCredit():
    listLevel2 = [_fdictWorkflowBlocker(2, "zenodo-verify-stale")]
    dictStates = fdictComputeStepLevelStates(
        _fdictWorkflowWithCleanSteps(1), [], listLevel2, [],
    )
    assert dictStates[0]["s2"] == _fdictCell("partial", 1, 2)


def testAStaleCacheStillCannotProduceAttained():
    """The property the old short-circuit was credited with.

    Asserted directly rather than inferred from the "?" mark, so it
    survives the precedence change that retired that mark here.
    """
    for sCriterion in ("github-verify-stale", "zenodo-verify-stale"):
        dictStates = fdictComputeStepLevelStates(
            _fdictWorkflowWithCleanSteps(1), [],
            [_fdictWorkflowBlocker(2, sCriterion)], [],
        )
        assert dictStates[0]["s2"]["sState"] != "attained", sCriterion


def testUnknownStillHoldsWhenNothingIsKnownSatisfied():
    """"?" survives where it means what it says.

    GitHub unknowable and Zenodo known-absent: nothing at L2 is known
    to be satisfied, so the cell must not claim the positive
    all-failed reading of "none" either.
    """
    listLevel2 = [
        _fdictWorkflowBlocker(2, "github-verify-stale"),
        _fdictStepBlocker(2, 0, "not-in-zenodo-deposit"),
    ]
    dictStates = fdictComputeStepLevelStates(
        _fdictWorkflowWithCleanSteps(1), [], listLevel2, [],
    )
    assert dictStates[0]["s2"] == _fdictCell("unknown", 0, 2)


def testStaleCacheDoesNotTouchLevelsOneAndThree():
    """INDEPENDENCE: unknown no longer propagates to L3."""
    listLevel2 = [_fdictWorkflowBlocker(2, "github-verify-stale")]
    dictStates = fdictComputeStepLevelStates(
        _fdictWorkflowWithCleanSteps(1), [], listLevel2, [],
    )
    assert dictStates[0]["s1"]["sState"] == "attained"
    assert dictStates[0]["s3"]["sState"] == "attained"


def testStaleCacheCoexistsWithAKnownFailureAndAKnownPass():
    """Three L2 criteria, one of each kind, on one cell.

    GitHub unknowable, Zenodo known-satisfied, figure freeze
    known-failed. The cell is partial on the strength of the one
    positive result; the unknowable one keeps it out of attained by
    the counting alone (1 of 3), which is the only thing the old
    ``unknown`` short-circuit was ever needed for.
    """
    dictWorkflow = _fdictWorkflowWithCleanSteps(1)
    dictWorkflow["dictRemotes"] = {"overleaf": {"sProjectId": "abc"}}
    dictWorkflow["listSteps"][0]["saPlotFiles"] = ["plot.pdf"]
    listLevel2 = [
        _fdictWorkflowBlocker(2, "github-verify-stale"),
        _fdictStepBlocker(2, 0, "figure-not-frozen"),
    ]
    dictStates = fdictComputeStepLevelStates(
        dictWorkflow, [], listLevel2, [],
    )
    assert dictStates[0]["s2"] == _fdictCell("partial", 1, 3)


def testPerStepLevel2BlockerAloneIsPartialNotUnknown():
    listLevel2 = [_fdictStepBlocker(2, 0, "not-in-github-mirror")]
    dictStates = fdictComputeStepLevelStates(
        _fdictWorkflowWithCleanSteps(1), [], listLevel2, [],
    )
    assert dictStates[0]["s2"] == _fdictCell("partial", 1, 2)


def testFigureFreezeOnlyApplicableWithOverleafBindingAndPlots():
    dictWorkflow = _fdictWorkflowWithCleanSteps(2)
    dictWorkflow["dictRemotes"] = {"overleaf": {"sProjectId": "abc"}}
    dictWorkflow["listSteps"][0]["saPlotFiles"] = ["plot.pdf"]
    dictStates = fdictComputeStepLevelStates(
        dictWorkflow, [], [], [],
    )
    assert dictStates[0]["s2"]["iTotal"] == 3
    assert dictStates[1]["s2"]["iTotal"] == 2


# ------------------------------------------------------------------------
# not-applicable: L3 with no applicable criterion, honest L3 counting
# ------------------------------------------------------------------------


def _fdictAttestedArtifactFreeStep(sName="aiDeclaration"):
    """Return an active interactive step with nothing to reproduce."""
    return {
        "sName": sName, "sDirectory": sName,
        "bNoInputData": True,
        "dictVerification": {"sUser": "passed"},
    }


def testArtifactFreeStepReadsNotApplicableAtLevelThree():
    """FALSIFICATION TARGET (vacuous-L3 bug): an attested interactive
    step with no outputs, scripts, binaries, or randomness flag must
    read not-applicable — never a vacuous attained (the GJ 1132 I02
    symptom: L3 'verified' while the workflow was not even L2)."""
    dictStates = fdictComputeStepLevelStates(
        _fdictWorkflowWithSteps([_fdictAttestedArtifactFreeStep()]),
        [], [], [],
    )
    assert dictStates[0]["s3"] == _fdictCell("not-applicable", 0, 0)
    assert dictStates[0]["s1"]["sState"] == "attained"


def testStrayStampOnNotApplicableCellStaysInert():
    """A high-water stamp minted while the cell read vacuously
    attained must not manufacture a regression warning."""
    dictStep = _fdictAttestedArtifactFreeStep()
    dictStep["dictLevelHighWater"] = {"3": "2026-06-12T00:00:00Z"}
    dictStates = fdictComputeStepLevelStates(
        _fdictWorkflowWithSteps([dictStep]), [], [], [],
    )
    assert dictStates[0]["s3"]["sState"] == "not-applicable"
    assert dictStates[0]["s3"]["bRegression"] is False


def testNotApplicableOutranksNotStarted():
    """A never-touched artifact-free step has nothing a rerun could
    verify, so its Level 3 cell reads not-applicable (2026-11-04) while
    the levels that do have requirements on it stay not-started."""
    dictStates = fdictComputeStepLevelStates(
        _fdictWorkflowWithSteps([{"sName": "stepOne"}]), [], [], [],
    )
    assert dictStates[0]["s3"]["sState"] == "not-applicable"
    assert dictStates[0]["s1"]["sState"] == "not-started"
    assert dictStates[0]["s2"]["sState"] == "not-started"


@pytest.mark.falsification
def testANeverRunDeclarationStepReadsNotApplicableAtLevelOne():
    """Two attested, clean ordinary steps and one never-run AI
    Declaration step: the declaration's Level 1 cell is not-applicable
    with no requirement (the 2026-07-02 ruling: its sign-off is a
    Level 2 requirement), its Level 2 cell is not-started (it has a
    real requirement there), and each ordinary step's Level 1 cell is
    attained. The Steps banner skips not-applicable cells, so the
    project's Level 1 is no longer held at partial by a step that has
    nothing to attain there.

    Kills: restoring the old order in _fsLevelCellState, where the
    inactivity override ran ahead of the empty-requirement check.
    """
    dictDeclaration = {
        "sName": "AI Declaration", "sDirectory": "AIDeclaration",
        "sStepKind": "ai-declaration", "sDeclarationFile": "AI_USAGE.md",
        "bInteractive": True, "saDataCommands": [],
        "saOutputDataFiles": [], "saPlotFiles": [],
    }
    dictStates = fdictComputeStepLevelStates(
        _fdictWorkflowWithSteps([
            _fdictActiveCleanStep("stepOne"), _fdictActiveCleanStep("stepTwo"),
            dictDeclaration,
        ]), [], [], [],
    )
    assert dictStates[2]["s1"] == _fdictCell("not-applicable", 0, 0)
    assert dictStates[2]["s2"]["sState"] == "not-started"
    assert dictStates[0]["s1"]["sState"] == "attained"
    assert dictStates[1]["s1"]["sState"] == "attained"


def testANeverRunOrdinaryStepStillReadsNotStartedAtLevelOne():
    """The override still fires where requirements exist."""
    dictStates = fdictComputeStepLevelStates(
        _fdictWorkflowWithSteps([
            _fdictActiveCleanStep("stepOne"),
            {"sName": "stepTwo", "sDirectory": "stepTwo",
             "saOutputDataFiles": ["stepTwo/output.json"]},
        ]), [], [], [],
    )
    assert dictStates[1]["s1"]["sState"] == "not-started"
    assert dictStates[1]["s1"]["iTotal"] > 0
    assert dictStates[0]["s1"]["sState"] == "attained"


def testEveryFailingCriterionCountsNotJustTheDominantOne():
    """FALSIFICATION TARGET (L3-never-red bug): a step failing every
    applicable criterion must read none with zero satisfied — the old
    dominant-only counting could never drop below 4 of 5."""
    dictStep = _fdictActiveCleanStep()
    dictStep.setdefault("dictVerification", {})[
        "bUnseededRandomnessWarning"] = True
    dictBlocker = _fdictStepBlocker(3, 0, "missing-from-manifest")
    dictBlocker["listFailingCriteria"] = [
        "missing-from-manifest", "nondeterminism-undeclared",
    ]
    dictStates = fdictComputeStepLevelStates(
        _fdictWorkflowWithSteps([dictStep]), [], [], [dictBlocker],
    )
    assert dictStates[0]["s3"] == _fdictCell("none", 0, 2)


def testBlockerWithoutFailingCriteriaFieldFallsBackToDominant():
    """A warm cache can hold entries minted before
    ``listFailingCriteria`` existed; the dominant criterion must
    still count as failing."""
    listLevel3 = [_fdictStepBlocker(3, 0, "missing-from-manifest")]
    dictStates = fdictComputeStepLevelStates(
        _fdictWorkflowWithCleanSteps(1), [], [], listLevel3,
    )
    assert dictStates[0]["s3"]["iSatisfied"] == 0


def testAiDeclarationStepLevel1ReadsNotApplicable():
    """RULING 2026-07-02: the AI declaration only has meaning at
    publication, so the declaration step has no L1 requirements — its
    L1 cell is a dash, and its sign-off is counted on its L2 cell."""
    dictStep = _fdictAttestedArtifactFreeStep("aiDeclaration")
    dictStep["sStepKind"] = "ai-declaration"
    dictStates = fdictComputeStepLevelStates(
        _fdictWorkflowWithSteps([dictStep]), [], [], [],
    )
    assert dictStates[0]["s1"] == _fdictCell("not-applicable", 0, 0)
    assert dictStates[0]["s2"]["iTotal"] == 3


def testDeclarationFileMakesLevelThreeApplicable():
    """The declaration file is canonical, so pinning it in the
    manifest is a real Level 3 requirement — the declaration step's
    L3 cell stops being a dash once a file is declared."""
    dictStep = _fdictAttestedArtifactFreeStep("aiDeclaration")
    dictStep["sStepKind"] = "ai-declaration"
    dictStep["sDeclarationFile"] = "AI_USAGE.md"
    dictStates = fdictComputeStepLevelStates(
        _fdictWorkflowWithSteps([dictStep]), [], [], [],
    )
    assert dictStates[0]["s3"] == _fdictCell("attained", 1, 1)
    assert dictStates[0]["s1"]["sState"] == "not-applicable"


def testUnattestedAiDeclarationDentsItsOwnLevel2Cell():
    dictStep = {
        "sName": "aiDeclaration", "sDirectory": "aiDeclaration",
        "sStepKind": "ai-declaration",
        "dictRunStats": {"fLastDurationSeconds": 1.0},
        "dictVerification": {"sUser": "untested"},
    }
    listLevel2 = [_fdictStepBlocker(2, 0, "ai-declaration-unattested")]
    dictStates = fdictComputeStepLevelStates(
        _fdictWorkflowWithSteps([dictStep]), [], listLevel2, [],
    )
    assert dictStates[0]["s1"]["sState"] == "not-applicable"
    assert dictStates[0]["s2"] == _fdictCell("partial", 2, 3)


def testNotApplicableRungCannotBlockTheStepLadder():
    dictStates = _fdictThreeCells(
        "attained", "attained", "not-applicable",
    )
    dictStates["s3"] = _fdictCell("not-applicable", 0, 0)
    assert fiStepProofLevel(dictStates) == 3
    assert fiLowestNonAttainedLevel(dictStates) == 4


# ------------------------------------------------------------------------
# Regression flag from the high-water ratchet stamps
# ------------------------------------------------------------------------


def testRegressionFlagWhenStampedLevelNotAttained():
    dictWorkflow = _fdictWorkflowWithCleanSteps(1)
    dictWorkflow["listSteps"][0]["dictLevelHighWater"] = {
        "2": "2026-06-01T00:00:00Z",
    }
    listLevel2 = [_fdictStepBlocker(2, 0, "not-in-github-mirror")]
    dictStates = fdictComputeStepLevelStates(
        dictWorkflow, [], listLevel2, [],
    )
    assert dictStates[0]["s2"]["bRegression"] is True
    assert dictStates[0]["s1"]["bRegression"] is False


def testNoRegressionFlagWhenStampedLevelStillAttained():
    dictWorkflow = _fdictWorkflowWithCleanSteps(1)
    dictWorkflow["listSteps"][0]["dictLevelHighWater"] = {
        "1": "2026-06-01T00:00:00Z",
    }
    dictStates = fdictComputeStepLevelStates(dictWorkflow, [], [], [])
    assert dictStates[0]["s1"]["sState"] == "attained"
    assert dictStates[0]["s1"]["bRegression"] is False


def testNoRegressionFlagWithoutStamp():
    listLevel3 = [_fdictStepBlocker(3, 0, "script-not-pinned")]
    dictStates = fdictComputeStepLevelStates(
        _fdictWorkflowWithCleanSteps(1), [], [], listLevel3,
    )
    assert dictStates[0]["s3"]["sState"] == "partial"
    assert dictStates[0]["s3"]["bRegression"] is False


# ------------------------------------------------------------------------
# fiStepProofLevel / fiLowestNonAttainedLevel over the new cells
# ------------------------------------------------------------------------


def _fdictThreeCells(sStateOne, sStateTwo, sStateThree):
    """Return a step-states dict from three bare state names."""
    return {
        "s1": _fdictCell(sStateOne, 0, 1),
        "s2": _fdictCell(sStateTwo, 0, 1),
        "s3": _fdictCell(sStateThree, 0, 1),
    }


def testStepLevelZeroWhenLevelOneNotAttained():
    assert fiStepProofLevel(
        _fdictThreeCells("partial", "attained", "attained"),
    ) == 0


def testStepLevelThreeWhenAllAttained():
    dictStates = _fdictThreeCells("attained", "attained", "attained")
    assert fiStepProofLevel(dictStates) == 3
    assert fiLowestNonAttainedLevel(dictStates) == 4


def testStepLevelContiguityIgnoresAttainedAboveGap():
    dictStates = _fdictThreeCells("attained", "partial", "attained")
    assert fiStepProofLevel(dictStates) == 1
    assert fiLowestNonAttainedLevel(dictStates) == 2


def testStepLevelHandlesEmptyOrNoneStates():
    assert fiStepProofLevel({}) == 0
    assert fiStepProofLevel(None) == 0
    assert fiLowestNonAttainedLevel({}) == 1


# ------------------------------------------------------------------------
# fdictComputeStepLevelWarnings — the consolidated regression column
# ------------------------------------------------------------------------


def testNoWarningWhenEverythingAttained():
    dictWorkflow = _fdictWorkflowWithCleanSteps(1)
    dictStates = fdictComputeStepLevelStates(dictWorkflow, [], [], [])
    dictWarnings = fdictComputeStepLevelWarnings(
        dictWorkflow, dictStates, [],
    )
    assert dictWarnings[0] == {
        "iLowestNonAttainedLevel": 4,
        "iWarningLevel": None,
        "sWarningSeverity": None,
        "sWarningHint": "",
    }


def testRegressionAboveLowestNonAttainedLevelEmitsNoWarning():
    """USER EXAMPLE: L1 attained + L2 partial + L3 regressed must show
    NO warning — the lowest non-attained level is 2 and the regression
    lives at 3, above the researcher's next action."""
    dictWorkflow = _fdictWorkflowWithCleanSteps(1)
    dictWorkflow["listSteps"][0]["dictLevelHighWater"] = {
        "3": "2026-06-01T00:00:00Z",
    }
    listLevel2 = [_fdictStepBlocker(2, 0, "not-in-github-mirror")]
    listLevel3 = [_fdictStepBlocker(3, 0, "missing-from-manifest")]
    dictStates = fdictComputeStepLevelStates(
        dictWorkflow, [], listLevel2, listLevel3,
    )
    assert dictStates[0]["s3"]["bRegression"] is True
    dictWarnings = fdictComputeStepLevelWarnings(
        dictWorkflow, dictStates, [],
    )
    assert dictWarnings[0]["iLowestNonAttainedLevel"] == 2
    assert dictWarnings[0]["iWarningLevel"] is None


def testRegressionAtLowestNonAttainedLevelWarnsOrange():
    dictWorkflow = _fdictWorkflowWithCleanSteps(1)
    dictWorkflow["listSteps"][0]["dictLevelHighWater"] = {
        "2": "2026-06-01T00:00:00Z",
    }
    listLevel2 = [_fdictStepBlocker(2, 0, "not-in-github-mirror")]
    dictStates = fdictComputeStepLevelStates(
        dictWorkflow, [], listLevel2, [],
    )
    dictWarnings = fdictComputeStepLevelWarnings(
        dictWorkflow, dictStates, [],
    )
    assert dictWarnings[0]["iWarningLevel"] == 2
    assert dictWarnings[0]["sWarningSeverity"] == "orange"
    assert "regressed" in dictWarnings[0]["sWarningHint"]


def testTimingBlockerAtLevelOneWarnsOrangeWithoutRegression():
    dictWorkflow = _fdictWorkflowWithCleanSteps(1)
    dictWorkflow["listSteps"][0]["dictVerification"][
        "bUpstreamModified"] = True
    listLevel1 = [_fdictStepBlocker(1, 0, "upstream-modified")]
    dictStates = fdictComputeStepLevelStates(
        dictWorkflow, listLevel1, [], [],
    )
    dictWarnings = fdictComputeStepLevelWarnings(
        dictWorkflow, dictStates, listLevel1,
    )
    assert dictWarnings[0]["iWarningLevel"] == 1
    assert dictWarnings[0]["sWarningSeverity"] == "orange"
    assert "re-run" in dictWarnings[0]["sWarningHint"]


def testFailedTestsAtLevelOneRegressionWarnsRed():
    dictWorkflow = _fdictWorkflowWithCleanSteps(1)
    dictWorkflow["listSteps"][0]["dictVerification"]["sUnitTest"] = (
        "failed"
    )
    dictWorkflow["listSteps"][0]["dictLevelHighWater"] = {
        "1": "2026-06-01T00:00:00Z",
    }
    dictStates = fdictComputeStepLevelStates(dictWorkflow, [], [], [])
    dictWarnings = fdictComputeStepLevelWarnings(
        dictWorkflow, dictStates, [],
    )
    assert dictWarnings[0]["iWarningLevel"] == 1
    assert dictWarnings[0]["sWarningSeverity"] == "red"


def testNonAttainedWithoutRegressionOrTimingEmitsNoWarning():
    """A merely partial level (e.g. tests never run) is not a warning;
    the level cells already carry that truth."""
    listLevel2 = [_fdictStepBlocker(2, 0, "not-in-github-mirror")]
    dictWorkflow = _fdictWorkflowWithCleanSteps(1)
    dictStates = fdictComputeStepLevelStates(
        dictWorkflow, [], listLevel2, [],
    )
    dictWarnings = fdictComputeStepLevelWarnings(
        dictWorkflow, dictStates, [],
    )
    assert dictWarnings[0]["iLowestNonAttainedLevel"] == 2
    assert dictWarnings[0]["iWarningLevel"] is None


# ------------------------------------------------------------------------
# fdictComputeWorkflowScopeLevelStates
#
# The L3 totals below count _T_WORKFLOW_LEVEL3_CRITERIA, read from the
# tuple rather than hand-typed. A registry criterion joined it and left
# it again on 2026-09-05: a container registry is a convenience, not a
# rung, so ``image-not-published`` is neither emitted nor counted.
# ------------------------------------------------------------------------


def _fiCountLevelTwoCriteria(bWithArxiv=False, bWithOverleaf=False):
    """How many criteria the workflow-scope L2 cell counts.

    Read from the gate's own tuples. A number written here by hand is
    wrong the day a criterion joins them, and a stale total reads
    exactly like the header-over-reports defect this cell exists to
    prevent.
    """
    from vaibify.reproducibility import levelGates
    iCount = len(levelGates._T_WORKFLOW_LEVEL2_BASE_CRITERIA)
    if bWithArxiv:
        iCount += len(levelGates._T_WORKFLOW_LEVEL2_ARXIV_CRITERIA)
    if bWithOverleaf:
        iCount += len(levelGates._T_WORKFLOW_LEVEL2_OVERLEAF_CRITERIA)
    return iCount


def _fiCountLevelThreeCriteria():
    """How many criteria the workflow-scope L3 cell counts."""
    from vaibify.reproducibility import levelGates
    return len(levelGates._T_WORKFLOW_LEVEL3_CRITERIA)



def testWorkflowScopeAllAttainedWhenCleanWithRepo():
    dictStates = fdictComputeWorkflowScopeLevelStates(
        _fdictWorkflowWithCleanSteps(1), [], [],
    )
    assert dictStates == {
        "s1": _fdictCell("attained", 1, 1),
        "s2": _fdictCell(
            "attained", _fiCountLevelTwoCriteria(),
            _fiCountLevelTwoCriteria(),
        ),
        "s3": _fdictCell(
            "attained", _fiCountLevelThreeCriteria(),
            _fiCountLevelThreeCriteria(),
        ),
    }


def testWorkflowScopeRepoMissingZeroesEveryLevel():
    """``flistLevel{2,3}Blockers`` return [] when the repo is missing;
    empty lists must not be mistaken for attainment."""
    dictStates = fdictComputeWorkflowScopeLevelStates(
        _fdictWorkflowWithCleanSteps(1, sProjectRepoPath=""), [], [],
    )
    assert dictStates["s1"] == _fdictCell("none", 0, 1)
    assert dictStates["s2"] == _fdictCell(
        "none", 0, _fiCountLevelTwoCriteria(),
    )
    assert dictStates["s3"] == _fdictCell(
        "none", 0, _fiCountLevelThreeCriteria(),
    )


def testWorkflowScopeExcludesMissingAiDeclarationStep():
    """The missing-ai-declaration-step blocker is re-homed to a ghost
    step row; the header must not double-report it."""
    listLevel2 = [
        _fdictWorkflowBlocker(2, "missing-ai-declaration-step"),
    ]
    dictStates = fdictComputeWorkflowScopeLevelStates(
        _fdictWorkflowWithCleanSteps(1), listLevel2, [],
    )
    assert dictStates["s2"] == _fdictCell(
        "attained", _fiCountLevelTwoCriteria(), _fiCountLevelTwoCriteria(),
    )


def testWorkflowScopeVerifyStaleIsAnUnsatisfiedRequirement():
    listLevel2 = [_fdictWorkflowBlocker(2, "github-verify-stale")]
    dictStates = fdictComputeWorkflowScopeLevelStates(
        _fdictWorkflowWithCleanSteps(1), listLevel2, [],
    )
    assert dictStates["s2"] == _fdictCell(
        "partial", _fiCountLevelTwoCriteria() - 1,
        _fiCountLevelTwoCriteria(),
    )


@pytest.mark.falsification
def testWorkflowScopeStaleCachesWithGreenAiProvenanceReadPartial():
    """Green AI-provenance declarations earn the header partial credit.

    The 2026-08-27 ruling: with both verify caches stale but the AI
    model and Personal AI Configuration declarations satisfied, the
    workflow L2 cell must read partial (orange), never none (red) —
    the declarations are independent project-level checks, and a red
    header beside green AI rows misled the researcher who had earned
    the credit.

    Kills: dropping ``ai-models-undeclared`` /
    ``personal-layer-unanswered`` from
    ``_T_WORKFLOW_LEVEL2_BASE_CRITERIA``. The cell intersects the live
    blockers against that tuple, so a criterion dropped from it is
    invisible: blocking the two AI declarations would then move the
    satisfied count by nothing. The expected total is read from the
    same tuple, so the count alone cannot see that mutation (it did,
    while the total was hand-typed); the CREDIT the declarations earn
    is what the assertion below pins.
    """
    listLevel2 = [
        _fdictWorkflowBlocker(2, "github-verify-stale"),
        _fdictWorkflowBlocker(2, "zenodo-verify-stale"),
    ]
    dictStates = fdictComputeWorkflowScopeLevelStates(
        _fdictWorkflowWithCleanSteps(1), listLevel2, [],
    )
    assert dictStates["s2"] == _fdictCell(
        "partial", _fiCountLevelTwoCriteria() - 2,
        _fiCountLevelTwoCriteria(),
    )
    dictStatesWithAiBlocked = fdictComputeWorkflowScopeLevelStates(
        _fdictWorkflowWithCleanSteps(1),
        listLevel2 + [
            _fdictWorkflowBlocker(2, "ai-models-undeclared"),
            _fdictWorkflowBlocker(2, "personal-layer-unanswered"),
        ],
        [],
    )
    assert (
        dictStates["s2"]["iSatisfied"]
        - dictStatesWithAiBlocked["s2"]["iSatisfied"]
    ) == 2, "the two AI declarations earned the header no credit"


def testWorkflowScopeEveryProjectCriterionBlockedReadsNone():
    listLevel2 = [
        _fdictWorkflowBlocker(2, "github-verify-stale"),
        _fdictWorkflowBlocker(2, "zenodo-verify-stale"),
        _fdictWorkflowBlocker(2, "ai-models-undeclared"),
        _fdictWorkflowBlocker(2, "personal-layer-unanswered"),
        # The divergence half of each remote's published-copy
        # check, added to the counted set on 2026-08-30. This
        # test means "every project criterion blocked", so it
        # has to block them too — otherwise it silently became
        # a partial-credit test under its old name.
        _fdictWorkflowBlocker(2, "not-in-github-mirror"),
        _fdictWorkflowBlocker(2, "not-in-zenodo-deposit"),
        # The environment-archive question, on the same terms: this
        # test means "every project criterion blocked", so leaving it
        # out would silently turn it into a partial-credit test under
        # its old name — which is exactly what happened when the
        # divergence pair joined.
        _fdictWorkflowBlocker(2, "image-archive-unanswered"),
        # Whether a reader can retrieve each copy (2026-10-30), on the
        # same terms again.
        _fdictWorkflowBlocker(2, "github-repository-not-public"),
        _fdictWorkflowBlocker(2, "zenodo-archive-not-public"),
    ]
    dictStates = fdictComputeWorkflowScopeLevelStates(
        _fdictWorkflowWithCleanSteps(1), listLevel2, [],
    )
    assert dictStates["s2"] == _fdictCell(
        "none", 0, _fiCountLevelTwoCriteria(),
    )


def testWorkflowScopeArxivCriteriaApplicableOnlyWithArxivConnection():
    """The two arXiv criteria join the L2 cell only when an arXiv
    submission is recorded — an Overleaf binding alone must not
    widen the requirement set (the arXiv claim is opt-in)."""
    dictWorkflow = _fdictWorkflowWithCleanSteps(1)
    dictWorkflow["dictRemotes"] = {
        "overleaf": {"sProjectId": "abc"},
        "arxiv": {"sArxivId": "2401.00001"},
    }
    listLevel2 = [_fdictWorkflowBlocker(2, "arxiv-mismatch")]
    dictStates = fdictComputeWorkflowScopeLevelStates(
        dictWorkflow, listLevel2, [],
    )
    # A bound Overleaf project counts its own two criteria (ruling F5).
    assert dictStates["s2"] == _fdictCell(
        "partial",
        _fiCountLevelTwoCriteria(bWithArxiv=True, bWithOverleaf=True) - 1,
        _fiCountLevelTwoCriteria(bWithArxiv=True, bWithOverleaf=True),
    )


def testWorkflowScopeOverleafBindingAloneAddsNoArxivCriteria():
    dictWorkflow = _fdictWorkflowWithCleanSteps(1)
    dictWorkflow["dictRemotes"] = {"overleaf": {"sProjectId": "abc"}}
    dictStates = fdictComputeWorkflowScopeLevelStates(
        dictWorkflow, [], [],
    )
    assert dictStates["s2"] == _fdictCell(
        "attained", _fiCountLevelTwoCriteria(bWithOverleaf=True),
        _fiCountLevelTwoCriteria(bWithOverleaf=True),
    )


def testWorkflowScopeIgnoresPerStepBlockerEntries():
    listLevel2 = [_fdictStepBlocker(2, 0, "not-in-zenodo-deposit")]
    dictStates = fdictComputeWorkflowScopeLevelStates(
        _fdictWorkflowWithCleanSteps(1), listLevel2, [],
    )
    assert dictStates["s2"]["sState"] == "attained"


def testWorkflowScopeLevel3BlockerOnlyDentsLevelThree():
    listLevel3 = [_fdictWorkflowBlocker(3, "dockerfile-not-pinned")]
    dictStates = fdictComputeWorkflowScopeLevelStates(
        _fdictWorkflowWithCleanSteps(1), [], listLevel3,
    )
    assert dictStates["s2"]["sState"] == "attained"
    assert dictStates["s3"] == _fdictCell(
        "partial", _fiCountLevelThreeCriteria() - 1,
        _fiCountLevelThreeCriteria(),
    )


def testWorkflowScopeRegressionFlagFromWorkflowHighWater():
    dictWorkflow = _fdictWorkflowWithCleanSteps(1)
    dictWorkflow["dictWorkflowLevelHighWater"] = {
        "3": "2026-06-01T00:00:00Z",
    }
    listLevel3 = [_fdictWorkflowBlocker(3, "dependency-lock-missing")]
    dictStates = fdictComputeWorkflowScopeLevelStates(
        dictWorkflow, [], listLevel3,
    )
    assert dictStates["s3"]["bRegression"] is True
    assert dictStates["s2"]["bRegression"] is False


# ------------------------------------------------------------------------
# Integration with the real L1 blocker generator
# ------------------------------------------------------------------------


def testProjectionAgreesWithRealLevel1Blockers():
    from vaibify.reproducibility.levelGates import flistLevel1Blockers
    dictStep = {
        "sName": "stepOne", "sDirectory": "stepOne",
        "saOutputDataFiles": [], "saPlotFiles": [],
        "dictVerification": {"sUser": "untested", "sUnitTest": "failed"},
    }
    dictWorkflow = {
        "sProjectRepoPath": "/repo", "listSteps": [dictStep],
    }
    listLevel1 = flistLevel1Blockers(dictWorkflow, {}, "/repo")
    dictStates = fdictComputeStepLevelStates(
        dictWorkflow, listLevel1, [], [],
    )
    assert dictStates[0]["s1"] == _fdictCell("partial", 1, 4)
    assert fiStepProofLevel(dictStates[0]) == 0


def testUndeclaredInputBlocksLevel1Cell():
    """The reported bug: an all-green step with no input declaration
    must NOT show the L1 cell attained. The declaration is a counted
    L1 requirement, so an undeclared step reads partial."""
    dictStep = {
        "sName": "stepOne", "sDirectory": "stepOne",
        "saOutputDataFiles": ["stepOne/out.json"],
        "dictVerification": {
            "sUser": "passed", "sUnitTest": "passed",
            "sIntegrity": "passed", "sQualitative": "passed",
            "sQuantitative": "passed",
        },
    }
    fnDeclareTestsInEveryCategory(dictStep)
    dictStates = fdictComputeStepLevelStates(
        _fdictWorkflowWithSteps([dictStep]), [], [], [],
    )
    assert dictStates[0]["s1"]["sState"] == "partial"
    # Declaring closes the gap -> attained.
    dictStep["bNoInputData"] = True
    dictStates = fdictComputeStepLevelStates(
        _fdictWorkflowWithSteps([dictStep]), [], [], [],
    )
    assert dictStates[0]["s1"]["sState"] == "attained"


# ------------------------------------------------------------------------
# Per-criterion requirement breakdown (2026-07-18): each cell ships
# listRequirements, the single source its counts derive from — the
# Step Viewer's level sections and the ⓘ modal render exactly this.
# ------------------------------------------------------------------------


def _flistRequirements(dictCell):
    return [
        (dictEntry["sName"], dictEntry["bMet"])
        for dictEntry in dictCell["listRequirements"]
    ]


def testRequirementListNamesEveryLevel1Criterion():
    dictStep = _fdictActiveCleanStep()
    dictStep["dictVerification"] = {
        "sUser": "untested", "sUnitTest": "passed",
        "sQuantitative": "failed",
    }
    dictStates = _fdictComputeStepLevelStatesWire(
        _fdictWorkflowWithSteps([dictStep]), [], [], [],
    )
    listRequirements = _flistRequirements(dictStates[0]["s1"])
    assert ("sUnitTest", True) in listRequirements
    assert ("sQuantitative", False) in listRequirements
    assert ("user-attestation", False) in listRequirements
    assert ("timing-clean", True) in listRequirements
    assert ("input-data-declared", True) in listRequirements


def testRequirementCountsAlwaysDeriveFromTheList():
    """The cell counts and the breakdown must be the SAME truth: for
    every level of every step, iSatisfied/iTotal equal the met/total
    of listRequirements — the divergence this catches is a second
    computation sneaking in."""
    dictStep = _fdictActiveCleanStep()
    dictStep["dictVerification"] = {"sUser": "passed",
                                    "sUnitTest": "failed"}
    dictStates = _fdictComputeStepLevelStatesWire(
        _fdictWorkflowWithSteps([dictStep]), [], [], [],
    )
    for sLevel in ("s1", "s2", "s3"):
        dictCell = dictStates[0][sLevel]
        listRequirements = dictCell["listRequirements"]
        assert dictCell["iTotal"] == len(listRequirements)
        assert dictCell["iSatisfied"] == sum(
            1 for d in listRequirements if d["bMet"] is True
        )


def testStaleVerifyCacheShipsUnknownNotFalse():
    """A stale cache is 'unknowable', never 'failing': the github
    entry must carry bMet None (JSON null), and the cell must not
    count it as satisfied."""
    listLevel2 = [_fdictWorkflowBlocker(2, "github-verify-stale")]
    dictStates = _fdictComputeStepLevelStatesWire(
        _fdictWorkflowWithCleanSteps(1), [], listLevel2, [],
    )
    listRequirements = _flistRequirements(dictStates[0]["s2"])
    assert ("github-mirror", None) in listRequirements
    assert ("zenodo-deposit", True) in listRequirements


def testLevel3BreakdownListsOnlyApplicableCriteria():
    dictStates = _fdictComputeStepLevelStatesWire(
        _fdictWorkflowWithCleanSteps(1), [], [], [],
    )
    listRequirements = _flistRequirements(dictStates[0]["s3"])
    assert listRequirements == [("missing-from-manifest", True)]


def testNotApplicableCellShipsAnEmptyBreakdown():
    dictStep = {
        "sName": "interactive", "sDirectory": "",
        "dictVerification": {"sUser": "passed"},
    }
    dictStates = _fdictComputeStepLevelStatesWire(
        _fdictWorkflowWithSteps([dictStep]), [], [], [],
    )
    assert dictStates[0]["s3"]["listRequirements"] == []
