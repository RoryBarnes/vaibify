"""Per-step L1 predicates — pure functions over ``dictStep``.

These predicates read only ``dictStep`` itself and have no dependency
on GUI state, so they live in the
reproducibility package as a neutral module. ``levelGates``
composes them into ``fbStepIsAtLeastLevel1``; the GUI re-exports
them from ``fileStatusManager`` for backward compatibility with
external callers and tests.

The module imports one thing, the classifier for ``bInteractive`` from
the leaf ``pipelineUtils``, so it can still be referenced from anywhere
in the package graph without introducing a cycle.

Test categories are ANSWERED (researcher ruling, 2026-12-27). Every
category of a step that must be tested is answered by tests that pass
or by a stated reason it does not apply, and no answer fails, as for
the determinism question: a value cannot express that someone
considered the question. The answer is read from the step's
``dictTests``, never from the stored word ``unnecessary``, which a
state file can hold long after the category changed.
"""

from vaibify.gui.pipelineUtils import fbStepIsInteractive


_T_TEST_VERIF_KEYS = (
    "sUnitTest", "sIntegrity", "sQualitative", "sQuantitative",
)


_T_GREEN_VERIF_VALUES = ("passed", "passed-from-marker", "unnecessary")
_T_PASSED_VERIF_VALUES = ("passed", "passed-from-marker")

# Compared as a literal so this module does not import the declaration
# module; a test pins it to ``aiDeclarationStep``'s constant.
S_AI_DECLARATION_STEP_KIND = "ai-declaration"

# (category name, its key in ``dictTests``, its key in ``dictVerification``)
T_TEST_CATEGORIES = (
    ("integrity", "dictIntegrity", "sIntegrity"),
    ("qualitative", "dictQualitative", "sQualitative"),
    ("quantitative", "dictQuantitative", "sQuantitative"),
)

S_ANSWER_TESTED = "tested"
S_ANSWER_NOT_APPLICABLE = "not-applicable"
S_ANSWER_UNANSWERED = "unanswered"
S_ANSWER_NOT_REQUIRED = "not-required"


__all__ = [
    "S_AI_DECLARATION_STEP_KIND",
    "S_ANSWER_NOT_APPLICABLE",
    "S_ANSWER_NOT_REQUIRED",
    "S_ANSWER_TESTED",
    "S_ANSWER_UNANSWERED",
    "T_TEST_CATEGORIES",
    "fbSignOffCoversDataFiles",
    "fbStepAttestationFresh",
    "fbStepHasTestCommands",
    "fbStepMustAnswerTestCategories",
    "fbStepTestResultsGreen",
    "fbStepTestsPassing",
    "fbStepTimingClean",
    "fbStepUserApproved",
    "fbTestCategoryAnswerMet",
    "fbUnitTestAggregateGreen",
    "fdictGetTestCategory",
    "flistExtractTestCommands",
    "flistUnansweredTestCategories",
    "fsExtractStatedReason",
    "fsTestCategoryAnswer",
]


def fbSignOffCoversDataFiles(dictStep):
    """Return True iff a sign-off of this step records its data files.

    A sign-off holds the bytes of what the researcher reviewed: the
    step's declared plots, or, for a step that declares none, its
    declared data outputs (ruled 2026-12-14). Before that ruling a
    plot-less step's sign-off recorded nothing, so no change to its
    outputs could ever make it stale.
    """
    if not isinstance(dictStep, dict):
        return False
    return not any(dictStep.get("saPlotFiles") or []) and any(
        dictStep.get("saOutputDataFiles") or [])


def fbStepUserApproved(dictStep):
    """Return True iff the step's ``sUser`` verification is ``passed``.

    The researcher attestation is the only field that requires a
    human click; every other gate field is derived. The server holds
    that line: ``update-step`` refuses ``dictVerification`` from the
    agent lane, and stamps ``sLastUserUpdate`` from its own clock on
    the researcher's route. A corrupt step
    (non-dict, missing ``dictVerification``) reads as not-approved
    so callers do not crash with ``AttributeError``. ``stale`` and
    ``untested`` both read as not-approved; the discriminator between
    them lives in the blocker dispatcher, not in this boolean gate.
    """
    if not isinstance(dictStep, dict):
        return False
    dictV = dictStep.get("dictVerification", {})
    if not isinstance(dictV, dict):
        return False
    return dictV.get("sUser") == "passed"


