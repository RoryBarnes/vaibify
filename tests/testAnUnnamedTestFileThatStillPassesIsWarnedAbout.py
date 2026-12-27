"""A test file no command names is warned about while its results still pass.

A step holds Level 1. Its tests folder also holds an older test file
that none of the step's test commands names, and that file's last
recorded results are passes that still stand. Nothing is wrong today,
and the dashboard used to say nothing. But the file is a problem in
waiting: when the step's outputs next change its results go out of
date, no command renews them, and its category drops to untested.

The researcher is told now, and told without being charged for it.
Every test here drives the real poll over a real project: real pytest
sessions write the marker, the route's own function records the
sign-off, and the Level 1 cell and blocker list are the gate's.

* the hub writes the sentence, for a file proven undeclared only;
* the step keeps Level 1: no blocker, the cell attained, every
  requirement met. A warning is never a silent demotion;
* a file whose coverage cannot be read says nothing, and neither does a
  category the step declares not applicable, where the marker is
  ignored and "will stop being current" would be false;
* a file that already holds its category back keeps the sentence it
  had and does not get this one as well;
* a run's answer carries the same sentence as the poll after it.

WHAT THIS DOES NOT COVER: the page (``tests/browser``).
"""

import copy
import os
import time

import pytest

from tests.perTestMarkerHarness import (
    S_PASS, S_STEP, fiRunPytest, fnWrite, fsBuildProject,
)
from tests.testPerTestMarkerEndToEnd import (
    LIST_CATEGORIES, S_CONTAINER_ID, LocalProjectConnection, _fdictPoll,
    _fdictPollContext, _fdictWorkflowFor,
)
from vaibify.gui import testCategoryVerdict, testCommandCoverage
from vaibify.gui.routes import stepRoutes
from vaibify.reproducibility.repoFiles import ffilesEnsureRepoFiles

S_OLD_INTEGRITY = "test_integrity_old.py"
S_OLD_QUALITATIVE = "test_qualitative_old.py"
S_WARNING = (
    "test_integrity_old.py is in this step's tests folder but none of "
    "the step's test commands names it. Its last results still pass, "
    "but the step's test commands will not run it again, so when this "
    "step's outputs change its results will go out of date and the "
    "integrity tests will stop being current. Delete it if it is "
    "obsolete, or add it to the step's test commands.")
DICT_DECLARED_FILES = {
    "test_integrity_x.py": S_PASS, "test_qualitative_x.py": S_PASS,
    "test_quantitative_x.py": S_PASS}


def _fsBuildProjectWithOldPassingFiles(tmp_path, listOldFiles):
    """A project whose old files each passed once, then every command ran."""
    sRepo = fsBuildProject(tmp_path, dict(
        DICT_DECLARED_FILES, **{sName: S_PASS for sName in listOldFiles}))
    for sName in listOldFiles:
        iExit, sOutput = fiRunPytest(sRepo, ["tests/" + sName])
        assert iExit == 0, sOutput
    for sCategory in LIST_CATEGORIES:
        iExit, sOutput = fiRunPytest(
            sRepo, ["tests/test_%s_x.py" % sCategory], sCategory)
        assert iExit == 0, sOutput
    return sRepo


def _fnSignTheStepOff(sRepo, dictWorkflow):
    """Record the researcher's sign-off with the route's own function."""
    dictStep = dictWorkflow["listSteps"][0]
    dictUpdates = {"dictVerification": dict(
        dictStep["dictVerification"], sUser="passed")}
    stepRoutes._fnRecordUserVerifiedHashes(
        ffilesEnsureRepoFiles(sRepo), dictWorkflow, 0, dictUpdates)
    dictUpdates["dictVerification"]["sLastUserUpdate"] = time.strftime(
        "%Y-%m-%d %H:%M:%S UTC", time.gmtime())
    dictStep["dictVerification"] = dictUpdates["dictVerification"]


