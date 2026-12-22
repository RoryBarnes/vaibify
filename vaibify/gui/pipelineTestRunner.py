"""Test execution within pipeline steps."""

__all__ = [
    "fiRunAllTests",
    "fsDescribeUnrecordableTestRun",
]

import asyncio
import posixpath
from datetime import datetime, timezone

from . import testCategoryVerdict
from . import workflowManager
from .determinismEnvironment import S_WORKFLOW_PATH_KEY
from .rerunEvidence import S_RERUN_EVIDENCE_KEY
from .pipelineUtils import (
    fsLabelFromStepIndex,
    _fnEmitBanner,
    _fnEmitCompletion,
    _fnEmitStepResult,
    _fdictBuildWorkflowVars,
    _fnRecordRunStats,
)


def _flistResolveTestCommands(dictStep):
    """Return test commands from structured tests or legacy list."""
    return workflowManager.flistResolveTestCommands(dictStep)


async def _fiRunTestCommands(
    connectionDocker, sContainerId, dictStep,
    sStepDirectory, dictVariables, fnStatusCallback,
    iStepNumber, sStepLabel="",
):
    """Run test commands per category and emit results."""
    listTestCommands = _flistResolveTestCommands(dictStep)
    if not listTestCommands:
        return 0
    await fnStatusCallback(
        {"sType": "output", "sLine": "--- Running unit tests ---"}
    )
    tMarkerReader = _ftMarkerReaderOfRun(
        connectionDocker, sContainerId, dictStep, dictVariables)
    setRunIdsBefore = await _fsetRunIdsBeforeTheTests(tMarkerReader)
    try:
        dictCategoryResults = await _fdictRunTestsByCategory(
            connectionDocker, sContainerId, dictStep,
            sStepDirectory, dictVariables, fnStatusCallback,
            sStepLabel=sStepLabel,
        )
        listAllLog = _flistCollectCategoryLogs(dictCategoryResults)
        await _fnWriteTestLog(
            connectionDocker, sContainerId, iStepNumber, listAllLog,
            dictVariables.get("sRepoRoot", ""),
        )
        dictVerdict = await _fdictVerdictOfTheTests(
            tMarkerReader, setRunIdsBefore, dictCategoryResults)
    except BaseException:
        # The marker was never read again: close the hub's watch on it.
        if tMarkerReader:
            testCategoryVerdict.fnStopWatchingForRuns(*tMarkerReader[1:])
        raise
    await _fnEmitPerCategoryResults(
        fnStatusCallback, iStepNumber, dictCategoryResults, dictVerdict)
    return _fiAggregateTestExitCode(dictCategoryResults)


def _ftMarkerReaderOfRun(connectionDocker, sContainerId, dictStep, dictVariables):
    """Return what reading this step's test marker takes, or () for a rerun.

    The marker is found from the project repository and the workflow's
    own file, both of which the run's variables carry. The attestation
    rerun reads none: its tests run in a shadow copy, and its events
    describe that copy, never the project the dashboard shows.
    """
    if dictVariables.get(S_RERUN_EVIDENCE_KEY) is not None:
        return ()
    dictWorkflowOfRun = {
        "sProjectRepoPath": dictVariables.get("sRepoRoot", ""),
        workflowManager.S_LOADED_FROM_KEY: dictVariables.get(
            S_WORKFLOW_PATH_KEY, ""),
    }
    return (connectionDocker, sContainerId, dictWorkflowOfRun, dictStep)


async def _fsetRunIdsBeforeTheTests(tMarkerReader):
    """Return the run ids the marker holds before the tests run.

    Also opens the hub's watch on the marker, so a poll that reads it
    while the tests run knows the new run is the hub's own.
    """
    if not tMarkerReader:
        return set()
    setRunIds = await asyncio.to_thread(
        testCategoryVerdict.fsetRunIdsOnRecord, *tMarkerReader)
    # Opened here, with no await before the tests start, so a cancelled
    # read cannot leave a watch that nothing closes.
    testCategoryVerdict.fnWatchForRunsOfStep(*tMarkerReader[1:], setRunIds)
    return setRunIds


async def _fdictVerdictOfTheTests(
    tMarkerReader, setRunIdsBefore, dictCategoryResults,
):
    """Return the hub's verdict on the runs just made; {} for a rerun.

    The exit status of a test command says nothing about a test file
    the command did not run, so the event carries what the marker says
    of the runs this step just made (``testCategoryVerdict``), and the
    hub's value for each test axis (``dictTestAxes``) for the page to
    store as given. Nothing here writes to the step: the page applies
    the event and the poll owns the step's saved state. With no
    marker, one that could not be read, or one that speaks for no
    category, the axes are what the hub makes of the exit statuses,
    and an axis it left at ``error`` stays there.
    """
    if not tMarkerReader:
        return {}
    dictCategoryStates = await asyncio.to_thread(
        testCategoryVerdict.fdictCategoryStatesOfRuns,
        *tMarkerReader, setRunIdsBefore)
    return testCategoryVerdict.fdictVerdictARunWouldGive(
        tMarkerReader[3], dictCategoryStates, {
            _DICT_GROUP_INVOCATION_SECTIONS[sGroupKey]:
                dictResult["iExitCode"]
            for sGroupKey, dictResult in dictCategoryResults.items()})


