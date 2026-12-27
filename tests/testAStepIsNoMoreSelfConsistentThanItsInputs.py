"""A step below one that does not hold Level 1 does not hold it either.

Researcher-reported: a step whose upstream step was failing showed its
Dependencies row as failed and its Level 1 cell as attained. The row
read the upstream step's Level 1 cell; the gate never asked the
question at all. A step uses its upstream steps' outputs, so it is no
more self-consistent than they are (ruling, 2026-12-24).

The claims, over a three-step chain make-data -> fit-model -> plot:

* a failing upstream step gives a clean step below it the
  ``upstream-below-level-one`` blocker, naming the upstream step, and
  its cell fails the ``upstream-at-level-one`` requirement;
* the failure reaches the bottom of the chain, two steps down;
* the Dependencies row and the cell read one function, so the row reads
  failed exactly when the cell's requirement fails;
* an upstream step that cannot be checked makes the step below unknown,
  never failed and never passed;
* a step with its own blocker keeps it and still lists the requirement;
* when every upstream step holds Level 1 nothing is added.

Step ids, labels and indices are kept distinct, because the defect
class this repository fears is a map keyed by one and read by another.
"""

import pytest

from vaibify.gui import dependencyEdges
from vaibify.reproducibility import levelGates
from vaibify.reproducibility.repoFiles import HostRepoFiles
from tests.stepTestFixtures import fnDeclareTestsInEveryCategory


S_BELOW = levelGates.S_UPSTREAM_BELOW_LEVEL_ONE_CRITERION
S_UNKNOWN = levelGates.S_UPSTREAM_LEVEL_ONE_UNKNOWN_CRITERION
S_REQUIREMENT = levelGates.S_UPSTREAM_REQUIREMENT


def _fdictPassedVerification():
    return {"sUnitTest": "passed", "sIntegrity": "passed",
            "sQualitative": "passed", "sQuantitative": "passed",
            "sUser": "passed", "sLastUserUpdate": "2026-12-24T00:00:00Z"}


def _fdictFailedVerification():
    dictVerify = _fdictPassedVerification()
    dictVerify["sUnitTest"] = "failed"
    dictVerify["sQuantitative"] = "failed"
    return dictVerify


def _fdictStep(sStepId, sLabel, sDirectory, sOutput, sCommand):
    dictStep = {"sStepId": sStepId, "sName": sDirectory, "sLabel": sLabel,
                "sDirectory": sDirectory, "bNoInputData": True,
                "saOutputDataFiles": [sOutput], "saPlotFiles": [],
                "saDataCommands": [sCommand],
                "dictVerification": _fdictPassedVerification()}
    fnDeclareTestsInEveryCategory(dictStep)
    return dictStep


def _fdictChain(sRepo):
    """make-data (A01) -> fit-model (A02) -> plot (A03)."""
    return {"sProjectRepoPath": sRepo, "listSteps": [
        _fdictStep("make-data", "A01", "MakeData", "samples.csv",
                   "python make.py"),
        _fdictStep("fit-model", "A02", "FitModel", "fit.json",
                   "python fit.py {step:make-data.samples}"),
        _fdictStep("plot", "A03", "PlotResults", "figure.json",
                   "python plot.py {step:fit-model.fit}"),
    ]}


@pytest.fixture
def sRepo(tmp_path):
    pathRepo = tmp_path / "repo"
    pathRepo.mkdir()
    return str(pathRepo)


def _flistBlockers(dictWorkflow, sRepo, dictUnchecked=None):
    return levelGates.flistLevel1Blockers(
        dictWorkflow, {}, HostRepoFiles(sRepo),
        dictUnknownFreshnessByStep=dictUnchecked)


def _fdictBlockerOf(listBlockers, iStep):
    return next((dictEntry for dictEntry in listBlockers
                 if dictEntry["iStepIndex"] == iStep), None)


def _fdictCells(dictWorkflow, listBlockers, dictUnchecked=None):
    return levelGates.fdictComputeStepLevelStates(
        dictWorkflow, listBlockers, [], [],
        dictUnknownFreshnessByStep=dictUnchecked)


def _fdictRequirementsOf(dictCells, iStep):
    return {dictReq["sName"]: dictReq["bMet"]
            for dictReq in dictCells[iStep]["s1"]["listRequirements"]}


@pytest.mark.falsification
def testACleanStepBelowAFailingStepDoesNotHoldLevelOne(sRepo):
    """Kills: never giving a step its upstream steps' Level 1 verdict."""
    dictWorkflow = _fdictChain(sRepo)
    dictWorkflow["listSteps"][0]["dictVerification"] = (
        _fdictFailedVerification())
    listBlockers = _flistBlockers(dictWorkflow, sRepo)
    dictBlocker = _fdictBlockerOf(listBlockers, 1)
    assert dictBlocker is not None, "fit-model must not be left unblocked"
    assert dictBlocker["sCriterion"] == S_BELOW
    assert dictBlocker["listOffendingUpstreamSteps"] == [0]
    assert dictBlocker["sRemediationHint"].startswith(
        "A01 does not hold Level 1")
    dictCells = _fdictCells(dictWorkflow, listBlockers)
    assert dictCells[1]["s1"]["sState"] != "attained"
    assert _fdictRequirementsOf(dictCells, 1)[S_REQUIREMENT] is False


