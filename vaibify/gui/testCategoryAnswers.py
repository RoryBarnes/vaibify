"""What the dashboard is told about each step's test categories.

Every test category of a step that must be tested is ANSWERED: by
tests that pass, or by a stated reason it does not apply. The rule is
``stepPredicates.fsTestCategoryAnswer`` and the Level 1 gate reads it.
This module is its wire form: every poll ships, for each step,

* ``sTestVerdict`` -- the step's Unit Tests verdict, folded the way the
  gate ranks its blockers: ``failed`` when a test failed, ``untested``
  when a declared test has no recorded pass, ``unanswered`` when a
  category has neither tests nor a reason, ``passed`` when every
  declared test passed and every category is answered,
  ``not-applicable`` when every category carries a reason and the step
  has no test, and ``not-required`` for a step that need not answer and
  has none;
* ``dictCategories`` -- for each category, its answer, the stated
  reason and who gave it, and the hub's sentence for a category that
  has no reason to show. A category with no answer also carries the
  test command the hub offers to move into it (``sMovableCommand``,
  ``sMovableFile``), when one of the step's commands outside the
  categories runs a file named for that category. A category that
  only the test generator's reason answers carries ``sWarning``: the
  reason counts and holds nothing back, but nobody has checked it.

The page draws these and computes none of them. It once judged the
step's tests by a rule of its own, which read only the three
categories, so a step whose one test ran outside them was drawn
untested beside a Level 1 the hub had granted.
"""

from vaibify.reproducibility import stepPredicates

from .pipelineUtils import fbStepIsInteractive


__all__ = [
    "S_ANSWERS_WIRE_KEY",
    "S_GENERATOR_REASON_WARNING",
    "S_NO_DATA_OUTPUTS_SENTENCE",
    "S_REASON_BY_GENERATOR",
    "S_REASON_BY_RESEARCHER",
    "S_VERDICT_FAILED",
    "S_VERDICT_NOT_APPLICABLE",
    "S_VERDICT_NOT_REQUIRED",
    "S_VERDICT_PASSED",
    "S_VERDICT_UNANSWERED",
    "S_VERDICT_UNTESTED",
    "T_REASON_KEYS",
    "fbResearcherReasonStands",
    "fdictBuildEmptyCategory",
    "fdictBuildReasonedCategory",
    "fdictCarryResearcherReasons",
    "fdictCarryStatedReasons",
    "fdictDescribeAnswersByStep",
    "fdictDescribeStepAnswers",
    "fdictSelectGeneratedCategoryToStore",
    "fsStepTestVerdict",
]

S_ANSWERS_WIRE_KEY = "dictTestAnswersByStep"

S_VERDICT_FAILED = "failed"
S_VERDICT_UNTESTED = "untested"
S_VERDICT_UNANSWERED = "unanswered"
S_VERDICT_PASSED = "passed"
S_VERDICT_NOT_APPLICABLE = "not-applicable"
S_VERDICT_NOT_REQUIRED = "not-required"

S_REASON_BY_GENERATOR = "generator"
S_REASON_BY_RESEARCHER = "researcher"

# What a stated reason is made of. Only the test generator and the
# researcher's own route write these; ``fdictCarryStatedReasons`` holds
# that line for every other writer of ``dictTests``.
T_REASON_KEYS = (
    "sNotApplicableReason", "sNotApplicableBy", "sNotApplicableRecordedUtc",
)

# The test generator's own sentence for a step with nothing to examine.
S_NO_DATA_OUTPUTS_SENTENCE = (
    "This step declares no output data files to check.")
S_INTERACTIVE_STEP_SENTENCE = (
    "This step's outputs are given by a person, and its sign-off is "
    "the check.")
S_UNANSWERED_SENTENCE = "No tests and no stated reason."
# A warning, not a verdict: the generator's reason answers the
# category and holds nothing back, but nobody has checked it.
S_GENERATOR_REASON_WARNING = (
    "The reason this step has no {sCategory} tests is the test "
    "generator's, and nobody has checked it. If it is right, state it "
    "yourself from this category's menu. If it is wrong, add the tests.")

_T_FAILED_VERIF_VALUES = ("failed", "error")


def _fbAnyTestFailed(dictStep):
    """Return True iff the aggregate or an answered category reads failed.

    A category with no answer has no test to fail: the gate names it
    unanswered whatever word its field still holds, and a badge that
    read that stale word said "failed" beside a blocker saying no test
    exists.
    """
    dictV = dictStep.get("dictVerification") or {}
    if not isinstance(dictV, dict):
        return False
    if dictV.get("sUnitTest") in _T_FAILED_VERIF_VALUES:
        return True
    return any(
        dictV.get(sAxisKey) in _T_FAILED_VERIF_VALUES
        for _sCategory, sTestsKey, sAxisKey
        in stepPredicates.T_TEST_CATEGORIES
        if stepPredicates.fsTestCategoryAnswer(dictStep, sTestsKey)
        != stepPredicates.S_ANSWER_UNANSWERED)