def fbStepAttestationFresh(dictStep):
    """Return True iff ``sUser`` is ``passed`` (fresh attestation).

    A companion to ``fbStepUserApproved`` exposing the same boolean
    under the name the blocker discriminator reads. The discriminator
    uses ``sUser == "stale"`` to distinguish *outputs-changed-after-
    attestation* from *never-attested*; this helper is the positive
    side of that split for callers that want to ask "is the
    attestation still current?" without re-implementing the check.
    """
    if not isinstance(dictStep, dict):
        return False
    dictV = dictStep.get("dictVerification", {})
    if not isinstance(dictV, dict):
        return False
    return dictV.get("sUser") == "passed"


def fbStepTimingClean(dictStep):
    """Return True iff the step has no upstream-modified flag or stale outputs.

    ``bUpstreamModified`` and a non-empty ``listModifiedFiles`` both
    signal that something changed since the step was last attested.
    Either one disqualifies the step from contributing to L1.
    """
    if not isinstance(dictStep, dict):
        return False
    dictV = dictStep.get("dictVerification", {})
    if not isinstance(dictV, dict):
        return False
    if dictV.get("bUpstreamModified") is True:
        return False
    if dictV.get("listModifiedFiles"):
        return False
    return True


def _fdictVerificationOf(dictStep):
    """Return the step's ``dictVerification``, or {} for a corrupt step."""
    if not isinstance(dictStep, dict):
        return {}
    dictV = dictStep.get("dictVerification", {})
    return dictV if isinstance(dictV, dict) else {}


def fdictGetTestCategory(dictStep, sTestsKey):
    """Return one category's declaration from ``dictTests``, or {}.

    Every reader of a category goes through this: a step whose
    ``dictTests`` or category is not a dictionary reads as declaring
    nothing, where an unguarded ``.get`` raised on every poll.
    """
    if not isinstance(dictStep, dict):
        return {}
    dictTests = dictStep.get("dictTests")
    if not isinstance(dictTests, dict):
        return {}
    dictCategory = dictTests.get(sTestsKey)
    return dictCategory if isinstance(dictCategory, dict) else {}


def _flistSelectNonBlankStrings(listValues):
    """Return the entries of a list that are strings holding more than blanks."""
    if not isinstance(listValues, list):
        return []
    return [sValue for sValue in listValues
            if isinstance(sValue, str) and sValue.strip()]


def flistExtractTestCommands(dictCategory):
    """Return the commands a test category declares.

    Only a non-blank string is a command. An empty string, a blank one
    or a value of another type once counted as a test, so a category
    holding ``[""]`` read as tested and a stale pass beside it as its
    result.
    """
    if not isinstance(dictCategory, dict):
        return []
    return _flistSelectNonBlankStrings(dictCategory.get("saCommands"))


def fsExtractStatedReason(dictCategory):
    """Return the reason a test category states, or "" when it states none.

    A reason is a string holding more than blanks: a single space, a
    number or ``True`` is not a statement anyone made.
    """
    if not isinstance(dictCategory, dict):
        return ""
    sReason = dictCategory.get("sNotApplicableReason")
    return sReason.strip() if isinstance(sReason, str) else ""


def fbStepMustAnswerTestCategories(dictStep):
    """Return True iff the step must answer its three test categories.

    A step must answer when it is not interactive, is not the AI
    Declaration, and declares at least one output data file, because
    the declared data outputs are what all three categories read
    (researcher ruling, 2026-12-27). An interactive step's outputs are
    given by a person and its sign-off is the check; a step that
    declares no data output has nothing for a category to examine.
    """
    if not isinstance(dictStep, dict):
        return False
    if fbStepIsInteractive(dictStep):
        return False
    if dictStep.get("sStepKind") == S_AI_DECLARATION_STEP_KIND:
        return False
    return any(dictStep.get("saOutputDataFiles") or [])


