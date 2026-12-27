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
  has no reason to show.

The page draws these and computes none of them. It once judged the
step's tests by a rule of its own, which read only the three
categories, so a step whose one test ran outside them was drawn
untested beside a Level 1 the hub had granted.
"""

from vaibify.reproducibility import stepPredicates

from .pipelineUtils import fbStepIsInteractive


__all__ = [
    "S_ANSWERS_WIRE_KEY",
    "S_NO_DATA_OUTPUTS_SENTENCE",
    "S_REASON_BY_GENERATOR",
    "S_REASON_BY_RESEARCHER",
    "S_VERDICT_FAILED",
    "S_VERDICT_NOT_APPLICABLE",
    "S_VERDICT_NOT_REQUIRED",
    "S_VERDICT_PASSED",
    "S_VERDICT_UNANSWERED",
    "S_VERDICT_UNTESTED",
    "fdictDescribeAnswersByStep",
    "fdictDescribeStepAnswers",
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

# The test generator's own sentence for a step with nothing to examine.
S_NO_DATA_OUTPUTS_SENTENCE = (
    "This step declares no output data files to check.")
S_INTERACTIVE_STEP_SENTENCE = (
    "This step's outputs are given by a person, and its sign-off is "
    "the check.")
S_UNANSWERED_SENTENCE = "No tests and no stated reason."

_T_FAILED_VERIF_VALUES = ("failed", "error")


def _fbAnyTestFailed(dictStep):
    """Return True iff the aggregate or an answered category reads failed."""
    dictV = dictStep.get("dictVerification") or {}
    if not isinstance(dictV, dict):
        return False
    if dictV.get("sUnitTest") in _T_FAILED_VERIF_VALUES:
        return True
    return any(
        dictV.get(sAxisKey) in _T_FAILED_VERIF_VALUES
        for _sCategory, _sTestsKey, sAxisKey
        in stepPredicates.T_TEST_CATEGORIES)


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
    dictCategory = (dictStep.get("dictTests") or {}).get(sTestsKey) or {}
    sReason = ""
    if sAnswer == stepPredicates.S_ANSWER_NOT_APPLICABLE:
        sReason = str(dictCategory.get("sNotApplicableReason") or "")
    sNote = ""
    if sAnswer == stepPredicates.S_ANSWER_UNANSWERED:
        sNote = S_UNANSWERED_SENTENCE
    elif sAnswer == stepPredicates.S_ANSWER_NOT_REQUIRED:
        sNote = _fsNotRequiredSentence(dictStep)
    return {
        "sAnswer": sAnswer,
        "sReason": sReason,
        # A reason recorded before authorship was kept is the test
        # generator's: nothing else was known to write one.
        "sReasonBy": (dictCategory.get("sNotApplicableBy")
                      or S_REASON_BY_GENERATOR) if sReason else "",
        "sNote": sNote,
    }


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
