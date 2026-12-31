"""Every test category of a step that must be tested is answered.

The researcher's ruling (2026-12-27): each test category of a step
that must be tested is answered by tests that pass or by a stated
reason it does not apply, and no answer fails. A step must answer when
it is not interactive, is not the AI Declaration, and declares at
least one output data file. Until this ruling the Level 1 gate read
only the stored verification word, an empty category was derived to
``unnecessary`` and counted green, and a category whose field was
missing was never asked about, so a computing step with no test at all
held Level 1.

Every expected value below is read off that ruling, never off the
code. The fixtures put an interactive step first, so the computing
step is ``A01`` at index 1 and its label and its index cannot stand in
for one another.
"""

import asyncio
import copy

import pytest

from tests.markerPollHarness import MarkerPollProject, S_CONTAINER_ID
from vaibify.gui import (
    fileStatusManager,
    testCategoryAnswers,
    workflowManager,
)
from vaibify.gui.routes import pipelineRoutes
from vaibify.reproducibility import (
    aiDeclarationStep,
    levelGates,
    stepPredicates,
)

S_REPO = "/repo"
S_REASON = "The outputs hold no numeric values to compare."
S_GENERATOR_REASON_WARNING = (
    "The reason this step has no %s tests is the test generator's, and "
    "nobody has checked it. If it is right, state it yourself from this "
    "category's menu. If it is wrong, add the tests.")
I_COMPUTING_STEP = 1


def _fdictInteractiveStep():
    """An interactive step that declares a data output and has no test."""
    return {
        "sName": "Pick Events", "sDirectory": "PickEvents",
        "bInteractive": True, "bNoInputData": True,
        "saOutputDataFiles": ["picked.json"], "saPlotFiles": [],
        "dictVerification": {"sUser": "passed"},
    }


def _fdictCategoryWithTests(sCategory):
    return {"saCommands": ["python3 -m pytest tests/test_%s.py" % sCategory],
            "sFilePath": "tests/test_%s.py" % sCategory}


def _fdictEmptyCategory():
    return {"saCommands": [], "sFilePath": ""}


def _fdictReasonedCategory():
    return {"saCommands": [], "sFilePath": "",
            "sNotApplicableReason": S_REASON}


def _fdictComputingStep(dictTests, dictVerification):
    """A step that declares a data output, signed off, with these tests."""
    return {
        "sName": "Fit Model", "sDirectory": "FitModel",
        "bNoInputData": True,
        "saDataCommands": ["python fit.py"],
        "saOutputDataFiles": ["fit.json"], "saPlotFiles": [],
        "saTestCommands": [
            sCommand for dictCategory in dictTests.values()
            for sCommand in dictCategory.get("saCommands", [])],
        "dictTests": dictTests,
        "dictVerification": dict({"sUser": "passed"}, **dictVerification),
    }


def _fdictStepWithIntegrityOnly(dictVerification=None):
    """Integrity is tested and passes; the other two have no answer."""
    return _fdictComputingStep(
        {"dictIntegrity": _fdictCategoryWithTests("integrity"),
         "dictQualitative": _fdictEmptyCategory(),
         "dictQuantitative": _fdictEmptyCategory()},
        dictVerification if dictVerification is not None else {
            "sUnitTest": "passed", "sIntegrity": "passed"})


def _fdictWorkflow(dictComputingStep):
    return {"sProjectRepoPath": S_REPO,
            "listSteps": [_fdictInteractiveStep(), dictComputingStep]}


def _flistBlockers(dictWorkflow):
    return levelGates.flistLevel1Blockers(dictWorkflow, {}, S_REPO)


def _fdictLevelOneCell(dictWorkflow, iStep):
    dictStates = levelGates.fdictComputeStepLevelStates(
        dictWorkflow, _flistBlockers(dictWorkflow), [], [])
    return dictStates[iStep]["s1"]


def _fdictRequirementRows(dictWorkflow, iStep):
    return {
        dictRow["sName"]: dictRow["bMet"]
        for dictRow in _fdictLevelOneCell(
            dictWorkflow, iStep)["listRequirements"]}


# ------------------------------------------------------- no answer fails