def fsStepTestVerdict(dictStep):
    """Return the step's Unit Tests verdict, in the gate's blocker order.

    A failed test, then a declared test with no recorded pass, then a
    category with no answer: the order ``levelGates`` ranks
    ``axis-not-green`` above ``test-category-unanswered``, so the badge
    and the step's blocker name the same thing.
    """
    if not isinstance(dictStep, dict):
        return S_VERDICT_UNTESTED
    if _fbAnyTestFailed(dictStep):
        return S_VERDICT_FAILED
    if not stepPredicates.fbStepTestResultsGreen(dictStep):
        return S_VERDICT_UNTESTED
    if stepPredicates.flistUnansweredTestCategories(dictStep):
        return S_VERDICT_UNANSWERED
    if stepPredicates.fbStepHasTestCommands(dictStep):
        return S_VERDICT_PASSED
    if stepPredicates.fbStepMustAnswerTestCategories(dictStep):
        return S_VERDICT_NOT_APPLICABLE
    return S_VERDICT_NOT_REQUIRED


def _fsNotRequiredSentence(dictStep):
    """Return why a step need not answer its test categories."""
    if fbStepIsInteractive(dictStep):
        return S_INTERACTIVE_STEP_SENTENCE
    return S_NO_DATA_OUTPUTS_SENTENCE


def _fdictDescribeCategory(dictStep, sTestsKey):
    """Return one category's answer, its reason, and the hub's sentence."""
    sAnswer = stepPredicates.fsTestCategoryAnswer(dictStep, sTestsKey)
    dictCategory = stepPredicates.fdictGetTestCategory(dictStep, sTestsKey)
    sReason = ""
    if sAnswer == stepPredicates.S_ANSWER_NOT_APPLICABLE:
        sReason = stepPredicates.fsExtractStatedReason(dictCategory)
    sNote = ""
    if sAnswer == stepPredicates.S_ANSWER_UNANSWERED:
        sNote = S_UNANSWERED_SENTENCE
    elif sAnswer == stepPredicates.S_ANSWER_NOT_REQUIRED:
        sNote = _fsNotRequiredSentence(dictStep)
    sReasonBy = _fsReasonAuthor(dictCategory) if sReason else ""
    dictAnswer = {
        "sAnswer": sAnswer,
        "sReason": sReason,
        "sReasonBy": sReasonBy,
        "sNote": sNote,
        "sWarning": _fsGeneratorReasonWarning(sTestsKey, sReasonBy),
    }
    if sAnswer == stepPredicates.S_ANSWER_UNANSWERED:
        dictAnswer.update(_fdictMovableCommand(dictStep, sTestsKey))
    return dictAnswer


def _fsGeneratorReasonWarning(sTestsKey, sReasonBy):
    """Return the warning for a category only the generator's reason answers.

    The researcher's own reason is a statement they made, so it carries
    none; a category with tests, with no answer, or on a step that
    need not answer has no stated reason to warn about.
    """
    if sReasonBy != S_REASON_BY_GENERATOR:
        return ""
    return S_GENERATOR_REASON_WARNING.format(
        sCategory=sTestsKey[len("dict"):].lower())


def _fsReasonAuthor(dictCategory):
    """Return who stated a category's reason, from the closed pair.

    A reason recorded before authorship was kept is the test
    generator's: nothing else was known to write one. Any other value
    reads the same way, so only the researcher's own route can make a
    reason read as theirs.
    """
    if dictCategory.get("sNotApplicableBy") == S_REASON_BY_RESEARCHER:
        return S_REASON_BY_RESEARCHER
    return S_REASON_BY_GENERATOR


def _fdictMovableCommand(dictStep, sTestsKey):
    """Return the test command the hub offers to move into a category, or {}.

    Read lazily: the command reader imports the workflow manager, which
    imports this module.
    """
    from . import testCommandCoverage
    sCommand, sFilePath = testCommandCoverage.ftMovableCommandOfCategory(
        dictStep, sTestsKey[len("dict"):].lower())
    if not sCommand:
        return {}
    return {"sMovableCommand": sCommand, "sMovableFile": sFilePath}


def fdictDescribeStepAnswers(dictStep):
    """Return one step's Unit Tests verdict and its three category answers."""
    if not isinstance(dictStep, dict):
        return {"sTestVerdict": S_VERDICT_UNTESTED, "dictCategories": {}}
    return {
        "sTestVerdict": fsStepTestVerdict(dictStep),
        "dictCategories": {
            sCategory: _fdictDescribeCategory(dictStep, sTestsKey)
            for sCategory, sTestsKey, _sAxisKey
            in stepPredicates.T_TEST_CATEGORIES},
    }


