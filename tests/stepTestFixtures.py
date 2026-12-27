"""One builder for the test categories a step fixture declares.

Every test category of a step that declares a data output is ANSWERED
(researcher ruling, 2026-12-27): by tests that pass, or by a stated
reason it does not apply. A fixture step whose verification reads
"passed" for a category therefore has to DECLARE that category's
tests, as a real step with a recorded pass does. Before the ruling the
gate read only the verification field, so dozens of fixtures claimed
passing categories with no test behind them.

A fixture that is BUILT gains a newly required field in one place; one
that is TYPED gains it in some files and silently not in others, which
is how a guard's test stops reaching the guard (the lesson recorded in
``syncStatusFixtures``).

Nothing here decides a verdict. The builders state what the step
declares; each test still sets the verification it means to exercise.
"""

__all__ = [
    "S_FIXTURE_REASON",
    "T_FIXTURE_CATEGORY_KEYS",
    "fdictTestsInEveryCategory",
    "fdictTestsWithReasons",
    "fnDeclareTestsInEveryCategory",
    "fnStateReasonInEveryCategory",
]

T_FIXTURE_CATEGORY_KEYS = (
    ("dictIntegrity", "integrity"),
    ("dictQualitative", "qualitative"),
    ("dictQuantitative", "quantitative"),
)

S_FIXTURE_REASON = "The outputs hold nothing of this kind to check."


def _fsTestFileName(sCategory, sStepName):
    """Return the test file a fixture declares for one category.

    Named for the step, as the generator names its files: two steps
    whose test files shared a name could not both be published to a
    flat archive.
    """
    sSuffix = "".join(
        sCharacter for sCharacter in sStepName if sCharacter.isalnum())
    return "test_" + sCategory + ("_" + sSuffix if sSuffix else "") + ".py"


def _fsCommandFor(sCategory, sStepName):
    """Return the pytest command a fixture declares for one category."""
    return "python3 -m pytest tests/" + _fsTestFileName(sCategory, sStepName)


def fdictTestsInEveryCategory(sStepName="", sDirectory=""):
    """Return a ``dictTests`` whose three categories each hold one command."""
    sPrefix = (sDirectory + "/") if sDirectory else ""
    return {
        sTestsKey: {
            "saCommands": [_fsCommandFor(sCategory, sStepName)],
            "sFilePath": sPrefix + "tests/" + _fsTestFileName(
                sCategory, sStepName),
        }
        for sTestsKey, sCategory in T_FIXTURE_CATEGORY_KEYS
    }


def fdictTestsWithReasons(listReasonedCategories, sStepName="", sDirectory=""):
    """Return a ``dictTests`` with a stated reason for the named categories.

    Every other category holds one command.
    """
    dictTests = fdictTestsInEveryCategory(sStepName, sDirectory)
    for sTestsKey, sCategory in T_FIXTURE_CATEGORY_KEYS:
        if sCategory in listReasonedCategories:
            dictTests[sTestsKey] = {
                "saCommands": [], "sFilePath": "",
                "sNotApplicableReason": S_FIXTURE_REASON,
            }
    return dictTests


def fnDeclareTestsInEveryCategory(dictStep):
    """Give a fixture step one command in each category, and their mirror."""
    sStepName = str(dictStep.get("sName") or "")
    dictStep["dictTests"] = fdictTestsInEveryCategory(
        sStepName, str(dictStep.get("sDirectory") or ""))
    dictStep["saTestCommands"] = [
        _fsCommandFor(sCategory, sStepName)
        for _sTestsKey, sCategory in T_FIXTURE_CATEGORY_KEYS
    ]


def fnStateReasonInEveryCategory(dictStep):
    """Give a fixture step a stated reason in each category, and no test.

    For a fixture about something other than tests: the step is
    answered, and its verification needs no test field at all.
    """
    dictStep["dictTests"] = fdictTestsWithReasons(
        [sCategory for _sTestsKey, sCategory in T_FIXTURE_CATEGORY_KEYS])