@pytest.mark.falsification
def testAnEmptyCategoryWithoutAReasonHoldsTheStepBelowLevelOne():
    """Two categories have neither tests nor a reason, so the step fails.

    Kills: answering not-applicable for an empty category that states
    no reason.
    """
    dictWorkflow = _fdictWorkflow(_fdictStepWithIntegrityOnly())
    listBlockers = _flistBlockers(dictWorkflow)
    assert len(listBlockers) == 1
    dictBlocker = listBlockers[0]
    assert dictBlocker["iStepIndex"] == I_COMPUTING_STEP
    assert dictBlocker["sStepLabel"] == "A01"
    assert dictBlocker["sCriterion"] == "test-category-unanswered"
    assert dictBlocker["listUnansweredCategories"] == [
        "qualitative", "quantitative"]
    assert dictBlocker["listOffendingFiles"] == []
    assert levelGates.fbAtLeastLevel1(dictWorkflow, S_REPO) is False
    assert _fdictLevelOneCell(
        dictWorkflow, I_COMPUTING_STEP)["sState"] != "attained"


def testTheUnansweredBlockerNamesEveryWayToAnswer():
    """The remedy can clear the state: tests, or the researcher's reason."""
    dictWorkflow = _fdictWorkflow(_fdictStepWithIntegrityOnly())
    sHint = _flistBlockers(dictWorkflow)[0]["sRemediationHint"]
    assert "qualitative, quantitative" in sHint
    assert "generate tests" in sHint
    assert "reason" in sHint
    assert "researcher" in sHint


@pytest.mark.falsification
def testAMissingVerificationFieldStillAsksForAnAnswer():
    """A category with no field in the verification is still a requirement.

    The stored verification holds no field for the two empty
    categories. Each is listed in the Level 1 cell and unmet, so the
    cell fails beside the blocker instead of reading attained above it.

    Kills: listing a category in the cell only when its field is
    present.
    """
    dictWorkflow = _fdictWorkflow(_fdictStepWithIntegrityOnly())
    dictVerification = dictWorkflow["listSteps"][I_COMPUTING_STEP][
        "dictVerification"]
    assert "sQualitative" not in dictVerification
    assert "sQuantitative" not in dictVerification
    dictRows = _fdictRequirementRows(dictWorkflow, I_COMPUTING_STEP)
    assert dictRows["sIntegrity"] is True
    assert dictRows["sQualitative"] is False
    assert dictRows["sQuantitative"] is False
    dictCell = _fdictLevelOneCell(dictWorkflow, I_COMPUTING_STEP)
    assert dictCell["sState"] == "partial"
    # The aggregate, three categories, sign-off, timing, input declaration.
    assert (dictCell["iSatisfied"], dictCell["iTotal"]) == (5, 7)


# ------------------------------------------------- a reason is an answer


@pytest.mark.falsification
def testAReasonedCategoryPassesAndAFigureOnlyStepAsksNothing():
    """A reason answers a category; a step with no data output owes none.

    Kills: asking a step that declares no output data file to answer.
    """
    dictAnswered = _fdictComputingStep(
        {"dictIntegrity": _fdictCategoryWithTests("integrity"),
         "dictQualitative": _fdictReasonedCategory(),
         "dictQuantitative": _fdictReasonedCategory()},
        {"sUnitTest": "passed", "sIntegrity": "passed"})
    dictFigureOnly = {
        "sName": "Draw Figure", "sDirectory": "DrawFigure",
        "bNoInputData": True, "saPlotCommands": ["python plot.py"],
        "saOutputDataFiles": [], "saPlotFiles": ["figure.pdf"],
        "dictVerification": {"sUser": "passed"},
    }
    dictWorkflow = _fdictWorkflow(dictAnswered)
    dictWorkflow["listSteps"].append(dictFigureOnly)
    assert _flistBlockers(dictWorkflow) == []
    assert levelGates.fbAtLeastLevel1(dictWorkflow, S_REPO) is True
    dictRows = _fdictRequirementRows(dictWorkflow, I_COMPUTING_STEP)
    assert dictRows["sQualitative"] is True
    assert dictRows["sQuantitative"] is True
    assert stepPredicates.fbStepMustAnswerTestCategories(
        dictFigureOnly) is False
    assert stepPredicates.flistUnansweredTestCategories(dictFigureOnly) == []