def fdictDescribeAnswersByStep(dictWorkflow):
    """Return ``{str(iStep): answers}`` for every step of the workflow."""
    return {
        str(iStep): fdictDescribeStepAnswers(dictStep)
        for iStep, dictStep in enumerate(
            dictWorkflow.get("listSteps", []) or [])}


def fdictBuildEmptyCategory():
    """Return a test category with no tests and no stated reason."""
    return {"saCommands": [], "sFilePath": ""}


def fdictBuildReasonedCategory(sReason, sReasonBy, sRecordedUtc=""):
    """Return a test category answered by a stated reason, with its author."""
    dictCategory = dict(
        fdictBuildEmptyCategory(),
        sNotApplicableReason=sReason, sNotApplicableBy=sReasonBy)
    if sRecordedUtc:
        dictCategory["sNotApplicableRecordedUtc"] = sRecordedUtc
    return dictCategory


def _fdictWithoutReason(dictCategory):
    """Return a category as offered, with any reason it states removed."""
    if not isinstance(dictCategory, dict):
        return dictCategory
    return {sField: dictCategory[sField] for sField in dictCategory
            if sField not in T_REASON_KEYS}


def fdictCarryStatedReasons(dictStoredTests, dictOfferedTests):
    """Return the offered ``dictTests``, holding the STORED reasons.

    Only the test generator and the researcher's own route state a
    reason, so one an update offers is dropped and the stored one kept:
    a client's update can neither plant a reason nor, by leaving the
    category out, erase one. A category the update gives commands
    loses its reason, because tests are the stronger answer.
    """
    dictCarried = {
        sKey: _fdictWithoutReason(dictOfferedTests[sKey])
        for sKey in dictOfferedTests or {}}
    for _sCategory, sTestsKey, _sAxisKey in stepPredicates.T_TEST_CATEGORIES:
        dictStored = stepPredicates.fdictGetTestCategory(
            {"dictTests": dictStoredTests}, sTestsKey)
        if not stepPredicates.fsExtractStatedReason(dictStored):
            continue
        dictOffered = dictCarried.get(sTestsKey)
        if stepPredicates.flistExtractTestCommands(dictOffered):
            continue
        dictKept = dict(dictOffered) if isinstance(
            dictOffered, dict) else fdictBuildEmptyCategory()
        dictKept.update({sField: dictStored[sField]
                         for sField in T_REASON_KEYS if sField in dictStored})
        dictCarried[sTestsKey] = dictKept
    return dictCarried


def fbResearcherReasonStands(dictStoredCategory, dictGeneratedCategory):
    """Return True iff a generation leaves the researcher's reason in place.

    The generator replaces a researcher's reason only by writing tests
    for that category. When it again finds nothing to check, or cannot
    read the outputs, the researcher's statement stands.
    """
    if not isinstance(dictStoredCategory, dict):
        return False
    if dictStoredCategory.get("sNotApplicableBy") != S_REASON_BY_RESEARCHER:
        return False
    if not stepPredicates.fsExtractStatedReason(dictStoredCategory):
        return False
    return not stepPredicates.flistExtractTestCommands(dictGeneratedCategory)


def fdictSelectGeneratedCategoryToStore(dictStep, dictGenerated):
    """Return what a generation stores for one category of a step.

    The generator's reason is stored only on a step that must answer.
    For a step that owes no answer it would be a sentence about the
    step as it stood ("declares no output data files"), kept after the
    step changed: declaring outputs later left three reasons standing
    in place of the answers the step then owed.
    """
    bOnlyAReason = stepPredicates.fsExtractStatedReason(dictGenerated) and (
        not stepPredicates.flistExtractTestCommands(dictGenerated))
    if bOnlyAReason and not (
            stepPredicates.fbStepMustAnswerTestCategories(dictStep)):
        return fdictBuildEmptyCategory()
    return dictGenerated


def fdictCarryResearcherReasons(dictStoredTests, dictNewTests):
    """Return ``dictNewTests`` holding each reason the RESEARCHER stated.

    For a writer that resets a step's test declarations, such as
    deleting its generated tests: the generator's own reasons go with
    its tests, and the researcher's statement is not a generated test.
    """
    dictCarried = dict(dictNewTests or {})
    for _sCategory, sTestsKey, _sAxisKey in stepPredicates.T_TEST_CATEGORIES:
        dictStored = stepPredicates.fdictGetTestCategory(
            {"dictTests": dictStoredTests}, sTestsKey)
        if fbResearcherReasonStands(dictStored, dictCarried.get(sTestsKey)):
            dictCarried[sTestsKey] = dict(
                dictCarried.get(sTestsKey) or fdictBuildEmptyCategory(),
                **{sField: dictStored[sField]
                   for sField in T_REASON_KEYS if sField in dictStored})
    return dictCarried
