"""What a step's test categories read, for the poll and for a test run.

One derivation serves both readers. A category's state is the marker
contract's fold over every test file present in the step's ``tests/``
folder (``testMarkerContract``), with each file's coverage by the
step's declared commands beside it (``testCommandCoverage``), so the
state names any file that holds the category back and that no command
is known to run.

The poll judges every recorded run against the files' hashes. A route
that has just run tests holds no such verdicts, so it vouches only for
the runs it made (``setRunsJudgedHere``): a present file with no result
from those runs reads untested in the route's answer, never passed. A
successful command therefore cannot paint an incomplete category green
for the poll to take back. The exit status sets a category only where
the marker does not speak for it at all.

The files a category names ride on the step as the transient
``dictUnrunTestFiles`` annotation, written whenever the states are
applied, which is where the Level 1 gate reads its hint from.
"""

import logging
import posixpath

from . import testCommandCoverage
from . import testMarkerContract


__all__ = [
    "T_MARKER_CATEGORIES",
    "fdictApplyVerdictOfRun",
    "fdictCategoryStatesOfRuns",
    "fdictDeriveCategoryStates",
    "fdictVerdictARunWouldGive",
    "flistCategoriesARunSpeaksFor",
    "fnAnnotateUnrunTestFiles",
    "fsCategoryOfTestFile",
    "fsetRunIdsOnRecord",
    "ftRunThenReadCategoryStates",
]

logger = logging.getLogger("vaibify")

T_MARKER_CATEGORIES = ("integrity", "qualitative", "quantitative")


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
    return dictStates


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


def fsetRunIdsOnRecord(connectionDocker, sContainerId, dictWorkflow, dictStep):
    """Return the run ids the step's marker holds now.

    Read before a route runs tests, so the runs it then makes are the
    ones the marker gained, told apart without comparing two clocks.
    """
    dictMarker, _dictFileInfo = _ftReadMarkerAndFiles(
        connectionDocker, sContainerId, dictWorkflow, dictStep)
    return set((dictMarker or {}).get("dictRuns") or {})


def fdictCategoryStatesOfRuns(
    connectionDocker, sContainerId, dictWorkflow, dictStep, setRunIdsBefore,
):
    """Return the category states the runs made since ``setRunIdsBefore`` give.

    ``{}`` when the step has no marker: nothing recorded the run, and
    the exit status is then all there is.
    """
    dictMarker, dictFileInfo = _ftReadMarkerAndFiles(
        connectionDocker, sContainerId, dictWorkflow, dictStep)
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
    genericResult = fgenericRunTheTests()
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
            "sUnitTest": dictVerification.get("sUnitTest", "untested")}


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


def _fdictStepAsItsExitCodesLeaveIt(dictStep, dictExitCodeByCategory):
    """Return a copy of the step with each run category set by its exit code.

    What a route's own recording leaves on the step before the marker's
    verdict is applied: the aggregate from whether every group exited
    0, and each category that ran from its own exit code.
    """
    from . import truthDerivation
    dictVerification = dict((dictStep or {}).get("dictVerification") or {})
    dictVerification["sUnitTest"] = (
        truthDerivation.fsResolveUnitTestFromExitCode(int(any(
            iExitCode != 0 for iExitCode in dictExitCodeByCategory.values()))))
    for sCategory in T_MARKER_CATEGORIES:
        if sCategory in dictExitCodeByCategory:
            dictVerification["s" + sCategory.capitalize()] = (
                truthDerivation.fsResolveUnitTestFromExitCode(
                    dictExitCodeByCategory[sCategory]))
    return dict(dictStep or {}, dictVerification=dictVerification)


def fdictVerdictARunWouldGive(
    dictStep, dictCategoryStates, dictExitCodeByCategory,
):
    """Return a whole-step run's verdict without changing the step.

    For a caller that reports a run and does not own the step's saved
    state -- the pipeline runner, whose events the page applies and
    whose step the poll writes. ``dictExitCodeByCategory`` holds every
    test group's exit code, by marker category where the group is one.
    The answer has the shape ``fdictApplyVerdictOfRun`` gives, and is
    ``{}`` when the marker speaks for no category: the exit status is
    then all there is, and the caller reports it as it always did.
    """
    dictProbe = _fdictStepAsItsExitCodesLeaveIt(
        dictStep, dictExitCodeByCategory or {})
    dictVerdict = _fdictSettleVerdictOnStep(
        dictProbe, "", dictCategoryStates,
        flistCategoriesARunSpeaksFor(dictStep))
    return dictVerdict if dictVerdict["dictCategoryStates"] else {}