@pytest.mark.falsification
def testAnInteractiveStepNeedsNoAnswers():
    """A person gives an interactive step's outputs; its sign-off is the check.

    The interactive step declares a data output and has no test and no
    reason, and it holds Level 1.

    Kills: dropping the interactive exemption from the must-answer rule.
    """
    dictAnswered = _fdictComputingStep(
        {sKey: _fdictReasonedCategory() for sKey in (
            "dictIntegrity", "dictQualitative", "dictQuantitative")}, {})
    dictWorkflow = _fdictWorkflow(dictAnswered)
    dictInteractive = dictWorkflow["listSteps"][0]
    assert dictInteractive["saOutputDataFiles"]
    assert stepPredicates.fbStepMustAnswerTestCategories(
        dictInteractive) is False
    assert _flistBlockers(dictWorkflow) == []
    assert _fdictLevelOneCell(dictWorkflow, 0)["sState"] == "attained"


def testTheDeclarationKindIsTheDeclarationModulesOwn():
    """The literal the leaf module compares is the declaration's constant."""
    assert (stepPredicates.S_AI_DECLARATION_STEP_KIND
            == aiDeclarationStep.S_AI_DECLARATION_STEP_KIND)
    dictDeclaration = {
        "sStepKind": aiDeclarationStep.S_AI_DECLARATION_STEP_KIND,
        "bInteractive": False, "saOutputDataFiles": ["declaration.json"]}
    assert stepPredicates.fbStepMustAnswerTestCategories(
        dictDeclaration) is False


# --------------------------------------- the stored word is never trusted


@pytest.mark.falsification
def testTheStoredUnnecessaryWordIsNeverTrusted():
    """``unnecessary`` in the state file answers nothing by itself.

    Beside a category that has tests it is not a pass: the tests have
    not run. Beside an empty category with no reason it is not an
    answer. The same word beside a stated reason stands.

    Kills: counting the stored word as a pass for a category that has
    tests.
    """
    dictTested = _fdictComputingStep(
        {sKey: _fdictCategoryWithTests(sKey[4:].lower()) for sKey in (
            "dictIntegrity", "dictQualitative", "dictQuantitative")},
        {"sUnitTest": "passed", "sIntegrity": "passed",
         "sQualitative": "unnecessary", "sQuantitative": "passed"})
    assert stepPredicates.fbStepTestsPassing(dictTested) is False
    dictBlocker = _flistBlockers(_fdictWorkflow(dictTested))[0]
    assert dictBlocker["sCriterion"] == "axis-not-green"
    assert dictBlocker["sSubState"] == "untested"
    assert "qualitative" in dictBlocker["sRemediationHint"]

    dictUnanswered = _fdictStepWithIntegrityOnly({
        "sUnitTest": "passed", "sIntegrity": "passed",
        "sQualitative": "unnecessary", "sQuantitative": "unnecessary"})
    assert stepPredicates.fbStepTestsPassing(dictUnanswered) is False
    assert _flistBlockers(_fdictWorkflow(dictUnanswered))[0][
        "sCriterion"] == "test-category-unanswered"

    dictReasoned = copy.deepcopy(dictUnanswered)
    for sKey in ("dictQualitative", "dictQuantitative"):
        dictReasoned["dictTests"][sKey] = _fdictReasonedCategory()
    assert stepPredicates.fbStepTestsPassing(dictReasoned) is True


@pytest.mark.falsification
def testACommandOutsideTheCategoriesIsATestThatMustRun():
    """A test command outside the categories is never "nothing to run".

    The step's one test command sits in ``saTestCommands`` alone and
    has not run. Its aggregate stays untested through the derivation,
    and the stored word ``unnecessary`` beside it is withdrawn.

    Kills: counting only the categories' commands as the step's tests.
    """
    dictStep = _fdictComputingStep(
        {sKey: _fdictReasonedCategory() for sKey in (
            "dictIntegrity", "dictQualitative", "dictQuantitative")},
        {"sUnitTest": "untested"})
    dictStep["saTestCommands"] = ["pytest tests/test_by_hand.py"]
    dictWorkflow = _fdictWorkflow(dictStep)
    workflowManager.fbDeriveUnnecessaryVerification(dictWorkflow)
    assert dictStep["dictVerification"]["sUnitTest"] == "untested"
    dictStep["dictVerification"]["sUnitTest"] = "unnecessary"
    assert workflowManager.fbDeriveUnnecessaryVerification(
        dictWorkflow) is True
    assert dictStep["dictVerification"]["sUnitTest"] == "untested"
    assert _flistBlockers(dictWorkflow)[0]["sCriterion"] == "axis-not-green"


