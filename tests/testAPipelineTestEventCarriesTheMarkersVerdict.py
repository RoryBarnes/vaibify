"""A pipeline run's testResult event carries the marker's verdict, not the exit status.

The three test-run routes answer with the marker's verdict on the runs
they made. The pipeline runner was the fourth way to run a step's
tests, and it still reported each category from its command's exit
code: the page painted that, saved it, and the next poll took it back
whenever a test file of the category was run by no declared command.

Here the runner's own function is driven over a real project. The
declared commands are run by real pytest sessions, so the marker the
runner reads before and after is a real one, read through the
container's real listing program. Only the command execution and the
run-log write are stood in for; the reads, the verdict and the event
are the runner's.

The runner does not write the verdict to its step. No pipeline path
records test results on the server -- the page applies the event and
the poll owns the saved state -- so the event is the only thing that
changes, and the tests assert the step is left exactly as it was.
"""

import asyncio
import copy
import os
from unittest.mock import AsyncMock, patch

import pytest

from tests.perTestMarkerHarness import (
    S_ONE_FAILS, S_PASS, S_STEP, fiRunPytest, fnWrite, fsBuildProject,
)
from tests.testPerTestMarkerEndToEnd import (
    LIST_CATEGORIES, S_CONTAINER_ID, LocalProjectConnection,
    _fdictWorkflowFor,
)
from vaibify.gui import (
    pipelineTestRunner, testCategoryVerdict, workflowManager,
)
from vaibify.gui.determinismEnvironment import (
    S_WORKFLOW_PATH_KEY, _fnInjectDeterminismEnvPrefix,
)
from vaibify.gui.rerunEvidence import S_RERUN_EVIDENCE_KEY

S_LEFTOVER = "test_quantitative.py"
S_DEFINITE = (
    "test_quantitative.py is in this step's tests folder but none of "
    "the step's test commands names it, so the quantitative tests "
    "cannot pass. Delete it if it is obsolete, or add it to the step's "
    "test commands.")


class _ConnectionThatCountsItsCommands(LocalProjectConnection):
    """The real local connection, counting the commands it is asked to run."""

    def __init__(self):
        super().__init__()
        self.iCommands = 0

    def ftResultExecuteCommand(self, sContainerId, sCommand, sWorkdir=None,
                               sLane=None):
        self.iCommands += 1
        return super().ftResultExecuteCommand(
            sContainerId, sCommand, sWorkdir, sLane)


class _ConnectionWhoseMarkerReadFails(LocalProjectConnection):
    def ftResultExecuteCommand(self, sContainerId, sCommand, sWorkdir=None,
                               sLane=None):
        raise OSError("the container did not answer")


def _fsBuildProjectWithALeftover(tmp_path, sLeftoverBody=S_ONE_FAILS):
    """An earlier quantitative file ran once, then the data moved on."""
    sRepo = fsBuildProject(tmp_path, {
        "test_integrity_x.py": S_PASS, "test_qualitative_x.py": S_PASS,
        S_LEFTOVER: sLeftoverBody, "test_quantitative_x.py": S_PASS})
    fiRunPytest(sRepo, ["tests/" + S_LEFTOVER], "quantitative")
    fnWrite(os.path.join(sRepo, S_STEP, "out.dat"), "v2 -- changed")
    return sRepo


def _fdictVariablesOfRun(sRepo, dictWorkflow):
    """The two things the run's variables carry for a marker read."""
    return {
        "sRepoRoot": sRepo,
        S_WORKFLOW_PATH_KEY: workflowManager.fsWorkflowLoadedFromPath(
            dictWorkflow)}


def _ftRunTheStepsTests(sRepo, dictWorkflow, dictVariables,
                        connectionDocker=None):
    """Run the declared commands through the runner; return (iExit, event)."""
    listEvents = []

    async def fnRecordEvent(dictEvent):
        listEvents.append(dictEvent)

    async def fdictRunTheDeclaredCommands(*args, **dictKeywords):
        dictResults = {}
        for sCategory in LIST_CATEGORIES:
            iExit, sOutput = fiRunPytest(
                sRepo, ["tests/test_%s_x.py" % sCategory], sCategory)
            dictResults["dict" + sCategory.capitalize()] = {
                "iExitCode": iExit, "sOutput": sOutput}
        return dictResults

    with patch.object(
        pipelineTestRunner, "_fdictRunTestsByCategory",
        fdictRunTheDeclaredCommands,
    ), patch.object(pipelineTestRunner, "_fnWriteTestLog", AsyncMock()):
        iExit = asyncio.run(pipelineTestRunner._fiRunTestCommands(
            connectionDocker or LocalProjectConnection(), S_CONTAINER_ID,
            dictWorkflow["listSteps"][0], os.path.join(sRepo, S_STEP),
            dictVariables, fnRecordEvent, 1))
    listResults = [
        dictEvent for dictEvent in listEvents
        if dictEvent["sType"] == "testResult"]
    assert len(listResults) == 1, listEvents
    return iExit, listResults[0]


