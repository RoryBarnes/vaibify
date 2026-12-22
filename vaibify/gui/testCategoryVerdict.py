"""What a step's test categories read, for the poll and for a test run.

One derivation serves both readers. A category's state is the marker
contract's fold over every test file present in the step's ``tests/``
folder (``testMarkerContract``), with each file's coverage by the
step's declared commands beside it (``testCommandCoverage``), so the
state names any file that holds the category back and that no command
is known to run. It also carries the hub's warning about a file no
command names whose results still pass (``sUndeclaredPassingNote``):
nothing is held back, the step keeps its level, and the researcher is
told before the step's outputs next change.

The poll judges every recorded run against the files' hashes. A route
that has just run tests holds no such verdicts, so it vouches only for
the runs it made (``setRunsJudgedHere``): a present file with no result
from those runs reads untested in the route's answer, never passed. A
successful command therefore cannot paint an incomplete category green
for the poll to take back. The exit status sets a category only where
the marker does not speak for it at all.

Every answer carries ``dictTestAxes``: the hub's own value for each of
the step's test axes, for the page to store as given. The page derives
none of them, so a value only the hub can decide -- ``error`` for a
category whose standards were refused, ``unnecessary`` -- reaches the
screen and the saved step unchanged. And an exit status alone never
writes a passing aggregate after a saved test's run: where the marker
gives no verdict for that test, the aggregate is what the category
axes fold to, and the answer says that no marker verdict exists.

The files a category names ride on the step as the transient
``dictUnrunTestFiles`` annotation, written whenever the states are
applied, which is where the Level 1 gate reads its hint from.
"""

import logging
import posixpath

from . import hubStartedTestRuns
from . import testCommandCoverage
from . import testMarkerContract


__all__ = [
    "S_NO_MARKER_VERDICT",
    "T_MARKER_CATEGORIES",
    "T_TEST_AXIS_KEYS",
    "fdictApplyVerdictOfRun",
    "fdictApplyVerdictOfSavedTest",
    "fdictCategoryStatesOfRuns",
    "fdictDeriveCategoryStates",
    "fdictTestAxesOfStep",
    "fdictVerdictARunWouldGive",
    "flistCategoriesARunSpeaksFor",
    "fnAnnotateUnrunTestFiles",
    "fnStopWatchingForRuns",
    "fnWatchForRunsOfStep",
    "fsCategoryOfTestFile",
    "fsetRunIdsOnRecord",
    "ftRunThenReadCategoryStates",
]

logger = logging.getLogger("vaibify")

T_MARKER_CATEGORIES = ("integrity", "qualitative", "quantitative")
T_TEST_AXIS_KEYS = ("sUnitTest", "sIntegrity", "sQualitative", "sQuantitative")

# Said of a saved test that exited 0 when the marker gave no verdict for
# it: its file name puts it in no test category, or the run recorded no
# result for the category it names.
S_NO_MARKER_VERDICT = (
    "The test exited 0. No recorded result of this run counts toward "
    "the step's test categories, so it did not change the step's "
    "unit-test verdict. Run the step's tests to judge the step.")


def fdictDeriveCategoryStates(
    dictWorkflow, dictStep, dictMarker, dictFileInfo, *,
    dictRunVerdicts=None, dictOutputMtimes=None,
    dictMatchedPathsByRun=None, setRunsJudgedHere=None,
):
    """Return a step's category states, each with its unrun-files sentence.

    ``dictFileInfo`` is the step's entry of the test-file listing
    (``listFiles``, ``dictMtimes``). The keyword evidence is the
    poll's; a test-run route passes ``setRunsJudgedHere`` instead.
    """
    listFiles = (dictFileInfo or {}).get("listFiles", [])
    dictStates = testMarkerContract.fdictCategoryStatesFromMarker(
        dictMarker, listFiles, (dictFileInfo or {}).get("dictMtimes", {}),
        dictRunVerdicts or {}, dictOutputMtimes or {},
        dictMatchedPathsByRun or {},
        dictCoverageByFile=testCommandCoverage.fdictCoverageOfTestFiles(
            dictStep, listFiles,
            (dictWorkflow or {}).get("sProjectRepoPath", "")),
        setRunsJudgedHere=setRunsJudgedHere,
    )
    for sCategory, dictState in dictStates.items():
        dictState["sUnrunFilesNote"] = (
            testCommandCoverage.fsDescribeUnrunFiles(sCategory, dictState))
        _fnWarnOfUndeclaredPassingFiles(dictStep, sCategory, dictState)
    return dictStates