@pytest.mark.falsification
def testTheDerivationWithdrawsAnUnreasonedUnnecessary():
    """The stored word follows the answer, in both directions.

    An empty category with no reason returns from ``unnecessary`` to
    ``untested`` and is never written back; one with a stated reason,
    and one on a step that need not answer, becomes ``unnecessary``.

    Kills: deriving ``unnecessary`` for every category that has no
    commands.
    """
    dictStep = _fdictComputingStep(
        {"dictIntegrity": _fdictCategoryWithTests("integrity"),
         "dictQualitative": _fdictEmptyCategory(),
         "dictQuantitative": _fdictReasonedCategory()},
        {"sUnitTest": "passed", "sIntegrity": "passed",
         "sQualitative": "unnecessary", "sQuantitative": "untested"})
    dictWorkflow = _fdictWorkflow(dictStep)
    dictWorkflow["listSteps"][0]["dictVerification"].update(
        {"sIntegrity": "untested"})
    assert workflowManager.fbDeriveUnnecessaryVerification(
        dictWorkflow) is True
    dictVerification = dictStep["dictVerification"]
    assert dictVerification["sQualitative"] == "untested"
    assert dictVerification["sQuantitative"] == "unnecessary"
    assert dictVerification["sIntegrity"] == "passed"
    assert dictWorkflow["listSteps"][0]["dictVerification"][
        "sIntegrity"] == "unnecessary"
    assert workflowManager.fbDeriveUnnecessaryVerification(
        dictWorkflow) is False


# ------------------------------------------------- what the page is told


def _fdictAnswersOf(dictStep):
    return testCategoryAnswers.fdictDescribeStepAnswers(dictStep)


@pytest.mark.falsification
def testTheUnitTestsVerdictFollowsTheGatesOrder():
    """Failed, then untested, then unanswered, then passed.

    The gate ranks a failing or unrun test above a category with no
    answer, and the badge names the same thing as the step's blocker.

    Kills: reporting passed for a step that has an unanswered category.
    """
    dictStep = _fdictStepWithIntegrityOnly()
    assert _fdictAnswersOf(dictStep)["sTestVerdict"] == "unanswered"
    dictStep["dictVerification"]["sIntegrity"] = "untested"
    dictStep["dictVerification"]["sUnitTest"] = "untested"
    assert _fdictAnswersOf(dictStep)["sTestVerdict"] == "untested"
    dictStep["dictVerification"]["sIntegrity"] = "failed"
    dictStep["dictVerification"]["sUnitTest"] = "failed"
    assert _fdictAnswersOf(dictStep)["sTestVerdict"] == "failed"
    dictAnswered = _fdictComputingStep(
        {"dictIntegrity": _fdictCategoryWithTests("integrity"),
         "dictQualitative": _fdictReasonedCategory(),
         "dictQuantitative": _fdictReasonedCategory()},
        {"sUnitTest": "passed", "sIntegrity": "passed"})
    assert _fdictAnswersOf(dictAnswered)["sTestVerdict"] == "passed"


def testAStepWithNoTestsReadsNotApplicableOrNotRequired():
    """With no test to run the verdict says why none is owed."""
    dictReasoned = _fdictComputingStep(
        {sKey: _fdictReasonedCategory() for sKey in (
            "dictIntegrity", "dictQualitative", "dictQuantitative")}, {})
    assert _fdictAnswersOf(dictReasoned)["sTestVerdict"] == "not-applicable"
    assert _fdictAnswersOf(
        _fdictInteractiveStep())["sTestVerdict"] == "not-required"


def testEachCategoryCarriesItsAnswerItsReasonAndWhoGaveIt():
    """The reason and its author travel; a legacy reason is the generator's."""
    dictStep = _fdictComputingStep(
        {"dictIntegrity": _fdictCategoryWithTests("integrity"),
         "dictQualitative": _fdictReasonedCategory(),
         "dictQuantitative": dict(
             _fdictReasonedCategory(), sNotApplicableBy="researcher")},
        {"sUnitTest": "passed", "sIntegrity": "passed"})
    dictCategories = _fdictAnswersOf(dictStep)["dictCategories"]
    assert dictCategories["integrity"] == {
        "sAnswer": "tested", "sReason": "", "sReasonBy": "", "sNote": "",
        "sWarning": ""}
    assert dictCategories["qualitative"] == {
        "sAnswer": "not-applicable", "sReason": S_REASON,
        "sReasonBy": "generator", "sNote": "",
        "sWarning": S_GENERATOR_REASON_WARNING % "qualitative"}
    assert dictCategories["quantitative"]["sReasonBy"] == "researcher"
    dictUnanswered = _fdictAnswersOf(
        _fdictStepWithIntegrityOnly())["dictCategories"]["qualitative"]
    assert dictUnanswered["sAnswer"] == "unanswered"
    assert dictUnanswered["sNote"] == "No tests and no stated reason."
    dictGiven = _fdictAnswersOf(
        _fdictInteractiveStep())["dictCategories"]["integrity"]
    assert dictGiven["sAnswer"] == "not-required"
    assert "given by a person" in dictGiven["sNote"]