async def _fdictRunTestsByCategory(
    connectionDocker, sContainerId, dictStep,
    sStepDirectory, dictVariables, fnStatusCallback, sStepLabel="",
):
    """Run each test group separately, return {sGroupKey: dict}."""
    dictResults = {}
    dictGroups = workflowManager.fdictResolveTestCommandGroups(dictStep)
    for sGroupKey, listCommands in dictGroups.items():
        dictResults[sGroupKey] = await _fdictRunOneCategoryCommands(
            connectionDocker, sContainerId, listCommands,
            sStepDirectory, dictVariables, fnStatusCallback,
            sInvocationScope=_fsGroupInvocationScope(sStepLabel, sGroupKey),
        )
    return dictResults


# Each test group's commands, named as the rerun's invocation sections.
_DICT_GROUP_INVOCATION_SECTIONS = {
    "dictIntegrity": "integrity",
    "dictQualitative": "qualitative",
    "dictQuantitative": "quantitative",
    workflowManager.S_LEGACY_TEST_GROUP: "legacy",
}


def _fsGroupInvocationScope(sStepLabel, sGroupKey):
    """Return ``<step label>.<section>`` for a group, or "" without a label."""
    if not sStepLabel:
        return ""
    return f"{sStepLabel}.{_DICT_GROUP_INVOCATION_SECTIONS[sGroupKey]}"


async def _fdictRunOneCategoryCommands(
    connectionDocker, sContainerId, listCommands,
    sStepDirectory, dictVariables, fnStatusCallback, sInvocationScope="",
):
    """Run commands for one test category, return result dict."""
    from .pipelineLogger import ffBuildLoggingCallback
    from .pipelineRunner import _ftRunCommandList  # noqa: deferred to avoid cycle

    listLog = []
    fnLog = ffBuildLoggingCallback(fnStatusCallback, listLog)
    iExitCode, _ = await _ftRunCommandList(
        connectionDocker, sContainerId, listCommands,
        sStepDirectory, dictVariables, fnLog,
        sInvocationScope=sInvocationScope,
    )
    return {
        "iExitCode": iExitCode,
        "sOutput": "\n".join(listLog),
    }


async def _fnEmitPerCategoryResults(
    fnStatusCallback, iStepNumber, dictCategoryResults, dictVerdict=None,
):
    """Emit testResult events with per-category detail.

    ``dictVerdict`` adds the marker's category states and the aggregate
    they fold to, for the categories the marker speaks for; the page
    then takes the exit statuses below only for the rest.
    """
    dictCatDetail = {}
    listAllOutput = []
    for sCatKey, dictResult in dictCategoryResults.items():
        bPassed = dictResult["iExitCode"] == 0
        sCatOutput = dictResult.get("sOutput", "")
        dictCatDetail[sCatKey] = {
            "sStatus": "passed" if bPassed else "failed",
            "sOutput": sCatOutput,
        }
        listAllOutput.append(sCatOutput)
    bAllPassed = all(
        d["sStatus"] == "passed" for d in dictCatDetail.values()
    )
    sAggResult = "passed" if bAllPassed else "failed"
    dictEvent = {
        "sType": "testResult",
        "iStepNumber": iStepNumber,
        "sResult": sAggResult,
        "sOutput": "\n".join(listAllOutput),
        "dictCategoryResults": dictCatDetail,
    }
    dictEvent.update(dictVerdict or {})
    await fnStatusCallback(dictEvent)


def _fiAggregateTestExitCode(dictCategoryResults):
    """Return 0 if all categories passed, 1 otherwise."""
    for dictResult in dictCategoryResults.values():
        if dictResult.get("iExitCode", 1) != 0:
            return 1
    return 0


def _flistCollectCategoryLogs(dictCategoryResults):
    """Collect all log lines from category results."""
    listLines = []
    for dictResult in dictCategoryResults.values():
        sOutput = dictResult.get("sOutput", "")
        if sOutput:
            listLines.extend(sOutput.split("\n"))
    return listLines


async def _fnWriteTestLog(
    connectionDocker, sContainerId, iStepNumber, listLogLines,
    sProjectRepoPath,
):
    """Write test output to a log file in the project's logs directory.

    The directory is created here, never assumed. ``.vaibify/logs`` is
    gitignored, so a fresh clone has none and neither does the shadow
    copy a Level 3 verification exports; the runner creates one only
    under the workflow's ``sProjectRepoPath``, which on the dashboard's
    shadow lane names the live repository rather than the copy these
    tests ran in. Assumed, every test log there was lost.
    """
    from .pipelineLogger import _fsEnsureLogsDirectory, fnWriteLogToContainer
    sLogsDir = await _fsEnsureLogsDirectory(
        connectionDocker, sContainerId, sProjectRepoPath,
    )
    sTimestamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    sFilename = f"test_Step{iStepNumber:02d}_{sTimestamp}.log"
    sLogPath = posixpath.join(sLogsDir, sFilename)
    await fnWriteLogToContainer(
        connectionDocker, sContainerId, sLogPath, listLogLines
    )