def _ftPollASignedOffStep(sRepo, dictWorkflow=None):
    """Return ``(dictWorkflow, dictCtx, dictAnswer)`` for the step, signed off.

    One poll applies the marker, the sign-off is recorded, and two more
    polls follow: a poll computes its blockers before it reads the test
    marker, so the last answer is the first to see everything.
    """
    dictWorkflow = dictWorkflow or _fdictWorkflowFor(sRepo)
    dictCtx = _fdictPollContext(sRepo, dictWorkflow)
    _fdictPoll(dictCtx, dictWorkflow)
    _fnSignTheStepOff(sRepo, dictWorkflow)
    _fdictPoll(dictCtx, dictWorkflow)
    return dictWorkflow, dictCtx, _fdictPoll(dictCtx, dictWorkflow)


def _fdictState(dictAnswer, sCategory):
    return dictAnswer["dictTestMarkers"]["0"]["dictCategoryStates"][sCategory]


def _fnAssertTheStepHoldsLevelOne(dictWorkflow, dictAnswer):
    """No blocker, the Level 1 cell attained, every requirement met."""
    assert [dictBlocker for dictBlocker in dictAnswer["listBlockers"]
            if dictBlocker["iStepIndex"] == 0] == []
    dictCell = dictAnswer["dictStepLevels"]["0"]["s1"]
    assert dictCell["sState"] == "attained", dictCell
    assert dictCell["iSatisfied"] == dictCell["iTotal"] > 0
    assert dictCell["listRequirements"]
    assert all(dictRequirement["bMet"] is True
               for dictRequirement in dictCell["listRequirements"]), dictCell
    assert testCommandCoverage.S_UNRUN_FILES_KEY not in (
        dictWorkflow["listSteps"][0])


# --------------------------------------------- told now, and not charged


@pytest.mark.falsification
def testAnUnnamedFileThatStillPassesIsWarnedAboutAndTheStepKeepsLevelOne(
    tmp_path,
):
    """The hub names the file in its own sentence, and Level 1 stands.

    The old integrity file passed once and nothing has changed since,
    so the category passes, as it must: every present file counts. The
    state now names the file and carries the warning. The warning costs
    nothing: no blocker, the Level 1 cell attained with every
    requirement met, and the sentence that says a category "cannot
    pass" is not said of it.

    Kills: saying nothing of a file no command names while its last
    results still pass.
    """
    sRepo = _fsBuildProjectWithOldPassingFiles(tmp_path, [S_OLD_INTEGRITY])
    dictWorkflow, _dictCtx, dictAnswer = _ftPollASignedOffStep(sRepo)
    dictState = _fdictState(dictAnswer, "integrity")
    assert dictState["sState"] == "passed"
    assert dictState["listUndeclaredPassingFiles"] == [S_OLD_INTEGRITY]
    assert dictState["sUndeclaredPassingNote"] == S_WARNING
    assert dictState["listUndeclaredFiles"] == []
    assert dictState["sUnrunFilesNote"] == ""
    for sCategory in ("qualitative", "quantitative"):
        assert _fdictState(dictAnswer, sCategory)[
            "sUndeclaredPassingNote"] == ""
    _fnAssertTheStepHoldsLevelOne(dictWorkflow, dictAnswer)


def testWithNoSuchFileNothingIsSaid(tmp_path):
    """The control: the same step without the old file carries no warning."""
    sRepo = _fsBuildProjectWithOldPassingFiles(tmp_path, [])
    dictWorkflow, _dictCtx, dictAnswer = _ftPollASignedOffStep(sRepo)
    for sCategory in LIST_CATEGORIES:
        dictState = _fdictState(dictAnswer, sCategory)
        assert dictState["listUndeclaredPassingFiles"] == []
        assert dictState["sUndeclaredPassingNote"] == ""
    _fnAssertTheStepHoldsLevelOne(dictWorkflow, dictAnswer)