@pytest.mark.falsification
def testAReasonOnlyTheGeneratorStatedIsWarnedAboutAndStillAnswers():
    """The generator's reason answers its category, and the hub says nobody checked it.

    The researcher's ruling (2026-12-28): a category answered only by
    the test generator's reason is flagged where the step is opened,
    and the step keeps Level 1. A reason recorded before authorship
    was kept reads as the generator's, so it is flagged too.

    Kills: the hub putting no warning on a reason only the generator stated.
    """
    dictStep = _fdictComputingStep(
        {"dictIntegrity": _fdictCategoryWithTests("integrity"),
         "dictQualitative": dict(
             _fdictReasonedCategory(), sNotApplicableBy="generator"),
         "dictQuantitative": _fdictReasonedCategory()},
        {"sUnitTest": "passed", "sIntegrity": "passed"})
    dictAnswers = _fdictAnswersOf(dictStep)
    assert dictAnswers["sTestVerdict"] == "passed"
    for sCategory in ("qualitative", "quantitative"):
        dictCategory = dictAnswers["dictCategories"][sCategory]
        assert dictCategory["sAnswer"] == "not-applicable"
        assert dictCategory["sWarning"] == (
            S_GENERATOR_REASON_WARNING % sCategory)
    dictWorkflow = _fdictWorkflow(dictStep)
    assert _flistBlockers(dictWorkflow) == []
    assert levelGates.fbAtLeastLevel1(dictWorkflow, S_REPO) is True


@pytest.mark.falsification
def testOnlyAReasonTheGeneratorStatedIsWarnedAbout():
    """The researcher's own reason is their statement, and nothing else has a reason.

    Kills: warning about a reason the researcher stated themselves.
    """
    dictStep = _fdictComputingStep(
        {"dictIntegrity": _fdictCategoryWithTests("integrity"),
         "dictQualitative": dict(
             _fdictReasonedCategory(), sNotApplicableBy="researcher"),
         "dictQuantitative": _fdictEmptyCategory()},
        {"sUnitTest": "passed", "sIntegrity": "passed"})
    dictCategories = _fdictAnswersOf(dictStep)["dictCategories"]
    assert dictCategories["qualitative"]["sReasonBy"] == "researcher"
    assert [dictCategories[sCategory]["sWarning"] for sCategory in (
        "integrity", "qualitative", "quantitative")] == ["", "", ""]
    dictGiven = _fdictAnswersOf(_fdictInteractiveStep())["dictCategories"]
    assert dictGiven["integrity"]["sWarning"] == ""


def testEveryStepIsDescribedByItsIndex():
    """The wire map is keyed by the step's index, as the other maps are."""
    dictWorkflow = _fdictWorkflow(_fdictStepWithIntegrityOnly())
    dictAnswers = testCategoryAnswers.fdictDescribeAnswersByStep(dictWorkflow)
    assert sorted(dictAnswers) == ["0", "1"]
    assert dictAnswers["0"]["sTestVerdict"] == "not-required"
    assert dictAnswers["1"]["sTestVerdict"] == "unanswered"


