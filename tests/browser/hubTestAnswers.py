"""A step's test answers as the hub puts them on the poll, for an altered poll.

Many journeys alter the real poll in flight to describe a step the
seeded project does not hold: one with tests in every category, a
failing tier, a leftover file. The page draws a step's Unit Tests badge
and its category rows from the hub's answers
(``dictTestAnswersByStep``), so a poll that describes such a step has
to carry the answers the hub would give for it, or the rows read "No
tests" over the markers the journey supplies.

Two builders. ``fdictStepTestAnswers`` writes the wire value out by
hand, for a journey that is ABOUT what the page draws from it.
``fdictAnswersTheHubGives`` asks the hub's own function about the step
a journey simulates, for a journey about something else (a note, a
toast, a control) that only needs its poll to be self-consistent.
"""

from vaibify.gui import testCategoryAnswers


__all__ = [
    "T_CATEGORIES",
    "fdictAnswersTheHubGives",
    "fdictCategoryAnswer",
    "fdictStepTestAnswers",
]

T_CATEGORIES = ("integrity", "qualitative", "quantitative")


def fdictCategoryAnswer(sAnswer="tested", sReason="", sReasonBy="", sNote="",
                        sWarning=""):
    """Return one category's answer in the wire's own shape."""
    return {"sAnswer": sAnswer, "sReason": sReason, "sReasonBy": sReasonBy,
            "sNote": sNote, "sWarning": sWarning}


def fdictStepTestAnswers(sTestVerdict, dictCategories=None):
    """Return one step's answers; every category is tested unless given."""
    dictAll = {sCategory: fdictCategoryAnswer() for sCategory in T_CATEGORIES}
    dictAll.update(dictCategories or {})
    return {"sTestVerdict": sTestVerdict, "dictCategories": dictAll}


def _fdictSimulatedTests(listReasonedCategories, sReason, sReasonBy):
    """Return ``dictTests`` with one command per category, or a reason."""
    dictTests = {}
    for sCategory in T_CATEGORIES:
        sKey = "dict" + sCategory.capitalize()
        if sCategory in listReasonedCategories:
            dictTests[sKey] = {"saCommands": [], "sFilePath": "",
                               "sNotApplicableReason": sReason,
                               "sNotApplicableBy": sReasonBy}
        else:
            dictTests[sKey] = {"saCommands": [
                "python3 -m pytest tests/test_" + sCategory + "_x.py"]}
    return dictTests


def fdictAnswersTheHubGives(
    dictVerification, listReasonedCategories=(), sReason="",
    sReasonBy="generator",
):
    """Return the hub's answers for a step with these tests and results.

    The step declares a data output and one test command in each
    category, but for the categories named, which state ``sReason``.
    The hub warns about a reason only the generator stated, so a
    journey about something else states it as the researcher's.
    """
    return testCategoryAnswers.fdictDescribeStepAnswers({
        "sName": "Simulated", "sDirectory": "Simulated",
        "saOutputDataFiles": ["numbers.json"],
        "saTestCommands": ["python3 -m pytest tests/"],
        "dictTests": _fdictSimulatedTests(
            listReasonedCategories, sReason, sReasonBy),
        "dictVerification": dict(dictVerification),
    })
