"""A step whose own files changed is told so, not told an upstream step changed.

Both timing signals -- an upstream step's outputs changed
(``bUpstreamModified``) and the step's own files changed
(``listModifiedFiles``) -- produced the ``upstream-modified`` blocker,
with every declared output listed and "Re-run step to clear stale
outputs". A step with no upstream at all, one of whose files was
flagged, was told an upstream step had changed and shown files that had
not (researcher-reported, 2026-12-14). ``outputs-modified`` now names
exactly the changed files; ``upstream-modified`` keeps its meaning.

The oracle is the workflow itself: a step with no upstream step cannot
have an upstream change, and the files that changed are the ones the
step's record names.
"""

import pytest

from vaibify.reproducibility.levelGates import (
    fdictComputeStepLevelWarnings,
    flistLevel1Blockers,
)

from tests.stepTestFixtures import fnDeclareTestsInEveryCategory


def _fdictStep(sName="A", **dictVerification):
    dictStep = {
        "sName": sName, "sDirectory": sName,
        "saOutputDataFiles": ["data.csv"], "saPlotFiles": ["plot.pdf"],
        "bNoInputData": True,
        "dictVerification": dict({
            "sUser": "passed", "sUnitTest": "passed",
            "sIntegrity": "passed", "sQualitative": "passed",
            "sQuantitative": "passed",
        }, **dictVerification),
    }
    fnDeclareTestsInEveryCategory(dictStep)
    return dictStep


def _fdictOnlyBlocker(listSteps):
    listBlockers = flistLevel1Blockers({"listSteps": listSteps}, {}, "/repo")
    assert len(listBlockers) == 1
    return listBlockers[0]


@pytest.mark.falsification
def testAStepsOwnChangedFileIsNotCalledAnUpstreamChange():
    """Kills: naming every timing failure an upstream change."""
    dictBlocker = _fdictOnlyBlocker([
        _fdictStep(listModifiedFiles=["A/data.csv"])])
    assert dictBlocker["sCriterion"] == "outputs-modified"
    assert dictBlocker["listOffendingUpstreamSteps"] == []
    assert "upstream" not in dictBlocker["sRemediationHint"].lower()


@pytest.mark.falsification
def testTheBlockerNamesOnlyTheFilesThatChanged():
    """Kills: listing every declared output, changed or not."""
    dictBlocker = _fdictOnlyBlocker([
        _fdictStep(listModifiedFiles=["A/data.csv"])])
    assert dictBlocker["listOffendingFiles"] == ["A/data.csv"]
    assert dictBlocker["dictOffendingFileMarks"] == {"A/data.csv": "stale"}


@pytest.mark.falsification
def testAnUpstreamChangeIsNamedFirst():
    """Kills: hiding an upstream change behind the files it explains."""
    dictUpstream = _fdictStep("A")
    dictDownstream = _fdictStep(
        "B", bUpstreamModified=True, listModifiedFiles=["B/data.csv"])
    dictDownstream["saDataCommands"] = ["python s.py {Step01.data}"]
    listBlockers = flistLevel1Blockers(
        {"listSteps": [dictUpstream, dictDownstream]},
        {"0": "20", "1": "10"}, "/repo")
    assert [dictBlocker["sCriterion"] for dictBlocker in listBlockers] == [
        "upstream-modified"]


@pytest.mark.falsification
def testAChangedFileStillRaisesTheStepsWarning():
    """Kills: a timing criterion the step warning does not count.

    The step warning is orange for every timestamp-out-of-order
    blocker; a new criterion missing from that family would silently
    drop a warning the same condition raised before the split.
    """
    dictStep = _fdictStep(listModifiedFiles=["A/data.csv"])
    dictWorkflow = {"listSteps": [dictStep]}
    dictWarnings = fdictComputeStepLevelWarnings(
        dictWorkflow,
        {0: {"s1": {"sState": "partial", "bRegression": False},
             "s2": {"sState": "partial", "bRegression": False},
             "s3": {"sState": "partial", "bRegression": False}}},
        flistLevel1Blockers(dictWorkflow, {}, "/repo"),
    )
    assert dictWarnings[0]["iWarningLevel"] == 1
    assert dictWarnings[0]["sWarningSeverity"] == "orange"