@pytest.mark.falsification
def testEveryPollShipsEachStepsTestAnswers():
    """The real poll carries the verdict and the answers the page draws.

    Step B (index 1) keeps its three tested categories; step C (index
    2) has its quantitative tests taken away and no reason given, so
    the poll reports it unanswered and names the category.

    Kills: the poll no longer shipping the test answers.
    """
    project = MarkerPollProject()
    dictStepC = project.dictWorkflow["listSteps"][2]
    listTakenAway = dictStepC["dictTests"]["dictQuantitative"]["saCommands"]
    dictStepC["dictTests"]["dictQuantitative"] = _fdictEmptyCategory()
    dictStepC["saTestCommands"] = [
        sCommand for sCommand in dictStepC["saTestCommands"]
        if sCommand not in listTakenAway]
    dictAnswer = asyncio.run(pipelineRoutes._fdictFetchOutputStatus(
        project.dictCtx, S_CONTAINER_ID, project.dictWorkflow,
        fileStatusManager._fdictBuildFileStatusVars(project.dictWorkflow)))
    dictAnswers = dictAnswer["dictTestAnswersByStep"]
    assert sorted(dictAnswers) == ["0", "1", "2"]
    assert dictAnswers["1"]["sTestVerdict"] == "passed"
    assert dictAnswers["2"]["sTestVerdict"] == "unanswered"
    assert dictAnswers["2"]["dictCategories"]["quantitative"] == {
        "sAnswer": "unanswered", "sReason": "", "sReasonBy": "",
        "sNote": "No tests and no stated reason.", "sWarning": ""}
    assert dictAnswers["2"]["dictCategories"]["integrity"][
        "sAnswer"] == "tested"


# ------------------------------- only a test is a test, only a reason a reason


def _fdictStepWithQualitative(dictQualitative):
    """Integrity and quantitative pass; qualitative is as given."""
    return _fdictComputingStep(
        {"dictIntegrity": _fdictCategoryWithTests("integrity"),
         "dictQualitative": dictQualitative,
         "dictQuantitative": _fdictCategoryWithTests("quantitative")},
        {"sUnitTest": "passed", "sIntegrity": "passed",
         "sQualitative": "passed", "sQuantitative": "passed"})


def _fnAssertQualitativeIsUnanswered(dictStep):
    dictWorkflow = _fdictWorkflow(dictStep)
    assert stepPredicates.fsTestCategoryAnswer(
        dictStep, "dictQualitative") == stepPredicates.S_ANSWER_UNANSWERED
    listBlockers = _flistBlockers(dictWorkflow)
    assert [dictBlocker["sCriterion"] for dictBlocker in listBlockers] == [
        "test-category-unanswered"]
    assert listBlockers[0]["listUnansweredCategories"] == ["qualitative"]
    assert _fdictLevelOneCell(
        dictWorkflow, I_COMPUTING_STEP)["sState"] != "attained"
    assert testCategoryAnswers.fsStepTestVerdict(dictStep) == "unanswered"


@pytest.mark.falsification
@pytest.mark.parametrize("listCommands", [[""], ["   "], [None], [0], "x"])
def testACommandThatIsNotACommandIsNotATest(listCommands):
    """A blank or non-string command beside a stale pass answers nothing.

    The field still reads ``passed`` from an earlier test. A category
    holding ``[""]`` once read as tested, and that stale word as its
    result.

    Kills: counting any truthy ``saCommands`` as tests.
    """
    _fnAssertQualitativeIsUnanswered(_fdictStepWithQualitative(
        {"saCommands": listCommands, "sFilePath": ""}))


@pytest.mark.falsification
@pytest.mark.parametrize("reasonValue", [" ", "\t", True, 1, ["x"]])
def testAReasonThatIsNotASentenceIsNotAReason(reasonValue):
    """A blank or non-string reason is not a statement anyone made.

    Kills: counting any truthy ``sNotApplicableReason`` as a reason.
    """
    _fnAssertQualitativeIsUnanswered(_fdictStepWithQualitative(
        {"saCommands": [], "sFilePath": "",
         "sNotApplicableReason": reasonValue}))


@pytest.mark.falsification
def testAStepWithACommandAndNoRecordFailsItsCellWithItsBlocker():
    """The cell lists the aggregate whenever the step has a test command.

    Three stated reasons, one test command added by hand and never
    run, and a verification with no ``sUnitTest`` field. The blocker
    list demands a recorded pass of that command; the cell skipped the
    missing field and read attained above it.

    Kills: listing the aggregate in the cell only when its field is
    present.
    """
    dictStep = _fdictComputingStep(
        {"dictIntegrity": _fdictReasonedCategory(),
         "dictQualitative": _fdictReasonedCategory(),
         "dictQuantitative": _fdictReasonedCategory()}, {})
    dictStep["saTestCommands"] = ["pytest tests/test_by_hand.py"]
    assert "sUnitTest" not in dictStep["dictVerification"]
    dictWorkflow = _fdictWorkflow(dictStep)
    assert [dictBlocker["sCriterion"]
            for dictBlocker in _flistBlockers(dictWorkflow)] == [
        "axis-not-green"]
    dictCell = _fdictLevelOneCell(dictWorkflow, I_COMPUTING_STEP)
    assert dictCell["sState"] == "partial"
    assert _fdictRequirementRows(
        dictWorkflow, I_COMPUTING_STEP)["sUnitTest"] is False
    assert testCategoryAnswers.fsStepTestVerdict(dictStep) == "untested"