# ------------------------------------------------- only where it is proved


@pytest.mark.falsification
def testAFileWhoseCoverageCannotBeReadIsNotWarnedAbout(tmp_path):
    """A command vaibify cannot read proves nothing, so nothing is said.

    The integrity command is a shell script. Whether it runs the old
    file is unknown, and a passing file of unknown coverage is no
    obstacle and no proven risk.

    Kills: warning about a file that was not proven undeclared.
    """
    sRepo = _fsBuildProjectWithOldPassingFiles(tmp_path, [S_OLD_INTEGRITY])
    dictWorkflow = _fdictWorkflowFor(sRepo)
    dictWorkflow["listSteps"][0]["dictTests"]["dictIntegrity"][
        "saCommands"] = ["bash runIntegrity.sh"]
    dictWorkflow, _dictCtx, dictAnswer = _ftPollASignedOffStep(
        sRepo, dictWorkflow)
    dictState = _fdictState(dictAnswer, "integrity")
    assert dictState["sState"] == "passed"
    assert dictState["listUndeclaredPassingFiles"] == []
    assert dictState["sUndeclaredPassingNote"] == ""
    assert dictState["sUnrunFilesNote"] == ""
    _fnAssertTheStepHoldsLevelOne(dictWorkflow, dictAnswer)


@pytest.mark.falsification
def testACategoryTheStepDoesNotCountMakesNoClaim(tmp_path):
    """Not applicable means the marker is ignored, so nothing can stop being current.

    The step states a reason its qualitative category does not apply,
    so the poll ignores whatever the marker says of that category. An
    old qualitative file sits beside an old integrity file. The
    integrity category counts and is warned about; the qualitative one
    carries no sentence and names no file.

    Kills: writing the warning for a category the step does not count.
    """
    sRepo = _fsBuildProjectWithOldPassingFiles(
        tmp_path, [S_OLD_INTEGRITY, S_OLD_QUALITATIVE])
    dictWorkflow = _fdictWorkflowFor(sRepo)
    dictStep = dictWorkflow["listSteps"][0]
    dictStep["dictTests"]["dictQualitative"] = {
        "saCommands": [], "sFilePath": "",
        "sNotApplicableReason": "The outputs have no names to check."}
    dictStep["dictVerification"]["sQualitative"] = "unnecessary"
    dictWorkflow, _dictCtx, dictAnswer = _ftPollASignedOffStep(
        sRepo, dictWorkflow)
    assert dictStep["dictVerification"]["sQualitative"] == "unnecessary"
    dictQualitative = _fdictState(dictAnswer, "qualitative")
    assert dictQualitative["bHasMarkerInfo"] is True
    assert dictQualitative["listUndeclaredPassingFiles"] == []
    assert dictQualitative["sUndeclaredPassingNote"] == ""
    assert _fdictState(dictAnswer, "integrity")[
        "sUndeclaredPassingNote"] == S_WARNING
    _fnAssertTheStepHoldsLevelOne(dictWorkflow, dictAnswer)


@pytest.mark.falsification
def testAFileAlreadyHoldingItsCategoryBackKeepsItsOwnSentenceOnly(tmp_path):
    """Out of date and unnamed is the old sentence; it does not get this one too.

    The step's output changes after the old file last ran, and the
    declared commands run again. The old file's results are out of
    date, so it holds the category at untested and is named as such.

    Kills: naming a file that holds its category back as one whose
    results still pass.
    """
    sRepo = _fsBuildProjectWithOldPassingFiles(tmp_path, [S_OLD_INTEGRITY])
    fnWrite(os.path.join(sRepo, S_STEP, "out.dat"), "v2 -- changed")
    for sCategory in LIST_CATEGORIES:
        fiRunPytest(sRepo, ["tests/test_%s_x.py" % sCategory], sCategory)
    dictWorkflow = _fdictWorkflowFor(sRepo)
    dictCtx = _fdictPollContext(sRepo, dictWorkflow)
    _fdictPoll(dictCtx, dictWorkflow)
    dictState = _fdictState(_fdictPoll(dictCtx, dictWorkflow), "integrity")
    assert dictState["sState"] == "untested"
    assert dictState["listUndeclaredFiles"] == [S_OLD_INTEGRITY]
    assert "cannot pass" in dictState["sUnrunFilesNote"]
    assert dictState["listUndeclaredPassingFiles"] == []
    assert dictState["sUndeclaredPassingNote"] == ""