def _fnWarnOfUndeclaredPassingFiles(dictStep, sCategory, dictState):
    """Write one category's warning about files that pass and no command names.

    Such a file holds nothing back, so this changes no state and feeds
    no blocker: it is a sentence beside a passing category. It is
    written only for a category the step counts. One the step declares
    not applicable is left out of the unit tests whatever the marker
    says, so nothing recorded about it can stop being current; its
    list is emptied with its sentence, because the list is what the
    sentence would be about.
    """
    from .testStatusManager import _fbCategoryDemandsAResult
    sKey = testCommandCoverage.S_UNDECLARED_PASSING_FILES_KEY
    if not _fbCategoryDemandsAResult(
            dictStep or {}, "dict" + sCategory.capitalize(),
            "s" + sCategory.capitalize()):
        dictState[sKey] = []
    dictState["sUndeclaredPassingNote"] = (
        testCommandCoverage.fsDescribeUndeclaredPassingFiles(
            sCategory, dictState.get(sKey) or []))


def _fnSetUnrunFilesOfStep(dictStep, dictUnrunFiles):
    """Write or clear one step's transient unrun-files annotation."""
    if dictUnrunFiles:
        dictStep[testCommandCoverage.S_UNRUN_FILES_KEY] = dictUnrunFiles
    else:
        dictStep.pop(testCommandCoverage.S_UNRUN_FILES_KEY, None)


def fnAnnotateUnrunTestFiles(dictWorkflow, dictTestMarkers):
    """Annotate every step with the unrun files its category states name.

    A step whose marker gave no states loses the annotation: nothing is
    known about its files, and an old note would outlive its evidence.
    """
    for iIndex, dictStep in enumerate(
            (dictWorkflow or {}).get("listSteps", []) or []):
        if not isinstance(dictStep, dict):
            continue
        dictEntry = (dictTestMarkers or {}).get(str(iIndex)) or {}
        _fnSetUnrunFilesOfStep(
            dictStep, testCommandCoverage.fdictUnrunFilesByCategory(
                dictEntry.get("dictCategoryStates")))


def fsCategoryOfTestFile(sFilePath):
    """Return the marker category a test file's name declares, or ""."""
    sCategory = testMarkerContract.fsCategoryOfFileName(
        posixpath.basename(sFilePath or ""))
    return sCategory if sCategory in T_MARKER_CATEGORIES else ""


# ---------------------------------------------------------------------------
# A test-run route's answer: the runs it made, and nothing more
# ---------------------------------------------------------------------------


def _fdictFetchStepTestInfo(
    connectionDocker, sContainerId, dictWorkflow, sDirectory,
):
    """Return the poll's marker-and-listing answer for one step directory.

    ``{}`` when it cannot be read: a test run is never failed for want
    of its own record, and the exit status is then all there is until
    the next poll reads the marker.
    """
    from vaibify.config.mutationAdmission import fnReRaiseControlPlaneRefusal
    from . import workflowManager
    from .fileStatusManager import fsWorkflowSlugFromPath
    from .routes.pipelineRoutes import _fdictFetchTestMarkers
    try:
        dictTestInfo = _fdictFetchTestMarkers(
            connectionDocker, sContainerId, [sDirectory],
            dictWorkflow.get("sProjectRepoPath", ""),
            fsWorkflowSlugFromPath(
                workflowManager.fsWorkflowLoadedFromPath(dictWorkflow)),
        )
    except Exception as error:  # noqa: BLE001 -- see the docstring
        fnReRaiseControlPlaneRefusal(error)
        logger.warning("test marker not read after a run: %s", error)
        return {}
    return dictTestInfo if isinstance(dictTestInfo, dict) else {}


def _ftReadMarkerAndFiles(connectionDocker, sContainerId, dictWorkflow, dictStep):
    """Return ``(dictMarker, dictFileInfo)`` for one step, as the poll reads them."""
    from .fileStatusManager import fsMarkerNameFromStepDirectory
    sDirectory = dictStep.get("sDirectory", "")
    if not sDirectory:
        return (None, {})
    dictTestInfo = _fdictFetchStepTestInfo(
        connectionDocker, sContainerId, dictWorkflow, sDirectory)
    dictMarker = testMarkerContract.fdictNormalizeMarker(
        (dictTestInfo.get("markers") or {}).get(
            fsMarkerNameFromStepDirectory(sDirectory)))
    dictFileInfo = (dictTestInfo.get("testFiles") or {}).get(sDirectory)
    return (dictMarker, dictFileInfo if isinstance(dictFileInfo, dict)
            else {})