async def fiRunAllTests(
    connectionDocker, sContainerId, dictWorkflow,
    sWorkdir, fnStatusCallback,
):
    """Run unit tests for all enabled steps.

    The test-support files are refreshed uncached first, as a pipeline
    run does, because a missing marker plugin leaves the poll showing
    the previous run's verdict. One that cannot be refreshed refuses
    the run before any test starts.
    """
    await fnStatusCallback(
        {"sType": "started", "sCommand": "runAllTests"}
    )
    dictVars = _fdictBuildWorkflowVars(dictWorkflow)
    from .pipelineRunner import (
        _fnAnnounceDeterminismEpochSource, _fnInjectDeterminismEnvPrefix,
        _flistRefreshConftestsBeforeRun,
    )
    listRefreshFailures = await asyncio.to_thread(
        _flistRefreshConftestsBeforeRun,
        connectionDocker, sContainerId, dictWorkflow,
    )
    if listRefreshFailures:
        sRefusal = fsDescribeUnrecordableTestRun(listRefreshFailures)
        await fnStatusCallback(
            {"sType": "preflightFailed", "listErrors": [sRefusal]})
        await _fnEmitCompletion(fnStatusCallback, 1)
        return 1
    await _fnInjectDeterminismEnvPrefix(
        connectionDocker, sContainerId, dictWorkflow, dictVars,
    )
    await _fnAnnounceDeterminismEpochSource(fnStatusCallback, dictVars)
    iFinalExitCode = await _fiRunTestsForAllSteps(
        connectionDocker, sContainerId, dictWorkflow,
        dictVars, fnStatusCallback,
    )
    await _fnEmitCompletion(fnStatusCallback, iFinalExitCode)
    return iFinalExitCode


def fsDescribeUnrecordableTestRun(listRefreshFailures):
    """Return why a test run was refused, naming the files to fix.

    The marker those files write is how the dashboard learns a run's
    result; without it a run answers once and every later poll keeps
    the PREVIOUS run's verdict, a pass shown over a failure.
    """
    return (
        " ".join(listRefreshFailures)
        + " The tests were not run: their result could not have been "
        "recorded, and the dashboard would have kept showing the "
        "previous run's. Make those files writable, then run the "
        "tests again."
    )


async def _fiRunTestsForAllSteps(
    connectionDocker, sContainerId, dictWorkflow,
    dictVars, fnStatusCallback,
):
    """Iterate enabled steps and run their test commands."""
    iFinalExitCode = 0
    listSteps = dictWorkflow.get("listSteps", [])
    for iIndex, dictStep in enumerate(listSteps):
        if not dictStep.get("bRunEnabled", True):
            continue
        if not _flistResolveTestCommands(dictStep):
            continue
        iStepNumber = iIndex + 1
        iExitCode = await _fiRunStepTests(
            connectionDocker, sContainerId, dictStep,
            dictVars, fnStatusCallback, iStepNumber,
            dictWorkflow,
        )
        if iExitCode != 0:
            iFinalExitCode = 1
    return iFinalExitCode


async def _fnEmitStepBanner(
    fnStatusCallback, iStepNumber, dictStep, dictWorkflow,
):
    """Emit banner and stepStarted event for a step."""
    sStepName = dictStep.get("sName", f"Step {iStepNumber}")
    sStepLabel = fsLabelFromStepIndex(dictWorkflow, iStepNumber - 1)
    await _fnEmitBanner(
        fnStatusCallback, iStepNumber, sStepName,
        sStepLabel=sStepLabel,
    )
    await fnStatusCallback(
        {"sType": "stepStarted", "iStepNumber": iStepNumber}
    )


async def _fiRunStepTests(
    connectionDocker, sContainerId, dictStep,
    dictVars, fnStatusCallback, iStepNumber,
    dictWorkflow,
):
    """Run tests for a single step and emit results."""
    sStepDirectory = workflowManager.fsResolveStepWorkdir(
        dictStep.get("sDirectory", ""), dictVars,
    )
    await _fnEmitStepBanner(
        fnStatusCallback, iStepNumber, dictStep, dictWorkflow,
    )
    iExitCode = await _fiRunTestCommands(
        connectionDocker, sContainerId, dictStep,
        sStepDirectory, dictVars, fnStatusCallback,
        iStepNumber,
    )
    await _fnEmitStepResult(
        fnStatusCallback, iStepNumber, iExitCode, bFromTestRun=True,
    )
    return iExitCode