# ----------------------------------------- a run's answer and the next poll


def testARunsAnswerCarriesTheSameSentenceAsThePollAfterIt(tmp_path):
    """The sentence rides with the category states, whoever derived them.

    Both integrity files are run inside one request, as a researcher's
    own pytest in the folder would run them. The route's derivation
    vouches for the runs of that request, finds the old file passing
    and undeclared, and answers with the sentence the next poll gives.
    """
    sRepo = _fsBuildProjectWithOldPassingFiles(tmp_path, [S_OLD_INTEGRITY])
    dictWorkflow, dictCtx, _dictAnswer = _ftPollASignedOffStep(sRepo)
    dictStep = dictWorkflow["listSteps"][0]
    _tResult, dictCategoryStates = (
        testCategoryVerdict.ftRunThenReadCategoryStates(
            LocalProjectConnection(), S_CONTAINER_ID, dictWorkflow, dictStep,
            lambda: fiRunPytest(sRepo, [
                "tests/test_integrity_x.py", "tests/" + S_OLD_INTEGRITY])))
    dictVerdict = testCategoryVerdict.fdictApplyVerdictOfRun(
        dictWorkflow, 0, dictCategoryStates, ["integrity"])
    dictAnswered = dictVerdict["dictCategoryStates"]["integrity"]
    assert dictAnswered["sState"] == "passed"
    assert dictAnswered["sUndeclaredPassingNote"] == S_WARNING
    dictPolled = _fdictState(_fdictPoll(dictCtx, dictWorkflow), "integrity")
    assert dictPolled["sUndeclaredPassingNote"] == S_WARNING
    assert dictPolled["listUndeclaredPassingFiles"] == (
        dictAnswered["listUndeclaredPassingFiles"])


# ---------------------------------------------------------- the sentence


def testTheSentenceAgreesInNumber():
    assert testCommandCoverage.fsDescribeUndeclaredPassingFiles(
        "integrity", [S_OLD_INTEGRITY]) == S_WARNING
    assert testCommandCoverage.fsDescribeUndeclaredPassingFiles(
        "quantitative", ["test_quantitative_a.py", "test_quantitative_b.py"]
    ) == (
        "test_quantitative_a.py and test_quantitative_b.py are in this "
        "step's tests folder but none of the step's test commands names "
        "them. Their last results still pass, but the step's test "
        "commands will not run them again, so when this step's outputs "
        "change their results will go out of date and the quantitative "
        "tests will stop being current. Delete them if they are "
        "obsolete, or add them to the step's test commands.")
    assert testCommandCoverage.fsDescribeUndeclaredPassingFiles(
        "integrity", []) == ""


def testTheWarningNeverReachesTheGatesAnnotation():
    """The Level 1 gate reads its hint from the annotation; this is not a hint."""
    dictStates = {"integrity": {
        "sState": "passed", "bHasMarkerInfo": True,
        "listUndeclaredFiles": [], "listCoverageUnknownFiles": [],
        "listUndeclaredPassingFiles": [S_OLD_INTEGRITY],
        "sUndeclaredPassingNote": S_WARNING}}
    dictBefore = copy.deepcopy(dictStates)
    assert testCommandCoverage.fdictUnrunFilesByCategory(dictStates) == {}
    assert dictStates == dictBefore