def _ftMarkerOfStep(sContainerId, dictWorkflow, dictStep):
    """Return the name ``hubStartedTestRuns`` knows a step's marker by."""
    from . import workflowManager
    from .fileStatusManager import fsWorkflowSlugFromPath
    return (sContainerId, (dictWorkflow or {}).get("sProjectRepoPath", ""),
            fsWorkflowSlugFromPath(
                workflowManager.fsWorkflowLoadedFromPath(dictWorkflow)),
            (dictStep or {}).get("sDirectory", ""))


def fsetRunIdsOnRecord(connectionDocker, sContainerId, dictWorkflow, dictStep):
    """Return the run ids the step's marker holds now.

    Read before a route runs tests, so the runs it then makes are the
    ones the marker gained, told apart without comparing two clocks.
    """
    dictMarker, _dictFileInfo = _ftReadMarkerAndFiles(
        connectionDocker, sContainerId, dictWorkflow, dictStep)
    return set((dictMarker or {}).get("dictRuns") or {})


def fnWatchForRunsOfStep(sContainerId, dictWorkflow, dictStep, setRunIdsBefore):
    """Open the hub's watch on a step's marker as its tests start.

    Until ``fdictCategoryStatesOfRuns`` or ``fnStopWatchingForRuns``
    closes it, a run the marker gains is one this hub started
    (``hubStartedTestRuns``), and a poll that lands meanwhile says so.
    """
    hubStartedTestRuns.fnWatchForRuns(
        _ftMarkerOfStep(sContainerId, dictWorkflow, dictStep),
        setRunIdsBefore)


def fnStopWatchingForRuns(sContainerId, dictWorkflow, dictStep):
    """Close the watch of a run that ended with no second marker reading."""
    hubStartedTestRuns.fnStopWatching(
        _ftMarkerOfStep(sContainerId, dictWorkflow, dictStep))


def fdictCategoryStatesOfRuns(
    connectionDocker, sContainerId, dictWorkflow, dictStep, setRunIdsBefore,
):
    """Return the category states the runs made since ``setRunIdsBefore`` give.

    ``{}`` when the step has no marker: nothing recorded the run, and
    the exit status is then all there is.
    """
    try:
        dictMarker, dictFileInfo = _ftReadMarkerAndFiles(
            connectionDocker, sContainerId, dictWorkflow, dictStep)
    except BaseException:
        fnStopWatchingForRuns(sContainerId, dictWorkflow, dictStep)
        raise
    hubStartedTestRuns.fnRecordRunsSince(
        _ftMarkerOfStep(sContainerId, dictWorkflow, dictStep),
        (dictMarker or {}).get("dictRuns") or {})
    if dictMarker is None:
        return {}
    return fdictDeriveCategoryStates(
        dictWorkflow, dictStep, dictMarker, dictFileInfo,
        setRunsJudgedHere=set(
            dictMarker.get("dictRuns") or {}) - set(setRunIdsBefore or ()),
    )


def ftRunThenReadCategoryStates(
    connectionDocker, sContainerId, dictWorkflow, dictStep,
    fgenericRunTheTests,
):
    """Run tests; return ``(genericResult, dictCategoryStates)`` for those runs.

    The marker's run ids are read before and after, inside the caller's
    worker, so the states are judged on the runs this request made and
    on nothing older.
    """
    setRunIdsBefore = fsetRunIdsOnRecord(
        connectionDocker, sContainerId, dictWorkflow, dictStep)
    fnWatchForRunsOfStep(sContainerId, dictWorkflow, dictStep, setRunIdsBefore)
    try:
        genericResult = fgenericRunTheTests()
    except BaseException:
        fnStopWatchingForRuns(sContainerId, dictWorkflow, dictStep)
        raise
    return genericResult, fdictCategoryStatesOfRuns(
        connectionDocker, sContainerId, dictWorkflow, dictStep,
        setRunIdsBefore)