def fsTestCategoryAnswer(dictStep, sTestsKey):
    """Return how one test category of a step is answered.

    ``tested`` when the category has commands, on any step: tests that
    exist must pass. Otherwise ``not-applicable`` when it carries a
    stated reason, ``not-required`` on a step that need not answer, and
    ``unanswered`` when a step that must answer has neither. Read from
    ``dictTests`` alone.
    """
    dictCategory = fdictGetTestCategory(dictStep, sTestsKey)
    if flistExtractTestCommands(dictCategory):
        return S_ANSWER_TESTED
    if fsExtractStatedReason(dictCategory):
        return S_ANSWER_NOT_APPLICABLE
    if not fbStepMustAnswerTestCategories(dictStep):
        return S_ANSWER_NOT_REQUIRED
    return S_ANSWER_UNANSWERED


def flistUnansweredTestCategories(dictStep):
    """Return the names of the step's unanswered categories, in order."""
    return [
        sCategory for sCategory, sTestsKey, _sAxisKey in T_TEST_CATEGORIES
        if fsTestCategoryAnswer(dictStep, sTestsKey) == S_ANSWER_UNANSWERED
    ]


def fbTestCategoryAnswerMet(dictStep, sTestsKey, sAxisKey):
    """Return True iff one category's answer satisfies Level 1.

    No answer is never met. A tested category is met by a recorded pass
    and by nothing else: a missing result is unmet, and so is the word
    ``unnecessary`` beside commands. A category with a stated reason,
    and one on a step that need not answer, is met unless its field
    holds a result that is not green, exactly as before the ruling.
    """
    sAnswer = fsTestCategoryAnswer(dictStep, sTestsKey)
    if sAnswer == S_ANSWER_UNANSWERED:
        return False
    dictV = _fdictVerificationOf(dictStep)
    if sAnswer == S_ANSWER_TESTED:
        return dictV.get(sAxisKey) in _T_PASSED_VERIF_VALUES
    return sAxisKey not in dictV or dictV[sAxisKey] in _T_GREEN_VERIF_VALUES


def fbStepHasTestCommands(dictStep):
    """Return True iff the step declares any test command at all.

    A command in a category, or one in ``saTestCommands`` outside them,
    which is where a hand-added test command lives.
    """
    if not isinstance(dictStep, dict):
        return False
    if _flistSelectNonBlankStrings(dictStep.get("saTestCommands")):
        return True
    return any(
        flistExtractTestCommands(fdictGetTestCategory(dictStep, sTestsKey))
        for _sCategory, sTestsKey, _sAxisKey in T_TEST_CATEGORIES)


def fbUnitTestAggregateGreen(dictStep):
    """Return True iff the aggregate ``sUnitTest`` does not block the step.

    A step with test commands needs a recorded pass: the word
    ``unnecessary`` says there is nothing to run, which is false of it,
    and so is no record at all. A step with no test command has no
    result to demand, and reads as it always has: only a present value
    that is not green blocks.
    """
    dictV = _fdictVerificationOf(dictStep)
    if fbStepHasTestCommands(dictStep):
        return dictV.get("sUnitTest") in _T_PASSED_VERIF_VALUES
    return "sUnitTest" not in dictV or (
        dictV["sUnitTest"] in _T_GREEN_VERIF_VALUES)


def fbStepTestResultsGreen(dictStep):
    """Return True iff no recorded test result holds the step back.

    The aggregate, and every category that has an answer. It says
    nothing about a category with none; that is
    ``flistUnansweredTestCategories``.
    """
    if not isinstance(dictStep, dict):
        return False
    if not isinstance(dictStep.get("dictVerification", {}), dict):
        return False
    if not fbUnitTestAggregateGreen(dictStep):
        return False
    return all(
        fbTestCategoryAnswerMet(dictStep, sTestsKey, sAxisKey)
        for _sCategory, sTestsKey, sAxisKey in T_TEST_CATEGORIES
        if fsTestCategoryAnswer(dictStep, sTestsKey) != S_ANSWER_UNANSWERED)


def fbStepTestsPassing(dictStep):
    """Return True iff the step's tests pass and every category is answered.

    Every test the step declares has a recorded pass
    (``fbStepTestResultsGreen``), and no category of a step that must
    answer is left without tests or a stated reason
    (``flistUnansweredTestCategories``).
    """
    if not fbStepTestResultsGreen(dictStep):
        return False
    return not flistUnansweredTestCategories(dictStep)