@pytest.mark.falsification
def testTheEventCarriesTheMarkersVerdictNotTheExitStatus(tmp_path):
    """Every command exits 0 and the event never says quantitative passed.

    The leftover is named by no declared command and was last run
    before the data changed. The run cannot judge it, so the event
    makes no claim about its category: no state rides for it, and its
    axis is the untested the step already held, not the pass its
    command's exit status would give. The exit statuses ride on the
    event as before; the marker's states for the other categories ride
    beside them, with the aggregate the axes fold to.

    Kills: emitting the testResult event without the marker's verdict.
    """
    sRepo = _fsBuildProjectWithALeftover(tmp_path)
    dictWorkflow = _fdictWorkflowFor(sRepo)
    dictStepBefore = copy.deepcopy(dictWorkflow["listSteps"][0])
    iExit, dictEvent = _ftRunTheStepsTests(
        sRepo, dictWorkflow, _fdictVariablesOfRun(sRepo, dictWorkflow))
    assert iExit == 0 and dictEvent["sResult"] == "passed"
    assert dictEvent["dictCategoryResults"]["dictQuantitative"][
        "sStatus"] == "passed"
    dictStates = dictEvent["dictCategoryStates"]
    assert {sCategory: dictState["sState"]
            for sCategory, dictState in dictStates.items()} == {
        "integrity": "passed", "qualitative": "passed"}
    assert dictEvent["dictTestAxes"] == {
        "sUnitTest": "untested", "sIntegrity": "passed",
        "sQualitative": "passed", "sQuantitative": "untested"}
    assert dictEvent["sUnitTest"] == "untested"
    assert dictWorkflow["listSteps"][0] == dictStepBefore


@pytest.mark.falsification
def testOnlyTheRunsTheStepJustMadeAreJudged(tmp_path):
    """An earlier run's pass is not this run's to count.

    The leftover PASSED before the data changed. The runner holds no
    hash verdicts, so it must not count that pass; the marker's run ids
    are read before the tests so the runs made now can be told apart.
    The leftover's result is then one the run cannot judge, and its
    category keeps the untested it held.

    Kills: reading no run ids before the tests, which makes every
    recorded run look like one this step just made.
    """
    sRepo = _fsBuildProjectWithALeftover(tmp_path, sLeftoverBody=S_PASS)
    dictWorkflow = _fdictWorkflowFor(sRepo)
    _iExit, dictEvent = _ftRunTheStepsTests(
        sRepo, dictWorkflow, _fdictVariablesOfRun(sRepo, dictWorkflow))
    assert "quantitative" not in dictEvent["dictCategoryStates"]
    assert dictEvent["dictTestAxes"]["sQuantitative"] == "untested"
    assert dictEvent["sUnitTest"] == "untested"


def testWithNothingLeftOverTheEventReadsPassed(tmp_path):
    sRepo = fsBuildProject(tmp_path, {
        "test_integrity_x.py": S_PASS, "test_qualitative_x.py": S_PASS,
        "test_quantitative_x.py": S_PASS})
    dictWorkflow = _fdictWorkflowFor(sRepo)
    _iExit, dictEvent = _ftRunTheStepsTests(
        sRepo, dictWorkflow, _fdictVariablesOfRun(sRepo, dictWorkflow))
    assert {dictState["sState"] for dictState in dictEvent[
        "dictCategoryStates"].values()} == {"passed"}
    assert dictEvent["sUnitTest"] == "passed"


def testTheAttestationRerunReadsNoMarkerAndCarriesNoVerdict(tmp_path):
    """A rerun's tests run in a shadow copy; its events describe that copy."""
    sRepo = _fsBuildProjectWithALeftover(tmp_path)
    dictWorkflow = _fdictWorkflowFor(sRepo)
    dictVariables = _fdictVariablesOfRun(sRepo, dictWorkflow)
    dictVariables[S_RERUN_EVIDENCE_KEY] = {"listLedger": []}
    connectionDocker = _ConnectionThatCountsItsCommands()
    _iExit, dictEvent = _ftRunTheStepsTests(
        sRepo, dictWorkflow, dictVariables, connectionDocker)
    assert connectionDocker.iCommands == 0
    assert "dictCategoryStates" not in dictEvent
    assert "sUnitTest" not in dictEvent
    assert dictEvent["sResult"] == "passed"