def flistCategoriesARunSpeaksFor(dictStep):
    """Return the marker categories a whole-step run speaks for.

    Every category but one showing ``error``: its standards were refused
    before a command ran, or it could not be generated, so no run
    speaks for it and the error must stay on screen. The step's other
    test group may run files of any category.
    """
    dictVerification = (dictStep or {}).get("dictVerification") or {}
    return [
        sCategory for sCategory in T_MARKER_CATEGORIES
        if dictVerification.get(
            "s" + sCategory.capitalize()) != "error"]


def _fdictStatesTheMarkerSpeaksFor(dictCategoryStates, listCategories):
    """Return the states of the named categories the marker speaks for."""
    return {
        sCategory: dictCategoryStates[sCategory]
        for sCategory in listCategories
        if (dictCategoryStates.get(sCategory) or {}).get("bHasMarkerInfo")}


def _fnMergeUnrunFilesOfStep(dictStep, dictSpoken, listCategories):
    """Replace the annotation's entries for the categories this run judged."""
    dictUnrunFiles = {
        sCategory: dictEntry for sCategory, dictEntry in (
            dictStep.get(testCommandCoverage.S_UNRUN_FILES_KEY) or {}).items()
        if sCategory not in listCategories}
    dictUnrunFiles.update(
        testCommandCoverage.fdictUnrunFilesByCategory(dictSpoken))
    _fnSetUnrunFilesOfStep(dictStep, dictUnrunFiles)


def _fdictSettleVerdictOnStep(
    dictStep, sStepLabel, dictCategoryStates, listCategories,
):
    """Write a run's verdict onto ``dictStep``; return what a page needs of it.

    Only ``listCategories`` are touched, and of those only the ones the
    marker speaks for: any other keeps the value it holds. The
    aggregate is refolded from the axes, as the poll refolds it.
    """
    from .routes.pipelineRoutes import _fbApplyCategoryStates
    from .testStatusManager import (
        _flistEligibleCategoryStates, _fnUpdateAggregateTestState,
    )
    dictVerification = dictStep.setdefault("dictVerification", {})
    dictSpoken = _fdictStatesTheMarkerSpeaksFor(
        dictCategoryStates or {}, listCategories)
    _fbApplyCategoryStates(
        dictVerification, dictSpoken, sStepLabel=sStepLabel)
    _fnMergeUnrunFilesOfStep(dictStep, dictSpoken, listCategories)
    if dictSpoken and _flistEligibleCategoryStates(dictStep):
        _fnUpdateAggregateTestState(dictStep)
    return {"dictCategoryStates": dictSpoken,
            "sUnitTest": dictVerification.get("sUnitTest", "untested"),
            "dictTestAxes": fdictTestAxesOfStep(dictStep)}


def fdictTestAxesOfStep(dictStep):
    """Return the step's test axes as the hub holds them, for a page to store.

    The hub's verdict as given: the aggregate and each category the
    step carries, in the hub's own words. A page that stores these
    never derives a value from an exit status.
    """
    dictVerification = (dictStep or {}).get("dictVerification") or {}
    return {sKey: dictVerification[sKey] for sKey in T_TEST_AXIS_KEYS
            if sKey in dictVerification}


def fdictApplyVerdictOfRun(
    dictWorkflow, iStepIndex, dictCategoryStates, listCategories,
):
    """Apply a run's category states to the step; return what the page needs.

    Only ``listCategories`` -- the categories whose commands this
    request ran -- are touched, and of those only the ones the marker
    speaks for: any other keeps the value the exit status gave it. The
    answer carries the applied states and the aggregate as saved.
    """
    from .pipelineUtils import fsLabelFromStepIndex
    return _fdictSettleVerdictOnStep(
        dictWorkflow["listSteps"][iStepIndex],
        fsLabelFromStepIndex(dictWorkflow, iStepIndex),
        dictCategoryStates, listCategories)


def _fsAggregateOfExitCodes(dictProbe, dictExitCodeByCategory):
    """Return the aggregate a whole-step run's exit codes give.

    A failure anywhere is a failure. With none, the aggregate is what
    the category axes fold to wherever the step has categories, so an
    axis the hub left at ``error`` is never folded into a pass; the
    exit status itself decides only for a step that declares none.
    """
    from . import truthDerivation
    from .testStatusManager import _flistEligibleCategoryStates
    if any(iExitCode != 0 for iExitCode in dictExitCodeByCategory.values()):
        return truthDerivation.fsResolveUnitTestFromExitCode(1)
    listStates = _flistEligibleCategoryStates(dictProbe)
    if not listStates:
        return truthDerivation.fsResolveUnitTestFromExitCode(0)
    return truthDerivation.fsAggregateUnitTestFromAxes(listStates)