def testTheFailureReachesTheBottomOfTheChain(sRepo):
    dictWorkflow = _fdictChain(sRepo)
    dictWorkflow["listSteps"][0]["dictVerification"] = (
        _fdictFailedVerification())
    listBlockers = _flistBlockers(dictWorkflow, sRepo)
    dictBlocker = _fdictBlockerOf(listBlockers, 2)
    assert dictBlocker["sCriterion"] == S_BELOW
    assert dictBlocker["listOffendingUpstreamSteps"] == [1], (
        "plot is held back by the step it uses, fit-model")
    assert _fdictCells(dictWorkflow, listBlockers)[2]["s1"]["sState"] != (
        "attained")


@pytest.mark.falsification
def testTheDependenciesRowFailsExactlyWhenTheCellsRequirementFails(sRepo):
    """Kills: the row and the gate reading an upstream cell differently."""
    dictWorkflow = _fdictChain(sRepo)
    dictWorkflow["listSteps"][0]["dictVerification"] = (
        _fdictFailedVerification())
    listBlockers = _flistBlockers(dictWorkflow, sRepo)
    dictCells = _fdictCells(dictWorkflow, listBlockers)
    dictWire = {str(iStep): dictCell for iStep, dictCell in dictCells.items()}
    dictEdges = dependencyEdges.fdictDescribeEdgesByStep(
        dictWorkflow, {}, None, dictWire)
    for iStep in (1, 2):
        sRow = dictEdges[str(iStep)][0]["sUpstreamStatus"]
        bMet = _fdictRequirementsOf(dictCells, iStep).get(S_REQUIREMENT, True)
        assert (sRow == "failed") == (bMet is False), (iStep, sRow, bMet)


def testAnUncheckedUpstreamStepIsNotAttainedAndTheRowAgrees(sRepo):
    """An upstream pass the poll could not check is not Level 1 held.

    Its cell reads partial (some requirements met, the test axes
    unknown), which is not attained, so the step below fails the
    requirement and the row beside it reads failed: the two agree.
    """
    dictWorkflow = _fdictChain(sRepo)
    dictUnchecked = {0: ["MakeData/samples.csv"]}
    listBlockers = _flistBlockers(dictWorkflow, sRepo, dictUnchecked)
    assert _fdictBlockerOf(listBlockers, 0)["sCriterion"] == (
        "test-freshness-unchecked")
    dictCells = _fdictCells(dictWorkflow, listBlockers, dictUnchecked)
    assert dictCells[0]["s1"]["sState"] == "partial"
    assert _fdictBlockerOf(listBlockers, 1)["sCriterion"] == S_BELOW
    assert _fdictRequirementsOf(dictCells, 1)[S_REQUIREMENT] is False


def testAnUpstreamCellThatSaysNothingMakesTheRequirementUnknown():
    """Unknown upstream standings give the unknown criterion, never failed."""
    assert levelGates._fsUpstreamCriterionFor(["unknown"]) == S_UNKNOWN
    assert levelGates._fsUpstreamCriterionFor(
        ["unknown", "failed"]) == S_BELOW
    assert levelGates._fsUpstreamCriterionFor([]) == ""
    listRequirements = levelGates._flistStepLevel1Requirements(
        _fdictStep("plot", "A03", "PlotResults", "figure.json", "python p.py"),
        {S_UNKNOWN})
    assert (S_REQUIREMENT, None) in listRequirements


def testAStepWithItsOwnBlockerKeepsItAndListsTheRequirement(sRepo):
    dictWorkflow = _fdictChain(sRepo)
    dictWorkflow["listSteps"][0]["dictVerification"] = (
        _fdictFailedVerification())
    dictWorkflow["listSteps"][1]["dictVerification"]["sUser"] = "untested"
    dictWorkflow["listSteps"][1]["dictVerification"].pop("sLastUserUpdate")
    listBlockers = _flistBlockers(dictWorkflow, sRepo)
    dictBlocker = _fdictBlockerOf(listBlockers, 1)
    assert dictBlocker["sCriterion"] == "user-not-approved"
    assert dictBlocker["sUpstreamLevelOneCriterion"] == S_BELOW
    assert dictBlocker["listUpstreamBelowLevelOne"] == [0]
    dictRequirements = _fdictRequirementsOf(
        _fdictCells(dictWorkflow, listBlockers), 1)
    assert dictRequirements[S_REQUIREMENT] is False
    assert dictRequirements["user-attestation"] is False


def testNothingIsAddedWhenEveryUpstreamStepHoldsLevelOne(sRepo):
    dictWorkflow = _fdictChain(sRepo)
    listBlockers = _flistBlockers(dictWorkflow, sRepo)
    assert listBlockers == []
    dictCells = _fdictCells(dictWorkflow, listBlockers)
    for iStep in range(3):
        assert dictCells[iStep]["s1"]["sState"] == "attained"
        assert S_REQUIREMENT not in _fdictRequirementsOf(dictCells, iStep)
    assert levelGates.fbAtLeastLevel1(dictWorkflow, HostRepoFiles(sRepo))


def testAnUpstreamStepLevelOneDoesNotApplyToHoldsNothingBack():
    assert levelGates.fsLevelOneStanding("not-applicable") == "passed"
    assert levelGates.fsLevelOneStanding("attained") == "passed"
    assert levelGates.fsLevelOneStanding("unknown") == "unknown"
    assert levelGates.fsLevelOneStanding("partial") == "failed"