def testWithoutTheWorkflowsFileNoVerdictIsCarried(tmp_path):
    """No marker namespace, no marker: the exit status is all there is."""
    sRepo = _fsBuildProjectWithALeftover(tmp_path)
    _iExit, dictEvent = _ftRunTheStepsTests(
        sRepo, _fdictWorkflowFor(sRepo), {"sRepoRoot": sRepo})
    assert "dictCategoryStates" not in dictEvent
    assert dictEvent["sResult"] == "passed"
    assert dictEvent["dictTestAxes"]["sQuantitative"] == "passed"


def testAMarkerThatCannotBeReadNeverFailsTheRun(tmp_path, caplog):
    """The run is reported by its exit status, and the reason is logged."""
    sRepo = _fsBuildProjectWithALeftover(tmp_path)
    dictWorkflow = _fdictWorkflowFor(sRepo)
    with caplog.at_level("WARNING", logger="vaibify"):
        iExit, dictEvent = _ftRunTheStepsTests(
            sRepo, dictWorkflow, _fdictVariablesOfRun(sRepo, dictWorkflow),
            _ConnectionWhoseMarkerReadFails())
    assert iExit == 0
    assert "dictCategoryStates" not in dictEvent
    assert any(
        "test marker not read after a run" in recordLog.getMessage()
        for recordLog in caplog.records)


@pytest.mark.falsification
def testTheRunsVariablesCarryTheWorkflowsOwnFile():
    """The runner finds the marker through the file the workflow was loaded from.

    Kills: preparing a run's variables without the workflow's own file,
    which leaves every pipeline event without a verdict.
    """
    from tests.testDeterminismEnvHonesty import _fMockDocker
    sWorkflowPath = "/workspace/repo/.vaibify/projects/demo.json"
    dictVariables = {}
    asyncio.run(_fnInjectDeterminismEnvPrefix(
        _fMockDocker(0, "1745798400\n"), "cid", {
            "sProjectRepoPath": "/workspace/repo",
            workflowManager.S_LOADED_FROM_KEY: sWorkflowPath},
        dictVariables))
    assert dictVariables[S_WORKFLOW_PATH_KEY] == sWorkflowPath
    assert pipelineTestRunner._ftMarkerReaderOfRun(
        None, "cid", {"sDirectory": "StepA"},
        dict(dictVariables, sRepoRoot="/workspace/repo"))[2] == {
            "sProjectRepoPath": "/workspace/repo",
            workflowManager.S_LOADED_FROM_KEY: sWorkflowPath}


# ------------------------------------- the verdict, without applying it


def _fdictState(sState, bHasMarkerInfo=True):
    return {"sState": sState, "bHasMarkerInfo": bHasMarkerInfo}


S_NO_DATA_OUTPUTS = "This step declares no output data files to check."


def _fdictHubAnswers(sTestVerdict, sAnswer="tested", sNote=""):
    """The hub's fold of the axes an event carries, as a page stores it.

    Written out here, never taken from the function under test: the
    Unit Tests verdict, and one entry per category saying how it is
    answered. Every fixture step below answers its three categories
    the same way.
    """
    return {"sTestVerdict": sTestVerdict, "dictCategories": {
        sCategory: {"sAnswer": sAnswer, "sReason": "", "sReasonBy": "",
                    "sNote": sNote}
        for sCategory in ("integrity", "qualitative", "quantitative")}}


def _fdictStepWithThreeCategories(**dictAxes):
    return {
        "sName": "Step A", "sDirectory": "StepA",
        "dictTests": {
            "dict" + sCategory.capitalize(): {"saCommands": ["run it"]}
            for sCategory in LIST_CATEGORIES},
        "dictVerification": dict({
            "sUnitTest": "untested", "sIntegrity": "untested",
            "sQualitative": "untested", "sQuantitative": "untested"},
            **dictAxes)}