def _fdictStepAsItsExitCodesLeaveIt(dictStep, dictExitCodeByCategory):
    """Return a copy of the step with each run category set by its exit code.

    What a route's own recording leaves on the step before the marker's
    verdict is applied: each category a run speaks for from its own
    exit code, and the aggregate those leave. A category showing
    ``error`` keeps it, as ``flistCategoriesARunSpeaksFor`` says.
    """
    from . import truthDerivation
    dictVerification = dict((dictStep or {}).get("dictVerification") or {})
    for sCategory in flistCategoriesARunSpeaksFor(dictStep):
        if sCategory in dictExitCodeByCategory:
            dictVerification["s" + sCategory.capitalize()] = (
                truthDerivation.fsResolveUnitTestFromExitCode(
                    dictExitCodeByCategory[sCategory]))
    dictProbe = dict(dictStep or {}, dictVerification=dictVerification)
    dictVerification["sUnitTest"] = _fsAggregateOfExitCodes(
        dictProbe, dictExitCodeByCategory)
    return dictProbe


def fdictVerdictARunWouldGive(
    dictStep, dictCategoryStates, dictExitCodeByCategory,
):
    """Return a whole-step run's verdict without changing the step.

    For a caller that reports a run and does not own the step's saved
    state -- the pipeline runner, whose events the page applies and
    whose step the poll writes. ``dictExitCodeByCategory`` holds every
    test group's exit code, by marker category where the group is one.
    The answer has the shape ``fdictApplyVerdictOfRun`` gives. When the
    marker speaks for no category it carries ``dictTestAxes`` alone:
    the exit statuses are then all there is, and the axes are what the
    hub makes of them, so the page still derives nothing.
    """
    dictProbe = _fdictStepAsItsExitCodesLeaveIt(
        dictStep, dictExitCodeByCategory or {})
    dictVerdict = _fdictSettleVerdictOnStep(
        dictProbe, "", dictCategoryStates,
        flistCategoriesARunSpeaksFor(dictStep))
    if dictVerdict["dictCategoryStates"]:
        return dictVerdict
    return {"dictTestAxes": dictVerdict["dictTestAxes"]}


def _fnWithdrawAPassNoMarkerGave(dictStep, sUnitTestBefore):
    """Replace an aggregate the exit status alone set to passed.

    The aggregate is what the category axes fold to; a step with no
    category to fold keeps the value it held before the run.
    """
    from .testStatusManager import (
        _flistEligibleCategoryStates, _fnUpdateAggregateTestState,
    )
    if _flistEligibleCategoryStates(dictStep):
        _fnUpdateAggregateTestState(dictStep)
    else:
        dictStep["dictVerification"]["sUnitTest"] = (
            sUnitTestBefore or "untested")


def fdictApplyVerdictOfSavedTest(
    dictWorkflow, iStepIndex, sFilePath, sUnitTestBefore, dictCategoryStates,
):
    """Apply a saved test's run to the step; return what the page needs.

    One file ran. Its command's exit status proves a failure and
    nothing more: a pass is the marker's to give, for the category the
    file's name declares. Where the marker gives none -- the name
    declares no category, or the run recorded no result for it -- the
    passing aggregate the exit status wrote is withdrawn, and the
    answer carries ``sNoMarkerVerdict`` to say so. ``sUnitTestBefore``
    is the aggregate the step held before this run.
    """
    sCategory = fsCategoryOfTestFile(sFilePath)
    dictVerdict = fdictApplyVerdictOfRun(
        dictWorkflow, iStepIndex, dictCategoryStates,
        [sCategory] if sCategory else [])
    dictStep = dictWorkflow["listSteps"][iStepIndex]
    if dictVerdict["dictCategoryStates"] or (
            dictStep["dictVerification"].get("sUnitTest") != "passed"):
        return dictVerdict
    _fnWithdrawAPassNoMarkerGave(dictStep, sUnitTestBefore)
    return dict(
        dictVerdict, sNoMarkerVerdict=S_NO_MARKER_VERDICT,
        sUnitTest=dictStep["dictVerification"]["sUnitTest"],
        dictTestAxes=fdictTestAxesOfStep(dictStep))