@pytest.mark.falsification
def testAStaleFailedWordOnAnUnansweredCategoryIsNotAFailedTest():
    """The badge and the blocker name the same thing: no test exists.

    Qualitative has neither tests nor a reason, and its field still
    holds ``failed`` from a test that is gone. The gate says
    unanswered; the badge once read the stale word and said failed.

    Kills: reading the field of a category that has no answer.
    """
    dictStep = _fdictStepWithQualitative(_fdictEmptyCategory())
    dictStep["dictVerification"]["sQualitative"] = "failed"
    dictWorkflow = _fdictWorkflow(dictStep)
    assert [dictBlocker["sCriterion"]
            for dictBlocker in _flistBlockers(dictWorkflow)] == [
        "test-category-unanswered"]
    assert testCategoryAnswers.fsStepTestVerdict(dictStep) == "unanswered"


@pytest.mark.falsification
@pytest.mark.parametrize("malformedCategory", ["x", None, 3, ["x"]])
def testACategoryThatIsNotADeclarationReadsAsDeclaringNothing(
    malformedCategory,
):
    """A malformed category is unanswered, and no reader raises on it.

    Every poll describes every step, so one step whose category was a
    string raised on each of them.

    Kills: handing a reader a category that is not a dictionary.
    """
    dictStep = _fdictStepWithQualitative(_fdictEmptyCategory())
    dictStep["dictTests"]["dictQualitative"] = malformedCategory
    _fnAssertQualitativeIsUnanswered(dictStep)
    dictAnswers = testCategoryAnswers.fdictDescribeStepAnswers(dictStep)
    assert dictAnswers["dictCategories"]["qualitative"]["sAnswer"] == (
        "unanswered")
    assert workflowManager.fdictResolveTestCommandGroups(dictStep).keys() == {
        "dictIntegrity", "dictQuantitative"}


def testTestDeclarationsThatAreNotADictionaryDeclareNothing():
    """``dictTests`` itself malformed: three unanswered, nothing raised."""
    dictStep = _fdictComputingStep({}, {})
    dictStep["dictTests"] = "x"
    assert stepPredicates.flistUnansweredTestCategories(dictStep) == [
        "integrity", "qualitative", "quantitative"]
    assert testCategoryAnswers.fdictDescribeStepAnswers(
        dictStep)["sTestVerdict"] == "unanswered"
    assert _flistBlockers(_fdictWorkflow(dictStep))[0]["sCriterion"] == (
        "test-category-unanswered")


@pytest.mark.falsification
def testAGenerationStoresNoReasonOnAStepThatOwesNoAnswer():
    """The generator's reason is kept only where a category must answer.

    A step with no declared output data file owes no answer, and the
    generator's sentence about it ("declares no output data files") was
    stored all the same. Declaring outputs afterwards left three
    reasons standing where the step then owed three answers.

    Kills: storing the generator's reason on a step that need not
    answer.
    """
    dictGenerated = {"saCommands": [], "sFilePath": "",
                     "sNotApplicableReason": S_REASON,
                     "sNotApplicableBy": "generator"}
    dictNoOutputs = _fdictComputingStep({}, {})
    dictNoOutputs["saOutputDataFiles"] = []
    assert testCategoryAnswers.fdictSelectGeneratedCategoryToStore(
        dictNoOutputs, dictGenerated) == {"saCommands": [], "sFilePath": ""}
    dictWithOutputs = _fdictComputingStep({}, {})
    assert testCategoryAnswers.fdictSelectGeneratedCategoryToStore(
        dictWithOutputs, dictGenerated) is dictGenerated
    dictTests = _fdictCategoryWithTests("integrity")
    assert testCategoryAnswers.fdictSelectGeneratedCategoryToStore(
        dictNoOutputs, dictTests) is dictTests