def testTheAggregateFoldsMarkerStatesWithTheOtherCategoriesExitCodes():
    """Where the marker is silent on a category, its exit code stands in the fold."""
    dictStep = _fdictStepWithThreeCategories()
    dictBefore = copy.deepcopy(dictStep)
    dictStates = {
        "integrity": _fdictState("untested", bHasMarkerInfo=False),
        "qualitative": _fdictState("passed"),
        "quantitative": _fdictState("passed")}
    dictExitCodes = {"integrity": 0, "qualitative": 0, "quantitative": 0}
    assert testCategoryVerdict.fdictVerdictARunWouldGive(
        dictStep, dictStates, dictExitCodes) == {
            "dictCategoryStates": {
                "qualitative": dictStates["qualitative"],
                "quantitative": dictStates["quantitative"]},
            "sUnitTest": "passed",
            "dictTestAxes": {
                "sUnitTest": "passed", "sIntegrity": "passed",
                "sQualitative": "passed", "sQuantitative": "passed"},
            "dictTestAnswers": _fdictHubAnswers("passed")}
    assert testCategoryVerdict.fdictVerdictARunWouldGive(
        dictStep, dictStates, dict(dictExitCodes, integrity=1))[
            "sUnitTest"] == "failed"
    assert dictStep == dictBefore


def testAMarkerThatSpeaksForNothingLeavesTheHubsAxesAndNoStates():
    """The exit statuses are all there is; the hub still says what they make.

    One group ran and exited 0. Its category reads passed, the two that
    did not run keep what they held, and the aggregate is their fold --
    never a pass taken from one exit status.
    """
    dictStep = _fdictStepWithThreeCategories()
    dictExpected = {"dictTestAxes": {
        "sUnitTest": "untested", "sIntegrity": "passed",
        "sQualitative": "untested", "sQuantitative": "untested"},
        "dictTestAnswers": _fdictHubAnswers("untested")}
    assert testCategoryVerdict.fdictVerdictARunWouldGive(
        dictStep, {}, {"integrity": 0}) == dictExpected
    assert testCategoryVerdict.fdictVerdictARunWouldGive(dictStep, {
        "integrity": _fdictState("passed", bHasMarkerInfo=False)},
        {"integrity": 0}) == dictExpected


def testAStepWithNoCategoriesIsJudgedByItsExitStatus():
    """With nothing to fold, the commands' exit status is the whole verdict.

    The step's one test command sits outside the categories, and the
    step declares no output data file, so it owes no category an
    answer: the hub's verdict is the command's own result.
    """
    dictStep = {"sName": "Step A", "sDirectory": "StepA", "dictTests": {},
                "saTestCommands": ["run it"],
                "dictVerification": {"sUnitTest": "untested"}}
    assert testCategoryVerdict.fdictVerdictARunWouldGive(
        dictStep, {}, {"legacy": 0}) == {
            "dictTestAxes": {"sUnitTest": "passed"},
            "dictTestAnswers": _fdictHubAnswers(
                "passed", "not-required", S_NO_DATA_OUTPUTS)}
    assert testCategoryVerdict.fdictVerdictARunWouldGive(
        dictStep, {}, {"legacy": 2}) == {
            "dictTestAxes": {"sUnitTest": "failed"},
            "dictTestAnswers": _fdictHubAnswers(
                "failed", "not-required", S_NO_DATA_OUTPUTS)}


@pytest.mark.falsification
def testAnAxisTheHubLeftAtErrorIsNeverReplacedByAnExitStatus():
    """``error`` is the hub's word; a command that exited 0 does not unsay it.

    The category's commands ran in the pipeline and exited 0, and the
    marker is silent. The axes the event carries keep ``error``, and
    the aggregate folds it: not a pass.

    Kills: setting a category from its exit code although the hub left
    it at error.
    """
    dictStep = _fdictStepWithThreeCategories(
        sIntegrity="passed", sQualitative="error", sQuantitative="passed")
    assert testCategoryVerdict.fdictVerdictARunWouldGive(dictStep, {}, {
        "integrity": 0, "qualitative": 0, "quantitative": 0}) == {
            "dictTestAxes": {
                "sUnitTest": "untested", "sIntegrity": "passed",
                "sQualitative": "error", "sQuantitative": "passed"},
            # An errored category is a failed verdict, never a pass.
            "dictTestAnswers": _fdictHubAnswers("failed")}


def testACategoryShowingAnErrorKeepsItAndIsLeftOffTheEvent():
    dictStep = _fdictStepWithThreeCategories(sQualitative="error")
    dictVerdict = testCategoryVerdict.fdictVerdictARunWouldGive(dictStep, {
        "qualitative": _fdictState("passed"),
        "quantitative": _fdictState("passed")}, {"quantitative": 0})
    assert sorted(dictVerdict["dictCategoryStates"]) == ["quantitative"]
